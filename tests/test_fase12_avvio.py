"""Test della Fase 12, avvio con doppio clic: istanza unica, chiusura automatica, Quit, log.

Nessuna rete esterna: solo il server locale su 127.0.0.1. I tempi della chiusura automatica sono
ridotti con le variabili SELECTA_AUTO_QUIT_* (lifecycle.timing_from_env).
"""

from __future__ import annotations

import configparser
import http.client
import json
import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from selecta import applog, cli, config, instance, lifecycle, raw, server
from selecta.app import create_app
from selecta.lifecycle import Lifecycle, Timing

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
ORIGIN = "http://127.0.0.1:8000"
SAME = {"Sec-Fetch-Site": "same-origin"}


# ---------- Decisione di chiudere (orologio finto) ----------


class Orologio:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _lc(**kw) -> tuple[Lifecycle, Orologio, list]:
    clock, uscite = Orologio(), []
    timing = Timing(page_timeout=90, grace=20, first_page=300, poll=1)
    lc = Lifecycle(enabled=True, request_exit=lambda: uscite.append(1), timing=timing, clock=clock)
    for k, v in kw.items():
        setattr(lc, k, v)
    return lc, clock, uscite


def test_resta_acceso_finche_la_pagina_batte():
    lc, clock, _ = _lc()
    lc.heartbeat("pagina-0001")
    for _ in range(100):  # 1000 s di battiti ogni 10 s
        clock.t += 10
        lc.heartbeat("pagina-0001")
        assert not lc.should_exit()


def test_chiusura_dopo_il_saluto_e_l_attesa():
    lc, clock, _ = _lc()
    lc.heartbeat("pagina-0001")
    lc.bye("pagina-0001")
    assert not lc.should_exit()  # parte l'attesa
    clock.t += 19
    assert not lc.should_exit()
    clock.t += 1
    assert lc.should_exit()


def test_ricaricamento_non_chiude():
    lc, clock, _ = _lc()
    lc.heartbeat("pagina-0001")
    lc.bye("pagina-0001")
    assert not lc.should_exit()
    clock.t += 1
    lc.heartbeat("pagina-0002")  # la pagina ricaricata ha un identificativo nuovo
    clock.t += 30
    lc.heartbeat("pagina-0002")
    assert not lc.should_exit()


def test_pagina_senza_saluto_scade():
    lc, clock, _ = _lc()
    lc.heartbeat("pagina-0001")
    clock.t += 89
    assert not lc.should_exit()
    clock.t += 2  # oltre page_timeout: la pagina si considera chiusa
    assert not lc.should_exit()  # inizia l'attesa
    clock.t += 20
    assert lc.should_exit()


def test_lavoro_in_corso_tiene_acceso_poi_chiude():
    lc, clock, _ = _lc()
    occupato = ["import"]
    lc.set_busy(lambda: occupato)
    lc.heartbeat("pagina-0001")
    lc.bye("pagina-0001")
    for _ in range(10):
        clock.t += 60
        assert not lc.should_exit()
    occupato.clear()  # fine dell'importazione
    assert not lc.should_exit()
    clock.t += 20
    assert lc.should_exit()


def test_errore_nel_controllo_non_chiude():
    lc, clock, _ = _lc()

    def rotto():
        raise RuntimeError("x")

    lc.set_busy(rotto)
    lc.heartbeat("pagina-0001")
    lc.bye("pagina-0001")
    clock.t += 1000
    assert not lc.should_exit()


def test_nessuna_pagina_mai_arrivata():
    lc, clock, _ = _lc()
    clock.t += 299
    assert not lc.should_exit()
    clock.t += 1
    assert lc.should_exit()


def test_pagine_limitate_in_memoria():
    lc, _, _ = _lc()
    for i in range(500):
        lc.heartbeat(f"pagina-{i:04d}")
    assert lc.open_pages() == lifecycle.MAX_PAGES


def test_disattivata_non_avvia_il_controllo():
    lc = Lifecycle(enabled=False, request_exit=lambda: None)
    lc.start()
    assert lc._thread is None


def test_thread_chiude_davvero(monkeypatch):
    uscito = []
    lc = Lifecycle(
        enabled=True,
        request_exit=lambda: uscito.append(1),
        timing=Timing(page_timeout=0.3, grace=0.2, first_page=0.2, poll=0.05),
    )
    lc.start()
    fine = time.monotonic() + 5
    while not uscito and time.monotonic() < fine:
        time.sleep(0.05)
    assert uscito == [1] and lc.exiting


def test_tempi_da_variabili_limitati(monkeypatch):
    monkeypatch.setenv("SELECTA_AUTO_QUIT_GRACE", "2")
    monkeypatch.setenv("SELECTA_AUTO_QUIT_PAGE_TIMEOUT", "0")
    monkeypatch.setenv("SELECTA_AUTO_QUIT_FIRST_PAGE", "nan")
    t = lifecycle.timing_from_env()
    assert t.grace == 2 and t.page_timeout == 0.5 and t.first_page == Timing().first_page
    monkeypatch.setenv("SELECTA_AUTO_QUIT_GRACE", "abc")
    assert lifecycle.timing_from_env().grace == Timing().grace


@pytest.mark.parametrize(
    ("config_value", "env", "keep", "atteso"),
    [
        (True, None, False, True),
        (False, None, False, False),
        (True, "0", False, False),
        (False, "1", False, True),
        (True, "1", True, False),  # --keep-running vince su tutto
        (True, "boh", False, True),
    ],
)
def test_precedenza_attivazione(monkeypatch, config_value, env, keep, atteso):
    if env is None:
        monkeypatch.delenv(lifecycle.AUTO_QUIT_ENV, raising=False)
    else:
        monkeypatch.setenv(lifecycle.AUTO_QUIT_ENV, env)
    assert server.auto_quit_enabled(config_value, keep) is atteso


def test_config_auto_quit(cartella_dati):
    cfg = config.load_config()
    assert cfg.app.auto_quit is True
    assert "auto_quit = true" in config.config_path().read_text("utf-8")
    config.config_path().write_text("[app]\nauto_quit = false\n", "utf-8")
    assert config.load_config().app.auto_quit is False
    config.config_path().write_text('[app]\nauto_quit = "no"\n', "utf-8")  # tipo sbagliato
    assert config.load_config().app.auto_quit is True


def test_docker_e_create_app_senza_chiusura_automatica(monkeypatch, tmp_path):
    """uvicorn --factory (Docker) non passa un Lifecycle: spenta salvo SELECTA_AUTO_QUIT=1."""
    monkeypatch.delenv(lifecycle.AUTO_QUIT_ENV, raising=False)
    with TestClient(create_app(frontend_dist=tmp_path / "x")) as c:
        assert c.app.state.lifecycle.enabled is False
    monkeypatch.setenv(lifecycle.AUTO_QUIT_ENV, "1")
    with TestClient(create_app(frontend_dist=tmp_path / "x")) as c:
        assert c.app.state.lifecycle.enabled is True
    righe = (ROOT / "Dockerfile").read_text("utf-8").splitlines()
    istruzioni = [r for r in righe if not r.lstrip().startswith("#")]
    assert not any("SELECTA_AUTO_QUIT" in r for r in istruzioni)  # nessun ENV la attiva
    assert any("SELECTA_AUTO_QUIT=1" in r for r in righe)  # documentata come opzione


# ---------- API: battito, saluto, stato, Quit e sicurezza ----------


@pytest.fixture
def app_lc(tmp_path):
    uscite: list[int] = []
    lc = Lifecycle(enabled=False, request_exit=lambda: uscite.append(1))
    with TestClient(create_app(frontend_dist=tmp_path / "x", lifecycle=lc)) as c:
        yield c, lc, uscite


def _post(c, path, body, headers=SAME, **kw):
    return c.post(
        path,
        content=json.dumps(body),
        headers={"Content-Type": "application/json", **headers},
        **kw,
    )


def test_battito_e_saluto(app_lc):
    c, lc, _ = app_lc
    r = _post(c, "/api/app/heartbeat", {"page": "pagina-0001"})
    assert r.status_code == 200
    assert r.json() == {"auto_quit": False, "heartbeat_seconds": 10, "busy": []}
    assert lc.open_pages() == 1
    assert _post(c, "/api/app/bye", {"page": "pagina-0001"}).status_code == 200
    assert lc.open_pages() == 0
    # Origin uguale a quella del server (browser senza Sec-Fetch-Site): accettato
    assert (
        _post(c, "/api/app/heartbeat", {"page": "pagina-0002"}, {"Origin": ORIGIN}).status_code
        == 200
    )


@pytest.mark.parametrize("pagina", ["", "corto", "x" * 65, "../../etc", "a b c d e f g h"])
def test_identificativo_di_pagina_valido(app_lc, pagina):
    c, lc, _ = app_lc
    assert _post(c, "/api/app/heartbeat", {"page": pagina}).status_code == 422
    assert lc.open_pages() == 0


@pytest.mark.parametrize("path", ["/api/app/heartbeat", "/api/app/bye", "/api/app/quit"])
@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},  # altro sito
        {"Origin": "http://127.0.0.1:9999"},  # altra porta
        {"Origin": "null"},
        {"Sec-Fetch-Site": "cross-site", "Origin": "http://evil.example"},
        {"Sec-Fetch-Site": "same-site", "Origin": "http://evil.127.0.0.1.nip.io"},
        {"Sec-Fetch-Site": "cross-site"},  # senza Origin
        {"Sec-Fetch-Site": "none"},  # barra degli indirizzi: non è una pagina
        {},  # richiesta senza Origin né Sec-Fetch-Site: rifiutata qui (non come gli altri endpoint)
    ],
)
def test_altri_siti_e_richieste_anonime_rifiutati(app_lc, path, headers):
    c, lc, uscite = app_lc
    lc.heartbeat("pagina-vera1")
    r = _post(c, path, {"page": "pagina-0001", "force": True}, headers)
    assert r.status_code == 403
    assert lc.open_pages() == 1  # il battito finto non registra nulla, il saluto non toglie nulla
    assert uscite == [] and not lc.exiting


def test_host_manipolato(app_lc):
    c, lc, uscite = app_lc
    for host in ("evil.example", "evil.example:8000", "127.0.0.1.evil.example:8000"):
        r = _post(c, "/api/app/quit", {}, {**SAME, "Host": host})
        assert r.status_code == 400
    # nome ammesso ma porta diversa da quella reale, con Origin coerente con l'Host falso
    r = _post(
        c,
        "/api/app/heartbeat",
        {"page": "pagina-0001"},
        {"Host": "127.0.0.1:9999", "Origin": "http://127.0.0.1:9999"},
    )
    assert r.status_code == 403
    assert lc.open_pages() == 0 and uscite == []


def test_battito_da_altro_sito_non_tiene_vivo(app_lc):
    """Un form o un fetch no-cors da un altro sito: Content-Type semplice e Origin estranea."""
    c, lc, _ = app_lc
    for ctype in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data"):
        r = c.post(
            "/api/app/heartbeat",
            content='{"page":"pagina-0001"}',
            headers={"Content-Type": ctype, "Origin": "http://evil.example"},
        )
        assert r.status_code == 403
    # anche dalla stessa origine serve JSON (da un altro sito JSON richiede un preflight CORS)
    r = c.post(
        "/api/app/heartbeat",
        content='{"page":"pagina-0001"}',
        headers={**SAME, "Content-Type": "text/plain"},
    )
    assert r.status_code == 415
    # nessuna risposta CORS: il preflight di un altro sito non è mai autorizzato
    r = c.options(
        "/api/app/heartbeat",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
    assert lc.open_pages() == 0


def test_quit_senza_lavori(app_lc, monkeypatch):
    c, lc, uscite = app_lc
    ordine = []
    monkeypatch.setattr(raw, "kill_worker", lambda: ordine.append("raw"))
    r = _post(c, "/api/app/quit", {})
    assert r.status_code == 200 and r.json() == {"status": "stopping"}
    assert ordine and ordine[0] == "raw"  # il figlio dei RAW si ferma per primo
    fine = time.monotonic() + 3
    while not uscite and time.monotonic() < fine:
        time.sleep(0.02)
    assert uscite == [1] and lc.exiting


def test_quit_con_lavoro_in_corso_chiede_conferma(app_lc, monkeypatch):
    c, lc, uscite = app_lc
    monkeypatch.setattr(c.app.state.jobs, "busy", lambda: True)
    assert c.get("/api/app/status", headers=SAME).json()["busy"] == ["import"]
    r = _post(c, "/api/app/quit", {})
    assert r.status_code == 409 and r.json()["detail"] == {"kind": "busy", "busy": ["import"]}
    assert not lc.exiting
    r = _post(c, "/api/app/quit", {"force": True})
    assert r.status_code == 200
    fine = time.monotonic() + 3
    while not uscite and time.monotonic() < fine:
        time.sleep(0.02)
    assert uscite == [1]


def test_lavori_contano_esportazione_e_valutazione(app_lc, monkeypatch):
    from selecta import export

    c, _, _ = app_lc
    monkeypatch.setattr(export, "active_exports", lambda: {3})
    monkeypatch.setattr(c.app.state.eval_jobs, "running_session", lambda: 3)
    assert c.get("/api/app/status", headers=SAME).json()["busy"] == ["evaluation", "export"]


def test_coda_import_conta_come_lavoro(monkeypatch):
    from selecta import jobs

    fatto = []
    monkeypatch.setattr(jobs, "run_import", lambda *a: time.sleep(0.3) or fatto.append(1))
    monkeypatch.setattr(jobs, "_import_status", lambda sid: "failed")
    j = jobs.ImportJobs(256)
    try:
        assert not j.busy()
        j.submit(1)
        assert j.busy()
        fine = time.monotonic() + 5
        while j.busy() and time.monotonic() < fine:
            time.sleep(0.02)
        assert fatto == [1] and not j.busy()
    finally:
        j.shutdown()


# ---------- Istanza unica ----------


def test_blocco_esclusivo_e_file_rimasto(tmp_path):
    primo = instance.InstanceLock.acquire(tmp_path)
    assert primo is not None
    assert instance.InstanceLock.acquire(tmp_path) is None  # seconda istanza
    primo.publish("http://127.0.0.1:8123/", 8123, "9.9.9")
    assert instance.read_url(tmp_path) == "http://127.0.0.1:8123/"
    primo.release()
    assert not (tmp_path / instance.INFO_FILE).exists()
    # Arresto brusco: lock file e instance.json restano, ma senza blocco non contano.
    (tmp_path / instance.INFO_FILE).write_text('{"url": "http://127.0.0.1:1/"}')
    secondo = instance.InstanceLock.acquire(tmp_path)
    assert secondo is not None
    secondo.publish("http://127.0.0.1:8124/", 8124, "9.9.9")
    assert instance.read_url(tmp_path) == "http://127.0.0.1:8124/"
    secondo.release()


def test_temporanei_orfani_tolti_quando_si_prende_il_blocco(tmp_path):
    """Un `.instance.json.<pid>.tmp` di un processo morto (altro PID) sparisce al prossimo avvio;
    gli altri file restano, e una seconda istanza senza blocco non tocca nulla."""
    orfani = [tmp_path / f".{instance.INFO_FILE}.{pid}.tmp" for pid in (1, 424242)]
    altri = [tmp_path / "config.toml", tmp_path / f".{instance.INFO_FILE}.x.tmp"]
    for f in orfani + altri:
        f.write_text("resto")
    lock = instance.InstanceLock.acquire(tmp_path)
    assert lock is not None
    assert not any(f.exists() for f in orfani) and all(f.exists() for f in altri)
    orfano = tmp_path / f".{instance.INFO_FILE}.7.tmp"
    orfano.write_text("in scrittura")
    assert instance.InstanceLock.acquire(tmp_path) is None
    assert orfano.exists()
    lock.release()


@pytest.mark.skipif(sys.platform == "win32", reason="permessi POSIX")
def test_instance_json_solo_per_l_utente(tmp_path):
    cartella = tmp_path / "istanza"
    cartella.mkdir()
    """instance.json nasce 0600 qualunque sia la umask (e anche sopra un temporaneo rimasto)."""
    vecchia = os.umask(0o000)
    try:
        lock = instance.InstanceLock.acquire(cartella)
        assert lock is not None
        (cartella / f".{instance.INFO_FILE}.{os.getpid()}.tmp").write_text("resto")
        lock.publish("http://127.0.0.1:8125/", 8125, "9.9.9")
    finally:
        os.umask(vecchia)
    info = cartella / instance.INFO_FILE
    assert (info.stat().st_mode & 0o777) == 0o600
    assert instance.read_url(cartella) == "http://127.0.0.1:8125/"
    assert sorted(p.name for p in cartella.iterdir()) == [instance.INFO_FILE, instance.LOCK_FILE]
    lock.release()


@pytest.mark.parametrize(
    "contenuto",
    [
        '{"url": "http://evil.example/"}',
        '{"url": "http://127.0.0.1:8000/x"}',
        '{"url": "https://127.0.0.1:8000/"}',
        '{"url": "http://127.0.0.1:99999/"}',
        '{"url": 5}',
        "[]",
        "non json",
    ],
)
def test_indirizzo_alterato_ignorato(tmp_path, contenuto):
    (tmp_path / instance.INFO_FILE).write_text(contenuto)
    assert instance.read_url(tmp_path) is None


def test_istanza_che_non_risponde(tmp_path):
    (tmp_path / instance.INFO_FILE).write_text('{"url": "http://127.0.0.1:1/"}')
    t0 = time.monotonic()
    assert instance.wait_running(tmp_path, 0.6) is None
    assert time.monotonic() - t0 < 5


# ---------- Log su file: niente chiavi, niente percorsi ----------


@pytest.mark.parametrize(
    "testo",
    [
        "cannot read /home/anna/Foto/Matrimonio 2026/IMG_0001.CR3",
        "cannot read '/home/anna/Foto/Matrimonio 2026/IMG_0001.CR3'",
        r"cannot read C:\Users\Anna\Pictures\IMG_0001.jpg",
        r"cannot read 'C:\Users\Anna\My Pictures\IMG_0001.jpg'",
        r"cannot read \\nas\foto\IMG_0001.jpg",
        "cannot read ~/Foto/IMG_0001.jpg",
        "cannot read file:///Users/anna/IMG_0001.jpg",
        "GET http://127.0.0.1:8000/api/fs/list?path=/home/anna/IMG_0001",
    ],
)
def test_percorsi_oscurati(testo):
    out = applog.redact_paths(testo)
    assert "IMG_0001" not in out and "anna" not in out.lower() and applog.PATH_REDACTED in out


def test_indirizzo_del_server_resta_leggibile():
    assert (
        applog.redact_paths("running at http://127.0.0.1:8000/")
        == "running at http://127.0.0.1:8000/"
    )


def test_file_di_log_senza_chiave_ne_percorsi(tmp_path):
    from selecta.logging_filter import register_secret

    chiave = "sk-FAKE-" + "A1b2C3d4" * 4
    register_secret(chiave, pinned=True)
    handler = applog.install(tmp_path)
    try:
        log = logging.getLogger("selecta.prova")
        log.info("Selecta is running at http://127.0.0.1:8000/")
        log.warning("bad key %s for /home/anna/Foto/IMG_0001.jpg", chiave)
        try:
            raise OSError(2, "No such file", "/home/anna/Foto/IMG_0002.jpg")
        except OSError:
            log.exception("import failed")
        logging.getLogger("uvicorn.access").warning('"GET /api/fs/list?path=/home/anna HTTP/1.1"')
    finally:
        applog.remove(handler)
    testo = (tmp_path / applog.LOG_DIR / applog.LOG_FILE).read_text("utf-8")
    assert "running at http://127.0.0.1:8000/" in testo
    assert "import failed" in testo and "No such file" in testo
    assert "A1b2C3d4" not in testo and "IMG_000" not in testo and "anna" not in testo


# ---------- Avvio reale senza argomenti (come il doppio clic) ----------


def _env(dati: Path, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SELECTA_")}
    env.update(
        SELECTA_DATA_DIR=str(dati),
        SELECTA_NO_BROWSER="1",
        SELECTA_AUTO_QUIT_GRACE="1",
        SELECTA_AUTO_QUIT_PAGE_TIMEOUT="2",
        SELECTA_AUTO_QUIT_FIRST_PAGE="60",
        **extra,
    )
    return env


def _avvia(dati: Path, **extra: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "selecta"],
        env=_env(dati, **extra),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _indirizzo(dati: Path, proc: subprocess.Popen) -> int:
    fine = time.monotonic() + 60
    while time.monotonic() < fine:
        assert proc.poll() is None, proc.stdout.read()
        url = instance.read_url(dati)
        if url and instance.answers(url):
            return int(re.search(r":(\d+)/", url).group(1))
        time.sleep(0.1)
    raise AssertionError("server non pronto")


def _post_vero(porta: int, path: str, body: dict) -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=10)
    try:
        conn.request(
            "POST",
            path,
            json.dumps(body),
            {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{porta}"},
        )
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def _aspetta_uscita(proc: subprocess.Popen, secondi: float) -> int:
    try:
        return proc.wait(timeout=secondi)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise AssertionError("il server non si è chiuso da solo") from None


def test_avvio_senza_argomenti_chiusura_automatica(tmp_path):
    dati = tmp_path / "dati-avvio"
    proc = _avvia(dati)
    porta = _indirizzo(dati, proc)
    # Secondo avvio: nessun secondo server, indirizzo del primo, uscita immediata.
    secondo = subprocess.run(
        [sys.executable, "-m", "selecta"],
        env=_env(dati),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert secondo.returncode == 0
    assert f"already running at http://127.0.0.1:{porta}/" in secondo.stdout
    assert _post_vero(porta, "/api/app/heartbeat", {"page": "pagina-0001"})[0] == 200
    time.sleep(3)  # la pagina batte poco prima: il server resta acceso
    assert _post_vero(porta, "/api/app/heartbeat", {"page": "pagina-0001"})[0] == 200
    assert proc.poll() is None
    assert _post_vero(porta, "/api/app/bye", {"page": "pagina-0001"})[0] == 200
    assert _aspetta_uscita(proc, 20) == 0
    assert not (dati / instance.INFO_FILE).exists()
    log = (dati / "logs" / "selecta.log").read_text("utf-8")
    assert "No Selecta page open" in log


def test_avvio_e_quit(tmp_path):
    dati = tmp_path / "dati-quit"
    proc = _avvia(dati, SELECTA_AUTO_QUIT="0")
    porta = _indirizzo(dati, proc)
    assert _post_vero(porta, "/api/app/quit", {})[0] == 200
    assert _aspetta_uscita(proc, 20) == 0


@pytest.mark.skipif(WINDOWS, reason="SIGKILL: su Windows lo copre il test di fumo")
def test_blocco_dopo_arresto_brusco(tmp_path):
    dati = tmp_path / "dati-crash"
    proc = _avvia(dati, SELECTA_AUTO_QUIT="0")
    _indirizzo(dati, proc)
    proc.send_signal(signal.SIGKILL)
    proc.wait()
    assert (dati / instance.INFO_FILE).exists()  # rimasto dal crash
    nuovo = _avvia(dati, SELECTA_AUTO_QUIT="0")
    try:
        porta = _indirizzo(dati, nuovo)  # il nuovo avvio parte e riscrive instance.json
        assert json.loads((dati / instance.INFO_FILE).read_text())["pid"] == nuovo.pid
        assert _post_vero(porta, "/api/app/quit", {})[0] == 200
        assert _aspetta_uscita(nuovo, 20) == 0
    finally:
        if nuovo.poll() is None:
            nuovo.kill()
            nuovo.wait()


def test_cli_scrive_l_errore_di_avvio_nel_log(cartella_dati, monkeypatch):
    cartella_dati.mkdir()
    (cartella_dati / "config.toml").write_text('[provider]\napi_key = "sk-FAKE-0000" oops\n')
    with pytest.raises(SystemExit):
        cli.main(["--no-browser"])
    log = (cartella_dati / "logs" / "selecta.log").read_text("utf-8")
    assert "Selecta cannot start" in log and "sk-FAKE" not in log


# ---------- Linux: selecta.desktop ----------


def _exec_argv(valore: str) -> list[str]:
    """Exec secondo la Desktop Entry Specification (come GLib): prima l'escape delle stringhe
    (`\\\\` -> `\\`), poi gli argomenti tra virgolette doppie, dove `\\` precede `"`, `` ` ``,
    `$` e `\\`."""
    testo = valore.replace("\\\\", "\\")
    argv, cur, i, quoted, inside = [], "", 0, False, False
    while i < len(testo):
        ch = testo[i]
        if inside:
            if ch == "\\" and i + 1 < len(testo) and testo[i + 1] in '"`$\\':
                cur += testo[i + 1]
                i += 1
            elif ch == '"':
                inside = False
            else:
                cur += ch
        elif ch == '"':
            inside = quoted = True
        elif ch == " ":
            if cur or quoted:
                argv.append(cur)
            cur, quoted = "", False
        else:
            cur += ch
        i += 1
    assert not inside, "virgolette non chiuse"
    if cur or quoted:
        argv.append(cur)
    return argv


@pytest.mark.skipif(WINDOWS, reason="serve sh")
def test_file_desktop_linux():
    p = ROOT / "packaging" / "linux" / "selecta.desktop"
    cp = configparser.RawConfigParser(interpolation=None)
    cp.optionxform = str
    cp.read_string(p.read_text("utf-8"))
    e = cp["Desktop Entry"]
    assert e["Type"] == "Application" and e["Name"] == "Selecta" and e["Terminal"] == "false"
    argv = _exec_argv(e["Exec"])
    assert argv[:2] == ["sh", "-c"] and argv[-1] == "%k"
    # Il comando avvia l'eseguibile accanto al file .desktop, senza argomenti.
    out = subprocess.run(
        ["sh", "-c", argv[2].replace("exec ", "echo ", 1), "/opt/x/selecta-1.0/selecta.desktop"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.strip() == "/opt/x/selecta-1.0/selecta"
    assert (ROOT / "backend" / "selecta" / "icons" / "selecta.svg").is_file()


# ---------- Packaging e CI ----------


def test_workflow_manuale_non_rilascia_e_non_pubblica():
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    assert "workflow_dispatch:" in rel
    for job in ("release", "testpypi", "pypi"):
        blocco = rel.split(f"\n  {job}:\n", 1)[1]
        cond = next(r for r in blocco.splitlines() if r.strip().startswith("if:"))
        assert "github.event_name == 'push'" in cond and "refs/tags/v" in cond, job
    # archivi come artefatti anche dal run manuale
    assert "upload-artifact" in rel.split("\n  executable:\n", 1)[1].split("\n  package:\n")[0]


def test_workflow_test_di_fumo_e_file_di_avvio():
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    assert "--app dist/Selecta.app" in rel
    assert "install -m 755 packaging/linux/selecta.desktop" in rel
    assert 'mv dist/Selecta.app "dist/$nome/"' in rel
    smoke = (ROOT / "packaging" / "smoke_test.py").read_text("utf-8")
    assert 'SELECTA_NO_BROWSER="1"' in smoke and '"--no-browser"' in smoke
    for fn in ("def run_c(", "def run_d(", "/api/app/quit", "/api/app/bye", "instance.json"):
        assert fn in smoke


def test_spec_senza_console_e_app_macos():
    spec = (ROOT / "packaging" / "selecta.spec").read_text("utf-8")
    assert 'WINDOWED = sys.platform in ("win32", "darwin")' in spec
    assert "console=not WINDOWED" in spec
    assert 'name="Selecta.app"' in spec and '"LSUIElement": True' in spec
    entry = (ROOT / "packaging" / "selecta_entry.py").read_text("utf-8")
    assert entry.index("freeze_support()") < entry.index("from selecta.cli import main")


def test_note_di_rilascio_prerelease_solo_per_le_rc(tmp_path):
    sys.path.insert(0, str(ROOT / "packaging"))
    import release_notes
    import targets

    for t, d in targets.TARGETS.items():
        rep = {"target": t, "python": d["python"], "rawpy": "0.28.0", "libraw": "0.22.2"}
        (tmp_path / f"build-{t}.json").write_text(json.dumps(rep))
    rc = release_notes.main("1.0.0rc2", tmp_path)
    assert "pre-release" in rc and "TestPyPI" in rc
    assert "pre-release" not in release_notes.main("1.0.0", tmp_path)


def test_note_di_rilascio_spiegano_il_doppio_clic(tmp_path):
    sys.path.insert(0, str(ROOT / "packaging"))
    import release_notes
    import targets

    for t, d in targets.TARGETS.items():
        rep = {"target": t, "python": d["python"], "rawpy": "0.28.0", "libraw": "0.22.2"}
        (tmp_path / f"build-{t}.json").write_text(json.dumps(rep))
    note = release_notes.main("1.0.0rc2", tmp_path)
    for testo in (
        "double-click",
        "selecta.exe",
        "Selecta.app",
        "selecta.desktop",
        "Quit Selecta",
        "instance.json",
        "com.apple.quarantine selecta-1.0.0rc2-macos-*/Selecta.app",
        "applications menu",  # voce facoltativa su Linux, solo con consenso
        "selecta --uninstall-launcher",
    ):
        assert testo in note


# ---------- Quit durante un'importazione RAW (come l'avvio D del test di fumo) ----------

_AVVIO_CON_DIAGNOSI = """
import faulthandler, sys
# Se l'arresto si blocca, lo stack di ogni thread finisce in questo file (diagnosi in CI).
faulthandler.dump_traceback_later(25, exit=False, file=open(sys.argv[1], "w"))
from selecta.cli import main
main([])
"""


def test_quit_durante_import_raw(tmp_path):
    import shutil

    sys.path.insert(0, str(Path(__file__).parent))
    from raw_sintetici import jpeg_bytes, make_raw

    dati, foto = tmp_path / "dati-d", tmp_path / "foto-d"
    foto.mkdir()
    primo = make_raw(foto / "RAW_0000.DNG", preview=jpeg_bytes(1200, 800), sensor=(600, 400))
    for i in range(1, 300):
        shutil.copy2(primo, foto / f"RAW_{i:04d}.DNG")
    stack = tmp_path / "stack.txt"
    proc = subprocess.Popen(
        [sys.executable, "-c", _AVVIO_CON_DIAGNOSI, str(stack)],
        env=_env(dati, SELECTA_AUTO_QUIT="0"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        porta = _indirizzo(dati, proc)
        stato, corpo = _post_vero(porta, "/api/sessions", {"folder": str(foto)})
        assert stato == 201, corpo
        # import in corso, figlio dei RAW avviato: almeno una foto letta e lo stato «processing»
        fine = time.monotonic() + 60
        while time.monotonic() < fine:
            conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=10)
            conn.request("GET", f"/api/sessions/{json.loads(corpo)['id']}/progress")
            prog = json.loads(conn.getresponse().read())
            conn.close()
            if prog["processed"] >= 1:
                break
            time.sleep(0.05)
        assert prog["status"] == "processing", prog
        assert _post_vero(porta, "/api/app/quit", {})[0] == 409
        assert _post_vero(porta, "/api/app/quit", {"force": True})[0] == 200
        try:
            assert proc.wait(timeout=30) == 0
        except subprocess.TimeoutExpired:
            proc.kill()
            uscita = proc.communicate()[0]
            log = (dati / "logs" / "selecta.log").read_text("utf-8", "replace")
            raise AssertionError(
                "il server non si è fermato dopo Quit\n--- stack ---\n"
                + (stack.read_text("utf-8", "replace") if stack.exists() else "(vuoto)")
                + "\n--- log ---\n"
                + log
                + "\n--- uscita ---\n"
                + uscita[-4000:]
            ) from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# ---------- Apertura del browser dall'eseguibile (difetto della prova manuale su KDE) ----------

from selecta import browser  # noqa: E402

URL = "http://127.0.0.1:8123/"


def test_ambiente_ripulito_dal_bootloader():
    bundle = os.path.abspath("/opt/selecta-1.0/_internal")
    app = os.path.dirname(bundle)
    env = {
        "LD_LIBRARY_PATH": bundle,
        "LD_LIBRARY_PATH_ORIG": "/usr/local/lib",
        "LD_PRELOAD": "/usr/lib/libutente.so",
        "_PYI_ARCHIVE_FILE": "x",
        "_PYI_PARENT_PROCESS_LEVEL": "-1",
        "_MEIPASS2": "x",
        "PATH": "/usr/bin",
    }
    out = browser.clean_env(env, [app, bundle])
    assert out["LD_LIBRARY_PATH"] == "/usr/local/lib"  # originale ripristinato
    assert "LD_LIBRARY_PATH_ORIG" not in out
    assert out["LD_PRELOAD"] == "/usr/lib/libutente.so"  # non toccata dal bootloader
    assert not any(k.startswith("_PYI_") for k in out) and "_MEIPASS2" not in out
    assert out["PATH"] == "/usr/bin"
    # originale assente: via le cartelle dell'archivio, restano le altre
    sep = os.pathsep
    out = browser.clean_env({"LD_LIBRARY_PATH": f"{bundle}{sep}/opt/altro"}, [app, bundle])
    assert out["LD_LIBRARY_PATH"] == "/opt/altro"
    out = browser.clean_env({"LD_LIBRARY_PATH": bundle, "DYLD_LIBRARY_PATH": app}, [app, bundle])
    assert "LD_LIBRARY_PATH" not in out and "DYLD_LIBRARY_PATH" not in out
    # fuori dall'eseguibile (python -m selecta) nulla cambia
    assert browser.clean_env({"LD_LIBRARY_PATH": "/x"}, []) == {"LD_LIBRARY_PATH": "/x"}


def _finto(cartella: Path, nome: str, corpo: str) -> None:
    p = cartella / nome
    p.write_text("#!/bin/sh\n" + corpo, "utf-8")
    p.chmod(0o755)


# Un finto programma esterno che, come kde-open su Fedora, non parte con le librerie
# dell'archivio: fallisce se LD_LIBRARY_PATH contiene la cartella _internal.
_COME_KDE_OPEN = """case ":$LD_LIBRARY_PATH:" in
  *"$FINTO_ARCHIVIO"*) echo "version GLIBCXX_3.4.32 not found (required by {nome})" >&2; exit 4;;
esac
echo "{nome} $1 LD=$LD_LIBRARY_PATH" >> "$FINTO_REGISTRO"
exit 0
"""


@pytest.fixture
def eseguibile_finto(tmp_path, monkeypatch):
    """Come l'eseguibile PyInstaller: frozen, LD_LIBRARY_PATH = <archivio>/_internal, PATH
    con i soli programmi finti (nessun browser vero si apre)."""
    archivio = tmp_path / "selecta-1.0-linux-x64"
    interno = archivio / "_internal"
    interno.mkdir(parents=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    registro = tmp_path / "registro.txt"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(interno), raising=False)
    monkeypatch.setattr(sys, "executable", str(archivio / "selecta"))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("PATH", str(bin_))
    monkeypatch.setenv("LD_LIBRARY_PATH", str(interno))
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    monkeypatch.delenv("BROWSER", raising=False)
    monkeypatch.setenv("FINTO_ARCHIVIO", str(interno))
    monkeypatch.setenv("FINTO_REGISTRO", str(registro))
    import webbrowser

    def nessun_browser(*a, **k):
        raise webbrowser.Error("none")

    monkeypatch.setattr(webbrowser, "get", nessun_browser)
    return bin_, registro


def _righe(registro: Path) -> list[str]:
    return registro.read_text().splitlines() if registro.exists() else []


@pytest.mark.real_commands
@pytest.mark.skipif(WINDOWS, reason="programmi finti in sh")
def test_riproduzione_kde_open_e_correzione(eseguibile_finto, caplog):
    bin_, registro = eseguibile_finto
    _finto(bin_, "xdg-open", _COME_KDE_OPEN.format(nome="xdg-open"))
    # Riproduzione: con l'ambiente ereditato dal bootloader il programma esterno fallisce.
    ok, dettaglio = browser.run_command(["xdg-open", URL], dict(os.environ))
    assert not ok and "exit code 4" in dettaglio and "GLIBCXX" in dettaglio
    # Correzione: ambiente ripulito, il browser si apre.
    with caplog.at_level(logging.INFO, logger="selecta.browser"):
        assert browser.open_url(URL) is True
    righe = _righe(registro)
    assert righe == [f"xdg-open {URL} LD="]  # LD_LIBRARY_PATH tolta (non c'era in origine)
    assert "Browser: xdg-open succeeded (exit code 0)" in caplog.text


@pytest.mark.real_commands
@pytest.mark.skipif(WINDOWS, reason="programmi finti in sh")
def test_strategie_in_ordine_con_esito_registrato(eseguibile_finto, caplog):
    bin_, registro = eseguibile_finto
    _finto(bin_, "xdg-open", 'echo "kde-open failed" >&2; exit 4\n')
    _finto(bin_, "kde-open", _COME_KDE_OPEN.format(nome="kde-open"))
    with caplog.at_level(logging.INFO, logger="selecta.browser"):
        assert browser.open_url(URL) is True
    assert _righe(registro) == [f"kde-open {URL} LD="]
    t = caplog.text
    assert "Browser: xdg-open failed (exit code 4: kde-open failed)" in t
    assert "Browser: gio open not available" in t
    assert "Browser: kde-open succeeded" in t
    assert t.index("xdg-open failed") < t.index("gio open") < t.index("kde-open succeeded")


@pytest.mark.real_commands
@pytest.mark.skipif(WINDOWS, reason="programmi finti in sh")
def test_browser_della_variabile_BROWSER(eseguibile_finto, monkeypatch):
    bin_, registro = eseguibile_finto
    _finto(bin_, "mio-browser", _COME_KDE_OPEN.format(nome="mio-browser"))
    monkeypatch.setenv("BROWSER", "mio-browser --new-tab %s")
    assert browser.open_url(URL) is True
    assert _righe(registro) == ["mio-browser --new-tab LD="]  # $1 = --new-tab, URL dopo


@pytest.mark.real_commands
@pytest.mark.skipif(WINDOWS, reason="programmi finti in sh")
def test_nessuna_strategia_riesce_log_e_notifica(eseguibile_finto, caplog, tmp_path):
    bin_, registro = eseguibile_finto
    for nome in ("xdg-open", "gio", "kde-open", "kde-open5"):
        _finto(bin_, nome, "exit 3\n")
    _finto(bin_, "notify-send", 'echo "notify $*" >> "$FINTO_REGISTRO"\n')
    with caplog.at_level(logging.INFO, logger="selecta.browser"):
        assert browser.open_url(URL) is False
    assert _righe(registro) == [
        f"notify --app-name=Selecta Selecta is running Open {URL} in your browser."
    ]
    assert f"Could not open the browser: open {URL} by hand" in caplog.text
    assert "Notification: notify-send sent" in caplog.text
    # nel file di log l'indirizzo resta leggibile
    assert applog.redact_paths(f"Could not open the browser: open {URL} by hand").count(URL) == 1


def test_browser_non_aperto_allunga_l_attesa():
    lc, clock, _ = _lc()
    lc.extend_first_page(server.FIRST_PAGE_AFTER_FAILURE)
    clock.t += 299  # oltre i 5 minuti normali: resta acceso
    assert not lc.should_exit()
    clock.t += 601  # 15 minuti
    assert lc.should_exit()


@pytest.mark.parametrize(
    "riga",
    [
        "Selecta is already running at http://127.0.0.1:8000/: opening it",
        "Selecta 1.0.0rc2 is running at http://127.0.0.1:8000/",
        "Could not open the browser: open http://127.0.0.1:8000/ by hand",
        "Notification: (http://localhost:8000/).",
    ],
)
def test_indirizzo_locale_mai_oscurato(riga):
    assert applog.redact_paths(riga) == riga


# ---------- Icone dal logo ufficiale ----------

ICONE = ROOT / "packaging" / "icons"  # .ico e .icns degli eseguibili
ICONE_PACCHETTO = ROOT / "backend" / "selecta" / "icons"  # .svg e .png: fonte unica


def test_icone_generate_dal_logo():
    from PIL import Image

    svg = (ICONE_PACCHETTO / "selecta.svg").read_text("utf-8")
    assert 'viewBox="0 0 1254 1254"' in svg and 'fill="#000000"' in svg  # logo-dark.svg
    ico = Image.open(ICONE / "selecta.ico")
    assert sorted(ico.info["sizes"]) == [(s, s) for s in (16, 24, 32, 48, 64, 128, 256)]
    icns = Image.open(ICONE / "selecta.icns")
    assert {s[:2] for s in icns.info["sizes"]} >= {
        (16, 16),
        (32, 32),
        (128, 128),
        (256, 256),
        (512, 512),
    }
    assert any(s == (512, 512, 2) for s in icns.info["sizes"])  # 1024 px (512@2x)
    assert Image.open(ICONE_PACCHETTO / "selecta.png").size == (256, 256)
    assert not (ROOT / "packaging" / "linux" / "selecta.svg").exists()  # vecchia S sostituita
    # una sola fonte per svg e png: nessuna copia in packaging/icons
    assert sorted(p.name for p in ICONE.iterdir()) == ["selecta.icns", "selecta.ico"]
    assert sorted(p.name for p in ICONE_PACCHETTO.iterdir()) == ["selecta.png", "selecta.svg"]


def test_spec_e_archivi_usano_le_icone():
    spec = (ROOT / "packaging" / "selecta.spec").read_text("utf-8")
    assert (
        'os.path.join(ICONS, "selecta.ico")' in spec
        and 'os.path.join(ICONS, "selecta.icns")' in spec
    )
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    for nome in ("selecta.svg", "selecta.png"):
        assert f"install -m 644 backend/selecta/icons/{nome} dist/selecta/{nome}" in rel
    assert "packaging/icons/selecta.svg" not in rel and "packaging/icons/selecta.png" not in rel
    sys.path.insert(0, str(ROOT / "packaging"))
    import prepare_release

    assert "selecta.png" in prepare_release.LAUNCH_FILES["linux"]
    assert "Selecta.app/Contents/Resources/selecta.icns" in prepare_release.LAUNCH_FILES["macos"]
    desktop = (ROOT / "packaging" / "linux" / "selecta.desktop").read_text("utf-8")
    from selecta.desktop_icon import ICON_NAME

    assert f"\nIcon={ICON_NAME}\n" in desktop


def test_icona_nel_tema_dell_utente(tmp_path, monkeypatch):
    from selecta import desktop_icon

    app = tmp_path / "selecta-1.0-linux-x64"
    app.mkdir()
    for nome in ("selecta.svg", "selecta.png"):
        (app / nome).write_bytes((ICONE_PACCHETTO / nome).read_bytes())
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(sys, "platform", "linux")
    assert desktop_icon.install(app) == []  # non è l'eseguibile: nulla
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    scritti = desktop_icon.install(app)
    tema = tmp_path / "xdg" / "icons" / "hicolor"
    assert scritti == [
        tema / "scalable" / "apps" / "io.github.leofrizzy28.selecta.svg",
        tema / "256x256" / "apps" / "io.github.leofrizzy28.selecta.png",
    ]
    assert desktop_icon.install(app) == []  # già presenti e uguali: nessuna scrittura
    (app / "selecta.png").unlink()  # file mancante: nessun errore, l'avvio continua
    (tema / "256x256" / "apps" / "io.github.leofrizzy28.selecta.png").unlink()
    assert desktop_icon.install(app) == []


def test_icona_pip_solo_con_consenso(tmp_path, monkeypatch):
    """pip/pipx: nessuna icona all'avvio; con il consenso (voce del menu) dal pacchetto."""
    from selecta import desktop_icon

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert desktop_icon.packaged_icons_dir() == ICONE_PACCHETTO
    assert desktop_icon.install() == []  # avvio normale: nulla
    assert not (tmp_path / "xdg").exists()
    scritti = desktop_icon.install(with_consent=True)
    tema = tmp_path / "xdg" / "icons" / "hicolor"
    assert scritti == [
        tema / "scalable" / "apps" / "io.github.leofrizzy28.selecta.svg",
        tema / "256x256" / "apps" / "io.github.leofrizzy28.selecta.png",
    ]
    for dst, nome in zip(scritti, ("selecta.svg", "selecta.png"), strict=True):
        assert dst.read_bytes() == (ICONE_PACCHETTO / nome).read_bytes()

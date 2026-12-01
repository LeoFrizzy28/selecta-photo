"""Test della Fase 12: versione unica, comando `selecta`, controllo Origin sulla porta reale,
lock file, figlio dei RAW su Windows/macOS, foto di esempio, coerenza della licenza.

Girano su Linux, Windows e macOS (CI: job «Platform tests on …»); i casi legati a un solo
sistema sono segnati. Nessuna rete esterna: solo il server locale su 127.0.0.1.
"""

from __future__ import annotations

import ctypes
import hashlib
import http.client
import importlib.metadata
import json
import logging
import os
import re
import socket
import struct
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import selecta
from selecta import DIST_NAME, cli, raw, security, server, winjob
from selecta import app as appmod
from selecta.app import create_app

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
SAMPLES = ROOT / "samples" / "photos"
WINDOWS = sys.platform == "win32"


def _porta_libera() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _vivo(pid: int) -> bool:
    """Il processo esiste ancora (gli zombie contano come terminati)?"""
    if WINDOWS:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not h:
            return False
        try:
            return k.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0x102  # WAIT_TIMEOUT
        finally:
            k.CloseHandle(ctypes.c_void_p(h))
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    stato = out.stdout.strip()
    return bool(stato) and not stato.startswith("Z")


def _aspetta_fine(pid: int, secondi: float) -> bool:
    fine = time.monotonic() + secondi
    while time.monotonic() < fine:
        if not _vivo(pid):
            return True
        time.sleep(0.1)
    return not _vivo(pid)


# ---------- 1. Versione unica ----------


def test_versione_unica_da_pyproject():
    progetto = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert progetto["name"] == DIST_NAME == "selecta-photo"
    versione = progetto["version"]
    # X.Y.Z oppure una pre-release (1.0.0rc2), già nella forma normalizzata PEP 440
    sys.path.insert(0, str(ROOT / "packaging"))
    import version_check

    assert version_check.normalize(versione)[0] == versione
    assert importlib.metadata.version(DIST_NAME) == versione, "reinstalla: pip install -e ."
    assert selecta.__version__ == versione
    with TestClient(create_app()) as client:
        assert client.get("/api/health").json()["version"] == versione
        assert client.app.version == versione
    # Nessun'altra copia della versione da tenere allineata a mano.
    init = (ROOT / "backend" / "selecta" / "__init__.py").read_text("utf-8")
    assert versione not in init and "version(DIST_NAME)" in init


# ---------- 2. Comando `selecta` ----------


def test_comando_registrato_nei_metadati():
    eps = importlib.metadata.distribution(DIST_NAME).entry_points
    assert {(e.name, e.value) for e in eps if e.group == "console_scripts"} == {
        ("selecta", "selecta.cli:main")
    }


def test_cli_version():
    out = subprocess.run(
        [sys.executable, "-m", "selecta", "--version"], capture_output=True, text=True, timeout=60
    )
    assert out.returncode == 0
    python = ".".join(map(str, sys.version_info[:3]))
    assert out.stdout.strip() == f"selecta {selecta.__version__} (Python {python})"


def test_cli_nessuna_opzione_per_altre_interfacce():
    parser = cli.build_parser()
    opzioni = {o for a in parser._actions for o in a.option_strings}
    assert opzioni == {
        "-h",
        "--help",
        "--version",
        "--port",
        "--data-dir",
        "--no-browser",
        "--keep-running",
        "--check-connection",  # solo diagnosi in uscita, nessun server
        "--install-launcher",  # voce del menu (solo Linux), nessun server
        "--uninstall-launcher",
    }
    for argomenti in (["--host", "0.0.0.0"], ["--bind", "0.0.0.0"], ["--port", "80"]):
        with pytest.raises(SystemExit):
            parser.parse_args(argomenti)


def test_cli_passa_opzioni_e_cartella_dati(tmp_path, monkeypatch):
    chiamate = {}

    def finto_run(port, open_browser, announce, keep_running):
        chiamate.update(
            port=port,
            browser=open_browser,
            sempre=keep_running,
            dati=os.environ["SELECTA_DATA_DIR"],
        )

    monkeypatch.delenv(cli.NO_BROWSER_ENV, raising=False)
    monkeypatch.setattr(server, "run", finto_run)
    cli.main(["--port", "8123", "--data-dir", str(tmp_path / "d"), "--no-browser"])
    assert chiamate == {
        "port": 8123,
        "browser": False,
        "sempre": False,
        "dati": str((tmp_path / "d").resolve()),
    }
    cli.main([])  # doppio clic: nessun argomento
    assert chiamate["port"] is None and chiamate["browser"] is True
    cli.main(["--keep-running"])
    assert chiamate["sempre"] is True
    monkeypatch.setenv(cli.NO_BROWSER_ENV, "1")  # CI: nessun browser
    cli.main([])
    assert chiamate["browser"] is False


def test_porta_occupata_si_passa_alla_successiva():
    occupata = server.bind_socket(0)
    occupata.listen()
    porta = occupata.getsockname()[1]
    try:
        s = server.choose_socket(porta, strict=False)
        try:
            host, scelta = s.getsockname()
            assert host == "127.0.0.1" and scelta != porta
        finally:
            s.close()
        with pytest.raises(server.PortInUse):
            server.choose_socket(porta, strict=True)
    finally:
        occupata.close()


def test_porta_esplicita_occupata_messaggio_chiaro():
    occupata = server.bind_socket(0)
    occupata.listen()
    porta = occupata.getsockname()[1]
    try:
        with pytest.raises(SystemExit) as exc:
            server.run(port=porta)
        assert f"port {porta} is already in use" in str(exc.value)
    finally:
        occupata.close()


class ServerVero:
    """`python -m selecta` in un processo a parte (stesso codice del comando `selecta`)."""

    def __init__(self, *argomenti: str) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "selecta", "--no-browser", *argomenti],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        riga = self.proc.stdout.readline()  # «Selecta X is running at http://127.0.0.1:N/»
        m = re.search(r"http://127\.0\.0\.1:(\d+)/", riga)
        assert m, riga + self.proc.stdout.read()
        self.porta = int(m.group(1))
        fine = time.monotonic() + 30
        while time.monotonic() < fine:
            try:
                if self.richiesta("GET", "/api/health")[0] == 200:
                    return
            except OSError:
                time.sleep(0.1)
        raise AssertionError("server non pronto")

    def richiesta(self, metodo: str, percorso: str, intestazioni: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.porta, timeout=10)
        try:
            # skip_host: l'intestazione Host la decide il test (anche manipolata).
            conn.putrequest(metodo, percorso, skip_host=True, skip_accept_encoding=True)
            h = {"Host": f"127.0.0.1:{self.porta}", **(intestazioni or {})}
            for k, v in h.items():
                conn.putheader(k, v)
            conn.endheaders()
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def chiudi(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


@pytest.fixture
def server_vero(cartella_dati):
    srv = ServerVero("--port", str(_porta_libera()))
    yield srv
    srv.chiudi()


def test_avvio_con_porta_di_config_occupata_sceglie_una_libera(cartella_dati):
    from selecta import config as cfgmod

    occupata = server.bind_socket(0)
    occupata.listen()
    porta = occupata.getsockname()[1]
    try:
        cfg = cfgmod.load_config()
        cfg.app.port = porta
        cfgmod.save_config(cfg)
        srv = ServerVero()
        try:
            assert srv.porta != porta
            stato, corpo = srv.richiesta("GET", "/api/health")
            assert stato == 200 and selecta.__version__.encode() in corpo
        finally:
            srv.chiudi()
    finally:
        occupata.close()


# ---------- 3. Controllo Origin: Host validato e porta reale ----------


def test_origin_sulla_porta_reale_non_predefinita(server_vero, tmp_path):
    srv, p = server_vero, server_vero.porta
    assert p != 8000
    url = f"/api/fs/browse?path={tmp_path}"
    casi = [
        ({"Origin": f"http://127.0.0.1:{p}"}, 200),  # pagina servita da questo server
        ({"Origin": f"http://localhost:{p}", "Host": f"localhost:{p}"}, 200),
        ({}, 200),  # nessun Origin: client non browser (curl, script)
        ({"Origin": "http://127.0.0.1:8000"}, 403),  # porta di config.toml, non quella reale
        ({"Origin": "https://evil.example"}, 403),  # altro sito
        ({"Origin": "null"}, 403),
        ({"Origin": f"http://localhost:{p}"}, 403),  # Host 127.0.0.1: origine diversa
        ({"Origin": f"https://127.0.0.1:{p}"}, 403),  # schema diverso
        # Host manipolato: nome estraneo (DNS rebinding) o porta diversa da quella reale
        ({"Host": "evil.example", "Origin": "http://evil.example"}, 400),
        ({"Host": "127.0.0.1:9999", "Origin": "http://127.0.0.1:9999"}, 403),
        ({"Host": "127.0.0.1", "Origin": "http://127.0.0.1"}, 403),
        # Porta con zeri iniziali: stessa porta numerica, ma non scritta come quella reale
        ({"Host": f"127.0.0.1:0{p}", "Origin": f"http://127.0.0.1:0{p}"}, 403),
        ({"Host": f"127.0.0.1:0{p}", "Origin": f"http://127.0.0.1:{p}"}, 403),
        # Sec-Fetch-Site decide da solo, anche con un Origin corretto
        ({"Sec-Fetch-Site": "cross-site", "Origin": f"http://127.0.0.1:{p}"}, 403),
        ({"Sec-Fetch-Site": "same-origin"}, 200),
    ]
    for intestazioni, atteso in casi:
        stato, _ = srv.richiesta("GET", url, intestazioni)
        assert stato == atteso, (intestazioni, stato)


def test_expected_origin_unitario():
    def req(host, server_addr):
        scope = {
            "type": "http",
            "headers": [(b"host", host.encode())] if host is not None else [],
            "server": server_addr,
        }
        from starlette.requests import Request

        return Request(scope)

    assert security.expected_origin(req("127.0.0.1:8123", ("127.0.0.1", 8123))) == (
        "http://127.0.0.1:8123"
    )
    assert security.expected_origin(req("LOCALHOST:8123", ("127.0.0.1", 8123))) == (
        "http://localhost:8123"
    )
    for host, srv in [
        ("127.0.0.1:8123", ("127.0.0.1", 8000)),
        ("127.0.0.1", ("127.0.0.1", 8123)),
        ("evil.example:8123", ("127.0.0.1", 8123)),
        ("127.0.0.1:８１２３", ("127.0.0.1", 8123)),  # cifre non ASCII
        ("127.0.0.1:08123", ("127.0.0.1", 8123)),  # zeri iniziali
        ("127.0.0.1:0008123", ("127.0.0.1", 8123)),
        ("127.0.0.1:+8123", ("127.0.0.1", 8123)),
        ("127.0.0.1: 8123", ("127.0.0.1", 8123)),
        ("127.0.0.1:", ("127.0.0.1", 8123)),
        ("127.0.0.1:8123", ("127.0.0.1", "8123")),  # porta del server non intera
        (None, ("127.0.0.1", 8123)),
        ("127.0.0.1:8123", None),
    ]:
        assert security.expected_origin(req(host, srv)) is None, host


def test_testserver_non_piu_ammesso():
    assert "testserver" not in appmod.ALLOWED_HOSTS


# ---------- 4. Lock file ----------


def _requisiti(nome: str) -> list[str]:
    testo = (ROOT / "requirements" / nome).read_text("utf-8")
    return re.findall(r"^([A-Za-z0-9][^\n]*)$", testo, re.M)


@pytest.mark.parametrize("nome", ["runtime.txt", "dev.txt", "build.txt", "audit.txt"])
def test_lock_versioni_esatte_con_hash(nome):
    testo = (ROOT / "requirements" / nome).read_text("utf-8")
    righe = _requisiti(nome)
    assert righe
    for riga in righe:
        assert re.match(r"^[A-Za-z0-9._-]+==[^ ;]+", riga), riga
    blocchi = re.split(r"\n(?=[A-Za-z0-9])", testo.split("\n", 2)[2])
    for blocco in blocchi:
        if blocco.strip() and not blocco.startswith("#"):
            assert "--hash=sha256:" in blocco, blocco.splitlines()[0]


def test_lock_rawpy_per_piattaforma_e_pyinstaller_fuori_dal_runtime():
    runtime = _requisiti("runtime.txt")
    rawpy = [r for r in runtime if r.startswith("rawpy==")]
    assert len(rawpy) == 2
    intel = next(r for r in rawpy if "0.25.1" in r)
    assert "sys_platform == 'darwin'" in intel and "platform_machine == 'x86_64'" in intel
    altri = next(r for r in rawpy if "0.25.1" not in r)
    assert altri.startswith("rawpy==0.28")
    nomi = {r.split("==")[0].lower() for r in runtime}
    assert not nomi & {"pyinstaller", "psutil", "pip-audit", "pytest", "ruff"}
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["dependencies"]
    assert not any(d.lower().startswith(("pyinstaller", "psutil")) for d in deps)
    assert any(r.startswith("pyinstaller==") for r in _requisiti("build.txt"))


# ---------- 5. Pacchetto: frontend incluso ----------


def test_frontend_dal_pacchetto_se_presente(tmp_path, monkeypatch):
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html>pacchetto</html>")
    monkeypatch.setattr(appmod, "PACKAGE_WEB", web)
    assert appmod.default_frontend_dist() == web
    with TestClient(create_app()) as client:
        assert "pacchetto" in client.get("/").text
    monkeypatch.setattr(appmod, "PACKAGE_WEB", tmp_path / "assente")
    assert appmod.default_frontend_dist() == appmod.REPO_FRONTEND_DIST


def test_pyproject_include_web_e_comando():
    progetto = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    assert "web/**/*" in progetto["tool"]["setuptools"]["package-data"]["selecta"]
    assert progetto["project"]["scripts"] == {"selecta": "selecta.cli:main"}


# ---------- 7f/7g. Figlio dei RAW: morte del padre e limiti, per sistema ----------


def test_thread_di_guardia_il_figlio_muore_con_il_padre(tmp_path):
    """Senza prctl né Job Object: solo il thread di guardia (l'unico meccanismo su macOS)."""
    padre = subprocess.Popen(
        [sys.executable, str(HERE / "figlio_prove.py"), "guardia", str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    figlio = None
    try:
        figlio = int(padre.stdout.readline())
        assert _vivo(figlio)
        padre.kill()  # SIGKILL / TerminateProcess: nessuna pulizia del padre
        padre.wait(timeout=10)
        assert _aspetta_fine(figlio, 10), "figlio rimasto orfano"
    finally:
        if padre.poll() is None:
            padre.kill()
            padre.wait()
        if figlio and _vivo(figlio):
            os.kill(figlio, 9)


def test_limiti_del_job_object():
    info = winjob.limits_for(512 * 1024 * 1024)
    flags = info.BasicLimitInformation.LimitFlags
    assert flags & winjob.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    assert flags & winjob.JOB_OBJECT_LIMIT_PROCESS_MEMORY
    assert flags & winjob.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
    assert info.BasicLimitInformation.ActiveProcessLimit == 1
    assert info.ProcessMemoryLimit == 512 * 1024 * 1024
    if ctypes.sizeof(ctypes.c_void_p) == 8:  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION su x64
        assert ctypes.sizeof(winjob.ExtendedLimits) == 144
    senza = winjob.limits_for(0).BasicLimitInformation.LimitFlags
    assert not senza & winjob.JOB_OBJECT_LIMIT_PROCESS_MEMORY
    if not WINDOWS:
        assert winjob.assign(os.getpid(), 1) is None


def test_protezioni_dichiarate_onestamente():
    assert "RLIMIT_AS" in raw.protection_summary(False, "linux")
    assert "memory limit: Job Object" in raw.protection_summary(True, "win32")
    assert "memory limit: NONE" in raw.protection_summary(False, "win32")
    mac = raw.protection_summary(False, "darwin")
    assert "memory limit: NONE" in mac and "not enforced" in mac


@pytest.mark.skipif(not WINDOWS, reason="Job Object: solo Windows")
def test_windows_job_object_termina_il_figlio_alla_morte_del_padre(tmp_path):
    padre = subprocess.Popen(
        [sys.executable, str(HERE / "figlio_prove.py"), "job", str(tmp_path)],
        stdout=subprocess.PIPE,
        text=True,
    )
    figlio = None
    try:
        pid, esito = padre.stdout.readline().split()
        figlio = int(pid)
        assert esito == "assigned"
        assert _vivo(figlio)
        padre.kill()
        padre.wait(timeout=10)
        assert _aspetta_fine(figlio, 10), "il Job Object non ha terminato il figlio"
    finally:
        if padre.poll() is None:
            padre.kill()
        if figlio and _vivo(figlio):
            subprocess.run(["taskkill", "/F", "/PID", str(figlio)], capture_output=True)


@pytest.mark.skipif(not WINDOWS, reason="Job Object: solo Windows")
def test_windows_job_object_limita_la_memoria():
    codice = (
        "import sys\nsys.stdin.readline()\n"
        "try:\n    b = bytearray(600 * 1024 * 1024)\n    print('allocated')\n"
        "except MemoryError:\n    print('memoryerror')\n"
    )
    figlio = subprocess.Popen(
        [sys.executable, "-c", codice], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    job = winjob.assign(figlio.pid, 256 * 1024 * 1024)
    try:
        assert job is not None
        out, _ = figlio.communicate("go\n", timeout=60)
        assert out.strip() == "memoryerror"
    finally:
        winjob.close(job)


# ---------- 10. Foto di esempio ----------


def test_ogni_foto_di_esempio_ha_provenienza():
    fonti = (ROOT / "samples" / "SOURCES.md").read_text("utf-8")
    righe = {m.group(1): m.group(0) for m in re.finditer(r"^\| `([^`]+)` \|.*$", fonti, re.M)}
    file = {p.name for p in SAMPLES.iterdir() if p.is_file()}
    assert file and file == set(righe), "ogni file in samples/photos ha una riga in SOURCES.md"
    for nome, riga in righe.items():
        assert "CC0 1.0" in riga, nome
        assert re.search(r"`[0-9a-f]{40}`", riga), nome


def test_foto_di_esempio_senza_gps_e_con_data_di_scatto():
    for p in SAMPLES.glob("*.jpg"):
        exif = Image.open(p).getexif()
        assert not exif.get_ifd(0x8825), f"{p.name}: coordinate GPS"
        assert exif.get_ifd(0x8769).get(36867), f"{p.name}: manca DateTimeOriginal"


def test_importazione_delle_foto_di_esempio(tmp_path):
    with TestClient(create_app(frontend_dist=tmp_path / "x")) as client:
        r = client.post("/api/sessions", json={"folder": str(SAMPLES)})
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        for _ in range(600):
            p = client.get(f"/api/sessions/{sid}/progress").json()
            if p["status"] == "done" and p["analysis"]["status"] == "done":
                break
            time.sleep(0.1)
        assert p["status"] == "done" and p["errors"] == []
        assert p["processed"] == len(list(SAMPLES.glob("*.jpg")))
        gruppi = client.get(f"/api/sessions/{sid}/groups").json()
        assert len(gruppi) >= 2  # almeno cigni e gabbiani separati
    # La cartella degli esempi resta intatta (nessuna scrittura, nessuna Selecta_selection).
    assert not (SAMPLES / "Selecta_selection").exists()


# ---------- Licenza e documenti ----------


def test_licenza_mit_coerente():
    lic = (ROOT / "LICENSE").read_text("utf-8")
    assert lic.splitlines()[0] == "MIT License"
    assert "provvisoria" not in lic
    progetto = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    assert progetto["license"] == "MIT" and progetto["license-files"] == ["LICENSE"]
    meta = importlib.metadata.metadata(DIST_NAME)
    assert meta["License-Expression"] == "MIT"
    readme = (ROOT / "README.md").read_text("utf-8")
    assert "MIT" in readme and "provvisoria" not in readme
    assert 'org.opencontainers.image.licenses="MIT"' in (ROOT / "Dockerfile").read_text("utf-8")


def test_documenti_della_comunita_presenti():
    for nome in (
        "CONTRIBUTING.md",
        "CODE_OF_CONDUCT.md",
        "SECURITY.md",
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/ISSUE_TEMPLATE/bug_report.yml",
        ".github/ISSUE_TEMPLATE/feature_request.yml",
        ".github/ISSUE_TEMPLATE/config.yml",
    ):
        assert (ROOT / nome).is_file(), nome


# ---------- 6, 7i, 12. Docker e workflow ----------


def test_dockerfile_sicuro():
    df = (ROOT / "Dockerfile").read_text("utf-8")
    froms = re.findall(r"^FROM (\S+)", df, re.M)
    assert froms and all(re.search(r"@sha256:[0-9a-f]{64}$", f) for f in froms)
    assert "--require-hashes -r /tmp/runtime.txt" in df
    assert re.search(r"^USER 10001$", df, re.M)
    pubblicazioni = re.findall(r"^#\s+-p (\S+)", df, re.M)  # istruzioni d'uso
    assert pubblicazioni and all(p.startswith("127.0.0.1:") for p in pubblicazioni)
    assert ":/photos:ro" in df
    ignora = (ROOT / ".dockerignore").read_text("utf-8").split()
    assert {"config.toml", "**/config.toml", ".env", "*.db"} <= set(ignora)


def _artefatti(testo: str) -> tuple[list[str], list[str]]:
    """(nomi caricati, nomi o pattern scaricati) di un workflow."""
    up = re.findall(r"upload-artifact@\S+[^\n]*\n\s+with:\n\s+name: (\S+)", testo)
    down = re.findall(r"download-artifact@\S+[^\n]*\n\s+with:\n\s+(?:name|pattern): (\S+)", testo)
    return up, down


def test_artefatti_caricati_e_scaricati_con_lo_stesso_nome():
    """Ogni artefatto scaricato corrisponde a un artefatto caricato (nome uguale o pattern), e i
    nomi sono in inglese."""
    import fnmatch

    for nome in ("ci.yml", "release.yml"):
        up, down = _artefatti((ROOT / ".github" / "workflows" / nome).read_text("utf-8"))
        assert up, nome
        # `${{ matrix.target }}` → un valore qualsiasi della matrice
        caricati = [re.sub(r"\$\{\{[^}]+\}\}", "x", n) for n in up]
        for d in down:
            assert any(fnmatch.fnmatchcase(c, d) for c in caricati), (nome, d, up)
        for n in up + down:
            assert not re.search(r"eseguibil|pacchett|uscita", n), n
    _, down = _artefatti((ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8"))
    assert sorted(down) == ["executable-*", "python-package", "python-package"]


def test_nomi_dei_workflow_e_dei_job_in_inglese():
    for nome in ("ci.yml", "release.yml"):
        testo = (ROOT / ".github" / "workflows" / nome).read_text("utf-8")
        jobs = testo.split("\njobs:\n", 1)[1]
        ids = re.findall(r"^  ([A-Za-z0-9_-]+):$", jobs, re.M)
        nomi = re.findall(r"^\s+- name: (.+)$|^    name: (.+)$|^name: (.+)$", testo, re.M)
        visibili = [x for t in nomi for x in t if x]
        for parola in ids + visibili:
            assert not re.search(
                r"\b(versione|eseguibil\w*|pacchett\w*|sistemi|segreti|metriche|immagine|"
                r"pubblica|dipendenze|avvio|archivio|licenze|nessun\w*|solo|su|dei|della|e)\b",
                parola,
                re.I,
            ), (nome, parola)


def test_workflow_azioni_fissate_per_sha_e_permessi_minimi():
    flussi = list((ROOT / ".github" / "workflows").glob("*.yml"))
    assert {p.name for p in flussi} >= {"ci.yml", "release.yml"}
    for p in flussi:
        testo = p.read_text("utf-8")
        for uso in re.findall(r"uses:\s*(\S+)", testo):
            assert re.search(r"@[0-9a-f]{40}$", uso), f"{p.name}: {uso} non fissata per SHA"
        assert re.search(r"^permissions:\s*\n\s+contents: read", testo, re.M), p.name
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    assert "contents: write" in rel  # solo il job che pubblica la Release
    assert "SHA256SUMS" in rel
    for etichetta in ("windows-", "macos-15-intel", "ubuntu-22.04"):
        assert etichetta in rel


# ---------- Giro di correzione C3 ----------

sys.path.insert(0, str(ROOT / "packaging"))

import binaries  # noqa: E402
import release_notes  # noqa: E402
import targets  # noqa: E402
import third_party_licenses  # noqa: E402


def _macho(arch: str, minos: str, legacy: bool = False) -> bytes:
    """Mach-O 64 bit minimo con un solo comando di versione (sintetico)."""
    major, minor = (int(x) for x in minos.split("."))
    packed = (major << 16) | (minor << 8)
    if legacy:
        cmd = struct.pack("<IIII", 0x24, 16, packed, packed)  # LC_VERSION_MIN_MACOSX
    else:
        cmd = struct.pack("<IIIIII", 0x32, 24, 1, packed, packed, 0)  # LC_BUILD_VERSION
    header = struct.pack("<IiiIIIII", 0xFEEDFACF, binaries.CPU_TYPES[arch], 0, 6, 1, len(cmd), 0, 0)
    return header + cmd


def _fat(*slices: tuple[str, bytes]) -> bytes:
    head = struct.pack(">II", 0xCAFEBABE, len(slices))
    offset = 4096
    body, entries = b"", b""
    for arch, data in slices:
        entries += struct.pack(
            ">iiIII", binaries.CPU_TYPES[arch], 0, offset + len(body), len(data), 12
        )
        body += data
    return (head + entries).ljust(offset, b"\0") + body


def test_minimo_macos_dai_comandi_mach_o(tmp_path):
    assert binaries.macho_minos(_macho("arm64", "14.0"), "arm64") == "14.0"
    assert binaries.macho_minos(_macho("arm64", "14.0"), "x86_64") is None
    assert binaries.macho_minos(_macho("x86_64", "10.13", legacy=True), "x86_64") == "10.13"
    fat = _fat(("x86_64", _macho("x86_64", "10.9")), ("arm64", _macho("arm64", "11.0")))
    assert binaries.macho_minos(fat, "arm64") == "11.0"
    assert binaries.macho_minos(fat, "x86_64") == "10.9"
    assert (
        binaries.macho_minos(b"\xca\xfe\xba\xbe" + b"\x00\x00\x00\x41" + b"\0" * 64, "arm64")
        is None
    )
    cartella = tmp_path / "bundle"
    (cartella / "_internal" / "numpy").mkdir(parents=True)
    (cartella / "selecta").write_bytes(_macho("arm64", "11.0"))
    (cartella / "_internal" / "Python").write_bytes(fat)
    (cartella / "_internal" / "numpy" / "_core.so").write_bytes(_macho("arm64", "14.0"))
    (cartella / "_internal" / "dati.txt").write_text("non Mach-O")
    assert binaries.max_macos(cartella, "arm64") == ("14.0", "_internal/numpy/_core.so")


def test_glibc_massima_dai_simboli_elf(tmp_path):
    (tmp_path / "a.so").write_bytes(b"\x7fELF" + b"..GLIBC_2.17\x00..GLIBC_2.35\x00")
    (tmp_path / "b.so").write_bytes(b"\x7fELF" + b"GLIBC_2.28\x00")
    (tmp_path / "c.txt").write_bytes(b"GLIBC_2.99\x00")  # non ELF: ignorato
    assert binaries.max_glibc(tmp_path) == ("2.35", "a.so")


def test_dati_dichiarati_coerenti_con_workflow_e_docker():
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    matrice = re.findall(r"- target: (\S+)\s+runner: (\S+)\s+python: \"([\d.]+)\"", rel)
    assert {t: (r, p) for t, r, p in matrice} == {
        t: (d["runner"], d["python"]) for t, d in targets.TARGETS.items()
    }
    assert "check-latest: false" in rel and "python-version: ${{ matrix.python }}" in rel
    # stessa patch sui tre sistemi principali; eccezione solo per macOS Intel
    assert {targets.TARGETS[t]["python"] for t in targets.MAIN_TARGETS} == {targets.PYTHON_MAIN}
    assert targets.TARGETS["macos-x86_64"]["python"].startswith("3.13.")
    df = (ROOT / "Dockerfile").read_text("utf-8")
    assert all(
        f"python:{targets.PYTHON_MAIN}-slim" in f
        for f in re.findall(r"^FROM \S*python\S*", df, re.M)
    )
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8")
    assert f'"{targets.PYTHON_MAIN}"' in ci
    # macOS minimo: 15 su arm64 (opencv 5.1.0.95 senza GPL), 14 su Intel (numpy/opencv 14_0)
    assert targets.TARGETS["macos-arm64"]["macos_min"] == "15.0"
    assert targets.TARGETS["macos-x86_64"]["macos_min"] == "14.0"
    assert targets.TARGETS["linux-x64"]["glibc"] == "2.35"


def test_nessuna_data_di_ritiro_del_runner_intel():
    """Nessuna fonte ufficiale conferma una data: si scrive di controllare runner-images."""
    file = [
        ROOT / ".github" / "workflows" / "release.yml",
        ROOT / "docs" / "distribution.md",
        ROOT / "docs" / "raw.md",
        *(ROOT / "packaging").glob("*.py"),
    ]
    for p in file:
        testo = p.read_text("utf-8")
        assert not re.search(r"agosto 2027|august 2027|fall 2027", testo, re.I), p.name
    assert "runner-images" in (ROOT / "docs" / "distribution.md").read_text("utf-8")


def test_macos_13_non_piu_dichiarato():
    for p in (
        ROOT / "packaging" / "release_notes.py",
        ROOT / "packaging" / "targets.py",
        ROOT / "docs" / "distribution.md",
    ):
        assert not re.search(r"macOS 13\+|macOS 13 or later|macOS 13 o", p.read_text("utf-8")), p


def _bundle_finto(cartella: Path) -> Path:
    """Bundle minimo con i file nativi che un eseguibile Linux contiene davvero."""
    for nome in (
        "selecta",
        "_internal/libpython3.14.so.1.0",
        "_internal/libssl.so.3",
        "_internal/libz.so.1",
        "_internal/rawpy.libs/libraw_r-abc.so.25",
        "_internal/numpy.libs/libscipy_openblas64_-x.so",
        "_internal/base_library.zip",
    ):
        (cartella / nome).parent.mkdir(parents=True, exist_ok=True)
        (cartella / nome).write_bytes(b"x")
    return cartella


def test_licenze_di_terze_parti_dal_bundle_e_riproducibili(tmp_path):
    import rawpy

    python = ".".join(map(str, sys.version_info[:3]))
    if python not in {targets.PYTHON_MAIN, targets.PYTHON_MACOS_INTEL}:
        # Gli eseguibili si costruiscono solo con queste patch; con un'altra il generatore si
        # ferma apposta (manca Doc/license.rst di quella versione).
        with pytest.raises(SystemExit):
            third_party_licenses.build(
                _bundle_finto(tmp_path / "x"), ROOT / "requirements" / "runtime.txt"
            )
        pytest.skip(f"Python {python}: non è una patch degli eseguibili")

    bundle = _bundle_finto(tmp_path / "selecta")
    lock = ROOT / "requirements" / "runtime.txt"
    a = third_party_licenses.build(bundle, lock)
    assert a == third_party_licenses.build(bundle, lock)  # stesso bundle, stesso file
    for atteso in (
        "THIRD-PARTY SOFTWARE LICENSES",
        f"Python {sys.version.split()[0]} (CPython)",
        "Software incorporated in CPython",
        "OpenSSL 3",
        "zlib",
        f"rawpy {rawpy.__version__}",
        f"LibRaw {'.'.join(map(str, rawpy.libraw_version))}",
        "GNU LESSER GENERAL PUBLIC LICENSE",
        "does NOT include the GPL demosaic packs",
        "numpy ",
        "fastapi ",
        "_internal/libssl.so.3  ->  OpenSSL 3",
        "_internal/rawpy.libs/libraw_r-abc.so.25  ->  rawpy",
    ):
        assert atteso in a, atteso
    assert "SQLite" not in a  # solo i componenti davvero presenti nel bundle
    (bundle / "_internal" / "libmisteriosa.so.1").write_bytes(b"x")
    with pytest.raises(SystemExit):
        third_party_licenses.build(bundle, lock)  # libreria non coperta: la build si ferma


def test_sorgenti_libraw_per_ogni_rawpy_del_lock():
    versioni = {
        m.group(1)
        for m in re.finditer(
            r"^rawpy==([\d.]+)", (ROOT / "requirements" / "runtime.txt").read_text("utf-8"), re.M
        )
    }
    assert versioni == set(third_party_licenses.LIBRAW_SOURCES) == {"0.28.0", "0.25.1"}
    for src in third_party_licenses.LIBRAW_SOURCES.values():
        assert re.fullmatch(r"[0-9a-f]{40}", src["commit"]) and re.fullmatch(
            r"[0-9a-f]{64}", src["sha256"]
        )
    with pytest.raises(SystemExit):
        third_party_licenses.libraw_section("0.28.0", {"DEMOSAIC_PACK_GPL3": True})


def test_licenze_in_ogni_artefatto_e_sorgenti_nella_release():
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    assert "third_party_licenses.py --bundle dist/selecta" in rel
    assert "prepare_release.py artefatti" in rel  # licenze in ogni archivio, sorgenti LibRaw
    assert "fetch_sources" in (ROOT / "packaging" / "prepare_release.py").read_text("utf-8")
    smoke = (ROOT / "packaging" / "smoke_test.py").read_text("utf-8")
    assert '"THIRD_PARTY_LICENSES.txt"' in smoke and "--target" in smoke


def _report(target: str, python: str) -> dict:
    return {"target": target, "python": python, "rawpy": "0.28.0", "libraw": "0.22.2"}


def test_note_di_rilascio_con_python_e_controllo_della_patch(tmp_path):
    for t, d in targets.TARGETS.items():
        (tmp_path / f"build-{t}.json").write_text(json.dumps(_report(t, d["python"])))
        (tmp_path / f"selecta-0.3.0-{t}.tar.gz").write_bytes(b"x")
    note = release_notes.main("0.3.0", tmp_path)
    assert f"| {targets.PYTHON_MAIN} |" in note and targets.PYTHON_MACOS_INTEL in note
    assert "THIRD_PARTY_LICENSES.txt" in note and "macOS 14" in note
    assert not re.search(r"2027", note)
    (tmp_path / "build-linux-x64.json").write_text(json.dumps(_report("linux-x64", "3.14.9")))
    with pytest.raises(SystemExit):
        release_notes.main("0.3.0", tmp_path)
    (tmp_path / "build-windows-x64.json").unlink()
    with pytest.raises(SystemExit):
        release_notes.main("0.3.0", tmp_path)


# ---------- Secondo giro C3: Anthropic (Authorization: Bearer, workspace ID) ----------

from test_fase6_correzioni import K_ANT, FintoTrasporto, ok_anthropic  # noqa: E402

from selecta import config as cfgmod  # noqa: E402
from selecta.providers import AnthropicProvider, make_cloud_provider  # noqa: E402

WID = "wrkspc_01TestWorkspaceId0000"  # finto, forma degli esempi ufficiali


def test_anthropic_bearer_e_workspace_id_facoltativo():
    t = FintoTrasporto(ok_anthropic())
    AnthropicProvider(K_ANT, "claude-haiku-5-5", t, workspace_id=WID).test_connection()
    h = t.chiamate[0]["headers"]
    assert h["Authorization"] == f"Bearer {K_ANT}" and "x-api-key" not in h
    assert h["anthropic-workspace-id"] == WID
    t2 = FintoTrasporto(ok_anthropic())
    make_cloud_provider("anthropic", K_ANT, "claude-haiku-5-5", t2).test_connection()
    assert "anthropic-workspace-id" not in t2.chiamate[0]["headers"]
    # gli altri provider ignorano il workspace
    assert make_cloud_provider("gemini", "AIza" + "x" * 30, "", None, workspace_id=WID)


def test_workspace_id_salvato_mostrato_e_mai_nei_log(caplog):
    caplog.set_level(logging.DEBUG)
    app = create_app(frontend_dist=ROOT / "assente")
    with TestClient(app) as client:
        app.state.provider_transport = t = FintoTrasporto(ok_anthropic())
        r = client.post("/api/key/test", json={"key": K_ANT, "workspace_id": WID})
        assert r.status_code == 200, r.text
        assert t.chiamate[-1]["headers"]["anthropic-workspace-id"] == WID
        stato = client.get("/api/config/status").json()
        assert stato["anthropic_workspace_id"] == WID and "api_key" not in stato
        # la valutazione usa il workspace salvato
        client.post("/api/key/test", json={})
        assert t.chiamate[-1]["headers"]["anthropic-workspace-id"] == WID
        # valore non valido: 400 con codice tradotto dall'interfaccia, nulla salvato
        r = client.put("/api/settings", json={"anthropic_workspace_id": "wrkspc_x\r\nX-Evil: 1"})
        assert r.status_code == 400 and r.json()["detail"]["error"] == "invalid_workspace_id"
        # «» lo toglie
        stato = client.put("/api/settings", json={"anthropic_workspace_id": ""}).json()
        assert stato["anthropic_workspace_id"] is None
        logging.getLogger("selecta").info("prova %s", WID)  # passa dal filtro dei segreti
    assert WID not in caplog.text and K_ANT not in caplog.text
    salvato = tomllib.loads(cfgmod.config_path().read_text("utf-8"))["provider"]
    assert salvato["anthropic_workspace_id"] == ""


def test_workspace_id_in_config_toml_validato(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(f'[provider]\nname = "anthropic"\nanthropic_workspace_id = "{WID}"\n')
    assert cfgmod.load_config(p).provider.anthropic_workspace_id == WID
    assert WID not in repr(cfgmod.load_config(p))
    p.write_text('[provider]\nanthropic_workspace_id = "a b"\n')
    with pytest.raises(cfgmod.ConfigError):
        cfgmod.load_config(p)


def test_testo_del_campo_workspace_nel_file_delle_costanti():
    testi = (ROOT / "frontend" / "src" / "texts.ts").read_text("utf-8")
    assert "Workspace ID" in testi and "invalid_workspace_id" in testi


# ---------- Secondo giro C3: OpenCV solo per l'analisi delle immagini ----------

# Le uniche funzioni di OpenCV che Selecta può usare: decodifica in memoria e filtri. Niente video
# (VideoCapture, VideoWriter: FFmpeg), niente rete o file (imread da URL o percorso, dnn, ...):
# le wheel incorporano FFmpeg e, su Linux, OpenSSL 1.1.1k fuori supporto.
CV2_ALLOWED = {
    "__version__",  # solo il numero di versione (script di confronto delle metriche)
    "imdecode",
    "IMREAD_GRAYSCALE",
    "error",
    "resize",
    "INTER_AREA",
    "INTER_LINEAR",
    "GaussianBlur",
    "Laplacian",
    "Sobel",
    "CV_32F",
    "dct",
}


def _usi_di_cv2(sorgente: str) -> tuple[set[str], list[str]]:
    import ast

    albero = ast.parse(sorgente)
    nomi_cv2 = {"cv2"}
    attributi, problemi = set(), []
    for nodo in ast.walk(albero):
        if isinstance(nodo, ast.Import):
            for a in nodo.names:
                if a.name == "cv2" or a.name.startswith("cv2."):
                    nomi_cv2.add(a.asname or a.name)
        elif isinstance(nodo, ast.ImportFrom) and (nodo.module or "").split(".")[0] == "cv2":
            problemi.append(f"from {nodo.module} import ...")
    for nodo in ast.walk(albero):
        if isinstance(nodo, ast.Attribute) and isinstance(nodo.value, ast.Name):
            if nodo.value.id in nomi_cv2:
                attributi.add(nodo.attr)
        elif isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Name):
            if nodo.func.id in ("getattr", "__import__") and nodo.args:
                primo = nodo.args[0]
                if isinstance(primo, ast.Name) and primo.id in nomi_cv2:
                    problemi.append("getattr(cv2, ...)")
                if isinstance(primo, ast.Constant) and str(primo.value).startswith("cv2"):
                    problemi.append("__import__('cv2')")
    return attributi, problemi


def test_opencv_usato_solo_per_le_immagini():
    usati: set[str] = set()
    for p in [*(ROOT / "backend" / "selecta").rglob("*.py"), *(ROOT / "scripts").glob("*.py")]:
        attributi, problemi = _usi_di_cv2(p.read_text("utf-8"))
        assert not problemi, (p.name, problemi)
        vietati = attributi - CV2_ALLOWED
        assert not vietati, f"{p.name} usa funzioni di OpenCV non ammesse: {sorted(vietati)}"
        usati |= attributi
    assert usati  # metrics.py usa davvero OpenCV: il controllo non è vuoto


def test_il_controllo_opencv_riconosce_video_e_rete():
    for codice in (
        "import cv2\ncv2.VideoCapture('rtsp://x')",
        "import cv2 as c\nc.VideoWriter('a.mp4', 0, 1, (1, 1))",
        "import cv2\ncv2.imread('http://example.com/a.jpg')",
        "import cv2\ncv2.dnn.readNet('https://x/model.onnx')",
    ):
        attributi, _ = _usi_di_cv2(codice)
        assert attributi - CV2_ALLOWED, codice
    assert _usi_di_cv2("from cv2 import VideoCapture")[1]
    assert _usi_di_cv2("import cv2\ngetattr(cv2, 'VideoCapture')")[1]


def test_modello_in_spegnimento_mai_predefinito():
    from selecta.providers import catalog

    assert catalog.RETIRING.get("gemini-3.1-flash-lite") == "2027-05-07"
    predefiniti = set(cfgmod.ModelsConfig().as_dict().values())
    predefiniti |= {modelli[0].id for modelli in catalog.CATALOG.values()}
    assert not predefiniti & set(catalog.RETIRING)


# ---------- Secondo giro C3: Release, versioni rc, pubblicazione ----------

import prepare_release  # noqa: E402
import version_check  # noqa: E402


def test_versioni_definitive_e_pre_release():
    assert version_check.normalize("1.0.0") == ("1.0.0", False)
    assert version_check.normalize("1.0.0-rc2") == ("1.0.0rc2", True)
    assert version_check.normalize("1.0.0rc2") == ("1.0.0rc2", True)
    assert version_check.normalize("1.0.0.dev3") == ("1.0.0.dev3", True)
    assert version_check.normalize("2.1.0-beta.2") == ("2.1.0b2", True)
    for brutta in ("1.0", "v1.0.0", "1.0.0+local", "1.0.0-rc", "1.0.0 rc1", "1.0.0rc2.post2"):
        with pytest.raises(SystemExit):
            version_check.normalize(brutta)


def test_tag_confrontato_con_pyproject(tmp_path):
    p = tmp_path / "pyproject.toml"
    p.write_text('[project]\nname = "x"\nversion = "1.0.0rc2"\n')
    assert version_check.check("v1.0.0-rc2", p) == ("1.0.0rc2", True)
    with pytest.raises(SystemExit):
        version_check.check("v1.0.0", p)
    with pytest.raises(SystemExit):
        version_check.check("1.0.0rc2", p)  # senza la v
    p.write_text('[project]\nname = "x"\nversion = "1.0.0"\n')
    assert version_check.check("v1.0.0", p) == ("1.0.0", False)


def test_un_tag_rc_non_arriva_su_pypi():
    rel = (ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    pypi = rel.split("\n  pypi:\n", 1)[1]
    testpypi = rel.split("\n  testpypi:\n", 1)[1].split("\n  pypi:\n", 1)[0]
    assert "needs.version.outputs.prerelease == 'false'" in pypi
    assert "--require-final" in pypi and "name: pypi" in pypi
    assert "repository-url" not in pypi  # PyPI vero solo qui
    assert "needs.version.outputs.prerelease == 'true'" in testpypi
    assert "https://test.pypi.org/legacy/" in testpypi and "name: testpypi" in testpypi
    for job in (pypi, testpypi):
        assert "id-token: write" in job
        assert "password" not in job and "secrets." not in job  # Trusted Publishing, nessun token
    assert "--prerelease" in rel
    # gli artefatti contengono i file direttamente (niente dist/ dentro l'artefatto)
    assert "path: uscita/" in rel and "prepare_release.py artefatti" in rel


def _archivio_finto(
    cartella: Path,
    versione: str,
    target: str,
    licenze: bool = True,
    eseguibile: bool = True,
    icone: bool = True,
) -> None:
    import io
    import tarfile
    import zipfile

    top = f"selecta-{versione}-{target}"
    sistema = target.split("-", 1)[0]
    nomi = [f"{top}/{n}" for n in prepare_release.LAUNCH_FILES[sistema]] + (
        [f"{top}/LICENSE.txt", f"{top}/THIRD_PARTY_LICENSES.txt"] if licenze else []
    )
    if target.startswith("windows"):
        with zipfile.ZipFile(cartella / f"{top}.zip", "w") as z:
            for n in nomi:
                z.writestr(n, "x")
    else:
        da_eseguire = {f"{top}/{n}" for n in prepare_release.EXECUTABLE[sistema]}
        with tarfile.open(cartella / f"{top}.tar.gz", "w:gz") as t:
            for n in nomi:
                nome = n.rsplit("/", 1)[1]
                dati = (
                    (prepare_release.ICON_SOURCE / nome).read_bytes()
                    if sistema == "linux" and nome in prepare_release.LINUX_ICONS and icone
                    else b"x"
                )
                info = tarfile.TarInfo(n)
                info.size = len(dati)
                info.mode = 0o755 if eseguibile and n in da_eseguire else 0o644
                t.addfile(info, io.BytesIO(dati))
    rep = {
        "target": target,
        "python": targets.TARGETS[target]["python"],
        "rawpy": "0.28.0",
        "libraw": "0.22.2",
    }
    (cartella / f"build-{target}.json").write_text(json.dumps(rep))


def test_preparazione_della_release_senza_rete(tmp_path):
    for t in targets.TARGETS:
        _archivio_finto(tmp_path, "1.0.0rc2", t)
    (tmp_path / "libraw-0.22.2-source-b93f6e45c194.tar.gz").write_bytes(b"src")
    file = prepare_release.prepare(tmp_path, "1.0.0rc2", fetch=False)
    nomi = {p.name for p in file}
    assert {
        f"selecta-1.0.0rc2-{t}{'.zip' if t.startswith('windows') else '.tar.gz'}"
        for t in targets.TARGETS
    } <= nomi
    assert "SHA256SUMS" in nomi and "libraw-0.22.2-source-b93f6e45c194.tar.gz" in nomi
    somme = (tmp_path / "SHA256SUMS").read_text().splitlines()
    assert len(somme) == 5 and all(re.fullmatch(r"[0-9a-f]{64}  \S+", r) for r in somme)
    assert "THIRD_PARTY_LICENSES.txt" in (tmp_path / "note.md").read_text()
    # archivio mancante, licenze mancanti, archivio in più: si ferma
    (tmp_path / "selecta-1.0.0rc2-linux-x64.tar.gz").unlink()
    with pytest.raises(SystemExit):
        prepare_release.prepare(tmp_path, "1.0.0rc2", fetch=False)
    _archivio_finto(tmp_path, "1.0.0rc2", "linux-x64", licenze=False)
    with pytest.raises(SystemExit):
        prepare_release.prepare(tmp_path, "1.0.0rc2", fetch=False)
    # permessi di esecuzione persi (.app o eseguibile Linux): si ferma
    for t in ("linux-x64", "macos-arm64"):
        _archivio_finto(tmp_path, "1.0.0rc2", t, eseguibile=False)
        with pytest.raises(SystemExit, match="not executable"):
            prepare_release.prepare(tmp_path, "1.0.0rc2", fetch=False)
        _archivio_finto(tmp_path, "1.0.0rc2", t)
    # icone Linux diverse dalla fonte unica (backend/selecta/icons): si ferma
    _archivio_finto(tmp_path, "1.0.0rc2", "linux-x64", icone=False)
    with pytest.raises(SystemExit, match="differs from backend/selecta/icons"):
        prepare_release.prepare(tmp_path, "1.0.0rc2", fetch=False)
    _archivio_finto(tmp_path, "1.0.0rc2", "linux-x64")
    (tmp_path / "selecta-0.9.0-linux-x64.tar.gz").write_bytes(b"x")
    with pytest.raises(SystemExit):
        prepare_release.prepare(tmp_path, "1.0.0rc2", fetch=False)


# ---------- Secondo giro C3: licenze dal bundle e librerie GPL ----------


def test_inventario_del_bundle_copre_ogni_libreria_e_trova_quelle_ignote():
    rel = [
        "selecta",
        "_internal/libpython3.14.so.1.0",
        "_internal/lib-dynload/_ssl.cpython-314-x86_64-linux-gnu.so",
        "_internal/libssl.so.3",
        "_internal/libcrypto.so.3",
        "_internal/libsqlite3.so.0",
        "_internal/libstdc++.so.6",
        "_internal/numpy.libs/libscipy_openblas64_-4b78795a.so",
        "_internal/numpy/_core/_multiarray_umath.cpython-314-x86_64-linux-gnu.so",
        "_internal/rawpy.libs/libraw_r-abc.so.25",
        "_internal/libraw_r-abc.so.25",  # copia nella radice
        "_internal/python314.dll",
        "_internal/VCRUNTIME140.dll",
        "_internal/api-ms-win-crt-heap-l1-1-0.dll",
        "_internal/_ssl.pyd",
        "_internal/Python",
    ]
    inventario, ignoti = third_party_licenses.classify(rel)
    assert not ignoti, ignoti
    assert inventario["_internal/libssl.so.3"] == "system:openssl"
    assert inventario["_internal/libraw_r-abc.so.25"] == "dist:rawpy"
    assert inventario["_internal/VCRUNTIME140.dll"] == "system:msvc"
    assert inventario["selecta"] == "pyinstaller"
    _, ignoti = third_party_licenses.classify(
        ["_internal/libmisteriosa.so.1", "_internal/libreadline.so.8"]
    )
    assert ignoti == ["_internal/libmisteriosa.so.1", "_internal/libreadline.so.8"]


def test_testi_di_licenza_di_sistema_presenti_e_verificati():
    fonti = (ROOT / "packaging" / "licenses" / "SOURCES.md").read_text("utf-8")
    for _cid, _t, _l, _p, file, _n in third_party_licenses.SYSTEM_COMPONENTS:
        for f in file:
            p = ROOT / "packaging" / "licenses" / f
            assert p.is_file(), f
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            assert f"`{f}`" in fonti and digest in fonti, f
    for py in {targets.PYTHON_MAIN, targets.PYTHON_MACOS_INTEL}:
        assert (ROOT / "packaging" / "licenses" / f"cpython-{py}-license.rst").is_file()


def test_scansione_delle_librerie_gpl(tmp_path):
    for nome in (
        "_internal/libx264.164.dylib",
        "_internal/cv2/.dylibs/libpostproc.58.3.100.dylib",
        "_internal/libreadline.so.8",
        "_internal/lib-dynload/readline.cpython-314-x86_64-linux-gnu.so",
        "_internal/libjpeg.62.4.0.dylib",
        "_internal/selecta/web/assets/history-abc.js",
    ):
        (tmp_path / nome).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / nome).write_bytes(b"x")
    assert binaries.gpl_libraries(tmp_path) == [
        "_internal/cv2/.dylibs/libpostproc.58.3.100.dylib",
        "_internal/lib-dynload/readline.cpython-314-x86_64-linux-gnu.so",
        "_internal/libreadline.so.8",
        "_internal/libx264.164.dylib",
    ]
    spec = (ROOT / "packaging" / "selecta.spec").read_text("utf-8")
    for modulo in ('"readline"', '"psutil"', '"curses"'):
        assert modulo in spec


def test_opencv_arm64_senza_gpl_nel_lock():
    runtime = (ROOT / "requirements" / "runtime.txt").read_text("utf-8")
    righe = [r for r in runtime.splitlines() if r.startswith("opencv-python-headless==")]
    arm = next(r for r in righe if "5.1.0.95" in r)
    assert "platform_machine == 'arm64'" in arm and "sys_platform == 'darwin'" in arm
    assert any(r.startswith("opencv-python-headless==5.0.0.93") for r in righe)
    assert targets.TARGETS["macos-arm64"]["macos_min"] == "15.0"
    assert targets.TARGETS["macos-x86_64"]["macos_min"] == "14.0"


def test_confronto_metriche_opencv_con_tolleranza():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "cmo", ROOT / "scripts" / "confronta_metriche_opencv.py"
    )
    cmo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cmo)
    a = cmo.measure()
    assert set(a["photos"]) == {p.name for p in SAMPLES.glob("*.jpg")}
    assert cmo.compare(a, a) == []
    b = json.loads(json.dumps(a))
    b["photos"]["cigni_01.jpg"]["sharpness"] *= 1.05  # oltre il 2%
    b["photos"]["gabbiano_01.jpg"]["flags"]["blurry"] = True
    problemi = cmo.compare(a, b)
    assert any("sharpness" in p for p in problemi) and any("classification" in p for p in problemi)
    req = cmo.requirement("5.1.0.95", ROOT / "requirements" / "dev.txt")
    assert req.startswith("opencv-python-headless==5.1.0.95 --hash=sha256:")

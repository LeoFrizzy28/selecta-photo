"""Voce nel menu delle applicazioni su Linux (launcher.py): contenuto, scrittura sicura,
rimozione, stato in config.toml, endpoint e comandi. Nessuna rete; HOME e XDG_DATA_HOME sono
cartelle temporanee (conftest.py), con la rete di sicurezza sulla cartella delle applicazioni."""

from __future__ import annotations

import configparser
import json
import logging
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from conftest import REFRESH_MENUS
from fastapi.testclient import TestClient

from selecta import cli, launcher
from selecta.app import create_app
from selecta.config import load_config, save_config
from selecta.lifecycle import Lifecycle

LINUX = sys.platform.startswith("linux")
WINDOWS = sys.platform == "win32"
SAME = {"Sec-Fetch-Site": "same-origin"}

STRANI = [
    "/opt/selecta-1.0/selecta",
    "/home/me/My Apps/Selecta 1.0/selecta",
    '/home/me/a"quoted"/selecta',
    "/home/me/$HOME and ${X}/selecta",
    "/home/me/100% sure/selecta",
    "/home/me/Fotografìa/sélecta àccenti/selecta",
    "/home/me/back\\slash/selecta",
    "/home/me/`tick`/selecta",
    "/home/me/semi;colon=eq#hash/selecta",
]


def exec_argv(valore: str) -> list[str]:
    """Exec come lo interpreta GLib: escape delle stringhe (`\\\\` -> `\\`, `\\s` ...), codici di
    campo (`%%` -> `%`), poi argomenti tra virgolette doppie con `\\` davanti a `"` `` ` `` `$`
    `\\`. Rifiuta codici di campo sconosciuti."""
    out, i = "", 0
    while i < len(valore):  # escape delle stringhe del file
        ch = valore[i]
        if ch == "\\" and i + 1 < len(valore):
            out += {"s": " ", "n": "\n", "t": "\t", "r": "\r", "\\": "\\"}.get(
                valore[i + 1], "\\" + valore[i + 1]
            )
            i += 2
            continue
        out += ch
        i += 1
    testo, i = "", 0
    while i < len(out):  # codici di campo
        if out[i] == "%":
            assert i + 1 < len(out) and out[i + 1] == "%", "codice di campo inatteso"
            testo += "%"
            i += 2
            continue
        testo += out[i]
        i += 1
    argv, cur, inside, quoted, i = [], "", False, False, 0
    while i < len(testo):
        ch = testo[i]
        if inside:
            if ch == "\\":
                assert i + 1 < len(testo) and testo[i + 1] in '"`$\\', "escape non ammesso"
                cur += testo[i + 1]
                i += 1
            elif ch == '"':
                inside = False
            else:
                assert ch not in "`$", "carattere riservato senza escape"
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


def entry(text: str) -> configparser.SectionProxy:
    cp = configparser.RawConfigParser(interpolation=None, strict=True)
    cp.optionxform = str
    cp.read_string(text)
    assert cp.sections() == ["Desktop Entry"]
    return cp["Desktop Entry"]


def fake_exe(folder: Path, name: str = "selecta") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / name
    exe.write_text("#!/bin/sh\nexit 0\n", "utf-8")
    exe.chmod(0o755)
    return exe


@pytest.fixture
def exe(tmp_path, monkeypatch):
    """Eseguibile finto trovato dal server; la voce è "di Linux" anche sugli altri sistemi solo
    dove serve (i test che scrivono la voce girano su Linux o forzano is_linux)."""
    path = fake_exe(tmp_path / "Apps dir" / "Selecta 1.0")
    monkeypatch.setattr(launcher, "find_executable", lambda: path)
    monkeypatch.setattr(launcher, "is_linux", lambda: True)
    # tmp_path può stare sotto /tmp (sticky): il controllo del percorso ha i suoi test sotto.
    monkeypatch.setattr(launcher, "location_problem", lambda p: None)
    return path


# ---------- contenuto ----------


@pytest.mark.parametrize("percorso", STRANI)
def test_exec_con_percorso_assoluto_e_escape(percorso):
    testo = launcher.render(Path(percorso))
    e = entry(testo)
    assert exec_argv(e["Exec"]) == [percorso]
    assert e["Exec"].startswith('"') and e["Exec"].endswith('"')
    assert "%" not in e["Exec"].replace("%%", "")


def test_contenuto_della_voce():
    e = entry(launcher.render(Path("/opt/selecta/selecta")))
    assert dict(e) == {
        "Type": "Application",
        "Version": "1.5",
        "Name": "Selecta",
        "GenericName": "Photo culling",
        "Comment": "Local AI photo culling: opens in your browser",
        "Exec": '"/opt/selecta/selecta"',
        "Icon": "io.github.leofrizzy28.selecta",
        "Terminal": "false",
        "Categories": "Graphics;Photography;",
        "StartupNotify": "false",
        "X-Selecta-Launcher": "true",
    }
    assert launcher.is_ours(launcher.render(Path("/x/selecta")))


@pytest.mark.parametrize(
    "cattivo", ["relative/selecta", "/a\nExec=evil/selecta", "/a\x00b", "/\udcff"]
)
def test_percorsi_non_validi_rifiutati(cattivo):
    with pytest.raises(launcher.LauncherError):
        launcher.render(Path(cattivo))


@pytest.mark.skipif(shutil.which("desktop-file-validate") is None, reason="desktop-file-utils")
@pytest.mark.parametrize("percorso", STRANI)
def test_desktop_file_validate(tmp_path, percorso):
    f = tmp_path / "selecta.desktop"
    f.write_text(launcher.render(Path(percorso)), "utf-8")
    out = subprocess.run(["desktop-file-validate", str(f)], capture_output=True, text=True)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "error" not in out.stdout.lower()


@pytest.mark.skipif(not LINUX or shutil.which("gio") is None, reason="serve gio (GLib)")
def test_gio_avvia_il_percorso_esatto(tmp_path):
    """GLib vero: la voce avvia lo script nel percorso con spazi, virgolette, $, accenti, \\."""
    # Niente «%»: GLib controlla che il programma esista prima di trasformare «%%» in «%», e
    # rifiuta la voce (limite di GLib; l'escape «%%» è quello della specifica, provato sopra).
    cartella = tmp_path / 'My "Apps" $HOME caffè `x` back\\slash'
    cartella.mkdir()
    segno = tmp_path / "avviato.txt"
    exe = cartella / "selecta"
    exe.write_text(f'#!/bin/sh\nprintf "%s" "$0" > "{segno}"\n', "utf-8")
    exe.chmod(0o755)
    f = tmp_path / "prova.desktop"
    f.write_text(launcher.render(exe), "utf-8")
    subprocess.run(["gio", "launch", str(f)], capture_output=True, timeout=30)
    fine = time.monotonic() + 15
    while time.monotonic() < fine and not segno.exists():
        time.sleep(0.1)
    assert segno.read_text("utf-8") == str(exe)


# ---------- scrittura ----------


def test_install_scrive_con_permessi_e_marcatore(exe, tmp_path):
    path = launcher.install()
    assert path == tmp_path / "home" / ".local" / "share" / "applications" / "selecta.desktop"
    e = entry(path.read_text("utf-8"))
    assert exec_argv(e["Exec"]) == [str(exe)]
    assert e["X-Selecta-Launcher"] == "true"
    if not WINDOWS:
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert [p.name for p in path.parent.iterdir()] == ["selecta.desktop"]  # nessun temporaneo


def test_xdg_data_home_rispettato(exe, tmp_path, monkeypatch):
    altro = tmp_path / "xdg altro"
    monkeypatch.setenv("XDG_DATA_HOME", str(altro))
    assert launcher.install() == altro / "applications" / "selecta.desktop"
    # relativo: ignorato come vuole la specifica XDG, si usa ~/.local/share
    monkeypatch.setenv("XDG_DATA_HOME", "relativo")
    assert launcher.entry_path() == tmp_path / "home" / ".local/share/applications/selecta.desktop"


@pytest.mark.skipif(WINDOWS, reason="collegamenti simbolici")
def test_destinazione_link_simbolico_rifiutata(exe, tmp_path):
    bersaglio = tmp_path / "bersaglio.txt"
    bersaglio.write_text("non toccare", "utf-8")
    dest = launcher.entry_path()
    dest.parent.mkdir(parents=True)
    dest.symlink_to(bersaglio)
    with pytest.raises(launcher.LauncherError) as err:
        launcher.install()
    assert err.value.kind == "launcher_symlink"
    with pytest.raises(launcher.LauncherError):
        launcher.uninstall()
    assert dest.is_symlink() and bersaglio.read_text("utf-8") == "non toccare"
    assert sorted(p.name for p in dest.parent.iterdir()) == ["selecta.desktop"]


def test_sostituzione_atomica(exe, monkeypatch):
    path = launcher.install()
    vecchio = path.read_text("utf-8")
    inode = path.stat().st_ino
    nuovo_exe = fake_exe(exe.parent.parent / "Selecta 2.0")
    monkeypatch.setattr(launcher, "find_executable", lambda: nuovo_exe)

    originale = os.replace

    def rotto(src, dst):
        raise OSError("disco pieno")

    # niente monkeypatch.undo(): annullerebbe anche l'isolamento di HOME del conftest
    monkeypatch.setattr(launcher.os, "replace", rotto)
    with pytest.raises(launcher.LauncherError):
        launcher.install()
    assert path.read_text("utf-8") == vecchio  # mai un file a metà
    assert [p.name for p in path.parent.iterdir()] == ["selecta.desktop"]  # temporaneo tolto
    monkeypatch.setattr(launcher.os, "replace", originale)
    launcher.install()
    assert exec_argv(entry(path.read_text("utf-8"))["Exec"]) == [str(nuovo_exe)]
    assert path.stat().st_ino != inode  # file nuovo rinominato al posto del vecchio


def test_voce_altrui_non_sovrascritta_ne_rimossa(exe):
    dest = launcher.entry_path()
    dest.parent.mkdir(parents=True)
    altrui = "[Desktop Entry]\nType=Application\nName=Selecta (mine)\nExec=/usr/bin/foo\n"
    dest.write_text(altrui, "utf-8")
    for azione in (launcher.install, launcher.uninstall):
        with pytest.raises(launcher.LauncherError) as err:
            azione()
        assert err.value.kind == "launcher_not_ours"
    assert dest.read_text("utf-8") == altrui
    # marcatore in un altro gruppo o con valore diverso: non vale
    for testo in (
        altrui + "[Other]\nX-Selecta-Launcher=true\n",
        altrui + "X-Selecta-Launcher=false\n",
    ):
        assert not launcher.is_ours(testo)


def test_rimozione_solo_della_nostra_voce(exe):
    assert launcher.uninstall() is False  # non c'era
    path = launcher.install()
    assert launcher.uninstall() is True
    assert not path.exists()
    assert launcher.uninstall() is False


def test_eseguibile_non_trovato_nessun_file(monkeypatch):
    monkeypatch.setattr(launcher, "find_executable", lambda: None)
    monkeypatch.setattr(launcher, "is_linux", lambda: True)
    with pytest.raises(launcher.LauncherError) as err:
        launcher.install()
    assert err.value.kind == "launcher_no_executable"
    assert not launcher.applications_dir().exists()


def test_non_linux_non_scrive(monkeypatch):
    monkeypatch.setattr(launcher, "is_linux", lambda: False)
    for azione in (launcher.install, launcher.uninstall):
        with pytest.raises(launcher.LauncherError) as err:
            azione()
        assert err.value.kind == "launcher_unsupported"
    assert not launcher.applications_dir().exists()


def test_log_senza_percorsi(exe, caplog):
    with caplog.at_level(logging.INFO, logger="selecta"):
        path = launcher.install()
        launcher.uninstall()
    testo = caplog.text
    assert "launcher installed" in testo and "launcher removed" in testo
    assert str(path.parent) not in testo and str(exe.parent) not in testo


# ---------- eseguibile ----------


@pytest.mark.skipif(WINDOWS, reason="permessi di esecuzione")
def test_trova_eseguibile_impacchettato(tmp_path, monkeypatch):
    archivio = tmp_path / "selecta 1.0"
    exe = fake_exe(archivio)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    assert launcher.find_executable() is None  # manca _internal
    (archivio / "_internal").mkdir()
    assert launcher.find_executable() == exe
    link = tmp_path / "collegamento"
    link.symlink_to(exe)
    monkeypatch.setattr(sys, "executable", str(link))
    assert launcher.find_executable() == exe  # il file reale, non il collegamento
    exe.chmod(0o644)
    assert launcher.find_executable() is None


@pytest.mark.skipif(WINDOWS, reason="permessi di esecuzione")
def test_trova_script_pip(tmp_path, monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    venv = tmp_path / "venv" / "bin"
    python = fake_exe(venv, "python")
    monkeypatch.setattr(sys, "executable", str(python))
    monkeypatch.setattr(sys, "argv", ["/usr/lib/pytest"])
    assert launcher.find_executable() is None  # nessuno script selecta accanto all'interprete
    script = fake_exe(venv)
    assert launcher.find_executable() == script
    pipx = fake_exe(tmp_path / "local bin")
    monkeypatch.setattr(sys, "argv", [str(pipx), "--no-browser"])
    assert launcher.find_executable() == pipx  # lo script con cui è stato avviato
    pipx.chmod(0o644)
    assert launcher.find_executable() == script  # non eseguibile: si scarta
    monkeypatch.setenv("PATH", str(tmp_path / "local bin"))
    script.unlink()
    assert launcher.find_executable() is None  # il PATH non si usa


# ---------- aggiornamento dei menu ----------


@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_aggiornamento_menu_senza_shell_e_ambiente_ripulito(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    registro = tmp_path / "chiamate.txt"
    for nome in ("update-desktop-database", "kbuildsycoca6", "kbuildsycoca5"):
        f = bin_ / nome
        bin_.mkdir(exist_ok=True)
        f.write_text(
            f'#!/bin/sh\necho "{nome} $* LD=${{LD_LIBRARY_PATH:-none}}" >> "{registro}"\nexit 3\n',
            "utf-8",
        )
        f.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_))
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/selecta/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib/mine")
    REFRESH_MENUS(tmp_path / "apps")  # codici di uscita diversi da 0: ignorati
    righe = registro.read_text("utf-8").splitlines()
    assert righe == [
        f"update-desktop-database {tmp_path / 'apps'} LD=/usr/lib/mine",
        "kbuildsycoca6  LD=/usr/lib/mine",  # solo il primo dei due
    ]


@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_aggiornamento_menu_tempo_scaduto_e_assenti(tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    lento = bin_ / "update-desktop-database"
    # `exec` con percorso assoluto: con PATH=<bin_> un `sleep` nudo non si troverebbe e lo
    # script uscirebbe subito, senza mai esercitare il timeout.
    lento.write_text("#!/bin/sh\nexec /bin/sleep 30\n", "utf-8")
    lento.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_))
    monkeypatch.setattr(launcher, "REFRESH_TIMEOUT", 0.5)
    inizio = time.monotonic()
    REFRESH_MENUS(tmp_path)  # nessuna eccezione
    assert time.monotonic() - inizio < 10
    monkeypatch.setenv("PATH", str(tmp_path / "vuota"))
    REFRESH_MENUS(tmp_path)  # nessuno strumento: nulla


# ---------- stato ----------


def test_stato_in_config(exe):
    assert load_config().app.launcher == "unasked"
    assert launcher.apply_action("decline") == "declined"
    assert load_config().app.launcher == "declined"
    assert not launcher.entry_path().exists()
    assert launcher.apply_action("install") == "accepted"
    assert load_config().app.launcher == "accepted" and launcher.entry_path().is_file()
    assert launcher.apply_action("remove") == "declined"
    assert load_config().app.launcher == "declined" and not launcher.entry_path().exists()
    with pytest.raises(ValueError):
        launcher.apply_action("explode")


def test_stato_sconosciuto_scritto_a_mano(cartella_dati):
    save_config(load_config())
    p = cartella_dati / "config.toml"
    p.write_text(p.read_text("utf-8").replace('launcher = "unasked"', 'launcher = "maybe"'))
    assert load_config().app.launcher == "unasked"
    testo = p.read_text("utf-8")
    assert "api_key" in testo and "launcher" in testo  # nessun dato sensibile aggiunto


def test_avvio_aggiorna_exec_cambiato(exe, monkeypatch, caplog):
    path = launcher.install()
    launcher.set_state("accepted")
    nuovo = fake_exe(exe.parent.parent / "Selecta 2.0")
    monkeypatch.setattr(launcher, "find_executable", lambda: nuovo)
    with caplog.at_level(logging.INFO, logger="selecta"):
        launcher.sync_at_startup()
    assert exec_argv(entry(path.read_text("utf-8"))["Exec"]) == [str(nuovo)]
    assert "launcher updated" in caplog.text and str(nuovo.parent) not in caplog.text
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="selecta"):
        launcher.sync_at_startup()  # già giusto: nulla
    assert "launcher updated" not in caplog.text


def test_avvio_voce_cancellata_a_mano_non_si_ricrea(exe):
    path = launcher.install()
    launcher.set_state("accepted")
    path.unlink()
    launcher.sync_at_startup()
    assert not path.exists()
    assert load_config().app.launcher == "declined"


def test_avvio_non_tocca_voci_altrui_ne_stati_diversi(exe, monkeypatch):
    dest = launcher.entry_path()
    dest.parent.mkdir(parents=True)
    dest.write_text("[Desktop Entry]\nExec=/usr/bin/foo\n", "utf-8")
    launcher.set_state("accepted")
    launcher.sync_at_startup()
    assert dest.read_text("utf-8") == "[Desktop Entry]\nExec=/usr/bin/foo\n"
    assert load_config().app.launcher == "accepted"
    dest.unlink()
    launcher.set_state("unasked")
    launcher.sync_at_startup()
    assert load_config().app.launcher == "unasked" and not dest.exists()
    launcher.set_state("accepted")
    monkeypatch.setattr(launcher, "is_linux", lambda: False)
    launcher.sync_at_startup()
    assert load_config().app.launcher == "accepted"


# ---------- endpoint ----------


@pytest.fixture
def client(exe, tmp_path):
    app = create_app(frontend_dist=tmp_path / "x", lifecycle=Lifecycle(enabled=False))
    with TestClient(app) as c:
        yield c


def _post(c, body, headers=SAME, **kw):
    return c.post(
        "/api/app/launcher",
        content=json.dumps(body),
        headers={"Content-Type": "application/json", **headers},
        **kw,
    )


def test_stato_esposto(client):
    r = client.get("/api/app/status", headers=SAME).json()
    assert r["launcher"] == {"supported": True, "state": "unasked"}
    hb = client.post(
        "/api/app/heartbeat",
        content=json.dumps({"page": "pagina-0001"}),
        headers={"Content-Type": "application/json", **SAME},
    )
    assert "launcher" not in hb.json()  # il battito non cambia forma


def test_endpoint_install_decline_remove(client, exe):
    r = _post(client, {"action": "install"})
    assert r.status_code == 200
    assert r.json() == {"launcher": {"supported": True, "state": "accepted"}}
    assert exec_argv(entry(launcher.entry_path().read_text("utf-8"))["Exec"]) == [str(exe)]
    assert str(exe) not in r.text
    r = _post(client, {"action": "remove"})
    assert r.json()["launcher"]["state"] == "declined" and not launcher.entry_path().exists()
    r = _post(client, {"action": "decline"})
    assert r.status_code == 200
    assert client.get("/api/app/status", headers=SAME).json()["launcher"]["state"] == "declined"


@pytest.mark.parametrize(
    "body",
    [
        {"action": "install", "path": "/tmp/evil"},
        {"action": "install", "exec": "/bin/sh"},
        {"action": "/tmp/evil"},
        {"action": "explode"},
        {"action": ""},
        {},
        {"action": ["install"]},
    ],
)
def test_endpoint_rifiuta_azioni_sconosciute_e_percorsi(client, body):
    r = _post(client, body)
    assert r.status_code in (400, 422)
    assert not launcher.entry_path().exists()
    assert load_config().app.launcher == "unasked"


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://evil.example"},
        {"Origin": "http://127.0.0.1:9999"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Sec-Fetch-Site": "same-site"},
        {},  # nessuna prova di venire dalla pagina
    ],
)
def test_endpoint_origin_respinta(client, headers):
    assert _post(client, {"action": "install"}, headers).status_code == 403
    assert not launcher.entry_path().exists()


def test_endpoint_host_respinto(client):
    r = _post(client, {"action": "install"}, {**SAME, "Host": "evil.example:8000"})
    assert r.status_code == 400
    assert not launcher.entry_path().exists()


def test_endpoint_vuole_json(client):
    r = client.post("/api/app/launcher", data={"action": "install"}, headers=SAME)
    assert r.status_code in (415, 422)
    assert not launcher.entry_path().exists()


def test_endpoint_voce_altrui(client):
    dest = launcher.entry_path()
    dest.parent.mkdir(parents=True)
    dest.write_text("[Desktop Entry]\nExec=/usr/bin/foo\n", "utf-8")
    r = _post(client, {"action": "remove"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "launcher_not_ours"
    assert dest.exists()


def test_non_linux_non_supportato(client, monkeypatch):
    monkeypatch.setattr(launcher, "is_linux", lambda: False)
    assert client.get("/api/app/status", headers=SAME).json()["launcher"]["supported"] is False
    r = _post(client, {"action": "install"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "launcher_unsupported"
    assert not launcher.applications_dir().exists()


def test_eseguibile_assente_non_supportato(client, monkeypatch):
    monkeypatch.setattr(launcher, "find_executable", lambda: None)
    assert client.get("/api/app/status", headers=SAME).json()["launcher"]["supported"] is False
    assert _post(client, {"action": "install"}).status_code == 409


def test_docker_non_supportato(exe, tmp_path):
    # uvicorn --factory (Docker): create_app senza lifecycle, come per la chiusura automatica
    with TestClient(create_app(frontend_dist=tmp_path / "x")) as c:
        assert c.get("/api/app/status", headers=SAME).json()["launcher"]["supported"] is False
        assert _post(c, {"action": "install"}).status_code == 409
    assert not launcher.applications_dir().exists()


# ---------- comandi ----------


@pytest.mark.skipif(not LINUX, reason="solo Linux: fuori da Linux la CLI rifiuta il comando")
def test_cli_install_e_uninstall(exe, capsys):
    with pytest.raises(SystemExit) as fine:
        cli.main(["--install-launcher"])
    assert fine.value.code == 0
    assert launcher.entry_path().is_file()
    assert load_config().app.launcher == "accepted"
    assert "added to the applications menu" in capsys.readouterr().out
    with pytest.raises(SystemExit) as fine:
        cli.main(["--uninstall-launcher"])
    assert fine.value.code == 0
    assert not launcher.entry_path().exists()
    assert load_config().app.launcher == "declined"


@pytest.mark.skipif(not LINUX, reason="solo Linux: fuori da Linux la CLI rifiuta il comando")
def test_cli_uninstall_voce_altrui(exe, capsys):
    dest = launcher.entry_path()
    dest.parent.mkdir(parents=True)
    dest.write_text("[Desktop Entry]\nExec=/usr/bin/foo\n", "utf-8")
    with pytest.raises(SystemExit) as fine:
        cli.main(["--uninstall-launcher"])
    assert fine.value.code == 1
    assert "not created by Selecta" in capsys.readouterr().err
    assert dest.exists()


@pytest.mark.skipif(not LINUX, reason="solo Linux: fuori da Linux la CLI rifiuta il comando")
def test_cli_install_senza_eseguibile(monkeypatch, capsys):
    monkeypatch.setattr(launcher, "find_executable", lambda: None)
    with pytest.raises(SystemExit) as fine:
        cli.main(["--install-launcher"])
    assert fine.value.code == 1
    assert "Could not find the selecta executable" in capsys.readouterr().err
    assert not launcher.applications_dir().exists()


@pytest.mark.parametrize("piattaforma", ["darwin", "win32"])
@pytest.mark.parametrize("opzione", ["--install-launcher", "--uninstall-launcher"])
def test_cli_non_linux(opzione, piattaforma, exe, monkeypatch, cartella_dati, capsys):
    """Su macOS e Windows i comandi della voce del menu escono con 1 senza scrivere nulla, anche
    con un eseguibile trovato e il launcher che si crede su Linux (fixture `exe`)."""
    xdg_data = Path(os.environ["XDG_DATA_HOME"])
    monkeypatch.setattr(sys, "platform", piattaforma)
    with pytest.raises(SystemExit) as fine:
        cli.main([opzione])
    assert fine.value.code == 1
    assert "Linux only" in capsys.readouterr().out
    assert not cartella_dati.exists()  # nemmeno la cartella dati o il log
    assert not xdg_data.exists()  # né la voce, né le icone, né altro in $XDG_DATA_HOME


def test_cli_opzioni_esclusive():
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["--install-launcher", "--uninstall-launcher"])


def test_selecta_desktop_dell_archivio_invariato():
    testo = (Path(__file__).parents[1] / "packaging/linux/selecta.desktop").read_text("utf-8")
    assert "%k" in testo and "X-Selecta-Launcher" not in testo


def test_variabili_isolate():
    assert os.environ["HOME"].endswith("home")
    assert launcher.applications_dir().is_relative_to(Path(os.environ["HOME"]))


# ---------- C3b: marcatore, PATH, percorso dell'eseguibile, ordine delle operazioni ----------


@pytest.mark.parametrize("sep", ["\u2028", "\u0085", "\x0b", "\x0c", "\x1c", "\r"])
def test_marcatore_dopo_separatori_unicode_non_vale(sep, exe):
    """GLib e KDE dividono le righe solo su \\n: `Comment=x<sep>X-Selecta-Launcher=true` è
    un commento altrui, non il nostro marcatore."""
    altrui = (
        f"[Desktop Entry]\nType=Application\nName=Mine\nComment=x{sep}X-Selecta-Launcher=true\n"
    )
    assert not launcher.is_ours(altrui)
    dest = launcher.entry_path()
    dest.parent.mkdir(parents=True)
    dest.write_bytes(altrui.encode("utf-8"))
    for azione in (launcher.install, launcher.uninstall):
        with pytest.raises(launcher.LauncherError) as err:
            azione()
        assert err.value.kind == "launcher_not_ours"
    assert dest.read_bytes() == altrui.encode("utf-8")


def test_chiave_ripetuta_vince_l_ultima_come_glib():
    testo = launcher.render(Path("/opt/selecta/selecta"))
    assert launcher.is_ours(testo)
    assert not launcher.is_ours(testo + f"{launcher.MARKER_KEY}=false\n")
    assert launcher._entry_keys(testo + "Exec=/altro\n")["Exec"] == "/altro"
    assert launcher.is_ours(
        f"[Desktop Entry]\n{launcher.MARKER_KEY}=false\n{launcher.MARKER_KEY}=true\n"
    )


def test_marcatore_con_crlf_resta_nostro():
    testo = launcher.render(Path("/opt/selecta/selecta")).replace("\n", "\r\n")
    assert launcher.is_ours(testo)
    assert launcher._entry_keys(testo)["Exec"] == '"/opt/selecta/selecta"'


@pytest.mark.real_commands
@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_path_relativo_o_vuoto_ignorato(tmp_path, monkeypatch):
    """PATH=":/usr/bin" (voce vuota = cartella corrente) e «.»: un finto programma nella cartella
    corrente non si esegue mai; un risultato non assoluto si rifiuta."""
    from selecta import browser, export

    cwd = tmp_path / "corrente"
    cwd.mkdir()
    segno = tmp_path / "eseguito.txt"
    for nome in ("update-desktop-database", "kbuildsycoca6", "kbuildsycoca5", "xdg-open", "x"):
        f = cwd / nome
        f.write_text(f'#!/bin/sh\necho {nome} >> "{segno}"\n', "utf-8")
        f.chmod(0o755)
    monkeypatch.chdir(cwd)
    vuota = tmp_path / "vuota"
    vuota.mkdir()
    for path in (f":{vuota}", f"{vuota}::", f".:{vuota}", "", "relativa/bin"):
        env = {"PATH": path}
        assert browser.which_absolute("x", env) is None
        assert browser.absolute_path_entries(path) in ("", str(vuota))
        monkeypatch.setenv("PATH", path)
        REFRESH_MENUS(tmp_path / "apps")
        assert browser.run_command(["xdg-open", "http://127.0.0.1:1/"], env) == (
            False,
            "not installed",
        )
        assert export.open_in_file_manager(str(tmp_path)) is False
    assert not segno.exists()
    # un nome con «/» relativo (es. da $BROWSER) non passa nemmeno con un PATH valido
    assert browser.which_absolute("./x", {"PATH": str(vuota)}) is None
    assert browser.which_absolute("sh", {"PATH": "/usr/bin:/bin"}) in ("/usr/bin/sh", "/bin/sh")


@pytest.mark.real_commands
@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_xdg_open_assoluto_e_ambiente_ripulito(tmp_path, monkeypatch):
    from selecta import export

    bin_ = tmp_path / "bin"
    bin_.mkdir()
    registro = tmp_path / "xdg.txt"
    f = bin_ / "xdg-open"
    f.write_text(f'#!/bin/sh\necho "$0 $1 LD=${{LD_LIBRARY_PATH:-none}}" > "{registro}"\n', "utf-8")
    f.chmod(0o755)
    monkeypatch.setenv("PATH", f":{bin_}")
    monkeypatch.setenv("LD_LIBRARY_PATH", "/opt/selecta/_internal")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib/mine")
    assert export.open_in_file_manager(str(tmp_path / "sel")) is True
    fine = time.monotonic() + 10
    while time.monotonic() < fine and not registro.exists():
        time.sleep(0.05)
    assert registro.read_text("utf-8").strip() == f"{f} {tmp_path / 'sel'} LD=/usr/lib/mine"


NON_SICURO = "is inside a shared temporary folder"


class _St:
    def __init__(self, mode: int, uid: int = 1000) -> None:
        self.st_mode, self.st_uid = mode, uid


def _finto_lstat(tabella: dict[str, _St]):
    def lstat(p):
        return tabella[str(p)]

    return lstat


SICURO = {
    "/": _St(stat.S_IFDIR | 0o755, 0),
    "/home": _St(stat.S_IFDIR | 0o755, 0),
    "/home/me": _St(stat.S_IFDIR | 0o700),
    "/home/me/Applications": _St(stat.S_IFDIR | 0o755),
    "/home/me/Applications/selecta": _St(stat.S_IFREG | 0o755),
}


def test_percorso_sicuro_accettato():
    exe = Path("/home/me/Applications/selecta")
    assert launcher.location_problem(exe, _finto_lstat(SICURO), uid=1000) is None


@pytest.mark.parametrize(
    ("voce", "st", "motivo"),
    [
        ("/home", _St(stat.S_IFDIR | 0o1777, 0), "shared temporary folder"),  # come /tmp
        ("/home/me", _St(stat.S_IFDIR | 0o700, 1001), "another user"),
        ("/home/me/Applications/selecta", _St(stat.S_IFREG | 0o755, 1001), "another user"),
        ("/home/me/Applications", _St(stat.S_IFDIR | 0o775), "other users can write"),
        ("/home/me/Applications", _St(stat.S_IFDIR | 0o757), "other users can write"),
        ("/home/me/Applications/selecta", _St(stat.S_IFREG | 0o777), "other users can write"),
    ],
)
def test_percorso_non_sicuro_rifiutato(voce, st, motivo):
    exe = Path("/home/me/Applications/selecta")
    assert motivo in launcher.location_problem(exe, _finto_lstat({**SICURO, voce: st}), uid=1000)


@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_percorsi_veri_sicuri_e_non(tmp_path):
    """Sul disco vero: /usr/bin/env è sicuro; una cartella 1777 o 0777 no."""
    assert launcher.location_problem(Path("/usr/bin/env")) is None
    for modo in (0o1777, 0o777, 0o775):
        cartella = tmp_path / f"m{modo:o}"
        cartella.mkdir()
        cartella.chmod(modo)
        assert launcher.location_problem(fake_exe(cartella / "sub")) is not None


def test_collegamento_senza_bit_di_modo_propri():
    """Un collegamento (sempre 0777) non è «scrivibile da altri»: conta il proprietario."""
    link = _St(stat.S_IFLNK | 0o777)
    exe = Path("/home/me/Applications/selecta")
    assert (
        launcher.location_problem(exe, _finto_lstat({**SICURO, str(exe): link}), uid=1000) is None
    )
    altrui = {**SICURO, "/home/me/Applications": _St(stat.S_IFLNK | 0o777, 1001)}
    assert "another user" in launcher.location_problem(exe, _finto_lstat(altrui), uid=1000)


@pytest.mark.skipif(sys.platform == "win32", reason="collegamenti simbolici")
def test_controllati_percorso_risolto_e_antenati_del_percorso_non_risolto(tmp_path, monkeypatch):
    vera = fake_exe(tmp_path / "apps")
    link = tmp_path / "scorciatoia"
    link.symlink_to(vera.parent, target_is_directory=True)
    visti: list[Path] = []
    monkeypatch.setattr(launcher, "location_problem", lambda p: visti.append(p))
    launcher.check_location(link / "selecta")
    assert visti == [Path(os.path.realpath(vera)), link]


def _cartella_di_prova_sicura(tmp_path: Path) -> None:
    if launcher.location_problem(tmp_path) is not None:
        pytest.skip("la basetemp è in una cartella non sicura (es. /tmp): usare --basetemp")


@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_install_rifiuta_collegamento_in_cartella_condivisa(tmp_path, monkeypatch):
    """Bersaglio sicuro, ma il collegamento scritto in Exec sta in una cartella 1777: un altro
    utente potrebbe sostituirlo (come /tmp/link -> ~/Apps)."""
    _cartella_di_prova_sicura(tmp_path)
    vera = fake_exe(tmp_path / "apps")
    assert launcher.location_problem(Path(os.path.realpath(vera))) is None
    condivisa = tmp_path / "condivisa"
    condivisa.mkdir()
    condivisa.chmod(0o1777)
    (condivisa / "link").symlink_to(vera.parent, target_is_directory=True)
    path = condivisa / "link" / "selecta"
    monkeypatch.setattr(launcher, "find_executable", lambda: path)
    with pytest.raises(launcher.LauncherError) as err:
        launcher.install()
    assert err.value.kind == "launcher_unsafe_location"
    assert not launcher.applications_dir().exists()


@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_install_accetta_collegamento_in_local_bin_verso_venv(tmp_path, monkeypatch):
    """Come pipx: ~/.local/bin/selecta -> ~/.local/share/venv/bin/selecta."""
    _cartella_di_prova_sicura(tmp_path)
    casa = Path(os.environ["HOME"])
    vera = fake_exe(casa / ".local" / "share" / "venvs" / "selecta" / "bin")
    bin_ = casa / ".local" / "bin"
    bin_.mkdir(parents=True)
    (bin_ / "selecta").symlink_to(vera)
    monkeypatch.setattr(launcher, "find_executable", lambda: bin_ / "selecta")
    voce = launcher.install()
    assert entry(voce.read_text("utf-8"))["Exec"] == launcher.exec_value(str(bin_ / "selecta"))


@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_install_rifiuta_percorso_non_sicuro(tmp_path, monkeypatch, capsys):
    condivisa = tmp_path / "condivisa"
    condivisa.mkdir()
    condivisa.chmod(0o1777)
    path = fake_exe(condivisa / "Selecta")
    monkeypatch.setattr(launcher, "find_executable", lambda: path)
    with pytest.raises(launcher.LauncherError) as err:
        launcher.install()
    assert err.value.kind == "launcher_unsafe_location"
    assert "Move Selecta to your home folder" in str(err.value) and str(path) not in str(err.value)
    assert not launcher.applications_dir().exists()
    with pytest.raises(SystemExit) as fine:
        cli.main(["--install-launcher"])
    assert fine.value.code == 1
    assert "Move Selecta to your home folder" in capsys.readouterr().err
    assert not launcher.applications_dir().exists()
    assert load_config().app.launcher == "unasked"


def test_endpoint_percorso_non_sicuro_409(client, monkeypatch):
    monkeypatch.setattr(launcher, "location_problem", lambda p: NON_SICURO)
    r = _post(client, {"action": "install"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "launcher_unsafe_location"
    assert not launcher.applications_dir().exists()
    assert load_config().app.launcher == "unasked"


def test_avvio_non_riscrive_verso_percorso_non_sicuro(exe, monkeypatch):
    path = launcher.install()
    launcher.set_state("accepted")
    vecchio = path.read_text("utf-8")
    nuovo = fake_exe(exe.parent.parent / "Selecta 2.0")
    monkeypatch.setattr(launcher, "find_executable", lambda: nuovo)
    monkeypatch.setattr(launcher, "location_problem", lambda p: NON_SICURO)
    launcher.sync_at_startup()
    assert path.read_text("utf-8") == vecchio


@pytest.mark.skipif(not LINUX, reason="solo Linux: fuori da Linux la CLI rifiuta il comando")
def test_percorso_con_percento_rifiutato(tmp_path, monkeypatch, capsys):
    path = fake_exe(tmp_path / "100% sure")
    monkeypatch.setattr(launcher, "find_executable", lambda: path)
    monkeypatch.setattr(launcher, "is_linux", lambda: True)
    monkeypatch.setattr(launcher, "location_problem", lambda p: None)
    with pytest.raises(launcher.LauncherError) as err:
        launcher.install()
    assert err.value.kind == "launcher_bad_path"
    assert "rename the folder without %" in str(err.value)
    assert not launcher.applications_dir().exists()
    with pytest.raises(SystemExit) as fine:
        cli.main(["--install-launcher"])
    assert fine.value.code == 1 and "without %" in capsys.readouterr().err
    assert not launcher.applications_dir().exists()
    assert not (tmp_path / "home" / ".local" / "share" / "icons").exists()  # nemmeno l'icona


@pytest.mark.skipif(not LINUX, reason="solo Linux: fuori da Linux la CLI rifiuta il comando")
def test_config_rotto_nessuna_voce_scritta(exe, cartella_dati, capsys):
    save_config(load_config())
    (cartella_dati / "config.toml").write_text("[app\nlauncher = ", "utf-8")
    from selecta.config import ConfigError

    with pytest.raises(ConfigError):
        launcher.apply_action("install")
    assert not launcher.entry_path().exists()
    with pytest.raises(SystemExit) as fine:
        cli.main(["--install-launcher"])
    assert fine.value.code == 1
    assert not launcher.entry_path().exists()
    assert "not valid TOML" in capsys.readouterr().err


def test_endpoint_config_rotto_nessuna_voce(client, cartella_dati):
    (cartella_dati / "config.toml").write_text("[app\nlauncher = ", "utf-8")
    r = _post(client, {"action": "install"})
    assert r.status_code == 409 and r.json()["detail"]["error"] == "config_invalid"
    assert not launcher.entry_path().exists()


@pytest.mark.skipif(not LINUX, reason="solo Linux")
def test_icone_dal_pacchetto_con_la_voce(exe, tmp_path, monkeypatch):
    """pip/pipx (non eseguibile): le icone del pacchetto arrivano nel tema solo con la voce."""
    monkeypatch.delattr(sys, "frozen", raising=False)
    tema = tmp_path / "home" / ".local" / "share" / "icons" / "hicolor"
    assert not tema.exists()
    launcher.install()
    svg = tema / "scalable" / "apps" / "io.github.leofrizzy28.selecta.svg"
    png = tema / "256x256" / "apps" / "io.github.leofrizzy28.selecta.png"
    sorgente = Path(__file__).parents[1] / "backend" / "selecta" / "icons"
    assert svg.read_bytes() == (sorgente / "selecta.svg").read_bytes()
    assert png.read_bytes() == (sorgente / "selecta.png").read_bytes()


# ---------- C3: mutazioni sopravvissute ----------


def test_avvio_del_comando_riscrive_exec_vecchio(exe, monkeypatch):
    """`selecta` senza argomenti chiama sync_at_startup: la voce accettata con un Exec vecchio
    si riscrive (se si toglie la chiamata in cli.py questo test fallisce)."""
    from selecta import server

    vecchio = fake_exe(exe.parent.parent / "Selecta 0.9")
    path = launcher.install(vecchio)
    launcher.set_state("accepted")
    assert exec_argv(entry(path.read_text("utf-8"))["Exec"]) == [str(vecchio)]
    chiamato = []
    monkeypatch.setattr(server, "run", lambda **kw: chiamato.append(kw))
    monkeypatch.setenv("SELECTA_NO_BROWSER", "1")
    cli.main([])
    assert chiamato, "server.run non chiamato"
    assert exec_argv(entry(path.read_text("utf-8"))["Exec"]) == [str(exe)]


def test_icona_installata_prima_della_voce(exe, monkeypatch):
    """install() chiama desktop_icon.install (con consenso) PRIMA di scrivere la voce."""
    from selecta import desktop_icon

    visto = []

    def finto(*args, **kwargs):
        visto.append((kwargs.get("with_consent"), launcher.entry_path().exists()))
        return []

    monkeypatch.setattr(desktop_icon, "install", finto)
    launcher.install()
    assert visto == [(True, False)]
    assert launcher.entry_path().is_file()

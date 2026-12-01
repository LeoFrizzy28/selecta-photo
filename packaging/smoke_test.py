"""Test di fumo di un eseguibile PyInstaller di Selecta (Fase 12), uguale su tutti i sistemi.

    python packaging/smoke_test.py dist/selecta --expect-version 0.3.0

Avvii dell'eseguibile, ognuno con una cartella dati temporanea (su macOS quello dentro
Selecta.app, `--app`):

A. avvio con --no-browser su una porta libera: /api/health risponde con la versione attesa, la
   pagina dell'interfaccia è servita, un'importazione con JPEG e RAW (DNG) finisce senza errori
   (rawpy/LibRaw incluso e processo figlio funzionante); poi arresto con Quit e controllo che non
   resti nessun processo;
B. arresto brutale: durante un'importazione lunga di RAW, appena il processo figlio dei RAW è
   vivo, il server viene ucciso (SIGKILL / TerminateProcess) e il figlio deve sparire da solo
   entro pochi secondi (PR_SET_PDEATHSIG, Job Object, thread di guardia);
C. avvio SENZA argomenti, come il doppio clic (browser spento con SELECTA_NO_BROWSER=1, tempi
   della chiusura automatica ridotti): indirizzo letto da instance.json, /api/health, un secondo
   avvio apre l'istanza esistente ed esce, poi la pagina finta batte e saluta e il server si
   chiude da solo; nessun processo rimasto;
D. di nuovo senza argomenti: importazione lunga di RAW in corso, Quit senza conferma rifiutato
   (409), Quit confermato chiude subito server e figlio dei RAW; nessun processo rimasto;
E. (Linux e macOS) senza argomenti e CON l'apertura del browser, ma con un finto apri-browser
   (`xdg-open` / `open`) nel PATH che, come kde-open su Fedora, fallisce se LD_LIBRARY_PATH
   contiene la cartella dell'archivio: deve ricevere l'indirizzo giusto con l'ambiente
   ripulito, e logs/selecta.log deve registrare il tentativo (strategia, esito, codice) con
   l'indirizzo leggibile. Su Windows os.startfile non si può simulare: lì solo i test unitari.
F. connessione HTTPS (`selecta --check-connection`) verso un finto server su 127.0.0.1 con la
   CA di prova di tests/tls, senza rete vera: le CA del sistema vengono trovate (mai «none»),
   il server non fidato dà «certificate» (non «network»), con SSL_CERT_FILE sulla CA di prova
   risponde, un proxy spento dà «proxy». Con SMOKE_TLS_IMAGE (CI Linux: fedora) lo stesso
   eseguibile gira in quel container, con la CA di prova aggiunta alle CA del sistema: è il
   difetto trovato su Fedora (OpenSSL della build che cerca le CA in /usr/lib/ssl).
G. voce nel menu delle applicazioni: su Linux `--install-launcher` con HOME e XDG_DATA_HOME in
   una cartella temporanea scrive `applications/selecta.desktop` (struttura, Exec con il
   percorso assoluto dell'eseguibile, marcatore, permessi 0644; update-desktop-database finto
   chiamato sulla cartella), `--uninstall-launcher` la toglie e rifiuta una voce altrui. La voce
   si rifiuta per un eseguibile sotto /tmp (cartella con sticky bit) o in cartelle scrivibili da
   altri: se l'eseguibile da provare sta in un posto così, prima si controlla il rifiuto, poi lo
   si copia in una cartella sicura (fuori da /tmp, accanto al repository) e si prova da lì. Su
   Windows e macOS le due opzioni escono con «Linux only» senza scrivere nulla.

Prima degli avvii (`--target`, dati dichiarati in packaging/targets.py), il valore reale deve
COINCIDERE con quello dichiarato:
- versione di Python inclusa (da `selecta --version`): stessa patch su Windows, macOS arm64 e
  Linux; macOS Intel ha l'eccezione dichiarata;
- macOS minimo (comandi di caricamento Mach-O di tutte le librerie) e glibc massima (Linux);
- presenza di LICENSE.txt e THIRD_PARTY_LICENSES.txt (con LibRaw e la versione di rawpy).

Infine: nessun file scritto nella cartella dell'eseguibile. `--report` scrive in JSON i valori
misurati (Python, rawpy, LibRaw, minimi) per il report di build e le note di rilascio.
Richiede psutil (requirements/build.txt) e, per creare i DNG di prova, numpy e Pillow
(tests/raw_sintetici.py). Nessuna rete esterna.
"""

from __future__ import annotations

import argparse
import hashlib
import http.server
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "packaging"))

from binaries import gpl_libraries, max_glibc, max_macos, version_key  # noqa: E402
from raw_sintetici import jpeg_bytes, make_raw  # noqa: E402
from targets import TARGETS  # noqa: E402

WINDOWS = sys.platform == "win32"
START_TIMEOUT = 180  # primo avvio su macOS/Windows: verifica della firma e antivirus
CHILD_EXIT_TIMEOUT = 15


def fail(msg: str) -> None:
    print(f"SMOKE TEST FAILED: {msg}", flush=True)
    raise SystemExit(1)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def snapshot(folder: Path) -> dict[str, str]:
    """Contenuto della cartella dell'eseguibile: percorso -> hash (per vedere scritture)."""
    out = {}
    for p in sorted(folder.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(folder))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def request(port: int, method: str, path: str, body: dict | None = None, timeout: float = 10):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method)
    req.add_header("Origin", f"http://127.0.0.1:{port}")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        ctype = resp.headers.get("content-type", "")
        return resp.status, (json.loads(raw) if "json" in ctype else raw.decode("utf-8", "replace"))


def start(exe: Path, port: int, data: Path, log: Path) -> subprocess.Popen:
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
    out = open(log, "wb")  # noqa: SIM115 - resta aperto finché vive il processo
    return subprocess.Popen(
        [str(exe), "--no-browser", "--port", str(port), "--data-dir", str(data)],
        stdout=out,
        stderr=subprocess.STDOUT,
        creationflags=flags,
    )


def double_click_env(data: Path, **extra: str) -> dict[str, str]:
    """Ambiente dell'avvio senza argomenti: niente browser (CI), tempi brevi, cartella dati."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SELECTA_")}
    env.update(
        SELECTA_DATA_DIR=str(data),
        SELECTA_NO_BROWSER="1",
        SELECTA_AUTO_QUIT_GRACE="2",
        SELECTA_AUTO_QUIT_PAGE_TIMEOUT="4",
        SELECTA_AUTO_QUIT_FIRST_PAGE="600",
        # Linux: le icone per selecta.desktop vanno nel tema dell'utente; qui in una cartella
        # temporanea, non in quello del runner.
        XDG_DATA_HOME=str(data.parent / f"{data.name}-xdg"),
        **extra,
    )
    return env


def start_plain(exe: Path, env: dict[str, str], log: Path) -> subprocess.Popen:
    out = open(log, "wb")  # noqa: SIM115 - resta aperto finché vive il processo
    return subprocess.Popen([str(exe)], stdout=out, stderr=subprocess.STDOUT, env=env)


def port_from_instance(proc: subprocess.Popen, data: Path, log: Path) -> int:
    """Porta scritta in instance.json dall'avvio senza argomenti (quando risponde)."""
    end = time.monotonic() + START_TIMEOUT
    while time.monotonic() < end:
        if proc.poll() is not None:
            print(log.read_text("utf-8", "replace"))
            fail(f"the executable exited with code {proc.returncode} before answering")
        try:
            info = json.loads((data / "instance.json").read_text("utf-8"))
            port = int(info["port"])
            if info["url"] == f"http://127.0.0.1:{port}/" and info["pid"] == proc.pid:
                status, _ = request(port, "GET", "/api/health", timeout=2)
                if status == 200:
                    return port
        except (OSError, ValueError, KeyError, urllib.error.URLError, ConnectionError):
            pass
        time.sleep(0.5)
    print(log.read_text("utf-8", "replace"))
    fail("instance.json / /api/health not ready in time")
    raise AssertionError


def wait_exit(proc: subprocess.Popen, timeout: float, what: str) -> None:
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        fail(f"the server did not stop {what}")
    if proc.returncode != 0:
        fail(f"the server stopped {what} with exit code {proc.returncode}")


def quit_server(port: int, force: bool = False) -> int:
    try:
        status, _ = request(port, "POST", "/api/app/quit", {"force": force})
    except urllib.error.HTTPError as err:
        return err.code
    return status


def wait_health(proc: subprocess.Popen, port: int, log: Path) -> dict:
    end = time.monotonic() + START_TIMEOUT
    while time.monotonic() < end:
        if proc.poll() is not None:
            print(log.read_text("utf-8", "replace"))
            fail(f"the executable exited with code {proc.returncode} before answering")
        try:
            status, body = request(port, "GET", "/api/health", timeout=2)
            if status == 200:
                return body
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            pass
        time.sleep(0.5)
    print(log.read_text("utf-8", "replace"))
    fail("/api/health did not answer in time")
    raise AssertionError


def photos(folder: Path, raws: int) -> Path:
    folder.mkdir(parents=True)
    samples = ROOT / "samples" / "photos"
    jpegs = sorted(samples.glob("*.jpg")) if samples.is_dir() else []
    for p in jpegs[:3]:
        shutil.copy2(p, folder / p.name)
    if not jpegs:
        (folder / "photo.jpg").write_bytes(jpeg_bytes(1200, 800))
    first = make_raw(folder / "RAW_0000.DNG", preview=jpeg_bytes(1200, 800), sensor=(600, 400))
    for i in range(1, raws):
        shutil.copy2(first, folder / f"RAW_{i:04d}.DNG")
    return folder


def descendants(pid: int) -> list[psutil.Process]:
    try:
        return psutil.Process(pid).children(recursive=True)
    except psutil.NoSuchProcess:
        return []


def gone(procs: list[psutil.Process], timeout: float) -> list[psutil.Process]:
    """Processi ancora vivi dopo `timeout` secondi (gli zombie contano come terminati)."""
    _gone, alive = psutil.wait_procs(procs, timeout=timeout)
    return [p for p in alive if p.is_running() and p.status() != psutil.STATUS_ZOMBIE]


def import_folder(port: int, folder: Path) -> int:
    status, body = request(port, "POST", "/api/sessions", {"folder": str(folder)})
    if status != 201:
        fail(f"session not created: {status} {body}")
    return body["id"]


def run_a(exe: Path, work: Path, version: str) -> None:
    port, data, log = free_port(), work / "data-a", work / "a.log"
    folder = photos(work / "photos-a", raws=3)
    proc = start(exe, port, data, log)
    try:
        health = wait_health(proc, port, log)
        if health.get("version") != version:
            fail(f"version {health.get('version')!r} != expected {version!r}")
        print(f"A: /api/health ok, version {health['version']}", flush=True)
        status, page = request(port, "GET", "/")
        if status != 200 or '<div id="root">' not in page:
            fail("the frontend page is not served")
        print("A: frontend served", flush=True)
        sid = import_folder(port, folder)
        end = time.monotonic() + 120
        prog: dict = {}
        while time.monotonic() < end:
            _s, prog = request(port, "GET", f"/api/sessions/{sid}/progress")
            if prog["status"] != "processing":
                break
            time.sleep(0.5)
        expected = len(list(folder.iterdir()))
        if not prog.get("raw_supported"):
            fail("rawpy is not available in the executable")
        if prog.get("status") != "done" or prog.get("errors") or prog["processed"] != expected:
            fail(f"import did not complete cleanly: {prog}")
        print(f"A: import ok ({prog['processed']} photos, RAW included)", flush=True)
        tree = [psutil.Process(proc.pid), *descendants(proc.pid)]
        # force: dopo l'importazione possono essere ancora in corso analisi e scene
        if quit_server(port, force=True) != 200:
            fail("Quit was not accepted")
        wait_exit(proc, 30, "after Quit")
        left = gone(tree, CHILD_EXIT_TIMEOUT)
        if left:
            fail(f"processes left after a clean stop: {[p.pid for p in left]}")
        print("A: Quit, clean stop, no processes left", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def run_b(exe: Path, work: Path) -> None:
    port, data, log = free_port(), work / "data-b", work / "b.log"
    folder = photos(work / "photos-b", raws=400)
    proc = start(exe, port, data, log)
    children: list[psutil.Process] = []
    try:
        wait_health(proc, port, log)
        import_folder(port, folder)
        end = time.monotonic() + 60
        while time.monotonic() < end and not children:
            children = descendants(proc.pid)
            time.sleep(0.05)
        if not children:
            fail("the RAW reader process never started")
        print(f"B: RAW reader running (pids {[c.pid for c in children]}); killing the server")
        psutil.Process(proc.pid).kill()  # SIGKILL / TerminateProcess: nessuna pulizia
        proc.wait(timeout=30)
        left = gone(children, CHILD_EXIT_TIMEOUT)
        if left:
            fail(f"RAW reader still alive after the server was killed: {[p.pid for p in left]}")
        print("B: RAW reader stopped by itself after the server was killed", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for c in children:
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass


def run_c(exe: Path, work: Path) -> None:
    data, log = work / "data-c", work / "c.log"
    proc = start_plain(exe, double_click_env(data), log)
    try:
        port = port_from_instance(proc, data, log)
        print(f"C: started without arguments, /api/health ok on port {port}", flush=True)
        second = subprocess.run(
            [str(exe)], env=double_click_env(data), capture_output=True, timeout=START_TIMEOUT
        )
        if second.returncode != 0:
            fail(f"second launch exited with code {second.returncode}")
        info = json.loads((data / "instance.json").read_text("utf-8"))
        if info["pid"] != proc.pid or proc.poll() is not None:
            fail("the second launch replaced the running instance")
        print("C: second launch reused the running instance and exited", flush=True)
        if sys.platform.startswith("linux"):
            theme = data.parent / f"{data.name}-xdg" / "icons" / "hicolor"
            icon = ROOT / "backend" / "selecta" / "icons"
            for sub, src in (("scalable/apps", "selecta.svg"), ("256x256/apps", "selecta.png")):
                dst = theme / sub / f"io.github.leofrizzy28.selecta{Path(src).suffix}"
                if not dst.is_file() or dst.read_bytes() != (icon / src).read_bytes():
                    fail(f"desktop icon not installed in the user's icon theme: {sub}")
            print("C: desktop icon installed in the user's icon theme", flush=True)
        page = {"page": "smoke-test-page"}
        if request(port, "POST", "/api/app/heartbeat", page)[0] != 200:
            fail("heartbeat rejected")
        time.sleep(3)
        if proc.poll() is not None:
            fail("the server stopped while the page was open")
        tree = [psutil.Process(proc.pid), *descendants(proc.pid)]
        request(port, "POST", "/api/app/bye", page)
        wait_exit(proc, 60, "after the last page was closed")
        left = gone(tree, CHILD_EXIT_TIMEOUT)
        if left:
            fail(f"processes left after the automatic stop: {[p.pid for p in left]}")
        if (data / "instance.json").exists():
            fail("instance.json left after a clean stop")
        print("C: stopped by itself after the page was closed, no processes left", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def run_d(exe: Path, work: Path) -> None:
    data, log = work / "data-d", work / "d.log"
    folder = photos(work / "photos-d", raws=400)
    proc = start_plain(exe, double_click_env(data), log)
    children: list[psutil.Process] = []
    try:
        port = port_from_instance(proc, data, log)
        import_folder(port, folder)
        end = time.monotonic() + 60
        while time.monotonic() < end and not children:
            children = descendants(proc.pid)
            time.sleep(0.05)
        if not children:
            fail("the RAW reader process never started")
        tree = [psutil.Process(proc.pid), *children]
        if quit_server(port) != 409:
            fail("Quit during an import did not ask for confirmation (expected 409)")
        if quit_server(port, force=True) != 200:
            fail("confirmed Quit was not accepted")
        wait_exit(proc, 30, "after a confirmed Quit")
        left = gone(tree, CHILD_EXIT_TIMEOUT)
        if left:
            fail(f"processes left after Quit during an import: {[p.pid for p in left]}")
        print("D: Quit during a RAW import stopped server and RAW reader", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for c in children:
            try:
                c.kill()
            except psutil.NoSuchProcess:
                pass


FAKE_OPENER = """#!/bin/sh
case ":$LD_LIBRARY_PATH:" in
  *"$FAKE_BUNDLE"*) echo "version GLIBCXX_3.4.32 not found (fake)" >&2; exit 4;;
esac
echo "$1 LD=$LD_LIBRARY_PATH" >> "$FAKE_LOG"
exit 0
"""


def run_e(exe: Path, work: Path) -> None:
    if WINDOWS:
        print("E: skipped on Windows (os.startfile cannot be faked)", flush=True)
        return
    data, log = work / "data-e", work / "e.log"
    fake_bin, fake_log = work / "fake-bin", work / "opened.txt"
    fake_bin.mkdir()
    opener = fake_bin / ("open" if sys.platform == "darwin" else "xdg-open")
    opener.write_text(FAKE_OPENER, "utf-8")
    opener.chmod(0o755)
    env = double_click_env(data)
    del env["SELECTA_NO_BROWSER"]
    env.update(PATH=str(fake_bin), FAKE_LOG=str(fake_log), FAKE_BUNDLE=str(exe.parent))
    env.pop("BROWSER", None)
    proc = start_plain(exe, env, log)
    try:
        port = port_from_instance(proc, data, log)
        url = f"http://127.0.0.1:{port}/"
        end = time.monotonic() + 60
        while time.monotonic() < end and not fake_log.exists():
            time.sleep(0.2)
        if not fake_log.exists():
            print(log.read_text("utf-8", "replace"))
            fail("the browser opener was never called")
        line = fake_log.read_text("utf-8").strip()
        if not line.startswith(url + " LD=") or str(exe.parent) in line:
            fail(f"opener called with a wrong address or the bundle's LD_LIBRARY_PATH: {line}")
        text = (data / "logs" / "selecta.log").read_text("utf-8", "replace")
        expected = f"Browser: {opener.name} succeeded (exit code 0)"
        if expected not in text or f"running at {url}" not in text:
            print(text)
            fail("selecta.log does not record the browser attempt and the address")
        print(
            f"E: browser opener called with a clean environment ({opener.name}), logged", flush=True
        )
        if quit_server(port, force=True) != 200:
            fail("Quit was not accepted")
        wait_exit(proc, 30, "after Quit")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


TLS = ROOT / "tests" / "tls"  # CA di prova e certificato per 127.0.0.1 (solo test)
NO_NET_VARS = (
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
)


class _Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


def https_server() -> http.server.ThreadingHTTPServer:
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(TLS / "server.pem", TLS / "server.key")
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def check_connection(exe: Path, data: Path, url: str, **extra: str) -> tuple[int, str]:
    """`selecta --check-connection URL`: codice d'uscita e righe del log (anche su Windows,
    dove l'eseguibile senza console non ha un terminale)."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("SELECTA_")}
    for name in NO_NET_VARS:
        env.pop(name, None)
    env.update(extra)
    out = subprocess.run(
        [str(exe), "--check-connection", url, "--data-dir", str(data)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    log = data / "logs" / "selecta.log"
    text = log.read_text("utf-8", "replace") if log.exists() else ""
    lines = [
        ln.split("Connection check: ", 1)[1]
        for ln in text.splitlines()
        if "Connection check: " in ln
    ]
    log.unlink(missing_ok=True)
    return out.returncode, "\n".join(lines)


def run_f(exe: Path, work: Path, report: dict) -> None:
    httpd = https_server()
    url = f"https://127.0.0.1:{httpd.server_address[1]}/"
    data = work / "data-f"
    try:
        code, lines = check_connection(exe, data, url)
        certs = lines.splitlines()[0] if lines else ""
        if not certs.startswith("certificates: ") or "none" in certs:
            fail(f"no system certificates found by the executable: {lines!r}")
        if code != 1 or f"{url} certificate (SSLCertVerificationError)" not in lines:
            fail(f"untrusted server not reported as a certificate error: {code} {lines!r}")
        report["certificates"] = certs.removeprefix("certificates: ")
        code, lines = check_connection(exe, data, url, SSL_CERT_FILE=str(TLS / "ca.pem"))
        if code != 0 or f"{url} ok (HTTP 200)" not in lines:
            fail(f"HTTPS with the test CA failed: {code} {lines!r}")
        code, lines = check_connection(
            exe, data, url, HTTPS_PROXY=f"http://127.0.0.1:{free_port()}"
        )
        if code != 1 or f"{url} proxy (" not in lines:
            fail(f"a proxy that is down is not reported as a proxy error: {code} {lines!r}")
        print(f"F: HTTPS check ok, certificates from {report['certificates']}", flush=True)
        image = os.environ.get("SMOKE_TLS_IMAGE")
        if image and sys.platform.startswith("linux"):
            run_f_container(exe, url, image)
    finally:
        httpd.shutdown()
        httpd.server_close()


def run_f_container(exe: Path, url: str, image: str) -> None:
    """L'eseguibile in un'altra distribuzione (Fedora), con la CA di prova tra quelle del
    sistema e nessuna variabile SSL_CERT_*: deve trovarle da solo."""
    tool = shutil.which("docker") or shutil.which("podman")
    if tool is None:
        fail("SMOKE_TLS_IMAGE is set but neither docker nor podman is available")
    script = (
        "cp /ca/ca.pem /etc/pki/ca-trust/source/anchors/selecta-test.pem && "
        "update-ca-trust extract && "
        f"/opt/selecta/{exe.name} --check-connection {url} --data-dir /tmp/d; c=$?; "
        "cat /tmp/d/logs/selecta.log; exit $c"
    )
    out = subprocess.run(
        [
            tool,
            "run",
            "--rm",
            "--network",
            "host",
            "--security-opt",
            "label=disable",  # SELinux (podman su Fedora): leggere le cartelle montate
            "-v",
            f"{exe.parent}:/opt/selecta:ro",
            "-v",
            f"{TLS}:/ca:ro",
            image,
            "sh",
            "-c",
            script,
        ],
        capture_output=True,
        text=True,
        timeout=600,
    )
    if out.returncode != 0 or f"{url} ok (HTTP 200)" not in out.stdout:
        print(out.stdout[-4000:], out.stderr[-4000:])
        fail(f"HTTPS check failed inside {image}: the system certificates were not found")
    certs = [ln for ln in out.stdout.splitlines() if "certificates:" in ln]
    print(f"F: HTTPS check ok inside {image} ({certs[-1].split('certificates: ')[-1]})", flush=True)


def _desktop_exec(value: str) -> str:
    """Un solo argomento di Exec= (Desktop Entry Specification): escape delle stringhe, `%%`,
    virgolette con `\\` davanti a `"` `` ` `` `$` `\\`."""
    value = value.replace("\\\\", "\x00").replace("%%", "%")
    if not (value.startswith('"') and value.endswith('"')):
        fail(f"Exec is not quoted: {value!r}")
    out, i, body = "", 0, value[1:-1].replace("\x00", "\\")
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body):
            i += 1
        out += body[i]
        i += 1
    return out


def unsafe_location(path: Path) -> bool:
    """Stessa regola di launcher.location_problem: sticky bit, altro proprietario o cartella
    scrivibile da gruppo o altri, sul file risolto e su ogni cartella che lo contiene."""
    import stat

    resolved = Path(os.path.realpath(path))
    for item in (resolved, *resolved.parents):
        st = os.lstat(item)
        if stat.S_ISDIR(st.st_mode) and st.st_mode & stat.S_ISVTX:
            return True
        if st.st_uid not in (os.getuid(), 0) or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return True
    return False


def run_g(exe: Path, work: Path) -> None:
    if sys.platform != "linux":
        _run_g(exe, work)
        return
    # Cartella sicura fuori da /tmp (sticky): accanto al repository, 0700, tolta alla fine.
    safe = Path(tempfile.mkdtemp(prefix=".smoke-g-", dir=ROOT))
    try:
        if unsafe_location(exe):
            _expect_unsafe_refused(exe, safe)
            bundle = safe / "Applications" / "selecta"
            shutil.copytree(exe.parent, bundle, symlinks=True)
            exe = bundle / exe.name
            if unsafe_location(exe):
                fail(f"G: no safe folder for the executable under {ROOT}")
            print("G: executable copied to a safe folder for the launcher run", flush=True)
        _run_g(exe, safe)
    finally:
        shutil.rmtree(safe, ignore_errors=True)


def _expect_unsafe_refused(exe: Path, work: Path) -> None:
    home, data = work / "home unsafe", work / "data-unsafe"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SELECTA_", "XDG_"))}
    env.update(HOME=str(home), XDG_DATA_HOME=str(home / "share"), SELECTA_DATA_DIR=str(data))
    out = subprocess.run(
        [str(exe), "--install-launcher"], env=env, capture_output=True, text=True,
        timeout=START_TIMEOUT,
    )  # fmt: skip
    if out.returncode == 0 or "Move Selecta to your home folder" not in out.stderr:
        print(out.stdout, out.stderr)
        fail("G: --install-launcher accepted an executable in an unsafe folder")
    if (home / "share" / "applications").exists():
        fail("G: a menu entry was written for an executable in an unsafe folder")
    print("G: unsafe executable folder refused, nothing written", flush=True)


def _run_g(exe: Path, work: Path) -> None:
    home = work / "home g"
    data = work / "data-g"
    fake_bin = work / "fake-bin-g"
    fake_bin.mkdir()
    called = work / "udd.txt"
    udd = fake_bin / "update-desktop-database"
    udd.write_text(f'#!/bin/sh\nprintf "%s" "$1" > "{called}"\n', "utf-8")
    udd.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SELECTA_", "XDG_"))}
    env.update(
        HOME=str(home),
        XDG_DATA_HOME=str(home / "share"),
        XDG_CONFIG_HOME=str(home / "config"),
        XDG_CACHE_HOME=str(home / "cache"),
        SELECTA_DATA_DIR=str(data),
        PATH=str(fake_bin),  # niente kbuildsycoca vero: tocca solo la cartella temporanea
    )

    def launcher(option: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(exe), option], env=env, capture_output=True, text=True, timeout=START_TIMEOUT
        )

    if sys.platform != "linux":
        for option in ("--install-launcher", "--uninstall-launcher"):
            out = launcher(option)
            if out.returncode == 0 or "Linux only" not in out.stdout + out.stderr:
                fail(f"G: {option} should refuse with 'Linux only' ({out.returncode})")
        if data.exists() or home.exists():
            fail("G: the launcher options wrote files outside Linux")
        print("G: launcher options refused outside Linux, nothing written", flush=True)
        return
    import configparser

    entry = home / "share" / "applications" / "selecta.desktop"
    out = launcher("--install-launcher")
    if out.returncode != 0 or not entry.is_file():
        print(out.stdout, out.stderr)
        fail("G: --install-launcher did not write the menu entry")
    cp = configparser.RawConfigParser(interpolation=None, strict=True)
    cp.optionxform = str
    cp.read_string(entry.read_text("utf-8"))
    e = cp["Desktop Entry"]
    expected = {
        "Type": "Application",
        "Name": "Selecta",
        "Terminal": "false",
        "Icon": "io.github.leofrizzy28.selecta",
        "X-Selecta-Launcher": "true",
    }
    if any(e.get(k) != v for k, v in expected.items()):
        fail(f"G: unexpected menu entry {dict(e)}")
    if _desktop_exec(e["Exec"]) != str(exe.resolve()):
        fail(f"G: Exec {e['Exec']!r} is not the absolute path of the executable")
    if entry.stat().st_mode & 0o777 != 0o644:
        fail(f"G: menu entry permissions {oct(entry.stat().st_mode & 0o777)}")
    if called.read_text("utf-8") != str(entry.parent):
        fail("G: update-desktop-database was not called on the applications folder")
    if 'launcher = "accepted"' not in (data / "config.toml").read_text("utf-8"):
        fail("G: the choice was not saved in config.toml")
    if not (home / "share" / "icons" / "hicolor" / "scalable" / "apps").is_dir():
        fail("G: the icon was not installed before the menu entry")
    out = launcher("--uninstall-launcher")
    if out.returncode != 0 or entry.exists():
        print(out.stdout, out.stderr)
        fail("G: --uninstall-launcher did not remove the menu entry")
    entry.write_text("[Desktop Entry]\nType=Application\nName=Other\nExec=/bin/true\n", "utf-8")
    out = launcher("--uninstall-launcher")
    if out.returncode == 0 or not entry.exists():
        fail("G: --uninstall-launcher removed an entry not created by Selecta")
    log = (data / "logs" / "selecta.log").read_text("utf-8", "replace")
    if "launcher installed" not in log or str(home) in log or str(exe.parent) in log:
        fail("G: the log must say 'launcher installed' without paths")
    print("G: menu entry installed, checked and removed; foreign entry left alone", flush=True)


def ico_entries(path: Path) -> list[bytes]:
    """Immagini di un file .ico (ICONDIR + ICONDIRENTRY)."""
    import struct

    data = path.read_bytes()
    _reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if kind != 1:
        fail(f"{path.name} is not an icon file")
    out = []
    for i in range(count):
        size, offset = struct.unpack_from("<II", data, 6 + 16 * i + 8)
        out.append(data[offset : offset + size])
    return out


def check_icons(folder: Path, exe: Path, app: Path | None) -> str:
    """Logo ufficiale: .ico nell'exe, .icns nel .app, svg/png e .desktop (Linux)."""
    icons = ROOT / "packaging" / "icons"  # .ico e .icns
    package_icons = ROOT / "backend" / "selecta" / "icons"  # .svg e .png: fonte unica
    if WINDOWS:
        binary = exe.read_bytes()
        missing = [
            i for i, blob in enumerate(ico_entries(icons / "selecta.ico")) if blob not in binary
        ]
        if missing:
            fail(f"selecta.exe does not embed the icon images {missing}")
    elif app is not None:
        import plistlib

        info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
        name = info.get("CFBundleIconFile", "")
        name = name if name.endswith(".icns") else f"{name}.icns"
        res = app / "Contents" / "Resources" / name
        if not res.is_file() or res.read_bytes() != (icons / "selecta.icns").read_bytes():
            fail(f"Selecta.app icon missing or different (CFBundleIconFile={name!r})")
    else:
        for name in ("selecta.svg", "selecta.png"):
            p = folder / name
            if not p.is_file() or p.read_bytes() != (package_icons / name).read_bytes():
                fail(f"{name} missing or different from backend/selecta/icons")
        desktop = (folder / "selecta.desktop").read_text("utf-8")
        if "\nIcon=io.github.leofrizzy28.selecta\n" not in desktop:
            fail("selecta.desktop does not use the installed icon name")
    print("Icon ok", flush=True)
    return hashlib.sha256((package_icons / "selecta.svg").read_bytes()).hexdigest()


def check_declared(folder: Path, exe: Path, target: str, version: str) -> dict:
    """Valori reali del bundle contro quelli dichiarati in packaging/targets.py."""
    declared = TARGETS[target]
    out = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=120)
    expected = f"selecta {version} (Python {declared['python']})"
    if out.stdout.strip() != expected:
        fail(f"--version printed {out.stdout.strip()!r}, expected {expected!r}")
    print(f"--version ok: {out.stdout.strip()}", flush=True)
    import rawpy

    report = {
        "target": target,
        "version": version,
        "python": declared["python"],
        "rawpy": rawpy.__version__,
        "libraw": ".".join(map(str, rawpy.libraw_version)),
        "system": declared["system"],
    }
    if "macos_min" in declared:
        real, where = max_macos(folder, declared["arch"])
        if version_key(real) != version_key(declared["macos_min"]):
            fail(f"macOS minimum is {real} ({where}), declared {declared['macos_min']}")
        print(f"macOS minimum ok: {real} ({where})", flush=True)
        report["macos_min"] = real
    if "glibc" in declared:
        real, where = max_glibc(folder)
        if version_key(real) != version_key(declared["glibc"]):
            fail(f"glibc minimum is {real} ({where}), declared {declared['glibc']}")
        print(f"glibc minimum ok: {real} ({where})", flush=True)
        report["glibc"] = real
    gpl = gpl_libraries(folder)
    if gpl:
        fail(f"GPL libraries in the bundle: {gpl}")
    print("No GPL libraries in the bundle", flush=True)
    for name in ("LICENSE.txt", "THIRD_PARTY_LICENSES.txt"):
        if not (folder / name).is_file():
            fail(f"{name} missing from the executable folder")
    third = (folder / "THIRD_PARTY_LICENSES.txt").read_text("utf-8")
    # Ogni file nativo del bundle compare nell'inventario delle licenze (coperto).
    from third_party_licenses import native_files

    marker = "Inventory of the bundled native files"
    if marker not in third:
        fail("THIRD_PARTY_LICENSES.txt has no inventory of the bundled native files")
    inventory = third.split(marker, 1)[1]
    listed = {line.split("  ->  ", 1)[0] for line in inventory.splitlines() if "  ->  " in line}
    missing = [rel for rel in native_files(folder) if rel not in listed]
    if missing:
        fail(f"native files not covered by THIRD_PARTY_LICENSES.txt: {missing[:20]}")
    report["native_files"] = len(listed)
    for needle in (
        f"rawpy {report['rawpy']}",
        f"LibRaw {report['libraw']}",
        "GNU LESSER GENERAL PUBLIC LICENSE",
        f"Python {declared['python']}",
    ):
        if needle not in third:
            fail(f"THIRD_PARTY_LICENSES.txt does not mention {needle!r}")
    print("License files ok", flush=True)
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("dist", type=Path, help="folder produced by PyInstaller (dist/selecta)")
    parser.add_argument("--expect-version", required=True)
    parser.add_argument("--target", required=True, choices=sorted(TARGETS))
    parser.add_argument("--report", type=Path, help="write the measured values as JSON")
    parser.add_argument(
        "--app", type=Path, help="macOS: Selecta.app, whose executable is used for the runs"
    )
    args = parser.parse_args()
    folder = args.dist.resolve()
    exe = folder / ("selecta.exe" if WINDOWS else "selecta")
    if not exe.is_file():
        fail(f"{exe} not found")
    folders = [folder]
    if args.app is not None:
        app = args.app.resolve()
        exe = app / "Contents" / "MacOS" / "selecta"
        if not exe.is_file() or not os.access(exe, os.X_OK):
            fail(f"{exe} not found or not executable")
        if gpl_libraries(app):
            fail(f"GPL libraries in {app.name}: {gpl_libraries(app)}")
        folders.append(app)
        print(f"Runs use the executable inside {app.name}", flush=True)
    before = [snapshot(f) for f in folders]
    report = check_declared(folder, exe, args.target, args.expect_version)
    report["icon_sha256"] = check_icons(folder, exe, args.app.resolve() if args.app else None)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        run_a(exe, work, args.expect_version)
        run_b(exe, work)
        run_c(exe, work)
        run_d(exe, work)
        run_e(exe, work)
        run_f(exe, work, report)
        run_g(exe, work)
    if [snapshot(f) for f in folders] != before:
        fail("files were written or changed inside the executable's folder (or Selecta.app)")
    print("No files written next to the executable", flush=True)
    if args.report:
        args.report.write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    print("SMOKE TEST PASSED", flush=True)
    return 0


if __name__ == "__main__":
    os.environ.pop("SELECTA_DATA_DIR", None)
    raise SystemExit(main())

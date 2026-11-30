"""Test della Fase 3: selettore di cartelle, elenco sessioni, foto e anteprime."""

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from selecta import config as cfgmod
from selecta.app import create_app

ORIGIN_OK = f"http://127.0.0.1:{cfgmod.DEFAULT_PORT}"


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def jpeg(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (800, 600), (10, 120, 200)).save(path, "JPEG")


def browse(client, path=None, **headers):
    params = {"path": str(path)} if path is not None else {}
    return client.get("/api/fs/browse", params=params, headers=headers)


# ---------- Selettore di cartelle ----------


def test_browse_elenca_solo_cartelle_non_nascoste(client, tmp_path):
    tmp_path = tmp_path / "radice"
    tmp_path.mkdir()
    (tmp_path / "b_dir").mkdir()
    (tmp_path / "A_dir").mkdir()
    (tmp_path / ".nascosta").mkdir()
    (tmp_path / "file.jpg").write_bytes(b"x")
    r = browse(client, tmp_path, Origin=ORIGIN_OK)
    assert r.status_code == 200
    body = r.json()
    assert [e["name"] for e in body["entries"]] == ["A_dir", "b_dir"]  # ordine, niente file
    assert all(Path(e["path"]).is_dir() for e in body["entries"])
    assert body["path"] == str(tmp_path.resolve())
    assert body["parent"] == str(tmp_path.resolve().parent)


def test_browse_senza_path_parte_dalla_radice(client):
    r = browse(client)
    assert r.status_code == 200
    assert r.json()["path"] == "/"
    assert r.json()["parent"] is None


def test_browse_nascoste_su_richiesta(client, tmp_path):
    tmp_path = tmp_path / "radice"
    tmp_path.mkdir()
    (tmp_path / ".nascosta").mkdir()
    r = client.get("/api/fs/browse", params={"path": str(tmp_path), "hidden": "true"})
    assert [e["name"] for e in r.json()["entries"]] == [".nascosta"]


@pytest.mark.parametrize("valore", ["cross-site", "same-site"])
def test_browse_sec_fetch_site_cross_site_403(client, tmp_path, valore):
    r = browse(client, tmp_path, **{"Sec-Fetch-Site": valore})
    assert r.status_code == 403
    assert str(tmp_path) not in r.text  # nessuna informazione sul filesystem


def test_browse_origin_falsa_403(client, tmp_path):
    (tmp_path / "x").mkdir()
    r = browse(client, tmp_path, Origin="https://evil.example")
    assert r.status_code == 403
    assert "entries" not in r.text


def test_browse_same_origin_ok(client, tmp_path):
    assert browse(client, tmp_path, **{"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_browse_host_estraneo_rifiutato(client, tmp_path):
    r = client.get(
        "/api/fs/browse", params={"path": str(tmp_path)}, headers={"Host": "evil.example"}
    )
    assert r.status_code == 400  # middleware TrustedHost


@pytest.mark.parametrize("path", ["relativo/dir", "/non/esiste/mai", "a\x00b", "x" * 5000])
def test_browse_percorsi_non_validi_4xx(client, path):
    r = client.get("/api/fs/browse", params={"path": path})
    assert 400 <= r.status_code < 500


def test_browse_su_un_file_400(client, tmp_path):
    f = tmp_path / "f.txt"
    f.write_text("x")
    assert browse(client, f).status_code == 400


def test_browse_cartella_senza_permessi_400(client, tmp_path):
    d = tmp_path / "chiusa"
    d.mkdir()
    d.chmod(0)
    try:
        if os.access(d, os.R_OK):  # es. test eseguito come root
            pytest.skip("permessi non applicabili")
        assert browse(client, d).status_code == 400
    finally:
        d.chmod(0o700)


# ---------- Sessioni, foto, anteprime ----------


def crea_e_attendi(client, cartella, **extra):
    r = client.post(
        "/api/sessions", json={"folder": str(cartella), **extra}, headers={"Origin": ORIGIN_OK}
    )
    assert r.status_code == 201
    sid = r.json()["id"]
    for _ in range(600):
        if client.get(f"/api/sessions/{sid}/progress").json()["status"] == "done":
            return r.json()
        time.sleep(0.05)
    raise AssertionError("importazione non terminata")


def test_nome_sessione_e_elenco(client, tmp_path):
    jpeg(tmp_path / "Venezia" / "a.jpg")
    s = crea_e_attendi(client, tmp_path / "Venezia", name="  Airshow  ", genre="nature")
    assert s["name"] == "Airshow"
    lista = client.get("/api/sessions").json()
    assert [x["id"] for x in lista] == [s["id"]]
    assert lista[0]["name"] == "Airshow" and lista[0]["total"] == 1
    # senza nome: usa quello della cartella
    s2 = crea_e_attendi(client, tmp_path / "Venezia")
    assert s2["name"] == "Venezia"
    assert client.get(f"/api/sessions/{s2['id']}").json()["name"] == "Venezia"
    assert client.get("/api/sessions/999").status_code == 404


def test_nome_con_caratteri_di_controllo_400(client, tmp_path):
    jpeg(tmp_path / "a.jpg")
    r = client.post("/api/sessions", json={"folder": str(tmp_path), "name": "a\x07b"})
    assert r.status_code == 400


def test_elenco_foto_e_anteprima(client, tmp_path):
    for i in range(3):
        jpeg(tmp_path / f"DSC_{i}.jpg")
    s = crea_e_attendi(client, tmp_path)
    foto = client.get(f"/api/sessions/{s['id']}/photos").json()
    assert [f["name"] for f in foto] == ["DSC_0.jpg", "DSC_1.jpg", "DSC_2.jpg"]
    assert all("path" not in f for f in foto)  # il percorso dell'originale non esce
    r = client.get(f"/api/sessions/{s['id']}/photos/{foto[0]['id']}/preview")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert r.content[:2] == b"\xff\xd8"
    assert client.get(f"/api/sessions/{s['id']}/photos/99999/preview").status_code == 404
    assert client.get("/api/sessions/999/photos").status_code == 404


def test_anteprima_di_altra_sessione_404(client, tmp_path):
    jpeg(tmp_path / "a" / "x.jpg")
    jpeg(tmp_path / "b" / "y.jpg")
    s1 = crea_e_attendi(client, tmp_path / "a")
    s2 = crea_e_attendi(client, tmp_path / "b")
    f1 = client.get(f"/api/sessions/{s1['id']}/photos").json()[0]
    assert client.get(f"/api/sessions/{s2['id']}/photos/{f1['id']}/preview").status_code == 404


def test_endpoint_foto_richiedono_csrf(client, tmp_path):
    jpeg(tmp_path / "a.jpg")
    s = crea_e_attendi(client, tmp_path)
    for url in ("/api/sessions", f"/api/sessions/{s['id']}/photos"):
        assert client.get(url, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403

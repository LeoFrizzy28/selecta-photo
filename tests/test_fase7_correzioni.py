"""Correzioni della revisione di sicurezza della Fase 7 (C3b).

- I1: un errore durante il salvataggio di un lotto ferma i lotti in coda (prima partivano
  tutti, pagati e non registrati in `ai_requests`).
- I2: i lotti stanno nel limite di token della risposta (`MAX_EVAL_TOKENS`) e una risposta
  tagliata dal provider divide il lotto invece di ripetere la stessa richiesta.

Provider simulati, nessuna rete (fixture `niente_rete` di test_fase7).
"""

from __future__ import annotations

import json
import sqlite3
import threading

import pytest
from test_fase7 import (  # noqa: F401 (fixture autouse)
    K_ANT,
    FintoProvider,
    cfg_prova,
    database,
    esegui,
    niente_rete,
    richieste,
    risposta_buona,
    risultati,
    semina,
)

from selecta import db
from selecta import evaluation as ev
from selecta.config import Config
from selecta.providers import OllamaProvider, make_cloud_provider
from selecta.providers.base import Evaluation, ProviderError, parse_json_text
from selecta.providers.cloud import MAX_EVAL_TOKENS
from selecta.providers.http import HttpResponse

# ---------- I1: errore di salvataggio ----------


def test_errore_di_salvataggio_ferma_i_lotti_in_coda(monkeypatch):
    # Il conto non dipende dai tempi della macchina (la CI è più lenta): si confronta con le
    # richieste già partite nel momento in cui viene alzato `stop`. Dopo quel momento può
    # arrivare al provider al massimo una richiesta per worker (quella che aveva già superato
    # il controllo di `stop`); nessun lotto in coda parte più.
    lotti, workers = 20, 2
    sid = semina([[{}] for _ in range(lotti)])
    originale = ev.EvaluationRun._save_batch
    conta = {"n": 0}
    provider = FintoProvider(ritardo=0.02)

    class Stop(threading.Event):
        partite: int | None = None

        def set(self):
            with provider.lock:
                if self.partite is None:
                    self.partite = len(provider.chiamate)
            super().set()

    def guasto(self, conn, out):
        conta["n"] += 1
        if conta["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return originale(self, conn, out)

    monkeypatch.setattr(ev.EvaluationRun, "_save_batch", guasto)
    stop = Stop()
    stato, run = esegui(sid, provider, cfg_prova(batch_size=1, max_parallel=workers), stop=stop)
    assert stato == "failed"
    assert run.stop is stop and stop.is_set() and stop.partite is not None
    assert len(provider.chiamate) <= stop.partite + workers
    assert len(provider.chiamate) < lotti


def _elimina_sessione(sid):
    conn = db.connect()
    try:
        conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))
        conn.commit()
    finally:
        conn.close()


def _salvataggio_in_ritardo(monkeypatch, lotti_finiti: int) -> threading.Event:
    """Forza l'ordine che sulla CI lenta capita da solo: il primo salvataggio (quello che fallisce
    perché la sessione non c'è più) resta fermo finché i worker non hanno finito `lotti_finiti`
    lotti. Così il thread di invio prende i lotti successivi *prima* che il coordinatore reagisca
    al fallimento, senza affidarsi alla velocità dei thread. Restituisce l'evento «cancello
    aperto» (se non si apre entro il limite di sicurezza, il test lo segnala)."""
    finiti = {"n": 0}
    lock = threading.Lock()
    cancello = threading.Event()
    valuta, salva = ev.EvaluationRun.evaluate_batch, ev.EvaluationRun._save_batch

    def valuta_e_conta(self, batch):
        try:
            return valuta(self, batch)
        finally:
            with lock:
                finiti["n"] += 1
                if finiti["n"] >= lotti_finiti:
                    cancello.set()

    def salva_dopo(self, conn, out):
        cancello.wait(timeout=10)  # limite di sicurezza: nel caso normale si apre subito
        return salva(self, conn, out)

    monkeypatch.setattr(ev.EvaluationRun, "evaluate_batch", valuta_e_conta)
    monkeypatch.setattr(ev.EvaluationRun, "_save_batch", salva_dopo)
    return cancello


def _nessuna_traccia():
    conn = db.connect()
    try:
        assert conn.execute("SELECT COUNT(*) FROM ai_results").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM ai_requests").fetchone()[0] == 0
    finally:
        conn.close()


def test_sessione_eliminata_durante_la_valutazione_ferma_gli_invii(monkeypatch):
    sid = semina([[{}] for _ in range(6)])
    cancello = _salvataggio_in_ritardo(monkeypatch, lotti_finiti=4)
    provider = FintoProvider()
    originale = provider.evaluate

    def elimina_poi_valuta(images, prompt):
        if not provider.chiamate:
            _elimina_sessione(sid)
        return originale(images, prompt)

    provider.evaluate = elimina_poi_valuta
    stato, _ = esegui(sid, provider, cfg_prova(batch_size=1, max_parallel=1))
    assert cancello.is_set()  # l'ordine forzato c'è stato davvero
    assert stato == "failed"
    # Solo la richiesta in volo quando la sessione è sparita: i lotti presi dopo non partono.
    assert len(provider.chiamate) == 1
    _nessuna_traccia()


def test_sessione_eliminata_con_invii_paralleli_solo_le_richieste_in_volo(monkeypatch):
    workers = 3
    sid = semina([[{}] for _ in range(12)])
    # Il cancello si apre quando ogni worker ha finito il suo lotto in volo e ne ha preso almeno
    # un altro: senza il controllo prima dell'invio, quegli altri lotti arriverebbero al provider.
    cancello = _salvataggio_in_ritardo(monkeypatch, lotti_finiti=2 * workers)
    # Tutte e tre le richieste sono già in volo quando la sessione sparisce.
    barriera = threading.Barrier(workers, action=lambda: _elimina_sessione(sid), timeout=10)
    provider = FintoProvider()
    originale = provider.evaluate

    def in_volo_poi_valuta(images, prompt):
        with provider.lock:
            prima_ondata = len(provider.chiamate) < workers
        if prima_ondata:
            barriera.wait()
        return originale(images, prompt)

    provider.evaluate = in_volo_poi_valuta
    stato, _ = esegui(sid, provider, cfg_prova(batch_size=1, max_parallel=workers))
    assert cancello.is_set()
    assert stato == "failed"
    assert len(provider.chiamate) == workers  # solo le richieste già in volo, nessuna nuova
    _nessuna_traccia()


def test_sessione_eliminata_durante_un_429_non_riprova(monkeypatch):
    sid = semina([[{}] for _ in range(3)])
    cancello = _salvataggio_in_ritardo(monkeypatch, lotti_finiti=3)
    provider = FintoProvider(script=[ProviderError("rate_limited")])
    originale = provider.evaluate

    def elimina_poi_429(images, prompt):
        if not provider.chiamate:
            _elimina_sessione(sid)
        return originale(images, prompt)

    provider.evaluate = elimina_poi_429
    stato, _ = esegui(sid, provider, cfg_prova(batch_size=1, max_parallel=1, max_retries=3))
    assert cancello.is_set()
    assert stato == "failed"
    assert len(provider.chiamate) == 1  # la riprova dopo il 429 non parte


# ---------- I2: limite di token della risposta ----------


@pytest.mark.parametrize("batch_size", [10, 38, 39, 50, 500])
def test_lotti_entro_il_limite_di_token_della_risposta(batch_size):
    cfg = Config()
    cfg.analysis.batch_size = batch_size
    scene = [[ev.Candidate(i, 1, "x", "h") for i in range(120)]]
    lotti = ev.make_batches(scene, batch_size, cfg.evaluation)
    assert sum(len(b) for b in lotti) == 120
    for b in lotti:
        assert len(b) <= batch_size
        assert ev.estimate_output_tokens(len(b), cfg.evaluation) <= MAX_EVAL_TOKENS


def test_stima_con_batch_size_massimo_non_supera_il_limite_della_risposta():
    cfg = Config()
    cfg.analysis.batch_size = 50
    sid = semina([[{} for _ in range(50)]])
    conn = db.connect()
    try:
        plan = ev.plan_evaluation(conn, sid, cfg, "anthropic", "claude-haiku-5-5")
    finally:
        conn.close()
    assert len(plan.batches) == 2
    assert all(
        ev.estimate_output_tokens(len(b), cfg.evaluation) <= MAX_EVAL_TOKENS for b in plan.batches
    )


class ProviderCheTaglia(FintoProvider):
    """Taglia la risposta (come per `max_tokens`) se il lotto ha più di `limite` foto."""

    def __init__(self, limite: int, script=()):
        super().__init__(script=script)
        self.limite = limite

    def evaluate(self, images, prompt):
        with self.lock:
            self.chiamate.append((list(images), prompt))
            azione = self.script.pop(0) if self.script else None
        if isinstance(azione, Exception):
            raise azione
        testo = json.dumps(risposta_buona(images, prompt))
        if len(images) > self.limite:
            return Evaluation(testo[: len(testo) // 2], None, 100, 4096, truncated=True)
        return Evaluation(testo, parse_json_text(testo), 100, 50)


def test_risposta_tagliata_divide_il_lotto_senza_ripetere_la_stessa_richiesta():
    sid = semina([[{} for _ in range(8)]])
    provider = ProviderCheTaglia(limite=4)
    stato, _ = esegui(sid, provider, cfg_prova(batch_size=8))
    assert stato == "done"
    assert [len(imgs) for imgs, _ in provider.chiamate] == [8, 4, 4]
    res = risultati(sid)
    assert len(res) == 8 and all(r["error"] is None for r in res.values())
    esiti = [r["outcome"] for r in richieste(sid)]
    assert esiti == ["truncated", "ok", "ok"]
    # i token della richiesta tagliata sono comunque contati
    assert sum(r["tokens_out"] for r in richieste(sid)) == 4096 + 50 + 50


def test_foto_singola_tagliata_risulta_in_errore_senza_riprova():
    sid = semina([[{}]])
    provider = ProviderCheTaglia(limite=0)
    stato, _ = esegui(sid, provider, cfg_prova())
    assert stato == "failed"  # nessuna foto valutata
    assert len(provider.chiamate) == 1
    assert next(iter(risultati(sid).values()))["error"] == "truncated"


def test_lotto_diviso_conserva_le_parti_valutate_se_poi_arriva_un_errore():
    sid = semina([[{} for _ in range(4)]])
    # 1ª richiesta (4 foto) tagliata; 2ª (2 foto) ok; 3ª (2 foto) 429 fino alla fine.
    errori = [ProviderError("rate_limited")] * 5
    provider = ProviderCheTaglia(limite=2, script=[None, None, *errori])
    stato, _ = esegui(sid, provider, cfg_prova(batch_size=4, max_retries=4))
    assert stato == "done"
    res = risultati(sid)
    ok = [p for p, r in res.items() if r["error"] is None]
    ko = [p for p, r in res.items() if r["error"] == "rate_limited"]
    assert len(ok) == 2 and len(ko) == 2


# ---------- I2: i provider dichiarano il troncamento ----------


class Trasporto:
    def __init__(self, data):
        self.data = data

    def request(self, method, url, headers, body, timeout):
        return HttpResponse(200, self.data)


@pytest.mark.parametrize(
    "nome, tagliata, completa",
    [
        (
            "anthropic",
            {"content": [{"type": "text", "text": "{"}], "stop_reason": "max_tokens"},
            {"content": [{"type": "text", "text": "{}"}], "stop_reason": "end_turn"},
        ),
        (
            "openai",
            {"choices": [{"message": {"content": "{"}, "finish_reason": "length"}]},
            {"choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}]},
        ),
        (
            "gemini",
            {"candidates": [{"content": {"parts": [{"text": "{"}]}, "finishReason": "MAX_TOKENS"}]},
            {"candidates": [{"content": {"parts": [{"text": "{}"}]}, "finishReason": "STOP"}]},
        ),
    ],
)
def test_provider_cloud_segnalano_la_risposta_tagliata(nome, tagliata, completa):
    chiave = K_ANT if nome == "anthropic" else "chiave-finta-" + "x" * 20
    p = make_cloud_provider(nome, chiave, "modello", Trasporto(tagliata))
    assert p.evaluate([b"img"], "prompt").truncated is True
    p = make_cloud_provider(nome, chiave, "modello", Trasporto(completa))
    assert p.evaluate([b"img"], "prompt").truncated is False


def test_ollama_segnala_la_risposta_tagliata():
    dati = {"message": {"content": "{"}, "done_reason": "length"}
    p = OllamaProvider("http://127.0.0.1:11434", "llava", Trasporto(dati))
    assert p.evaluate([b"img"], "prompt").truncated is True
    dati = {"message": {"content": "{}"}, "done_reason": "stop"}
    p = OllamaProvider("http://127.0.0.1:11434", "llava", Trasporto(dati))
    assert p.evaluate([b"img"], "prompt").truncated is False


# ---------- C3, B1: risposte anomale e errori imprevisti ----------


def _risposta(testo_o_dict):
    testo = testo_o_dict if isinstance(testo_o_dict, str) else json.dumps(testo_o_dict)
    return lambda images, prompt: testo


@pytest.mark.parametrize(
    "foto",
    [
        {"id": "²", "score": 5},  # "²".isdigit() è vero, int("²") solleva
        {"id": 1, "score": 10**400},  # float(10**400) solleva OverflowError
        {"id": "1", "score": "1e400"},  # stringa che diventa inf
    ],
)
def test_valori_anomali_nella_risposta_non_fanno_fallire_la_valutazione(foto):
    sid = semina([[{}, {}]])
    risposta = {"photos": [foto, {"id": 2, "score": 7, "reason": "ok", "defects": []}]}
    p = FintoProvider(script=[_risposta(risposta)])
    stato, _ = esegui(sid, p)
    assert stato == "done"
    res = risultati(sid)
    primo, secondo = semina.ids[0]
    assert res[secondo]["score"] == 7
    assert res[primo]["error"] == "missing"
    assert len(p.chiamate) == 1


def test_errore_imprevisto_nella_lettura_vale_come_json_non_valido(monkeypatch):
    sid = semina([[{}]])

    def guasto(ev_, batch):
        raise RuntimeError("valore ricevuto dal provider")

    monkeypatch.setattr(ev, "parse_response", guasto)
    p = FintoProvider()
    stato, _ = esegui(sid, p)
    assert len(p.chiamate) == 2  # una sola riprova
    assert [r["outcome"] for r in richieste(sid)] == ["invalid_json", "invalid_json"]
    assert stato == "failed"
    assert righe_sessione(sid)["eval_error"] == "no_results"


def test_eccezione_nel_coordinatore_ferma_i_lotti_in_coda(monkeypatch):
    sid = semina([[{}] for _ in range(6)])
    originale = ev.EvaluationRun.evaluate_batch
    eseguiti = {"n": 0}

    def guasto(self, batch):
        eseguiti["n"] += 1
        if eseguiti["n"] == 1:
            raise MemoryError  # non un Exception gestito dal lotto: arriva al coordinatore
        return originale(self, batch)

    monkeypatch.setattr(ev.EvaluationRun, "evaluate_batch", guasto)
    p = FintoProvider(ritardo=0.02)
    stato, _ = esegui(sid, p, cfg_prova(batch_size=1, max_parallel=1))
    assert stato == "failed"
    assert eseguiti["n"] <= 2  # il lotto guasto e al massimo quello già preso dal worker
    assert len(p.chiamate) <= 1


def test_log_dell_errore_interno_senza_contenuto_della_risposta(monkeypatch, caplog):
    import logging

    sid = semina([[{}]])

    def guasto(self, conn, out):
        raise sqlite3.OperationalError("valore-segreto-della-risposta")

    monkeypatch.setattr(ev.EvaluationRun, "_save_batch", guasto)
    caplog.set_level(logging.DEBUG)
    stato, _ = esegui(sid, FintoProvider())
    assert stato == "failed"
    assert "valore-segreto-della-risposta" not in caplog.text
    assert "OperationalError" in caplog.text


# ---------- C3, I1: contatori della valutazione corrente ----------


def righe_sessione(sid):
    conn = db.connect()
    try:
        return conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
    finally:
        conn.close()


def _progresso(sid):
    conn = db.connect()
    try:
        return ev.progress_payload(conn, sid, 0.0)
    finally:
        conn.close()


def test_contatori_del_progresso_solo_della_valutazione_corrente():
    sid = semina([[{}, {}]])
    esegui(sid, FintoProvider())
    primo = _progresso(sid)
    assert primo["requests"] == 1 and primo["session"]["requests"] == 1
    # Secondo avvio: tutto in cache, nessuna richiesta nuova.
    p = FintoProvider()
    esegui(sid, p)
    assert len(p.chiamate) == 0
    secondo = _progresso(sid)
    assert (secondo["requests"], secondo["tokens_in"], secondo["cost"]) == (0, 0, 0)
    assert secondo["session"] == primo["session"]
    # Cambio di modello: una richiesta nuova, il totale della sessione ne conta due.
    esegui(sid, FintoProvider(model="claude-sonnet-5-5"))
    terzo = _progresso(sid)
    assert terzo["requests"] == 1 and terzo["session"]["requests"] == 2
    assert terzo["session"]["tokens_in"] == primo["tokens_in"] + terzo["tokens_in"]


# ---------- C3, I2: nessuna foto valutata non è un successo ----------


def test_429_persistente_su_tutti_i_lotti_finisce_in_errore_no_results():
    sid = semina([[{}, {}]])
    p = FintoProvider(script=[ProviderError("rate_limited")] * 10)
    stato, _ = esegui(sid, p, cfg_prova(max_retries=2))
    assert stato == "failed"
    s = righe_sessione(sid)
    assert (s["eval_status"], s["eval_error"], s["eval_done"], s["eval_errors"]) == (
        "failed",
        "no_results",
        0,
        2,
    )


def test_risultati_parziali_restano_un_successo():
    sid = semina([[{}], [{}]])
    p = FintoProvider(script=[ProviderError("timeout")])
    stato, _ = esegui(sid, p, cfg_prova(batch_size=1, max_parallel=1))
    assert stato == "done"
    s = righe_sessione(sid)
    assert (s["eval_done"], s["eval_errors"]) == (1, 1)


def test_tutto_in_cache_senza_errori_resta_un_successo():
    sid = semina([[{}, {}]])
    esegui(sid, FintoProvider())
    stato, _ = esegui(sid, FintoProvider())
    assert stato == "done"

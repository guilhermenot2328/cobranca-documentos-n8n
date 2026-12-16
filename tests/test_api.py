"""The approval guarantees, through the same HTTP API that n8n uses."""

import json
import threading
from dataclasses import replace
from http.server import ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from docbridge import api as api_module
from docbridge import core, llm
from tests.conftest import ROOT

client = TestClient(api_module.app)
INBOX = ROOT / "samples" / "inbox"


def payment(i=1, desc="TRF P/ CANALIZACOES SOUSA LDA", amount=-184.5):
    return {"transaction_id": f"T-{i}", "date": "2026-11-09", "description": desc, "amount": amount}


@pytest.fixture(autouse=True)
def clean_db():
    for table in ("documents", "requests", "audit_log"):
        api_module.con.execute(f"DELETE FROM {table}")
    api_module.con.commit()


def test_nothing_can_be_sent_without_human_approval():
    rid = client.post("/api/requests", json={"payment": payment()}).json()["id"]
    assert client.post(f"/api/requests/{rid}/sent", json={"thread_id": "t1"}).status_code == 409
    assert client.get("/api/requests", params={"status": "approved"}).json() == []

    client.post(f"/ui/requests/{rid}/approve", data={"subject": "", "body": ""})
    assert [r["id"] for r in client.get("/api/requests", params={"status": "approved"}).json()] == [rid]
    assert client.post(f"/api/requests/{rid}/sent", json={"thread_id": "t1"}).status_code == 200
    # sending twice is refused too
    assert client.post(f"/api/requests/{rid}/sent", json={"thread_id": "t1"}).status_code == 409


def test_rejected_request_is_never_offered_to_the_sender():
    rid = client.post("/api/requests", json={"payment": payment()}).json()["id"]
    client.post(f"/ui/requests/{rid}/reject", data={})
    assert client.get("/api/requests", params={"status": "approved"}).json() == []


def test_accountant_edits_are_what_gets_sent_and_are_audited():
    rid = client.post("/api/requests", json={"payment": payment()}).json()["id"]
    client.post(f"/ui/requests/{rid}/approve", data={"subject": "Assunto corrigido", "body": "Texto corrigido"})
    row = client.get("/api/requests", params={"status": "approved"}).json()[0]
    assert (row["subject"], row["body"]) == ("Assunto corrigido", "Texto corrigido")
    actions = [r[0] for r in api_module.con.execute("SELECT action FROM audit_log")]
    assert "pedido_aprovado" in actions


def test_one_request_per_bank_line():
    client.post("/api/requests", json={"payment": payment()})
    assert client.post("/api/requests", json={"payment": payment()}).status_code == 409
    assert all(p["transaction_id"] != "T-1" for p in client.get("/api/missing-payments").json())


def test_reply_on_unknown_thread_is_ignored():
    assert client.get("/api/requests/by-thread/nao-existe").json() == {"found": False, "request": None}
    r = client.post("/api/documents", json={"thread_id": "nao-existe", "filename": "x.pdf", "mime_type": "application/pdf", "extracted": {}})
    assert r.status_code == 404


def test_document_proposal_then_approval_closes_the_request():
    rid = client.post("/api/requests", json={"payment": payment()}).json()["id"]
    client.post(f"/ui/requests/{rid}/approve", data={})
    client.post(f"/api/requests/{rid}/sent", json={"thread_id": "t9"})
    pdf = (INBOX / "fatura_canalizacoes_sousa.pdf").read_bytes()
    res = client.post("/api/documents/upload", data={"request_id": rid}, files={"file": ("f.pdf", pdf, "application/pdf")}).json()
    assert res["score"] == 100 and res["checks_failed"] == []
    assert "Pronto a lançar" in client.get("/").text
    client.post(f"/ui/documents/{res['document_id']}/approve")
    status = api_module.con.execute("SELECT status FROM requests WHERE id = ?", (rid,)).fetchone()[0]
    assert status == "closed"


def test_token_is_required_when_configured(monkeypatch):
    monkeypatch.setattr(api_module, "settings", replace(api_module.settings, api_token="segredo"))
    assert client.get("/api/missing-payments").status_code == 401
    assert client.get("/api/missing-payments", headers={"Authorization": "Bearer segredo"}).status_code == 200


def test_llm_path_against_an_openai_compatible_stub(monkeypatch):
    """Exercises docbridge's own LLM calls (draft, PDF, photo) against scripts/fake_openai.py."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("fake_openai", ROOT / "scripts" / "fake_openai.py")
    fake = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fake)
    server = ThreadingHTTPServer(("127.0.0.1", 0), fake.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        cfg = replace(core.settings, llm_api_key="sk-test", llm_base_url=f"http://127.0.0.1:{server.server_port}/v1")
        for mod in (core, llm):
            monkeypatch.setattr(mod, "settings", cfg)
        subject, body, by = core.draft_request(payment(), core.find_recipient(payment()["description"]))
        assert by == "llm" and subject and body
        fields, method = core.extract_document((INBOX / "fatura_canalizacoes_sousa.pdf").read_bytes(), "application/pdf")
        assert method == "llm" and fields["total"] == 184.5
        fields, method = core.extract_document((INBOX / "talao_bytefix.jpg").read_bytes(), "image/jpeg")
        expected = json.loads((ROOT / "samples" / "model_outputs" / "talao_bytefix.json").read_text(encoding="utf-8"))
        assert method == "llm" and fields == expected
    finally:
        server.shutdown()

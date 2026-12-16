"""HTTP API used by the n8n workflows, plus the accountant's approval page.

    uvicorn docbridge.api:app --port 8000

API (JSON, for n8n)                     Page (HTML, for the accountant)
GET  /api/missing-payments              GET  /            approval queue
POST /api/requests                      POST /ui/requests/{id}/approve | reject
GET  /api/requests?status=approved      POST /ui/documents/{id}/approve | reject
POST /api/requests/{id}/sent            GET  /ui/audit
GET  /api/requests/by-thread/{thread}
POST /api/documents          (fields already extracted by the LLM in n8n)
POST /api/documents/upload   (raw file; extracted here)
"""

from __future__ import annotations

import asyncio
import json
from html import escape
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

from . import core, store
from .config import settings

app = FastAPI(title="docbridge", version="0.1.0", description="Pedidos de documentos em falta, com aprovação humana.")
con = store.connect(settings.db_path)
_db_lock = asyncio.Lock()


@app.middleware("http")
async def one_request_at_a_time(request, call_next):
    # One shared SQLite connection: n8n sends items in parallel, so requests are serialised here.
    # Plenty for one firm; a multi-firm version would use Postgres and a connection pool.
    async with _db_lock:
        return await call_next(request)


def auth(authorization: str = Header(default="")) -> None:
    if settings.api_token and authorization != f"Bearer {settings.api_token}":
        raise HTTPException(401, "token em falta ou inválido")


# --------------------------------------------------------------------------- API for n8n
class Payment(BaseModel):
    transaction_id: str
    date: str
    description: str
    amount: float


class NewRequest(BaseModel):
    payment: Payment
    subject: str | None = None  # when n8n already drafted it with its LLM node
    body: str | None = None
    drafted_by: str = "llm"


class Sent(BaseModel):
    thread_id: str
    message_id: str | None = None


class ExtractedDocument(BaseModel):
    thread_id: str
    filename: str
    mime_type: str
    extracted: dict


def _missing_payments() -> list[dict]:
    payments = json.loads(Path(settings.missing_payments_json).read_text(encoding="utf-8"))
    requested = {r[0] for r in con.execute("SELECT transaction_id FROM requests")}
    out = []
    for p in payments:
        if p["transaction_id"] not in requested:
            out.append({**p, "recipient": core.find_recipient(p["description"]), "client_name": settings.client_name,
                        "client_nif": settings.client_nif, "signature": settings.firm_signature.replace("\n", ", ")})
    return out


@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/missing-payments", dependencies=[Depends(auth)])
def missing_payments() -> list[dict]:
    """Payments without an invoice that have no request yet, with the suggested recipient."""
    return _missing_payments()


@app.post("/api/requests", dependencies=[Depends(auth)])
def create_request(req: NewRequest) -> dict:
    payment = req.payment.model_dump()
    if con.execute("SELECT 1 FROM requests WHERE transaction_id = ?", (payment["transaction_id"],)).fetchone():
        raise HTTPException(409, "já existe um pedido para este movimento")
    recipient = core.find_recipient(payment["description"])
    if req.subject and req.body:
        subject, body, by = req.subject, req.body, req.drafted_by
    else:
        subject, body, by = core.draft_request(payment, recipient)
    rid = store.create_request(con, payment, recipient, subject, body, by)
    return {"id": rid, "status": "pending_approval", "recipient": recipient}


@app.get("/api/requests", dependencies=[Depends(auth)])
def list_requests(status: str | None = None) -> list[dict]:
    q, args = "SELECT * FROM requests", ()
    if status:
        q, args = q + " WHERE status = ?", (status,)
    return [dict(r) for r in con.execute(q + " ORDER BY id", args)]


@app.post("/api/requests/{rid}/sent", dependencies=[Depends(auth)])
def mark_sent(rid: int, sent: Sent) -> dict:
    row = con.execute("SELECT status FROM requests WHERE id = ?", (rid,)).fetchone()
    if not row:
        raise HTTPException(404)
    if row["status"] != "approved":
        # the guard that matters: nothing is marked as sent unless a person approved it
        raise HTTPException(409, f"pedido em estado {row['status']}, não aprovado")
    store.set_request_status(con, rid, "sent", "n8n", thread_id=sent.thread_id, message_id=sent.message_id)
    return {"id": rid, "status": "sent"}


@app.get("/api/requests/by-thread/{thread_id}", dependencies=[Depends(auth)])
def by_thread(thread_id: str) -> dict:
    row = con.execute("SELECT * FROM requests WHERE thread_id = ?", (thread_id,)).fetchone()
    return {"found": bool(row), "request": dict(row) if row else None}


def _propose(rid: int, filename: str, mime: str, fields: dict, method: str) -> dict:
    req = dict(con.execute("SELECT * FROM requests WHERE id = ?", (rid,)).fetchone())
    payment = {"date": req["tx_date"], "description": req["tx_description"], "amount": req["tx_amount"],
               "recipient_kind": req["recipient_kind"]}
    checks = core.check_document(fields)
    score, reasons = core.score_document(fields, payment)
    did = store.add_document(con, rid, filename, mime, fields, method, checks, score, reasons)
    return {"document_id": did, "score": score, "checks_failed": [c["check"] for c in checks if not c["ok"]]}


@app.post("/api/documents", dependencies=[Depends(auth)])
def receive_extracted(doc: ExtractedDocument) -> dict:
    row = con.execute("SELECT id FROM requests WHERE thread_id = ?", (doc.thread_id,)).fetchone()
    if not row:
        raise HTTPException(404, "conversa sem pedido associado")
    return _propose(row["id"], doc.filename, doc.mime_type, doc.extracted, "llm")


@app.post("/api/documents/upload", dependencies=[Depends(auth)])
async def receive_file(request_id: int = Form(...), file: UploadFile = File(...)) -> dict:
    data = await file.read()
    try:
        fields, method = core.extract_document(data, file.content_type or "")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return _propose(request_id, file.filename or "anexo", file.content_type or "", fields, method)


# --------------------------------------------------------------------------- approval page
STATUS_PT = {
    "pending_approval": ("A aguardar aprovação", "warn"), "approved": ("Aprovado, a enviar", "info"),
    "rejected": ("Rejeitado", "muted"), "sent": ("Enviado, à espera de resposta", "info"),
    "answered": ("Documento recebido", "ok"), "closed": ("Concluído", "ok"),
}
CSS = """
body{font-family:Inter,system-ui,-apple-system,Segoe UI,sans-serif;background:#F4F6F8;color:#1F2937;margin:0}
header{background:#0F766E;color:#fff;padding:18px 40px;display:flex;justify-content:space-between;align-items:center}
header h1{font-size:20px;margin:0;font-weight:650} header span{opacity:.85;font-size:14px}
main{max-width:1180px;margin:28px auto;padding:0 32px}
h2{font-size:17px;margin:30px 0 12px} .sub{color:#6B7280;font-size:13px;margin:-6px 0 14px}
.card{background:#fff;border:1px solid #E5E7EB;border-radius:12px;padding:18px 22px;margin-bottom:14px}
.row{display:flex;gap:28px} .col{flex:1;min-width:0}
.label{font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:#6B7280;margin-bottom:4px}
.amount{font-weight:650;font-variant-numeric:tabular-nums}
.mail{background:#F9FAFB;border:1px solid #E5E7EB;border-radius:8px;padding:12px 14px;white-space:pre-wrap;font-size:14px;line-height:1.45}
input[type=text],textarea{width:100%;box-sizing:border-box;border:1px solid #D1D5DB;border-radius:8px;padding:8px 10px;font:inherit;font-size:14px}
textarea{min-height:250px} .actions{display:flex;gap:10px;margin-top:12px}
button{border:0;border-radius:8px;padding:8px 16px;font-weight:600;cursor:pointer;font-size:14px}
.primary{background:#0F766E;color:#fff} .secondary{background:#fff;border:1px solid #D1D5DB;color:#374151}
.pill{display:inline-block;border-radius:999px;padding:2px 10px;font-size:12px;font-weight:600}
.pill.warn{background:#FFF3CD;color:#7A5B00} .pill.ok{background:#E7F6EC;color:#1E6B3A}
.pill.info{background:#E0F2FE;color:#075985} .pill.muted{background:#F3F4F6;color:#6B7280} .pill.bad{background:#FDE8E8;color:#9B1C1C}
ul.checks{list-style:none;padding:0;margin:6px 0 0} ul.checks li{font-size:14px;margin:4px 0}
.ok-i{color:#15803D;font-weight:700} .bad-i{color:#B91C1C;font-weight:700}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden;border:1px solid #E5E7EB}
td,th{padding:9px 12px;border-bottom:1px solid #F0F1F3;font-size:14px;text-align:left} th{background:#F9FAFB;color:#6B7280;font-weight:600}
.score{font-size:26px;font-weight:700} .muted{color:#6B7280;font-size:13px} a{color:#0F766E}
"""


def page(body: str) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><html lang='pt-PT'><head><meta charset='utf-8'><title>Pedidos de documentos</title>"
        f"<style>{CSS}</style></head><body><header><h1>Pedidos de documentos em falta</h1>"
        f"<span>{escape(settings.client_name)} · {escape(settings.firm_name)} · <a style='color:#fff' href='/ui/audit'>Registo</a></span>"
        f"</header><main>{body}</main></body></html>"
    )


def pill(status: str) -> str:
    text, cls = STATUS_PT.get(status, (status, "muted"))
    return f"<span class='pill {cls}'>{text}</span>"


@app.get("/", response_class=HTMLResponse)
def queue() -> HTMLResponse:
    reqs = [dict(r) for r in con.execute("SELECT * FROM requests ORDER BY id")]
    docs = [store.row_to_dict(r) for r in con.execute("SELECT * FROM documents WHERE status = 'proposed' ORDER BY id")]
    by_id = {r["id"]: r for r in reqs}
    pending = [r for r in reqs if r["status"] == "pending_approval"]
    html = []

    if docs:
        html.append(f"<h2>Documentos recebidos para confirmar ({len(docs)})</h2>")
        html.append("<p class='sub'>O modelo leu o anexo; as verificações abaixo são feitas por código, não pelo modelo.</p>")
    for d in docs:
        r, x = by_id[d["request_id"]], d["extracted"]
        checks = "".join(
            f"<li><span class='{'ok-i' if c['ok'] else 'bad-i'}'>{'✓' if c['ok'] else '!'}</span> {escape(c['detail'])}</li>" for c in d["checks"]
        )
        failed = sum(not c["ok"] for c in d["checks"])
        verdict = "<span class='pill ok'>Pronto a lançar</span>" if d["score"] >= 80 and not failed else \
                  f"<span class='pill bad'>{failed} alerta(s)</span>" if failed else "<span class='pill warn'>Rever</span>"
        html.append(f"""
        <div class='card'><div class='row'>
          <div class='col'><div class='label'>Pagamento no extrato</div>
            <div class='amount'>{core.eur(r['tx_amount'])} · {r['tx_date'][8:10]}/{r['tx_date'][5:7]}/{r['tx_date'][:4]}</div>
            <div class='muted'>{escape(r['tx_description'])}</div>
            <div class='label' style='margin-top:12px'>Anexo recebido</div>
            <div>{escape(d['filename'])} <span class='muted'>· lido {'pelo modelo de IA' if d['extracted_by'] == 'llm' else 'por regras, sem IA'}</span></div></div>
          <div class='col'><div class='label'>Dados lidos</div>
            <div><b>{escape(str(x.get('fornecedor_nome') or '—'))}</b></div>
            <div class='muted'>{escape(str(x.get('tipo_documento') or ''))} {escape(str(x.get('numero') or ''))} · {escape(str(x.get('data_emissao') or ''))}</div>
            <div class='amount'>{core.eur(x['total']) if x.get('total') is not None else '—'}</div>
            <ul class='checks'>{checks}</ul></div>
          <div style='width:190px'><div class='label'>Correspondência</div><div class='score'>{d['score']}</div>{verdict}
            <ul class='checks'>{''.join(f"<li class='muted'>{escape(t)}</li>" for t in d['reasons'])}</ul></div>
        </div>
        <form class='actions' method='post'>
          <button class='primary' formaction='/ui/documents/{d['id']}/approve'>Aprovar e associar</button>
          <button class='secondary' formaction='/ui/documents/{d['id']}/reject'>Rejeitar</button>
        </form></div>""")

    if pending:
        html.append(f"<h2>E-mails à espera de aprovação ({len(pending)})</h2>")
        html.append("<p class='sub'>Nada é enviado sem aprovação. Pode corrigir o texto antes de aprovar.</p>")
    for r in pending:
        html.append(f"""
        <div class='card'><div class='row'>
          <div class='col' style='max-width:330px'><div class='label'>Pagamento sem fatura</div>
            <div class='amount'>{core.eur(r['tx_amount'])} · {r['tx_date'][8:10]}/{r['tx_date'][5:7]}/{r['tx_date'][:4]}</div>
            <div class='muted'>{escape(r['tx_description'])}</div>
            <div class='label' style='margin-top:12px'>Para</div>
            <div>{escape(r['recipient_name'])} <span class='muted'>({escape(r['recipient_kind'])})</span><br>
            <span class='muted'>{escape(r['recipient_email'])}</span></div>
            <div class='label' style='margin-top:12px'>Redigido por</div><div class='muted'>{'modelo de IA' if r['drafted_by']=='llm' else 'modelo de texto'}</div></div>
          <div class='col'><form method='post'>
            <div class='label'>Assunto</div><input type='text' name='subject' value='{escape(r['subject'], quote=True)}'>
            <div class='label' style='margin-top:10px'>Mensagem</div><textarea name='body'>{escape(r['body'])}</textarea>
            <div class='actions'>
              <button class='primary' formaction='/ui/requests/{r['id']}/approve'>Aprovar envio</button>
              <button class='secondary' formaction='/ui/requests/{r['id']}/reject'>Não enviar</button></div>
          </form></div></div></div>""")

    rows = "".join(
        f"<tr><td>{r['tx_date'][8:10]}/{r['tx_date'][5:7]}</td><td class='amount'>{core.eur(r['tx_amount'])}</td>"
        f"<td>{escape(r['tx_description'])}</td><td>{escape(r['recipient_name'])}</td><td>{pill(r['status'])}</td></tr>"
        for r in reqs
    )
    html.append(f"<h2>Todos os pedidos ({len(reqs)})</h2><table><tr><th>Data</th><th>Valor</th><th>Movimento</th><th>Destinatário</th><th>Estado</th></tr>{rows}</table>")
    return page("".join(html))


@app.post("/ui/requests/{rid}/{action}")
def ui_request(rid: int, action: str, subject: str = Form(""), body: str = Form("")) -> RedirectResponse:
    user = "Ana Ferreira (demo)"  # in production: the firm's single sign-on user
    if action == "approve":
        cur = con.execute("SELECT subject, body FROM requests WHERE id = ?", (rid,)).fetchone()
        edited = (subject and subject != cur["subject"]) or (body and body.replace("\r\n", "\n") != cur["body"])
        fields = {"subject": subject, "body": body.replace("\r\n", "\n")} if edited else {}
        store.set_request_status(con, rid, "approved", user, **fields)
    elif action == "reject":
        store.set_request_status(con, rid, "rejected", user)
    else:
        raise HTTPException(404)
    return RedirectResponse("/", status_code=303)


@app.post("/ui/documents/{did}/{action}")
def ui_document(did: int, action: str) -> RedirectResponse:
    if action not in ("approve", "reject"):
        raise HTTPException(404)
    store.decide_document(con, did, action == "approve", "Ana Ferreira (demo)")
    return RedirectResponse("/", status_code=303)


@app.get("/ui/audit", response_class=HTMLResponse)
def audit() -> HTMLResponse:
    rows = "".join(
        f"<tr><td>{r['at'][:19].replace('T', ' ')}</td><td>{escape(r['actor'])}</td><td>{escape(r['action'])}</td>"
        f"<td>{escape(r['entity'])}</td><td class='muted'>{escape(r['detail'] or '')}</td></tr>"
        for r in con.execute("SELECT * FROM audit_log ORDER BY id DESC")
    )
    return page(f"<h2>Registo de auditoria</h2><table><tr><th>Quando (UTC)</th><th>Quem</th><th>Ação</th><th>Entidade</th><th>Detalhe</th></tr>{rows}</table>")

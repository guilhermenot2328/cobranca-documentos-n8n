"""End-to-end demo without n8n, Gmail or an API key.

It calls the same HTTP API the n8n workflows call, and plays the parts of
Gmail (an outbox folder) and of the accountant (approving in the queue).

    python demo.py                 # whole cycle
    python demo.py --until drafts  # stop with e-mails waiting for approval (then open the queue)
    uvicorn docbridge.api:app      # approval queue on http://localhost:8000
"""

from __future__ import annotations

import argparse
import json
import os
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("DOCBRIDGE_DB", str(ROOT / "docbridge.db"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--until", choices=["drafts", "sent", "all"], default="all")
    args = ap.parse_args()

    db = Path(os.environ["DOCBRIDGE_DB"])
    db.unlink(missing_ok=True)
    from fastapi.testclient import TestClient

    from docbridge.api import app

    api = TestClient(app)
    step = lambda n, t: print(f"\n[{n}] {t}")  # noqa: E731

    step(1, "n8n · pagamentos sem fatura vindos da conciliação")
    payments = api.get("/api/missing-payments").json()
    for p in payments:
        print(f"    {p['date']}  {p['amount']:>9.2f} €  {p['description']:<46} → {p['recipient']['kind']}: {p['recipient']['email']}")

    step(2, "n8n · redigir um pedido por pagamento e pôr na fila de aprovação")
    ids = {}
    for p in payments:
        r = api.post("/api/requests", json={"payment": {k: p[k] for k in ("transaction_id", "date", "description", "amount")}}).json()
        ids[p["description"]] = r["id"]
        print(f"    pedido #{r['id']} criado, estado {r['status']}")
    if args.until == "drafts":
        print("\nPedidos à espera de aprovação. Abra a fila: uvicorn docbridge.api:app → http://localhost:8000")
        return

    step(3, "Contabilista · aprova 3 pedidos e recusa 1 (a fatura da gráfica já existe, a diferença é de 9 €)")
    for desc, rid in ids.items():
        action = "reject" if "GRAFICA" in desc else "approve"
        api.post(f"/ui/requests/{rid}/{action}", data={}, follow_redirects=False)
        print(f"    pedido #{rid}: {'recusado' if action == 'reject' else 'aprovado'}")

    step(4, "n8n · enviar só os aprovados (aqui: ficheiros .eml em outbox/)")
    outbox = ROOT / "outbox"
    outbox.mkdir(exist_ok=True)
    thread_of = {}
    for r in api.get("/api/requests", params={"status": "approved"}).json():
        msg = EmailMessage()
        msg["To"], msg["Subject"] = r["recipient_email"], r["subject"]
        msg.set_content(r["body"])
        (outbox / f"pedido_{r['id']}.eml").write_bytes(bytes(msg))
        thread = f"demo-thread-{r['id']}"
        api.post(f"/api/requests/{r['id']}/sent", json={"thread_id": thread})
        thread_of[r["tx_description"]] = (r["id"], thread)
        print(f"    enviado #{r['id']} para {r['recipient_email']}")
    blocked = api.post(f"/api/requests/{ids[next(d for d in ids if 'GRAFICA' in d)]}/sent", json={"thread_id": "x"})
    print(f"    tentativa de enviar o pedido recusado → HTTP {blocked.status_code}: {blocked.json()['detail']}")
    if args.until == "sent":
        return

    step(5, "n8n · respostas com anexos: ler, verificar e propor correspondência")
    inbox = ROOT / "samples" / "inbox"
    replies = [
        ("CANALIZACOES", "fatura_canalizacoes_sousa.pdf", "application/pdf"),
        ("PAG SERV", "fatura_frio_total.pdf", "application/pdf"),
        ("BYTEFIX", "talao_bytefix.jpg", "image/jpeg"),
    ]
    for key, filename, mime in replies:
        rid, thread = next(v for d, v in thread_of.items() if key in d)
        data = (inbox / filename).read_bytes()
        if mime == "application/pdf" or os.getenv("LLM_API_KEY"):
            res = api.post("/api/documents/upload", data={"request_id": rid}, files={"file": (filename, data, mime)}).json()
        else:
            # photo without an API key: use the sample output of the vision model, as n8n would post it
            sample = json.loads((ROOT / "samples" / "model_outputs" / "talao_bytefix.json").read_text(encoding="utf-8"))
            res = api.post("/api/documents", json={"thread_id": thread, "filename": filename, "mime_type": mime, "extracted": sample}).json()
        alerts = ", ".join(res["checks_failed"]) or "nenhum"
        print(f"    {filename:<32} pontuação {res['score']:>3} · alertas: {alerts}")

    print("\nPropostas à espera do contabilista. Abra a fila: uvicorn docbridge.api:app → http://localhost:8000")


if __name__ == "__main__":
    main()

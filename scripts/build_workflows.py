"""Builds the three n8n workflows in workflows/ from one place.

Keeping them in Python makes the shared pieces (settings node, API calls,
prompts) identical across the three files. Run: python scripts/build_workflows.py
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMPT_DRAFT = (ROOT / "prompts" / "redigir_pedido.md").read_text(encoding="utf-8").strip()
PROMPT_EXTRACT = (ROOT / "prompts" / "extrair_fatura.md").read_text(encoding="utf-8").strip()
SETTINGS = "Configuração"


def node(name, type_, version, pos, params, **extra):
    n = {"parameters": params, "id": str(uuid.uuid5(uuid.NAMESPACE_URL, name + type_)), "name": name,
         "type": type_, "typeVersion": version, "position": list(pos)}
    n.update(extra)
    return n


def sticky(name, pos, text, w=420, h=300, color=7):
    return node(name, "n8n-nodes-base.stickyNote", 1, pos, {"content": text, "width": w, "height": h, "color": color})


def settings(pos):
    fields = [
        ("api_url", "http://localhost:8000", "string"),
        ("api_token", "", "string"),
    ]
    return node(SETTINGS, "n8n-nodes-base.set", 3.4, pos, {
        "assignments": {"assignments": [
            {"id": str(uuid.uuid5(uuid.NAMESPACE_URL, k)), "name": k, "value": v, "type": t} for k, v, t in fields
        ]},
        "options": {},
    })


def api(name, pos, method, path_expr, body_expr=None):
    params = {
        "method": method,
        "url": "={{ $('" + SETTINGS + "').first().json.api_url }}" + path_expr,
        "sendHeaders": True,
        "headerParameters": {"parameters": [
            {"name": "Authorization", "value": "=Bearer {{ $('" + SETTINGS + "').first().json.api_token }}"}
        ]},
        "options": {},
    }
    if body_expr:
        params.update({"sendBody": True, "specifyBody": "json", "jsonBody": "={{ JSON.stringify(" + body_expr + ") }}"})
    return node(name, "n8n-nodes-base.httpRequest", 4.2, pos, params)


def openai_chat(name, pos):
    return node(name, "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.2, pos, {
        "model": {"__rl": True, "value": "gpt-4o-mini", "mode": "list", "cachedResultName": "gpt-4o-mini"},
        "options": {"temperature": 0.2},
    }, credentials={"openAiApi": {"id": "", "name": "OpenAI account"}})


def chain(name, pos, text):
    return node(name, "@n8n/n8n-nodes-langchain.chainLlm", 1.5, pos, {"promptType": "define", "text": text})


def code(name, pos, js):
    return node(name, "n8n-nodes-base.code", 2, pos, {"jsCode": js.strip()})


def connect(*pairs, ai=None):
    conns: dict = {}
    for src, dst, *rest in pairs:
        out = rest[0] if rest else 0
        main = conns.setdefault(src, {}).setdefault("main", [])
        while len(main) <= out:
            main.append([])
        main[out].append({"node": dst, "type": "main", "index": 0})
    for model, target in (ai or []):
        conns.setdefault(model, {})["ai_languageModel"] = [[{"node": target, "type": "ai_languageModel", "index": 0}]]
    return conns


def workflow(name, nodes, connections, tags=None):
    return {"name": name, "nodes": nodes, "connections": connections, "pinData": {},
            "settings": {"executionOrder": "v1"}, "active": False,
            "meta": {"templateCredsSetupCompleted": False}, "tags": []}


# ---------------------------------------------------------------- 01: ask for missing documents
PARSE_DRAFT = r"""
// The model answers {"assunto": "...", "corpo": "..."}; anything else falls back to the
// server's own template (by sending no subject/body), so a bad answer never blocks the queue.
return $input.all().map((item, i) => {
  const p = $('Pagamentos sem fatura').itemMatching(i).json;
  const raw = String(item.json.text || '').replace(/```json|```/g, '').trim();
  let ai = {};
  try { ai = JSON.parse(raw); } catch (e) { ai = {}; }
  const ok = typeof ai.assunto === 'string' && typeof ai.corpo === 'string' && ai.corpo.length > 40;
  return { json: {
    payment: { transaction_id: p.transaction_id, date: p.date, description: p.description, amount: p.amount },
    subject: ok ? ai.assunto : null,
    body: ok ? ai.corpo : null,
    drafted_by: ok ? 'llm' : 'template',
  } };
});
"""

DRAFT_TEXT = "=" + PROMPT_DRAFT + """

Dados do movimento:
- Data: {{ $json.date.split('-').reverse().join('/') }}
- Valor: {{ Math.abs($json.amount).toFixed(2).replace('.', ',') }} €
- Descrição no extrato: {{ $json.description }}
- Destinatário: {{ $json.recipient.name }} ({{ $json.recipient.kind }})
- Cliente: {{ $json.client_name }}, NIF {{ $json.client_nif }}
- Assinatura: {{ $json.signature }}"""


def wf_request():
    nodes = [
        sticky("Leia-me", (380, -330), "## 1 · Pedir documentos em falta\n\nTodos os dias úteis às 8h lê os pagamentos sem fatura que a **conciliação** deixou em aberto, redige um pedido por pagamento com o modelo de linguagem e põe-no na **fila de aprovação** do docbridge.\n\n**Este fluxo não envia e-mails.** O envio é o fluxo 2, e só para pedidos aprovados por uma pessoa.\n\nConfigure `api_url` e `api_token` no nó *Configuração* e a credencial OpenAI.", 520, 250, 4),
        node("Dias úteis às 8h", "n8n-nodes-base.scheduleTrigger", 1.2, (400, -60), {
            "rule": {"interval": [{"field": "cronExpression", "expression": "0 8 * * 1-5"}]}}),
        node("Executar agora", "n8n-nodes-base.manualTrigger", 1, (400, 120), {}),
        settings((640, 40)),
        api("Pagamentos sem fatura", (860, 40), "GET", "/api/missing-payments"),
        chain("Redigir pedido", (1080, 40), DRAFT_TEXT),
        openai_chat("Modelo OpenAI", (1100, 260)),
        code("Ler resposta do modelo", (1400, 40), PARSE_DRAFT),
        api("Pôr na fila de aprovação", (1620, 40), "POST", "/api/requests", "$json"),
    ]
    conns = connect(("Dias úteis às 8h", SETTINGS), ("Executar agora", SETTINGS), (SETTINGS, "Pagamentos sem fatura"),
                    ("Pagamentos sem fatura", "Redigir pedido"), ("Redigir pedido", "Ler resposta do modelo"),
                    ("Ler resposta do modelo", "Pôr na fila de aprovação"), ai=[("Modelo OpenAI", "Redigir pedido")])
    return workflow("Documentos em falta · 1 · Pedir documentos", nodes, conns, ["contabilidade"])


# ---------------------------------------------------------------- 02: send approved requests
def wf_send():
    nodes = [
        sticky("Leia-me", (380, -330), "## 2 · Enviar pedidos aprovados\n\nA cada 15 minutos busca **só os pedidos que uma pessoa aprovou** na fila do docbridge e envia-os pelo Gmail.\n\nDepois regista no docbridge o `threadId` da conversa, para que o fluxo 3 saiba a que pedido pertence cada resposta.\n\nSe alguém tentar marcar como enviado um pedido não aprovado, o docbridge recusa (HTTP 409).", 520, 250, 4),
        node("A cada 15 minutos", "n8n-nodes-base.scheduleTrigger", 1.2, (400, -60), {
            "rule": {"interval": [{"field": "minutes", "minutesInterval": 15}]}}),
        node("Executar agora", "n8n-nodes-base.manualTrigger", 1, (400, 120), {}),
        settings((640, 40)),
        api("Pedidos aprovados", (860, 40), "GET", "/api/requests?status=approved"),
        node("Enviar pelo Gmail", "n8n-nodes-base.gmail", 2.1, (1080, 40), {
            "sendTo": "={{ $json.recipient_email }}",
            "subject": "={{ $json.subject }}",
            "emailType": "text",
            "message": "={{ $json.body }}",
            "options": {"appendAttribution": False},
        }, credentials={"gmailOAuth2": {"id": "", "name": "Gmail account"}}, webhookId=str(uuid.uuid5(uuid.NAMESPACE_URL, "send"))),
        api("Registar envio", (1300, 40), "POST",
            "/api/requests/{{ $('Pedidos aprovados').item.json.id }}/sent",
            "{ thread_id: $json.threadId, message_id: $json.id }"),
    ]
    conns = connect(("A cada 15 minutos", SETTINGS), ("Executar agora", SETTINGS), (SETTINGS, "Pedidos aprovados"),
                    ("Pedidos aprovados", "Enviar pelo Gmail"), ("Enviar pelo Gmail", "Registar envio"))
    return workflow("Documentos em falta · 2 · Enviar aprovados", nodes, conns, ["contabilidade"])


# ---------------------------------------------------------------- 03: read replies and attachments
SPLIT = r"""
// One item per attachment we can read (PDF or photo), carrying the request it answers.
const out = [];
$input.all().forEach((item, i) => {
  if (!item.json.found) return;                       // reply to a conversation we did not start
  const mail = $('Nova resposta com anexo').itemMatching(i);
  for (const [key, bin] of Object.entries(mail.binary || {})) {
    const mime = (bin.mimeType || '').toLowerCase();
    if (!(mime === 'application/pdf' || mime.startsWith('image/'))) continue;
    out.push({
      json: { thread_id: mail.json.threadId, request_id: item.json.request.id,
              filename: bin.fileName || key, mime_type: mime, is_pdf: mime === 'application/pdf' },
      binary: { data: bin },
    });
  }
});
return out;
"""

PARSE_EXTRACT = r"""
// Both branches end here: the chain answers in json.text, the vision call in json.output.
return $input.all().map((item, i) => {
  const att = $('Um item por anexo').itemMatching(i).json;
  let raw = item.json.text;
  if (!raw && Array.isArray(item.json.output)) {
    raw = item.json.output.flatMap(o => o.content || []).filter(c => c.type === 'output_text').map(c => c.text).join('\n');
  }
  raw = String(raw || '').replace(/```json|```/g, '').trim();
  let extracted;
  try { extracted = JSON.parse(raw); }
  catch (e) { extracted = { confianca: 0, campos_incertos: ['tudo'], erro: 'resposta do modelo não é JSON' }; }
  return { json: { thread_id: att.thread_id, filename: att.filename, mime_type: att.mime_type, extracted } };
});
"""


def wf_read():
    nodes = [
        sticky("Leia-me", (380, -360), "## 3 · Ler respostas e anexos\n\nQuando chega uma resposta com anexo a uma conversa iniciada pelo fluxo 2:\n\n1. confirma no docbridge a que pedido pertence;\n2. **PDF**: extrai o texto e o modelo lê os campos;\n3. **fotografia**: o modelo de visão lê os campos da imagem;\n4. envia os campos ao docbridge, que **verifica por código** (NIF, totais, ATCUD) e propõe a correspondência ao contabilista.\n\nNada é lançado sem aprovação.", 560, 290, 4),
        node("Nova resposta com anexo", "n8n-nodes-base.gmailTrigger", 1.2, (400, 40), {
            "pollTimes": {"item": [{"mode": "everyX", "value": 5, "unit": "minutes"}]},
            "simple": False,
            "filters": {"q": "has:attachment newer_than:3d", "labelIds": ["INBOX"]},
            "options": {"downloadAttachments": True, "dataPropertyAttachmentsPrefixName": "attachment_"},
        }, credentials={"gmailOAuth2": {"id": "", "name": "Gmail account"}}),
        settings((620, 40)),
        api("Procurar pedido da conversa", (840, 40), "GET",
            "/api/requests/by-thread/{{ $('Nova resposta com anexo').item.json.threadId }}"),
        code("Um item por anexo", (1060, 40), SPLIT),
        node("É PDF?", "n8n-nodes-base.if", 2.2, (1280, 40), {
            "conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
                           "conditions": [{"id": "pdf", "leftValue": "={{ $json.is_pdf }}", "rightValue": True,
                                           "operator": {"type": "boolean", "operation": "true", "singleValue": True}}],
                           "combinator": "and"}, "options": {}}),
        node("Texto do PDF", "n8n-nodes-base.extractFromFile", 1, (1500, -60), {"operation": "pdf", "options": {}}),
        chain("Ler fatura (texto)", (1720, -60), "=" + PROMPT_EXTRACT + "\n\nTexto do documento:\n{{ $json.text }}"),
        openai_chat("Modelo OpenAI", (1740, 160)),
        node("Ler fatura (fotografia)", "@n8n/n8n-nodes-langchain.openAi", 2, (1720, 360), {
            "resource": "image", "operation": "analyze",
            "modelId": {"__rl": True, "value": "gpt-4o-mini", "mode": "list", "cachedResultName": "GPT-4O-MINI"},
            "text": PROMPT_EXTRACT, "inputType": "base64", "binaryPropertyName": "data", "simplify": False,
            "options": {"detail": "high", "maxTokens": 800},
        }, credentials={"openAiApi": {"id": "", "name": "OpenAI account"}}),
        code("Juntar campos lidos", (2000, 140), PARSE_EXTRACT),
        api("Propor ao contabilista", (2220, 140), "POST", "/api/documents", "$json"),
    ]
    conns = connect(("Nova resposta com anexo", SETTINGS), (SETTINGS, "Procurar pedido da conversa"),
                    ("Procurar pedido da conversa", "Um item por anexo"), ("Um item por anexo", "É PDF?"),
                    ("É PDF?", "Texto do PDF", 0), ("É PDF?", "Ler fatura (fotografia)", 1),
                    ("Texto do PDF", "Ler fatura (texto)"), ("Ler fatura (texto)", "Juntar campos lidos"),
                    ("Ler fatura (fotografia)", "Juntar campos lidos"), ("Juntar campos lidos", "Propor ao contabilista"),
                    ai=[("Modelo OpenAI", "Ler fatura (texto)")])
    return workflow("Documentos em falta · 3 · Ler respostas", nodes, conns, ["contabilidade"])


def main() -> None:
    out = ROOT / "workflows"
    out.mkdir(exist_ok=True)
    for fname, wf in (("01-pedir-documentos.json", wf_request()), ("02-enviar-aprovados.json", wf_send()),
                      ("03-ler-respostas.json", wf_read())):
        (out / fname).write_text(json.dumps(wf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("escrito", out / fname)


if __name__ == "__main__":
    main()

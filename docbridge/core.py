"""Business logic: who to ask, the request e-mail, reading a document, checking it, matching it.

The n8n workflows call these through the API (api.py); demo.py calls them directly.
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from datetime import date

from pypdf import PdfReader
from rapidfuzz import fuzz

from . import llm
from .config import settings


# --------------------------------------------------------------------------- helpers
def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", text.upper()).split())


def eur(value: float) -> str:
    s = f"{abs(value):,.2f}".replace(",", " ").replace(".", ",")
    return f"{'-' if value < 0 else ''}{s} €"


def nif_is_valid(value: str | None) -> bool:
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) != 9 or digits[0] not in "1235689":
        return False
    total = sum(int(d) * w for d, w in zip(digits[:8], range(9, 1, -1)))
    check = 0 if total % 11 < 2 else 11 - total % 11
    return check == int(digits[8])


# --------------------------------------------------------------------------- 1. who to ask
def find_recipient(description: str) -> dict:
    """Known supplier in the contacts list -> ask the supplier. Otherwise ask the client."""
    desc = normalize(description)
    with open(settings.contacts_csv, encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter=";"):
            if normalize(row["procurar"]) in desc:
                return {"kind": "fornecedor", "name": row["nome"], "email": row["email"]}
    return {"kind": "cliente", "name": settings.client_name, "email": settings.client_email}


# --------------------------------------------------------------------------- 2. the request e-mail
def draft_request(payment: dict, recipient: dict) -> tuple[str, str, str]:
    """Return (subject, body, drafted_by). Uses the LLM when configured, else a template."""
    if settings.llm_api_key:
        facts = (
            f"Destinatário: {recipient['name']} ({recipient['kind']})\n"
            f"Cliente: {settings.client_name}, NIF {settings.client_nif}\n"
            f"Movimento: {payment['date']} · {eur(abs(payment['amount']))} · \"{payment['description']}\"\n"
            f"Assinatura: {settings.firm_signature}"
        )
        out = llm.parse_json(llm.chat(llm.prompt("redigir_pedido"), facts))
        return out["assunto"], out["corpo"], "llm"

    d = date.fromisoformat(payment["date"]).strftime("%d/%m/%Y")
    value = eur(abs(payment["amount"]))
    subject = f"Pedido de fatura · pagamento de {value} em {d}"
    if recipient["kind"] == "fornecedor":
        body = (
            "Bom dia,\n\n"
            f"Somos o gabinete de contabilidade da {settings.client_name.rstrip('.')}. No extrato bancário encontrámos um pagamento "
            f"de {value}, feito a {d} com a descrição \"{payment['description']}\", para o qual ainda não temos fatura.\n\n"
            "Podem enviar-nos a fatura ou fatura-recibo, em PDF ou fotografia legível, em resposta a este e-mail? "
            f"O documento deve estar emitido ao NIF {settings.client_nif}.\n\n"
            f"Agradecemos desde já.\n\n{settings.firm_signature}"
        )
    else:
        body = (
            "Bom dia,\n\n"
            f"Na conciliação do extrato encontrámos um pagamento de {value}, feito a {d} com a descrição "
            f"\"{payment['description']}\", sem documento associado.\n\n"
            "Pode indicar-nos a que diz respeito e enviar a fatura correspondente, em PDF ou fotografia, em resposta "
            f"a este e-mail?\n\nObrigado.\n\n{settings.firm_signature}"
        )
    return subject, body, "template"


# --------------------------------------------------------------------------- 3. reading a document
_FIELD_PATTERNS = {
    "numero": r"(?:Fatura(?:-Recibo)?|Fatura Simplificada|Recibo)\s+N\.?º?\s*([A-Z]{1,3}\s?[A-Z0-9]*/\d+)",
    "atcud": r"ATCUD:?\s*([A-Z0-9]{8,}-\d+)",
    "data_emissao": r"Data(?: de emissão)?:?\s*(\d{2}[-/]\d{2}[-/]\d{4}|\d{4}-\d{2}-\d{2})",
    "fornecedor_nif": r"NIF:?\s*(\d{9})",
    "cliente_nif": r"(?:NIF do cliente|Contribuinte do cliente|NIF Adquirente):?\s*(\d{9})",
    "total_sem_iva": r"Total s/ IVA:?\s*([\d.\s]+,\d{2})",
    "iva": r"^\s*IVA(?: \d+\s?%)?:?\s*([\d.\s]+,\d{2})",
    "total": r"Total(?: a pagar)?:?\s*([\d.\s]+,\d{2})\s*€?\s*$",
}


def _pt_number(s: str) -> float:
    return float(s.replace(" ", "").replace(".", "").replace(",", "."))


def pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


def extract_with_rules(text: str) -> dict:
    """Fallback without an LLM, for digital PDFs with a standard layout."""
    out: dict = {"moeda": "EUR", "campos_incertos": []}
    for field, pattern in _FIELD_PATTERNS.items():
        m = re.search(pattern, text, re.I | re.M)
        if not m:
            out[field] = None
            out["campos_incertos"].append(field)
            continue
        value = m.group(1).strip()
        if field in ("total_sem_iva", "iva", "total"):
            out[field] = _pt_number(value)
        elif field == "data_emissao" and not re.match(r"\d{4}-", value):
            d, mth, y = re.split(r"[-/]", value)
            out[field] = f"{y}-{mth}-{d}"
        else:
            out[field] = value
    first_line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
    out["fornecedor_nome"] = first_line
    out["tipo_documento"] = "fatura-recibo" if "Fatura-Recibo" in text else "fatura"
    out["descricao_curta"] = None
    out["confianca"] = round(1 - len(out["campos_incertos"]) / len(_FIELD_PATTERNS), 2)
    return out


def extract_document(data: bytes, mime: str) -> tuple[dict, str]:
    """Return (fields, method). PDFs: text layer + LLM (or rules). Images: vision LLM."""
    system = llm.prompt("extrair_fatura")
    if mime == "application/pdf":
        text = pdf_text(data)
        if settings.llm_api_key and text.strip():
            return llm.parse_json(llm.chat(system, text[:12000])), "llm"
        if text.strip():
            return extract_with_rules(text), "regras"
        if settings.llm_api_key:  # scanned PDF without text layer: needs OCR or a vision model
            raise ValueError("PDF digitalizado: converta para imagem e use a leitura por visão")
        raise ValueError("PDF sem texto e sem LLM configurado")
    if mime.startswith("image/"):
        if not settings.llm_api_key:
            raise ValueError("Leitura de fotografias precisa de um modelo com visão (LLM_API_KEY)")
        return llm.parse_json(llm.chat(system, [{"type": "text", "text": "Documento em anexo."}, llm.image_part(data, mime)])), "llm"
    raise ValueError(f"Tipo de ficheiro não suportado: {mime}")


# --------------------------------------------------------------------------- 4. checking it
def check_document(doc: dict, today: date | None = None) -> list[dict]:
    """Deterministic checks on what the model read. The model is never trusted blindly."""
    today = today or date.today()
    checks = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"check": name, "ok": ok, "detail": detail})

    add("nif_fornecedor", nif_is_valid(doc.get("fornecedor_nif")),
        f"NIF do fornecedor {doc.get('fornecedor_nif') or '(em falta)'}" + ("" if nif_is_valid(doc.get("fornecedor_nif")) else ": dígito de controlo inválido ou ilegível"))
    buyer = re.sub(r"\D", "", str(doc.get("cliente_nif") or ""))
    add("nif_cliente", buyer == settings.client_nif,
        f"Emitida ao NIF {buyer or '(sem NIF)'}" + ("" if buyer == settings.client_nif else f", esperado {settings.client_nif} ({settings.client_name})"))
    net, vat, total = doc.get("total_sem_iva"), doc.get("iva"), doc.get("total")
    if None not in (net, vat, total):
        ok = abs(net + vat - total) <= 0.02
        add("totais", ok, f"{eur(net)} + IVA {eur(vat)} = {eur(net + vat)}" + ("" if ok else f", mas o total lido é {eur(total)}"))
    else:
        add("totais", False, "Não foi possível confirmar base + IVA = total")
    add("atcud", bool(doc.get("atcud")), "ATCUD presente" if doc.get("atcud") else "Sem ATCUD (obrigatório nas faturas emitidas em Portugal)")
    try:
        issued = date.fromisoformat(doc.get("data_emissao") or "")
        add("data", issued <= today, f"Emitida a {issued:%d/%m/%Y}" + ("" if issued <= today else " (data no futuro)"))
    except ValueError:
        add("data", False, "Data de emissão ilegível")
    if doc.get("campos_incertos"):
        add("leitura", False, "Campos com leitura incerta: " + ", ".join(doc["campos_incertos"]))
    return checks


# --------------------------------------------------------------------------- 5. matching it to the payment
def score_document(doc: dict, payment: dict) -> tuple[int, list[str]]:
    """0-100: amount (50), supplier name vs bank description (25), date (25)."""
    reasons, score = [], 0
    paid = abs(payment["amount"])
    total = doc.get("total")
    if total is not None and abs(total - paid) <= 0.005:
        score += 50
        reasons.append(f"Total do documento igual ao pagamento ({eur(paid)})")
    elif total is not None and abs(total - paid) <= 1:
        score += 30
        reasons.append(f"Total {eur(total)} quase igual ao pagamento {eur(paid)}")
    else:
        reasons.append(f"Total {eur(total) if total is not None else '(ilegível)'} diferente do pagamento {eur(paid)}")

    words = [w for w in normalize(doc.get("fornecedor_nome") or "").split() if len(w) >= 4 and w not in {"LDA", "UNIPESSOAL"}]
    desc = normalize(payment["description"])
    hits = [w for w in words if any(fuzz.ratio(w, t) >= 85 for t in desc.split())]
    if words and hits:
        score += round(25 * len(hits) / len(words))
        reasons.append(f"Fornecedor {doc.get('fornecedor_nome')}: {len(hits)} de {len(words)} palavras na descrição do banco")
    elif payment.get("recipient_kind") == "fornecedor":
        score += 15
        reasons.append("Documento enviado pelo fornecedor a quem foi pedido")

    try:
        delta = (date.fromisoformat(payment["date"]) - date.fromisoformat(doc.get("data_emissao") or "")).days
        if -10 <= delta <= 60:
            score += 25
            reasons.append(f"Data da fatura {abs(delta)} dias {'antes' if delta >= 0 else 'depois'} do pagamento")
        else:
            reasons.append(f"Data da fatura longe do pagamento ({delta} dias)")
    except ValueError:
        reasons.append("Sem data para comparar")
    return min(score, 100), reasons

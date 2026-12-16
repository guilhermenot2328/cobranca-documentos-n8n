from datetime import date

import pytest

from docbridge import core
from tests.conftest import ROOT

INBOX = ROOT / "samples" / "inbox"


@pytest.mark.parametrize("nif,ok", [("519834020", True), ("514289635", True), ("519834021", False), ("12345", False), (None, False)])
def test_nif_check_digit(nif, ok):
    assert core.nif_is_valid(nif) is ok


def test_known_supplier_is_asked_directly_otherwise_the_client():
    assert core.find_recipient("TRF P/ CANALIZACOES SOUSA LDA REPARACAO FORNO")["kind"] == "fornecedor"
    assert core.find_recipient("PAG SERV ENT 21455 REF 334556778")["kind"] == "cliente"


def test_template_draft_without_llm_mentions_amount_date_and_nif():
    payment = {"date": "2026-11-09", "description": "TRF P/ CANALIZACOES SOUSA LDA", "amount": -184.5}
    subject, body, by = core.draft_request(payment, core.find_recipient(payment["description"]))
    assert by == "template"
    assert "184,50 €" in subject and "09/11/2026" in body and "519834020" in body
    assert "Lda.." not in body


def test_reads_a_digital_pdf_with_rules():
    fields, method = core.extract_document((INBOX / "fatura_canalizacoes_sousa.pdf").read_bytes(), "application/pdf")
    assert method == "regras"
    assert fields["total"] == 184.5 and fields["fornecedor_nif"] == "514289635" and fields["cliente_nif"] == "519834020"
    assert not [c for c in core.check_document(fields, today=date(2026, 12, 1)) if not c["ok"]]


def test_flags_invoice_issued_to_wrong_nif():
    fields, _ = core.extract_document((INBOX / "fatura_frio_total.pdf").read_bytes(), "application/pdf")
    failed = {c["check"] for c in core.check_document(fields, today=date(2026, 12, 1)) if not c["ok"]}
    assert failed == {"nif_cliente"}


def test_photo_without_llm_is_refused_not_guessed():
    with pytest.raises(ValueError):
        core.extract_document((INBOX / "talao_bytefix.jpg").read_bytes(), "image/jpeg")


def test_checks_catch_bad_totals_future_date_and_uncertain_fields():
    doc = {"fornecedor_nif": "514289635", "cliente_nif": "519834020", "total_sem_iva": 100, "iva": 23, "total": 130,
           "atcud": None, "data_emissao": "2027-01-01", "campos_incertos": ["total"]}
    failed = {c["check"] for c in core.check_document(doc, today=date(2026, 12, 1)) if not c["ok"]}
    assert failed == {"totais", "atcud", "data", "leitura"}


def test_score_rewards_amount_supplier_and_date():
    doc = {"total": 184.5, "fornecedor_nome": "Canalizações Sousa, Lda.", "data_emissao": "2026-11-07"}
    payment = {"amount": -184.5, "description": "TRF P/ CANALIZACOES SOUSA LDA", "date": "2026-11-09"}
    score, reasons = core.score_document(doc, payment)
    assert score == 100 and len(reasons) == 3
    score, _ = core.score_document({**doc, "total": 150.0}, payment)
    assert score == 50

"""Build the fictitious sample replies in samples/inbox/ (2 PDFs and 1 phone photo).

All companies, NIFs and codes are invented. NIF check digits are valid so the
validator can be exercised; the bodies are random and not real entities.
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
INBOX = ROOT / "samples" / "inbox"
FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
pdfmetrics.registerFont(TTFont("DV", str(FONT_DIR / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DVB", str(FONT_DIR / "DejaVuSans-Bold.ttf")))

CLIENT_NIF = "519834020"  # Pastelaria Aurora, Lda. (fictitious)


def pdf_invoice(path: Path, inv: dict) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    w, h = A4
    teal = HexColor("#334155")
    c.setFont("DVB", 16)
    c.drawString(50, h - 60, inv["supplier"])
    c.setFont("DV", 9)
    y = h - 76
    for line in inv["supplier_lines"]:
        c.drawString(50, y, line)
        y -= 12
    c.drawString(50, y, f"NIF: {inv['supplier_nif']}")

    c.setFillColor(teal)
    c.rect(w - 250, h - 110, 200, 60, fill=1, stroke=0)
    c.setFillColor(HexColor("#FFFFFF"))
    c.setFont("DVB", 12)
    c.drawString(w - 238, h - 72, f"{inv['doc_type']} N.º {inv['number']}")
    c.setFont("DV", 9)
    c.drawString(w - 238, h - 88, f"Data de emissão: {inv['date']}")
    c.drawString(w - 238, h - 101, f"ATCUD: {inv['atcud']}")
    c.setFillColor(HexColor("#111827"))

    c.setFont("DVB", 10)
    c.drawString(50, h - 160, "Cliente")
    c.setFont("DV", 10)
    c.drawString(50, h - 175, inv["customer"])
    c.drawString(50, h - 189, f"NIF do cliente: {inv['customer_nif']}")

    y = h - 240
    c.setFont("DVB", 9)
    for x, t in ((50, "Descrição"), (330, "Qtd."), (380, "Preço unit."), (460, "IVA"), (510, "Valor")):
        c.drawString(x, y, t)
    c.line(50, y - 5, w - 50, y - 5)
    c.setFont("DV", 9)
    y -= 20
    for desc, qty, unit in inv["lines"]:
        c.drawString(50, y, desc)
        c.drawRightString(350, y, str(qty))
        c.drawRightString(440, y, f"{unit:.2f}".replace(".", ","))
        c.drawString(460, y, "23%")
        c.drawRightString(w - 50, y, f"{qty * unit:.2f}".replace(".", ","))
        y -= 15

    net = round(sum(q * u for _, q, u in inv["lines"]), 2)
    vat = round(net * 0.23, 2)
    y -= 20
    c.line(330, y + 10, w - 50, y + 10)
    c.setFont("DV", 10)
    c.drawString(330, y, f"Total s/ IVA: {net:.2f}".replace(".", ","))
    c.drawString(330, y - 15, f"IVA 23%: {vat:.2f}".replace(".", ","))
    c.setFont("DVB", 12)
    c.drawString(330, y - 35, f"Total: {net + vat:.2f} €".replace(".", ","))
    c.setFont("DV", 7.5)
    c.setFillColor(HexColor("#6B7280"))
    c.drawString(50, 60, inv["footer"])
    c.drawString(50, 48, "Documento de demonstração com dados fictícios.")
    c.save()


def phone_photo(path: Path) -> None:
    """A thermal receipt, then rotated, warped, shadowed and blurred like a phone photo."""
    mono = ImageFont.truetype(str(FONT_DIR / "DejaVuSansMono.ttf"), 22)
    bold = ImageFont.truetype(str(FONT_DIR / "DejaVuSansMono-Bold.ttf"), 26)
    lines = [
        ("BYTEFIX INFORMATICA", bold), ("Rua das Flores 18, Lisboa", mono), ("NIF: 516043277", mono), ("", mono),
        ("FATURA SIMPLIFICADA", bold), ("Fatura Simplificada N.º FS 1/8842", mono), ("Data: 13-11-2026 11:42", mono),
        ("ATCUD: KX7P2M4Q-8842", mono), ("NIF Adquirente: 519834020", mono), ("-" * 34, mono),
        ("Rato sem fios        1 x  24,90", mono), ("Teclado USB          1 x  34,90", mono), ("Cabo HDMI 2m         2 x  15,05", mono),
        ("-" * 34, mono), ("Total s/ IVA:         73,09", mono), ("IVA 23%:              16,81", mono),
        ("TOTAL:               89,90 EUR", bold), ("", mono), ("Pago: Cartao ****4521", mono), ("Obrigado pela preferencia!", mono),
    ]
    receipt = Image.new("RGB", (560, 40 + 34 * len(lines)), "#FBFAF5")
    d = ImageDraw.Draw(receipt)
    for i, (text, font) in enumerate(lines):
        d.text((30, 24 + i * 34), text, fill="#2B2B2B", font=font)

    bg = Image.new("RGB", (900, 1100), "#8C7B6A")  # wooden table
    rng = random.Random(7)
    px = bg.load()
    for yy in range(bg.height):
        for xx in range(bg.width):
            n = rng.randint(-12, 12)
            r, g, b = px[xx, yy]
            px[xx, yy] = (r + n + (yy % 37 == 0) * -18, g + n, b + n)
    rotated = receipt.rotate(-4, expand=True, fillcolor=(0, 0, 0))
    mask = receipt.convert("L").point(lambda _: 255).rotate(-4, expand=True)
    shadow = Image.new("RGBA", rotated.size, (0, 0, 0, 90))
    bg.paste(shadow, (190, 150), mask)
    bg.paste(rotated, (170, 125), mask)
    # uneven light from a window on the left
    light = Image.linear_gradient("L").rotate(90).resize(bg.size)
    bg = Image.composite(bg, Image.new("RGB", bg.size, "#3A332C"), light.point(lambda v: 140 + v // 2.2))
    bg = bg.filter(ImageFilter.GaussianBlur(0.9))
    bg.save(path, "JPEG", quality=78)


if __name__ == "__main__":
    INBOX.mkdir(parents=True, exist_ok=True)
    pdf_invoice(INBOX / "fatura_canalizacoes_sousa.pdf", {
        "supplier": "Canalizações Sousa, Lda.", "supplier_nif": "514289635",
        "supplier_lines": ["Av. da República 210, 2675-000 Odivelas", "faturacao@canalizacoes-sousa.example"],
        "doc_type": "Fatura-Recibo", "number": "FR A/311", "date": "09-11-2026", "atcud": "JFH2K3M9-311",
        "customer": "Pastelaria Aurora, Lda.", "customer_nif": CLIENT_NIF,
        "lines": [("Reparação de forno: substituição de válvula", 1, 95.00), ("Mão de obra (h)", 2, 27.50)],
        "footer": "Processado por programa certificado n.º 0000/AT (fictício).",
    })
    pdf_invoice(INBOX / "fatura_frio_total.pdf", {
        "supplier": "Frio Total Manutenção, Lda.", "supplier_nif": "515720640",
        "supplier_lines": ["Rua do Comércio 45, 4000-000 Porto", "geral@friototal.example"],
        "doc_type": "Fatura", "number": "FT 2026/1042", "date": "12-11-2026", "atcud": "QW83NB2L-1042",
        "customer": "Rui Costa", "customer_nif": "218403658",  # issued to the manager personally: must be flagged
        "lines": [("Contrato de manutenção de câmaras frigoríficas, novembro", 1, 51.32)],
        "footer": "Pagamento por referência multibanco. Processado por programa certificado n.º 0000/AT (fictício).",
    })
    phone_photo(INBOX / "talao_bytefix.jpg")

    # What a vision model returns for the photo (sample output, used when no API key is set).
    (ROOT / "samples" / "model_outputs").mkdir(exist_ok=True)
    (ROOT / "samples" / "model_outputs" / "talao_bytefix.json").write_text(json.dumps({
        "tipo_documento": "fatura simplificada", "numero": "FS 1/8842", "atcud": "KX7P2M4Q-8842",
        "data_emissao": "2026-11-13", "fornecedor_nome": "Bytefix Informática", "fornecedor_nif": "516043277",
        "cliente_nif": "519834020", "total_sem_iva": 73.09, "iva": 16.81, "total": 89.90, "moeda": "EUR",
        "descricao_curta": "rato, teclado e cabos HDMI", "confianca": 0.86, "campos_incertos": ["atcud"],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Amostras criadas em", INBOX)

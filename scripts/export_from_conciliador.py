"""Export the "payments without invoice" of the latest reconciliation run to JSON.

    python scripts/export_from_conciliador.py ../conciliador-extratos/conciliacao.db samples/missing_payments.json
"""

import json
import sqlite3
import sys

src, dst = sys.argv[1], sys.argv[2]
con = sqlite3.connect(src)
rows = con.execute("SELECT transaction_id, date, description, amount FROM v_missing_documents WHERE status = 'aberto'").fetchall()
payments = [{"transaction_id": t, "date": d, "description": desc, "amount": a} for t, d, desc, a in rows]
with open(dst, "w", encoding="utf-8") as fh:
    json.dump(payments, fh, ensure_ascii=False, indent=2)
print(f"{len(payments)} pagamentos sem fatura exportados para {dst}")

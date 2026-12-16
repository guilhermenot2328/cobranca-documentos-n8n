"""SQLite storage for document requests, received documents and the audit log."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    transaction_id  TEXT NOT NULL UNIQUE,
    tx_date         TEXT NOT NULL,
    tx_description  TEXT NOT NULL,
    tx_amount       REAL NOT NULL,
    recipient_kind  TEXT NOT NULL,             -- fornecedor | cliente
    recipient_name  TEXT NOT NULL,
    recipient_email TEXT NOT NULL,
    subject         TEXT NOT NULL,
    body            TEXT NOT NULL,
    drafted_by      TEXT NOT NULL,             -- llm | template
    status          TEXT NOT NULL DEFAULT 'pending_approval',
                    -- pending_approval | approved | rejected | sent | answered | closed
    decided_by      TEXT,
    decided_at      TEXT,
    thread_id       TEXT,
    message_id      TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id    INTEGER NOT NULL REFERENCES requests(id),
    filename      TEXT NOT NULL,
    mime_type     TEXT NOT NULL,
    extracted     TEXT NOT NULL,     -- JSON returned by the model
    extracted_by  TEXT NOT NULL,     -- llm | regex | sample
    checks        TEXT NOT NULL,     -- JSON list of {check, ok, detail}
    score         INTEGER NOT NULL,
    reasons       TEXT NOT NULL,     -- JSON list
    status        TEXT NOT NULL DEFAULT 'proposed',   -- proposed | approved | rejected
    decided_by    TEXT,
    decided_at    TEXT,
    received_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    at      TEXT NOT NULL,
    actor   TEXT NOT NULL,
    action  TEXT NOT NULL,
    entity  TEXT NOT NULL,
    detail  TEXT
);
"""


STATUS_LOG = {"approved": "aprovado", "rejected": "rejeitado", "sent": "enviado", "answered": "respondido", "closed": "concluido"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def log(con: sqlite3.Connection, actor: str, action: str, entity: str, detail: Any = None) -> None:
    con.execute(
        "INSERT INTO audit_log (at, actor, action, entity, detail) VALUES (?, ?, ?, ?, ?)",
        (now(), actor, action, entity, json.dumps(detail, ensure_ascii=False) if detail is not None else None),
    )


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    d = dict(row)
    for key in ("extracted", "checks", "reasons"):
        if key in d and isinstance(d[key], str):
            d[key] = json.loads(d[key])
    return d


def create_request(con: sqlite3.Connection, payment: dict, recipient: dict, subject: str, body: str, drafted_by: str) -> int:
    with con:
        rid = con.execute(
            "INSERT INTO requests (transaction_id, tx_date, tx_description, tx_amount, recipient_kind, recipient_name,"
            " recipient_email, subject, body, drafted_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                payment["transaction_id"], payment["date"], payment["description"], payment["amount"],
                recipient["kind"], recipient["name"], recipient["email"], subject, body, drafted_by, now(), now(),
            ),
        ).lastrowid
        log(con, "n8n", "pedido_redigido", f"request:{rid}", {"para": recipient["email"], "por": drafted_by})
    return rid


def set_request_status(con: sqlite3.Connection, rid: int, status: str, actor: str, **fields: Any) -> None:
    sets = ["status = ?", "updated_at = ?"]
    values: list[Any] = [status, now()]
    if status in ("approved", "rejected"):
        sets += ["decided_by = ?", "decided_at = ?"]
        values += [actor, now()]
    for key, value in fields.items():
        sets.append(f"{key} = ?")
        values.append(value)
    with con:
        con.execute(f"UPDATE requests SET {', '.join(sets)} WHERE id = ?", (*values, rid))
        log(con, actor, "pedido_" + STATUS_LOG.get(status, status), f"request:{rid}", fields or None)


def add_document(con: sqlite3.Connection, rid: int, filename: str, mime: str, extracted: dict, extracted_by: str,
                 checks: list[dict], score: int, reasons: list[str]) -> int:
    with con:
        did = con.execute(
            "INSERT INTO documents (request_id, filename, mime_type, extracted, extracted_by, checks, score, reasons, received_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (rid, filename, mime, json.dumps(extracted, ensure_ascii=False), extracted_by,
             json.dumps(checks, ensure_ascii=False), score, json.dumps(reasons, ensure_ascii=False), now()),
        ).lastrowid
        con.execute("UPDATE requests SET status = 'answered', updated_at = ? WHERE id = ?", (now(), rid))
        log(con, "n8n", "documento_recebido", f"document:{did}", {"pedido": rid, "ficheiro": filename, "pontuacao": score})
    return did


def decide_document(con: sqlite3.Connection, did: int, approve: bool, actor: str) -> None:
    status = "approved" if approve else "rejected"
    with con:
        con.execute("UPDATE documents SET status = ?, decided_by = ?, decided_at = ? WHERE id = ?", (status, actor, now(), did))
        if approve:
            rid = con.execute("SELECT request_id FROM documents WHERE id = ?", (did,)).fetchone()[0]
            con.execute("UPDATE requests SET status = 'closed', updated_at = ? WHERE id = ?", (now(), rid))
        log(con, actor, "documento_" + STATUS_LOG.get(status, status), f"document:{did}")

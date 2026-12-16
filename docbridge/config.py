"""Settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings:
    db_path: str = os.getenv("DOCBRIDGE_DB", str(ROOT / "docbridge.db"))
    firm_name: str = os.getenv("FIRM_NAME", "Gabinete Exemplo Contabilidade")
    firm_signature: str = os.getenv("FIRM_SIGNATURE", "Ana Ferreira\nGabinete Exemplo Contabilidade")
    client_name: str = os.getenv("CLIENT_NAME", "Pastelaria Aurora, Lda.")
    client_nif: str = os.getenv("CLIENT_NIF", "519834020")
    client_email: str = os.getenv("CLIENT_EMAIL", "geral@pastelaria-aurora.example")
    contacts_csv: str = os.getenv("CONTACTS_CSV", str(ROOT / "samples" / "contacts.csv"))
    missing_payments_json: str = os.getenv("MISSING_PAYMENTS_JSON", str(ROOT / "samples" / "missing_payments.json"))
    api_token: str = os.getenv("DOCBRIDGE_TOKEN", "")  # if set, n8n must send it as Bearer token
    # Optional real LLM (any OpenAI-compatible endpoint, e.g. an EU-hosted one). Not needed for the demo.
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    llm_model: str = os.getenv("LLM_MODEL", "gpt-4o-mini")


settings = Settings()

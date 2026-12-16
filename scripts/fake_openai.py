"""A stand-in for the OpenAI API, used only to test the n8n workflows offline.

It answers the two calls the workflows make, logs every prompt it receives
(so the test can check that n8n filled in the expressions), and never needs a key:

  /v1/chat/completions  e-mail drafts, and invoice fields read from PDF text
                        (with the same rules docbridge uses offline)
  /v1/responses         vision call for photos: returns the sample model output

    python scripts/fake_openai.py 8099
"""

from __future__ import annotations

import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from docbridge import core  # noqa: E402

LOG = Path("/tmp/fake_openai_prompts.jsonl")
SAMPLE = ROOT / "samples" / "model_outputs" / "talao_bytefix.json"


def draft(prompt: str) -> dict:
    get = lambda label: (re.search(rf"- {label}: (.+)", prompt) or [None, ""])[1].strip()  # noqa: E731
    data, valor, desc = get("Data"), get("Valor"), get("Descrição no extrato")
    signature = get("Assinatura").replace(", ", "\n")
    return {
        "assunto": f"Fatura em falta: pagamento de {valor} a {data}",
        "corpo": (f"Bom dia,\n\nNo extrato do nosso cliente consta um pagamento de {valor}, feito a {data} "
                  f"com a descrição \"{desc}\", para o qual ainda não recebemos a fatura.\n\n"
                  f"Podem enviar-nos a fatura em PDF ou fotografia legível, em resposta a este e-mail?\n\n"
                  f"Com os melhores cumprimentos,\n{signature}"),
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, obj: dict) -> None:
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
        if self.path.endswith("/chat/completions"):
            parts: list = []
            for m in req["messages"]:
                parts += [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]
            prompt = "\n".join(p.get("text", "") for p in parts)
            user = req["messages"][-1]["content"]
            if any(p.get("type") == "image_url" for p in parts):  # docbridge's own vision call
                answer, kind = json.loads(SAMPLE.read_text(encoding="utf-8")), "vision-chat"
            elif "Extrai os dados" in prompt:
                text = prompt.split("Texto do documento:", 1)[1] if "Texto do documento:" in prompt else user
                answer, kind = core.extract_with_rules(text), "extract"
            else:
                answer, kind = draft(prompt), "draft"
            LOG.open("a").write(json.dumps({"kind": kind, "prompt": prompt}, ensure_ascii=False) + "\n")
            self._send({"id": "chatcmpl-fake", "object": "chat.completion", "created": int(time.time()),
                        "model": req.get("model", "fake"),
                        "choices": [{"index": 0, "finish_reason": "stop",
                                     "message": {"role": "assistant", "content": json.dumps(answer, ensure_ascii=False)}}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        elif self.path.endswith("/responses"):
            parts = req["input"][0]["content"]
            has_image = any(p["type"] == "input_image" and p["image_url"].startswith("data:image/") for p in parts)
            LOG.open("a").write(json.dumps({"kind": "vision", "has_image": has_image}) + "\n")
            sample = SAMPLE.read_text(encoding="utf-8")
            self._send({"id": "resp-fake", "object": "response", "status": "completed",
                        "output": [{"type": "message", "role": "assistant",
                                    "content": [{"type": "output_text", "text": sample}]}],
                        "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}})
        else:
            self.send_error(404)

    def log_message(self, *args) -> None:
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1]) if len(sys.argv) > 1 else 8099), Handler).serve_forever()

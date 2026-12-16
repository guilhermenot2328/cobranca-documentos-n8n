"""Runs the three workflows inside a real n8n, offline, and checks the result in docbridge.

What is real: n8n itself, every node's expressions, the HTTP calls to docbridge,
PDF text extraction, the LLM chain and the vision node (pointed at scripts/fake_openai.py).
What is replaced: Gmail (send and trigger) by Code nodes with the same output shape.

    N8N_BIN=/path/to/node_modules/.bin/n8n python scripts/check_workflows_in_n8n.py
"""

from __future__ import annotations

import base64
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N8N = os.environ.get("N8N_BIN", "n8n")
API, LLM = "http://127.0.0.1:8010", "http://127.0.0.1:8099/v1"
CRED_ID = "fakeOpenAiCred01"


def http(method: str, url: str, data: dict | None = None, form: bool = False):
    body, headers = None, {}
    if data is not None:
        body = urllib.parse.urlencode(data).encode() if form else json.dumps(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req) as r:  # noqa: S310 (local only)
        raw = r.read()
    return json.loads(raw) if raw.startswith((b"[", b"{")) else raw


def adapt(wf: dict, wid: str) -> dict:
    wf = copy.deepcopy(wf)
    wf["id"] = wid
    for n in wf["nodes"]:
        if n["name"] == "Configuração":
            for a in n["parameters"]["assignments"]["assignments"]:
                if a["name"] == "api_url":
                    a["value"] = API
        if "openAiApi" in n.get("credentials", {}):
            n["credentials"]["openAiApi"] = {"id": CRED_ID, "name": "Fake OpenAI"}
    # the CLI starts from the manual trigger; drop schedules
    wf["nodes"] = [n for n in wf["nodes"] if n["type"] != "n8n-nodes-base.scheduleTrigger"]
    wf["connections"] = {k: v for k, v in wf["connections"].items() if k in {n["name"] for n in wf["nodes"]}}
    return wf


def mock_node(wf: dict, name: str, js: str) -> None:
    for n in wf["nodes"]:
        if n["name"] == name:
            n.update({"type": "n8n-nodes-base.code", "typeVersion": 2, "parameters": {"jsCode": js}})
            n.pop("credentials", None)
            n.pop("webhookId", None)


def run(env: dict, path: Path, wid: str) -> str:
    subprocess.run([N8N, "import:workflow", f"--input={path}"], env=env, check=True, capture_output=True)
    res = subprocess.run([N8N, "execute", f"--id={wid}", "--rawOutput"], env=env, capture_output=True, text=True, timeout=300)
    if res.returncode != 0:
        print(res.stdout[-3000:], res.stderr[-3000:])
        raise SystemExit(f"workflow {wid} failed")
    return res.stdout


def main() -> None:
    work = Path(tempfile.mkdtemp(prefix="n8ncheck-"))
    env = {**os.environ, "N8N_USER_FOLDER": str(work), "N8N_DIAGNOSTICS_ENABLED": "false",
           "N8N_ENCRYPTION_KEY": "local-test-key", "DOCBRIDGE_DB": str(work / "docbridge.db"),
           "N8N_LOG_LEVEL": "warn"}
    Path("/tmp/fake_openai_prompts.jsonl").unlink(missing_ok=True)
    procs = [
        subprocess.Popen([sys.executable, "-m", "uvicorn", "docbridge.api:app", "--port", "8010"], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=open(Path(tempfile.gettempdir()) / "docbridge_check.log", "w")),
        subprocess.Popen([sys.executable, "scripts/fake_openai.py", "8099"], cwd=ROOT, env=env),
    ]
    try:
        time.sleep(3)
        creds = work / "creds.json"
        creds.write_text(json.dumps([{"id": CRED_ID, "name": "Fake OpenAI", "type": "openAiApi",
                                      "data": {"apiKey": "sk-test", "url": LLM, "header": False}}]))
        subprocess.run([N8N, "import:credentials", f"--input={creds}"], env=env, check=True, capture_output=True)
        wfdir = ROOT / "workflows"

        # 1 · ask for documents
        wf1 = adapt(json.loads((wfdir / "01-pedir-documentos.json").read_text()), "docbridgeTest001")
        (work / "wf1.json").write_text(json.dumps(wf1))
        run(env, work / "wf1.json", "docbridgeTest001")
        reqs = http("GET", f"{API}/api/requests")
        assert len(reqs) == 4 and all(r["status"] == "pending_approval" for r in reqs), reqs
        assert all(r["drafted_by"] == "llm" for r in reqs), "the LLM draft was not used"
        prompts = [json.loads(line) for line in Path("/tmp/fake_openai_prompts.jsonl").read_text().splitlines()]
        assert "- Valor: 184,50 €" in prompts[0]["prompt"] and "{{" not in prompts[0]["prompt"], prompts[0]["prompt"]
        print("1 · pedir documentos: 4 pedidos na fila, redigidos pelo modelo, nada enviado")

        # the accountant approves three and refuses the print shop (its invoice exists)
        for r in reqs:
            action = "reject" if "GRAFICA" in r["tx_description"] else "approve"
            http("POST", f"{API}/ui/requests/{r['id']}/{action}", {"subject": "", "body": ""}, form=True)

        # 2 · send approved
        wf2 = adapt(json.loads((wfdir / "02-enviar-aprovados.json").read_text()), "docbridgeTest002")
        mock_node(wf2, "Enviar pelo Gmail",
                  "return $input.all().map(i => ({ json: { id: 'msg-' + i.json.id, threadId: 'thread-' + i.json.id, labelIds: ['SENT'] } }));")
        (work / "wf2.json").write_text(json.dumps(wf2))
        run(env, work / "wf2.json", "docbridgeTest002")
        reqs = {r["id"]: r for r in http("GET", f"{API}/api/requests")}
        sent = [r for r in reqs.values() if r["status"] == "sent"]
        assert len(sent) == 3 and all(r["thread_id"] == f"thread-{r['id']}" for r in sent), reqs
        assert next(r for r in reqs.values() if "GRAFICA" in r["tx_description"])["status"] == "rejected"
        print("2 · enviar aprovados: 3 enviados com o threadId registado, o recusado ficou por enviar")

        # 3 · read replies (Gmail trigger replaced by a node with the same output shape)
        def thread_for(key):
            return next(f"thread-{r['id']}" for r in sent if key in r["tx_description"])

        inbox = ROOT / "samples" / "inbox"
        mails = [
            (thread_for("CANALIZACOES"), "fatura_canalizacoes_sousa.pdf", "application/pdf"),
            (thread_for("PAG SERV"), "fatura_frio_total.pdf", "application/pdf"),
            (thread_for("BYTEFIX"), "talao_bytefix.jpg", "image/jpeg"),
            ("thread-desconhecida", "fatura_canalizacoes_sousa.pdf", "application/pdf"),  # not ours: ignored
        ]
        items = [{"json": {"id": f"m{i}", "threadId": t, "subject": "Re: pedido"},
                  "binary": {"attachment_0": {"data": base64.b64encode((inbox / f).read_bytes()).decode(),
                                              "mimeType": m, "fileName": f, "fileExtension": f.rsplit(".", 1)[1]}}}
                 for i, (t, f, m) in enumerate(mails)]
        wf3 = adapt(json.loads((wfdir / "03-ler-respostas.json").read_text()), "docbridgeTest003")
        trigger = next(n for n in wf3["nodes"] if n["name"] == "Nova resposta com anexo")
        mock_node(wf3, "Nova resposta com anexo", "return " + json.dumps(items) + ";")
        wf3["nodes"].append({"parameters": {}, "id": "manual-test", "name": "Executar teste",
                             "type": "n8n-nodes-base.manualTrigger", "typeVersion": 1,
                             "position": [trigger["position"][0] - 220, trigger["position"][1]]})
        wf3["connections"]["Executar teste"] = {"main": [[{"node": "Nova resposta com anexo", "type": "main", "index": 0}]]}
        (work / "wf3.json").write_text(json.dumps(wf3))
        run(env, work / "wf3.json", "docbridgeTest003")

        import sqlite3

        con = sqlite3.connect(env["DOCBRIDGE_DB"])
        docs = con.execute("SELECT filename, score, checks FROM documents ORDER BY id").fetchall()
        assert len(docs) == 3, docs
        for filename, score, checks in docs:
            failed = [c["check"] for c in json.loads(checks) if not c["ok"]]
            print(f"3 · ler respostas: {filename:<30} pontuação {score:>3} · alertas: {', '.join(failed) or 'nenhum'}")
        vision = [p for p in (json.loads(x) for x in Path("/tmp/fake_openai_prompts.jsonl").read_text().splitlines()) if p["kind"] == "vision"]
        assert vision and vision[0]["has_image"], "the photo did not reach the vision call"
        print("\nTudo certo: os três fluxos correram num n8n real contra o docbridge.")
    finally:
        for p in procs:
            p.terminate()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()

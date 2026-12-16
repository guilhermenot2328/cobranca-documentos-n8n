import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# must happen before docbridge is imported: settings are read once
os.environ["DOCBRIDGE_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")
for var in ("LLM_API_KEY", "DOCBRIDGE_TOKEN"):
    os.environ.pop(var, None)
sys.path.insert(0, str(ROOT))

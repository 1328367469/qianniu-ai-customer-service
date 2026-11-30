import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from src.preflight import run_preflight

try:
    print(run_preflight())
except Exception as exc:
    print({"ok": False, "error": str(exc)})
    raise SystemExit(2)

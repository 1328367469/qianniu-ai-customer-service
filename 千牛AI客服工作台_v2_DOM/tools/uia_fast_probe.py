"""Bounded UIA smoke probe; never scans the Chromium accessibility tree."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))
from src.uia_adapter import QNUIAAdapter

start = time.monotonic()
try:
    a = QNUIAAdapter()
    a.refresh()
    print("UIA_WINDOW=OK")
    print(a.fast_status())
    print(f"ELAPSED={time.monotonic()-start:.2f}s")
except Exception as exc:
    print(f"UIA_PROBE_ERROR={exc}")
    print(f"ELAPSED={time.monotonic()-start:.2f}s")
    raise SystemExit(2)

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))

from src.config_paths import resolve_runtime_paths


def test_delivery_paths_are_rooted_at_current_directory(tmp_path):
    cfg = {
        "profile_dir": "F:/old/dev/data/browser_profile",
        "product_catalog": "data/product_catalog.json",
        "audit_log": "logs/audit.jsonl",
    }
    out = resolve_runtime_paths(cfg, tmp_path)
    assert out["profile_dir"] == str(tmp_path / "data" / "browser_profile")
    assert out["product_catalog"] == str(tmp_path / "data" / "product_catalog.json")
    assert out["audit_log"] == str(tmp_path / "logs" / "audit.jsonl")

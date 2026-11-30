"""将配置中的相对路径和开发机绝对路径统一到当前交付目录。"""
from pathlib import Path

PATH_KEYS = ("profile_dir", "product_catalog", "profile_store", "reply_guard", "audit_log")


def resolve_runtime_paths(cfg, root):
    root = Path(root).resolve()
    out = dict(cfg)
    for key in PATH_KEYS:
        raw = str(out.get(key, "") or "").strip()
        if not raw:
            continue
        p = Path(raw)
        if not p.is_absolute():
            out[key] = str((root / p).resolve())
            continue
        # 交付包不能沿用开发机盘符；保留 data/logs 后的相对结构。
        parts = list(p.parts)
        marker = next((m for m in ("data", "logs") if m in parts), None)
        if marker and not p.exists():
            out[key] = str((root / Path(*parts[parts.index(marker):])).resolve())
    return out

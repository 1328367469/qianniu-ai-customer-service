from pathlib import Path
from .faq import FAQStore


def load_pipe_faq(path):
    """Load the existing ``question|answer|keywords|category`` FAQ file."""
    rows = []
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("|")
        if len(parts) < 2:
            continue
        rows.append({
            "question": parts[0].strip(),
            "answer": parts[1].strip(),
            "keywords": [x.strip() for x in (parts[2] if len(parts) > 2 else "").split(",") if x.strip()],
            "category": parts[3].strip() if len(parts) > 3 else "",
        })
    return FAQStore(rows)

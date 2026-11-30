from difflib import SequenceMatcher


class FAQStore:
    def __init__(self, rows=None):
        self.rows = rows or []

    def match(self, question: str, threshold: float = 0.72):
        q = (question or "").strip()
        if not q:
            return None
        best = None
        for row in self.rows:
            score = SequenceMatcher(None, q, str(row.get("question", ""))).ratio()
            for keyword in row.get("keywords", []):
                if keyword and keyword in q:
                    score = max(score, 0.9)
            if best is None or score > best[0]:
                best = (score, row)
        return best[1].get("answer") if best and best[0] >= threshold else None

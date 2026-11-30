"""两级知识库管理：
  - FAQ 精确层：SQLite(faq.db)，常见问题→标准答案，关键词/相似度命中即回（零 LLM 成本）
  - 文档兜底层：kb.md，FAQ 未命中时整段喂给 LLM 生成
两级都支持在工作台里动态编辑、保存即热加载（文档按 mtime 缓存，改完不重启即生效）。
"""
import os
import re
import json
import sqlite3
import difflib
import time
from paths import FAQ_DB_PATH, KB_MD_PATH


def _conn():
    return sqlite3.connect(FAQ_DB_PATH)


def _init_db():
    with _conn() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS faq (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                keywords TEXT DEFAULT '',
                category TEXT DEFAULT '',
                updated_at TEXT
            )
        """)


def _bigrams(s):
    s = re.sub(r"\s+", "", s or "")
    return set(s[i:i + 2] for i in range(len(s) - 1))


def _similarity(a, b):
    A, B = _bigrams(a), _bigrams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


class KBManager:
    def __init__(self):
        _init_db()
        self._doc_mtime = 0.0
        self._doc_cache = ""

    # ---------- FAQ ----------
    def add_faq(self, question, answer, keywords="", category=""):
        with _conn() as c:
            c.execute("INSERT INTO faq(question,answer,keywords,category,updated_at) VALUES(?,?,?,?,?)",
                      (question.strip(), answer.strip(), keywords.strip(), category.strip(),
                       time.strftime("%Y-%m-%d %H:%M:%S")))

    def update_faq(self, fid, question, answer, keywords="", category=""):
        with _conn() as c:
            c.execute("UPDATE faq SET question=?,answer=?,keywords=?,category=?,updated_at=? WHERE id=?",
                      (question.strip(), answer.strip(), keywords.strip(), category.strip(),
                       time.strftime("%Y-%m-%d %H:%M:%S"), fid))

    def delete_faq(self, fid):
        with _conn() as c:
            c.execute("DELETE FROM faq WHERE id=?", (fid,))

    def clear_faqs(self):
        with _conn() as c:
            c.execute("DELETE FROM faq")

    def list_faqs(self):
        with _conn() as c:
            rows = c.execute("SELECT id,question,answer,keywords,category,updated_at FROM faq ORDER BY id").fetchall()
        return [{"id": r[0], "question": r[1], "answer": r[2],
                 "keywords": r[3], "category": r[4], "updated_at": r[5]} for r in rows]

    def get_faq(self, fid):
        with _conn() as c:
            r = c.execute("SELECT id,question,answer,keywords,category FROM faq WHERE id=?", (fid,)).fetchone()
        return {"id": r[0], "question": r[1], "answer": r[2], "keywords": r[3], "category": r[4]} if r else None

    def match_faq(self, text, threshold=0.55):
        """命中返回 (answer, score)，未命中返回 None。先关键词包含，再 bigram 相似度。"""
        if not text or not text.strip():
            return None
        t = text.strip()
        best = None
        best_score = 0.0
        for faq in self.list_faqs():
            # 1) 关键词精确包含（最高优先）
            for kw in re.split(r"[，,;；\s]+", faq.get("keywords", "")):
                if kw and kw in t:
                    return (faq["answer"], 1.0)
            # 2) 问题相似度（bigram Jaccard 与 difflib 取较大，中文短句更稳）
            sc = max(_similarity(t, faq["question"]),
                     difflib.SequenceMatcher(None, t, faq["question"]).ratio())
            if sc > best_score:
                best_score = sc
                best = faq["answer"]
        if best is not None and best_score >= threshold:
            return (best, round(best_score, 3))
        return None

    def import_faqs(self, path):
        """从 txt 导入，格式：每行 `问题|答案`（或 `问题|答案|关键词|分类`）。返回导入条数。"""
        n = 0
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("|")
                if len(parts) >= 2 and parts[0].strip() and parts[1].strip():
                    kw = parts[2] if len(parts) > 2 else ""
                    cat = parts[3] if len(parts) > 3 else ""
                    self.add_faq(parts[0], parts[1], kw, cat)
                    n += 1
        return n

    def export_faqs(self, path):
        with open(path, "w", encoding="utf-8") as f:
            for faq in self.list_faqs():
                f.write(f"{faq['question']}|{faq['answer']}|{faq['keywords']}|{faq['category']}\n")
        return len(self.list_faqs())

    # ---------- 文档兜底 ----------
    def get_document(self):
        """按 mtime 热加载 kb.md，改完不重启即读到最新。"""
        try:
            mt = os.path.getmtime(KB_MD_PATH)
        except OSError:
            return ""
        if mt != self._doc_mtime:
            with open(KB_MD_PATH, encoding="utf-8") as f:
                self._doc_cache = f.read()
            self._doc_mtime = mt
        return self._doc_cache

    def save_document(self, text):
        with open(KB_MD_PATH, "w", encoding="utf-8") as f:
            f.write(text)
        self._doc_cache = text
        self._doc_mtime = os.path.getmtime(KB_MD_PATH)

    def has_document(self):
        t = self.get_document().strip()
        return len(t) > 30 and "（请填写" not in t


# 默认知识库文档模板（首次运行时若 kb.md 不存在则写入）
KB_TEMPLATE = """# 店铺知识库（自动回复只依据这里的内容，可直接在界面里编辑，保存即生效）

[店铺]
店铺名：成都爱控电子（请核对）
主营：工业控制产品（CAN转换器、电机驱动器等）

[产品参数]
（请填写主力产品的型号、参数、价格区间）

[发货与物流]
（发货时间、快递、运费）

[售后政策]
（退换货、质保、技术支持方式）
"""


def ensure_document():
    if not os.path.exists(KB_MD_PATH):
        with open(KB_MD_PATH, "w", encoding="utf-8") as f:
            f.write(KB_TEMPLATE)

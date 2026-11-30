"""一键环境自检：依赖 / Key / 视觉模式 / 知识库 / 窗口 / 标定。"""
import importlib
from config import get_api_key, get_env
from locator import load_layout


def run_selfcheck(config, kb, find_reception_fn):
    checks = []

    for m, label in (("PIL", "图像库 Pillow"), ("win32gui", "Win32 键鼠"), ("requests", "HTTP 请求库")):
        try:
            importlib.import_module(m)
            checks.append({"name": label, "ok": True, "detail": "已安装"})
        except Exception as e:
            checks.append({"name": label, "ok": False, "detail": f"缺失：{e}"})

    key = get_api_key()
    checks.append({"name": "API Key", "ok": bool(key),
                   "detail": "已配置" if key else "未配置（可启用本地 Ollama 代替）"})

    pv = get_env("VISION_PROVIDER", "qwen-vl").strip().lower()
    if pv == "ollama":
        import urllib.request
        try:
            urllib.request.urlopen("http://localhost:11434/api/tags", timeout=2)
            checks.append({"name": "本地 Ollama 视觉", "ok": True, "detail": "服务在线"})
        except Exception:
            checks.append({"name": "本地 Ollama 视觉", "ok": False,
                           "detail": "服务未启动（运行 ollama serve，或切回云端）"})
    else:
        checks.append({"name": "视觉模式", "ok": True, "detail": f"云端 {get_env('VISION_MODEL', 'qwen-vl-plus')}"})

    faq_n = len(kb.list_faqs())
    checks.append({"name": "FAQ 知识库", "ok": faq_n > 0, "detail": f"{faq_n} 条"})
    doc_ok = kb.has_document()
    checks.append({"name": "文档知识库 kb.md", "ok": doc_ok,
                   "detail": "已填写" if doc_ok else "未填写（未填则转人工）"})

    h = find_reception_fn()
    checks.append({"name": "千牛接待中心窗口", "ok": h is not None,
                   "detail": "已找到" if h else "未找到（请登录并打开接待中心）"})

    layout_ok = load_layout() is not None
    checks.append({"name": "坐标标定 layout.json", "ok": layout_ok,
                   "detail": "已标定" if layout_ok else "未标定（首次运行自动生成）"})

    return checks

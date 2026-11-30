"""路径常量。统一管理数据/日志目录，兼容开发态与 PyInstaller 打包态。

- 开发态：BASE_DIR = 项目根目录（app/ 的上一级）
- 打包态：BASE_DIR = exe 所在目录（数据放 exe 旁，方便客户找到编辑）
"""
import os
import sys


def _base_dir():
    if getattr(sys, "frozen", False):  # PyInstaller 打包后
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = _base_dir()
DATA_DIR = os.path.join(BASE_DIR, "data")
LOG_DIR = os.path.join(BASE_DIR, "logs")

CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
FAQ_DB_PATH = os.path.join(DATA_DIR, "faq.db")
KB_MD_PATH = os.path.join(DATA_DIR, "kb.md")
LAYOUT_PATH = os.path.join(DATA_DIR, "layout.json")
ENV_PATH = os.path.join(DATA_DIR, "qn.env")
AUDIT_DB_PATH = os.path.join(DATA_DIR, "audit.db")


def ensure_dirs():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)


ensure_dirs()

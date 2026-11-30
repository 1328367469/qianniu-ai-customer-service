"""本地密钥加载器：从 qn.env 读取 DASHSCOPE_API_KEY 注入环境变量（不写进代码）。"""
import os

from paths import ENV_PATH


def load_env(path=None):
    p = path or ENV_PATH
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    return os.environ.get("DASHSCOPE_API_KEY", "")


# 导入本模块即自动加载，确保 vision_client / phase3 都能拿到 Key
load_env()

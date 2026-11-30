"""v2 一键运行入口：千牛 UIA + 视觉历史读取 + FAQ 服务。"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "app"))

from .faq_loader import load_pipe_faq
from .preflight import run_preflight
from .service import QNService
from .uia_adapter import QNUIAAdapter
from .vision_history import VisionHistoryReader
from .config_paths import resolve_runtime_paths


def load_env_file(path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


def main():
    cfg = resolve_runtime_paths(json.loads((ROOT / "data" / "v2_config.json").read_text(encoding="utf-8")), ROOT)
    load_env_file(ROOT / "data" / "qn.env")
    adapter = QNUIAAdapter()
    print("PREFLIGHT", run_preflight(adapter))
    faq = load_pipe_faq(ROOT / "data" / "爱控电子FAQ.txt")
    from app.vision_client import VisionClient
    from .llm_client import DeepSeekReplyClient
    from .erp_client import ERPClient
    provider = cfg.get("vision_provider") or os.environ.get("VISION_PROVIDER", "")
    if not provider or provider == "assistant":
        raise RuntimeError("VISION-001: 未配置视觉历史读取后端，已安全停止（不发送）")
    client = VisionClient(provider=provider, model=os.environ.get("VISION_MODEL"))
    client.request_timeout = int(cfg.get("vision_timeout_seconds", 8))
    reader = VisionHistoryReader(adapter._handle(), client,
                                 capture_dir=ROOT / "logs" / "captures",
                                 timeout=client.request_timeout,
                                 activate=adapter._activate_window)
    llm = DeepSeekReplyClient(
        base_url=cfg.get("deepseek_base_url"),
        model=cfg.get("deepseek_model"),
        api_key=cfg.get("deepseek_api_key") or os.environ.get("DEEPSEEK_API_KEY", ""),
        timeout=cfg.get("model_timeout_seconds", 8),
    )
    erp = ERPClient(cfg.get("erp_base_url", ""), cfg.get("erp_api_token") or os.environ.get("ERP_API_TOKEN", ""),
                    cfg.get("erp_timeout_seconds", 3), cfg.get("erp_lookup_path", "/customer/lookup"),
                    cfg.get("erp_customer_param", "nickname"))
    service = QNService(adapter, faq, cfg, model=llm, erp=erp)
    print("SERVICE_RUNNING provider=", provider)
    service.run_forever(reader)


if __name__ == "__main__":
    main()

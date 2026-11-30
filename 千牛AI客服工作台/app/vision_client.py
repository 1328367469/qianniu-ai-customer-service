"""
多模态视觉理解客户端（阶段一~三复用）
支持 provider:
  - assistant : 无 API Key 时的降级模式，仅保存图片，由外部助手/人工核对
  - qwen-vl   : 阿里云百炼 DashScope (DASHSCOPE_API_KEY)，默认可用 qwen-vl-plus
  - gpt-4o    : OpenAI (OPENAI_API_KEY)
  - claude    : Anthropic (ANTHROPIC_API_KEY)
  - ollama    : 本地 Ollama（OpenAI 兼容接口，零成本）→ 降本方案，需先 `ollama pull qwen2.5-vl:3b`
通过环境变量 VISION_PROVIDER / 对应 KEY 切换，无需改代码。
"""
import os
import base64
import json
import requests

# 自动从本地 qn.env 载入密钥（不写进代码）
try:
    from qn_config import load_env
    load_env()
except Exception:
    pass


class VisionClient:
    def __init__(self, provider=None, api_key=None, model=None):
        self.provider = (provider or os.environ.get("VISION_PROVIDER", "assistant")).strip().lower()
        self.api_key = api_key or os.environ.get(self._key_env(self.provider), "")
        self.model = model or self._default_model(self.provider)

    @staticmethod
    def _key_env(p):
        return {
            "qwen-vl": "DASHSCOPE_API_KEY",
            "gpt-4o": "OPENAI_API_KEY",
            "claude": "ANTHROPIC_API_KEY",
            "ollama": "OLLAMA_API_KEY",
        }.get(p, "")

    @staticmethod
    def _default_model(p):
        return {
            "qwen-vl": "qwen-vl-plus",
            "gpt-4o": "gpt-4o-2024-08-06",
            "claude": "claude-3-5-sonnet-20241022",
            "ollama": "qwen2.5-vl:3b",
        }.get(p, "")

    def analyze(self, image_path, prompt):
        """返回模型文本（通常是 JSON 字符串）。无 Key 时抛 RuntimeError 并附带图片路径。"""
        # ollama 为本地模型，无需任何密钥；其余 provider 必须有 Key
        if self.provider == "assistant" or (self.provider != "ollama" and not self.api_key):
            raise RuntimeError("NO_API_KEY:assistant_mode:" + image_path)
        b64 = self._b64(image_path)
        if self.provider == "qwen-vl":
            return self._call_qwen(b64, prompt)
        if self.provider == "gpt-4o":
            return self._call_gpt(b64, prompt)
        if self.provider == "claude":
            return self._call_claude(b64, prompt)
        if self.provider == "ollama":
            return self._call_ollama(b64, prompt)
        raise ValueError("unknown provider: " + self.provider)

    @staticmethod
    def _b64(p):
        with open(p, "rb") as f:
            return base64.b64encode(f.read()).decode()

    def _call_qwen(self, b64, prompt):
        # 新版百炼 Key（sk-ws-）需走 OpenAI 兼容接口；旧 multimodal-generation 接口返回 403
        url = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
                {"type": "text", "text": prompt},
            ]}],
        }
        r = requests.post(url, headers=headers, json=body,
                          timeout=getattr(self, "request_timeout", 30))
        if not r.ok:
            raise RuntimeError(f"DASHSCOPE_HTTP_{r.status_code}: {r.text[:300]}")
        return r.json()["choices"][0]["message"]["content"]

    def _call_ollama(self, b64, prompt):
        # 本地 Ollama（OpenAI 兼容接口），用于零成本视觉检测（降本方案）。
        # 需先在本机 `ollama pull qwen2.5-vl:3b` 并运行 `ollama serve`（默认 11434）。
        base = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1").rstrip("/")
        url = base + "/chat/completions"
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
                {"type": "text", "text": prompt},
            ]}],
            "stream": False,
        }
        try:
            r = requests.post(url, json=body,
                              timeout=getattr(self, "request_timeout", 45))
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except Exception as e:
            raise RuntimeError(f"OLLAMA_CALL_FAIL:{base} model={self.model} -> {e}")

    def _call_gpt(self, b64, prompt):
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        body = {
            "model": self.model,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}},
            ]}],
            "response_format": {"type": "json_object"},
        }
        r = requests.post(url, headers=headers, json=body,
                          timeout=getattr(self, "request_timeout", 30))
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]

    def _call_claude(self, b64, prompt):
        url = "https://api.anthropic.com/v1/messages"
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
        body = {
            "model": self.model,
            "max_tokens": 1500,
            "messages": [{"role": "user", "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}},
                {"type": "text", "text": prompt},
            ]}],
        }
        r = requests.post(url, headers=headers, json=body,
                          timeout=getattr(self, "request_timeout", 30))
        r.raise_for_status()
        return r.json()["content"][0]["text"]


def parse_json_text(text):
    """从模型返回里尽量抠出 JSON（兼容 ```json 包裹）。"""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1]
        if text.lower().startswith("json"):
            text = text[4:]
    try:
        return json.loads(text)
    except Exception:
        s = text.find("{")
        e = text.rfind("}")
        if s != -1 and e != -1:
            return json.loads(text[s:e + 1])
        raise

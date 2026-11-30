"""Optional DeepSeek/OpenAI-compatible reply client.

FAQ matching remains the zero-cost fast path. This client is only called for
questions that do not match the local knowledge base and only when a key is
present; otherwise the engine uses its safe handoff reply.
"""
import os
import requests


class DeepSeekReplyClient:
    def __init__(self, base_url=None, model=None, api_key=None, timeout=8):
        self.base_url = (base_url or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")).rstrip("/")
        self.model = model or os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        self.timeout = float(timeout)

    def __call__(self, question, context, timeout=None):
        if not self.api_key:
            return ""
        # 限制每条 OCR/网页文本长度，避免商品页原文把模型上下文撑大，
        # 导致延迟、截断或模型忽略最新买家问题。
        items = []
        for m in (context or [])[-10:]:
            text = (m.text or "").strip()
            if len(text) > 1200:
                text = text[:1200] + "…"
            items.append(f"{m.timestamp or '-'} | {'买家' if m.side == 'customer' else '店铺' if m.side == 'shop' else '系统'}: {text}")
        history = "\n".join(items)
        prompt = (
            "你是淘宝店铺客服。请先阅读完整上下文，判断买家当前真正未解决的问题，"
            "不要机械重复已经回答过的内容；如果买家连续提出多个问题，逐项回答。"
            "仅根据给定对话和知识库回答，不要编造库存、价格或承诺；"
            "如果上下文包含商品链接信息，先提取其中已有的商品标题、商品ID、实时价格、分类和参数，"
            "已有信息足够时必须直接回答，不得让客户重复发送型号或截图；"
            "只有上下文完全没有可用商品信息时，才礼貌请求补充型号、截图或关键参数。"
            "无法确认时请明确说正在核对，回复简洁自然。只输出最终发给买家的话术，不要输出分析过程。\n"
            f"历史对话：\n{history}\n当前买家问题：{question}"
        )
        body = {"model": self.model, "messages": [
            {"role": "system", "content": "你是严谨的中文电商客服。"},
            {"role": "user", "content": prompt},
        ], "temperature": 0.2, "max_tokens": 300}
        r = requests.post(self.base_url + "/v1/chat/completions",
                          headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                          json=body, timeout=float(timeout or self.timeout))
        if not r.ok:
            raise RuntimeError(f"DEEPSEEK_HTTP_{r.status_code}: {r.text[:200]}")
        return (r.json().get("choices", [{}])[0].get("message", {}).get("content") or "").strip()

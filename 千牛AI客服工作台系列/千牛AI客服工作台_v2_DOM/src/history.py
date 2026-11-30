"""历史消息方向判定与轻量意图摘要。

输入来自 UIA/OCR 适配层的结构化消息，不直接猜测气泡文本。核心安全规则：
只有最后一条有效消息属于买家时才允许触发回复；店铺/机器人自己的消息永远不触发。
"""
from dataclasses import dataclass
from .models import ChatMessage

CUSTOMER = {"customer", "buyer", "client", "buyer_message", "left", "买家", "客户", "买方", "左侧"}
SHOP = {"shop", "seller", "seller_message", "merchant", "agent", "service", "right", "卖家", "商家", "店主", "店铺", "客服", "机器人", "右侧"}
PRODUCT_MARKERS = ("http://", "https://", "商品", "宝贝", "链接", "型号", "参数", "规格", "¥", "￥", "月销", "图片", "截图")


def normalize_side(value):
    value = str(value or "").strip().lower()
    if value in CUSTOMER:
        return "customer"
    if value in SHOP:
        return "shop"
    if value in {"system", "系统"}:
        return "system"
    return "unknown"


@dataclass
class HistoryDigest:
    messages: list[ChatMessage]
    latest: ChatMessage | None
    latest_buyer_question: str
    intent: str

    @property
    def should_reply(self):
        # Do not blindly gate on the absolute last bubble. A buyer question
        # can remain unresolved after a short shop acknowledgement.
        if not self.latest_buyer_question:
            return False
        if self.latest and self.latest.side == "customer":
            return True
        buyer_idx = max((i for i, m in enumerate(self.messages)
                         if m.side == "customer"), default=-1)
        if buyer_idx < 0:
            return False
        shop_after = [m.text for m in self.messages[buyer_idx + 1:] if m.side == "shop"]
        return not shop_after or not reply_resolves_question(self.latest_buyer_question, shop_after[-1])


def reply_resolves_question(question, reply):
    """Conservative local check; model/ERP can still improve the answer."""
    q, a = (question or "").strip(), (reply or "").strip()
    if not a or len(a) < 4:
        return False
    if any(x in a for x in ("已收到", "正在为您核对", "请稍候", "稍等")):
        return False
    # 商品卡片/链接不能被普通寒暄或泛泛的服务话术标记为已解决。
    # 必须至少出现商品事实词；带价格/数量/型号的问题还要有对应证据。
    if any(x in q for x in PRODUCT_MARKERS):
        if not any(x in a for x in ("商品", "宝贝", "型号", "参数", "规格", "价格", "库存", "现货", "发货", "元")):
            return False
        if any(x in q for x in ("http://", "https://", "链接", "商品卡片", "图片")):
            if not any(x in a for x in ("型号", "参数", "规格", "价格", "库存", "现货", "发货", "元")):
                return False
        if any(x in q for x in ("价格", "多少钱", "库存", "有货", "多少", "参数", "规格", "型号")):
            if not any(x in a for x in ("价格", "元", "库存", "现货", "型号", "参数", "规格", "发货")):
                return False
    if any(x in q for x in ("多少", "具体数量", "库存")) and any(x in q for x in ("多少", "具体")):
        # An exact quantity question is not fully resolved by a generic
        # “现货充足” statement unless a number is supplied.
        if not any(ch.isdigit() for ch in a) and "数量" not in a:
            return False
    return True


def summarize_intent(text):
    text = text or ""
    rules = (
        ("库存/可售数量", ("库存", "有货", "多少")),
        ("价格/优惠", ("价格", "多少钱", "优惠", "便宜")),
        ("发货/时效", ("发货", "多久", "几天", "到货")),
        ("产品兼容性", ("兼容", "适配", "能不能用", "支持")),
        ("售后/退换", ("售后", "退货", "换货", "坏了")),
    )
    for name, words in rules:
        if any(w in text for w in words):
            return name
    return "一般咨询"


def digest_history(messages, max_messages=10):
    normalized = []
    for i, item in enumerate(messages or []):
        if isinstance(item, ChatMessage):
            msg = item
        elif isinstance(item, dict):
            msg = ChatMessage(str(item.get("message_id", i)), str(item.get("customer_id", "")),
                              normalize_side(item.get("side")), str(item.get("text", "")).strip(),
                              str(item.get("timestamp", "")))
        else:
            continue
        side = normalize_side(msg.side)
        text = (msg.text or "").strip()
        if text and side != "unknown":
            msg.side = side
            msg.text = text
            normalized.append(msg)
    window = normalized[-max_messages:]
    latest = next((m for m in reversed(window) if m.side in {"customer", "shop"}), None)
    latest_buyer = next((m for m in reversed(window) if m.side == "customer"), None)
    question = latest_buyer.text if latest_buyer else ""
    return HistoryDigest(window, latest, question, summarize_intent(question))

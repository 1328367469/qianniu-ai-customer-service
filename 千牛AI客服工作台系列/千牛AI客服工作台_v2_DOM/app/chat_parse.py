"""聊天消息解析：从视觉模型返回的结构化消息里，只挑出【客户侧】的最后一条发言。

为什么单独一个模块：
  - 纯函数、零依赖（不 import win32/PIL），可以直接写单元测试做回归；
  - 识别规则集中一处，后续调 prompt 或加规则不用翻 monitor.py。

背景 Bug（2026-09-24）：
  人工客服在千牛里回复了客户「有什么需要」，视觉模型把这条【店铺侧】消息
  当成了客户提问去生成回复，导致机器人把欢迎语又发了一遍。
  根因：旧提示词只说"客户最后一条提问"，没有布局说明、没有发送方约束，
  模型看到聊天区最后一条文本就直接返回。

千牛聊天区布局（也是提示词的依据）：
  - 客户消息：气泡靠【左】，白底，头像在气泡左侧；
  - 店铺消息（人工客服 / 机器人小艾 / 系统自动回复）：气泡靠【右】，
    彩底，头像在气泡右侧，上方常带「成都爱控电子小艾」店铺名；
  - 系统消息：居中一行灰色小字（时间、邀请评价等）。
"""

# 客户侧的合法取值（模型可能返回的各种写法都归一化到这里）
CUSTOMER_SIDES = {"customer", "client", "buyer", "left", "客户", "买家", "顾客", "左", "左侧"}
# 店铺/系统侧（一律排除）
SHOP_SIDES = {"shop", "seller", "agent", "service", "right", "store",
              "客服", "店铺", "商家", "小艾", "机器人", "人工", "系统", "右", "右侧"}


def _norm_side(side):
    s = str(side or "").strip().lower()
    if s in CUSTOMER_SIDES:
        return "customer"
    if s in SHOP_SIDES:
        return "shop"
    return "unknown"


def customer_messages(data, exclude_substrings=None):
    """按时间顺序返回所有客户侧消息文本（只保留非空、非标题栏杂质的）。

    exclude_substrings：需要排除的关键词列表。传客户昵称可过滤聊天窗口
    顶部标题栏（标题栏=昵称+商品标题，视觉模型常把它误当成一条客户消息，
    2026-09-24 实测「李涛lt99 CAN转换器偏好」被当问题）；"系统预估" 等
    系统栏文案同理。
    """
    if not isinstance(data, dict):
        return []
    excludes = [e for e in (exclude_substrings or []) if e]

    def _is_junk(text):
        if not text:
            return True
        low = text.lower()
        for e in excludes:
            if e and str(e).lower() in low:
                return True
        return False

    out = []
    for msg in data.get("messages") or []:
        if not isinstance(msg, dict):
            continue
        if _norm_side(msg.get("side")) != "customer":
            continue
        text = str(msg.get("text") or "").strip()
        if _is_junk(text):
            continue
        out.append(text)
    return out


def pick_customer_question(data):
    """从视觉模型返回的消息列表里取【最后一条客户侧发言】。

    data 兼容两种格式：
      - 新格式：{"messages": [{"side": "customer|shop|system", "text": "..."}, ...]}
        （按时间先后排序，vision_read 的提示词要求这样返回）
      - 旧格式：{"last_question": "..."}（历史兼容，直接透传）

    边界规则：
      1. 只认 side 归一化后 == customer 的消息；shop/system/unknown 一律排除
         （unknown 宁可漏不可错——把客服消息当客户提问的代价远大于漏答一条）；
      2. 空文本 / 纯空白 / 标题栏杂质（见 customer_messages）跳过；
      3. 客户与客服连续交替发言时，取时间上最后一条客户消息；
      4. 找不到客户侧消息返回 ""（调用方据此跳过本轮，不生成回复）。
    """
    if not isinstance(data, dict):
        return ""
    # 旧格式兼容
    if "messages" not in data:
        q = str(data.get("last_question") or "").strip()
        return q
    msgs = customer_messages(data)
    return msgs[-1] if msgs else ""


def latest_unanswered_customer_question(data, exclude_substrings=None):
    """只在聊天记录的最后一条有效会话消息是买家时，返回该问题。

    这条规则用于监控重启/列表状态延迟场景：历史中可能仍有待回复标记，
    但最后实际消息已经是店铺侧回复。此时若再从历史里找最后一条买家消息，
    就会造成重复发送。系统提示可以忽略；店铺侧或未知侧作为最后有效消息时
    一律返回空（宁可漏答，也不能重复答）。
    """
    if not isinstance(data, dict):
        return ""
    if "messages" not in data:  # 历史返回格式没有侧别，只能兼容旧行为
        return str(data.get("last_question") or "").strip()
    excludes = [str(x).lower() for x in (exclude_substrings or []) if x]
    for msg in reversed(data.get("messages") or []):
        if not isinstance(msg, dict):
            continue
        text = str(msg.get("text") or "").strip()
        if not text:
            continue
        if any(x in text.lower() for x in excludes):
            continue
        side = _norm_side(msg.get("side"))
        if side == "shop":
            return ""
        if side == "customer":
            return text
        # system / unknown: 不把它当答复，但也不作为可安全发送的依据
        if side == "unknown":
            return ""
    return ""

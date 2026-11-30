"""回归测试：聊天识别只取客户侧消息（chat_parse.pick_customer_question）。

背景 Bug：人工客服回复「有什么需要」被当成客户提问，机器人又答了一遍。
本测试断言：识别对象（发送方）与识别结果（取到的文本）均正确。

运行：D:/python/python.exe tools/test_chat_parse.py
"""
import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
from chat_parse import pick_customer_question, latest_unanswered_customer_question  # noqa: E402

FAILED = []


def check(name, got, want):
    ok = got == want
    print(f"{'PASS' if ok else 'FAIL'}  {name}: got={got!r} want={want!r}")
    if not ok:
        FAILED.append(name)


# ---------- 用例 1：核心 Bug 场景 ----------
# 客户发「你好」，人工客服回了「亲，你好」「有什么需要」——
# 旧逻辑把最后一条「有什么需要」当问题；必须取客户侧的「你好」
check("bug复现-人工回复在最后",
      pick_customer_question({"messages": [
          {"side": "customer", "text": "你好"},
          {"side": "shop", "text": "亲，你好"},
          {"side": "shop", "text": "有什么需要"},
      ]}), "你好")
check("最后是店铺回复-绝不重复发送",
      latest_unanswered_customer_question({"messages": [
          {"side": "customer", "text": "想看看优惠"},
          {"side": "shop", "text": "当前活动以页面为准"},
      ]}), "")
check("最后是买家新追问-允许处理",
      latest_unanswered_customer_question({"messages": [
          {"side": "customer", "text": "想看看优惠"},
          {"side": "shop", "text": "当前活动以页面为准"},
          {"side": "customer", "text": "还有券吗"},
      ]}), "还有券吗")

# ---------- 用例 2：客户与客服连续交替发言 ----------
check("交替发言-取最后一条客户消息",
      pick_customer_question({"messages": [
          {"side": "customer", "text": "CAN转换器有货吗"},
          {"side": "shop", "text": "有现货"},
          {"side": "customer", "text": "多少钱"},
          {"side": "shop", "text": "240元"},
          {"side": "customer", "text": "能便宜点吗"},
      ]}), "能便宜点吗")

# ---------- 用例 3：客户首句寒暄 ----------
check("首句寒暄-取你好",
      pick_customer_question({"messages": [
          {"side": "customer", "text": "你好"},
      ]}), "你好")

# ---------- 用例 4：人工介入后客户继续对话 ----------
check("人工介入后客户继续问",
      pick_customer_question({"messages": [
          {"side": "customer", "text": "你好"},
          {"side": "shop", "text": "您好，人工客服为您服务"},
          {"side": "customer", "text": "发票能开专票吗"},
      ]}), "发票能开专票吗")

# ---------- 用例 5：系统消息混在其中 ----------
check("系统消息被排除",
      pick_customer_question({"messages": [
          {"side": "customer", "text": "在吗"},
          {"side": "system", "text": "2026-9-24 11:53:08"},
          {"side": "shop", "text": "邀请您评价本次服务"},
      ]}), "在吗")

# ---------- 用例 6：只有店铺/系统消息，没有客户发言 ----------
check("无客户消息-返回空",
      pick_customer_question({"messages": [
          {"side": "shop", "text": "有什么需要"},
          {"side": "system", "text": "欢迎光临"},
      ]}), "")

# ---------- 用例 7：模型用 left/right/买家/客服 等别名 ----------
check("别名-left/right",
      pick_customer_question({"messages": [
          {"side": "left", "text": "发货时间"},
          {"side": "right", "text": "当天18点前下单当天发"},
      ]}), "发货时间")
check("别名-买家/客服",
      pick_customer_question({"messages": [
          {"side": "买家", "text": "质保几年"},
          {"side": "客服", "text": "一年"},
      ]}), "质保几年")

# ---------- 用例 8：未知发送方宁可漏不可错 ----------
check("unknown发送方-排除",
      pick_customer_question({"messages": [
          {"side": "customer", "text": "在吗"},
          {"side": "unknown", "text": "猜猜这是谁说的"},
      ]}), "在吗")

# ---------- 用例 9：空文本 / 缺字段 ----------
check("空文本跳过",
      pick_customer_question({"messages": [
          {"side": "customer", "text": "  "},
          {"side": "customer", "text": "还在吗"},
          {"side": "customer"},
      ]}), "还在吗")

# ---------- 用例 10：旧格式兼容（last_question 直传） ----------
check("旧格式-last_question",
      pick_customer_question({"last_question": "多久发货"}), "多久发货")

# ---------- 用例 11：异常输入 ----------
check("空dict", pick_customer_question({}), "")
check("None", pick_customer_question(None), "")
check("messages非列表", pick_customer_question({"messages": "垃圾数据"}), "")

print()
if FAILED:
    print(f"结果：{len(FAILED)} 个用例失败 -> {FAILED}")
    sys.exit(1)
print("结果：全部通过")

# ================= 第二批：冷静期新消息判定 + 标题栏过滤（2026-09-24 12:30） =================
print("---- 第二批 ----")
from chat_parse import customer_messages  # noqa: E402


def case2(name, got, want):
    check(name, got, want)


# 用例 12：冷静期复查——客户发新消息后，消息列表应能取到新文本
case2("新消息-文本变化",
      customer_messages({"messages": [
          {"side": "customer", "text": "你好"},
          {"side": "shop", "text": "您好，请问有什么可以帮您？"},
          {"side": "customer", "text": "CAN转换器多少钱"},
      ]}), ["你好", "CAN转换器多少钱"])

# 用例 13：聊天窗口标题栏被视觉模型误当成客户消息 → 按昵称过滤
case2("标题栏-含客户昵称被过滤",
      customer_messages({"messages": [
          {"side": "customer", "text": "李涛lt99 CAN转换器偏好"},
          {"side": "customer", "text": "发货时间"},
      ]}, exclude_substrings=["李涛lt99", "系统预估"]),
      ["发货时间"])

# 用例 14：系统预估提示条被误读 → 过滤
case2("系统预估条-被过滤",
      customer_messages({"messages": [
          {"side": "customer", "text": "偏好USB转CAN适配器 系统预估用户对USB转CAN转换器感兴趣"},
          {"side": "customer", "text": "在吗"},
      ]}, exclude_substrings=["李涛lt99", "系统预估"]),
      ["在吗"])

# 用例 15：过滤后一条不剩 → 空列表（触发跳过逻辑）
case2("过滤后为空",
      customer_messages({"messages": [
          {"side": "customer", "text": "李涛lt99 CAN转换器偏好"},
      ]}, exclude_substrings=["李涛lt99", "系统预估"]),
      [])

# 用例 16：正常消息不受过滤影响（不含昵称/系统预估）
case2("正常消息保留",
      customer_messages({"messages": [
          {"side": "customer", "text": "你好"},
          {"side": "shop", "text": "在的"},
      ]}, exclude_substrings=["李涛lt99", "系统预估"]),
      ["你好"])

# 用例 17：旧格式在 customer_messages 下安全返回空
case2("旧格式-空", customer_messages({"last_question": "多久发货"}), [])

print()
if FAILED:
    print(f"结果：{len(FAILED)} 个用例失败 -> {FAILED}")
    sys.exit(1)
print("结果：全部通过")

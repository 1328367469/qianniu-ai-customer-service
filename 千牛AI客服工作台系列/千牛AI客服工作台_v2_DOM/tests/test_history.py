import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))

from src.history import digest_history, normalize_side
from src.engine import Engine
from src.faq import FAQStore


def test_shop_last_effective_answer_does_not_reply_again():
    d = digest_history([
        {"side": "customer", "text": "你们支持哪些电压"},
        {"side": "shop", "text": "支持12V、24V和48V等常见电压，具体以型号参数为准"},
    ])
    assert d.latest.side == "shop"
    assert d.should_reply is False


def test_shop_acknowledgement_does_not_block_unresolved_buyer_question():
    d = digest_history([
        {"side": "customer", "text": "具体有多少库存呢"},
        {"side": "shop", "text": "已收到，正在核对"},
    ])
    assert d.latest_buyer_question == "具体有多少库存呢"
    assert d.should_reply is True


def test_buyer_last_extracts_question_and_intent():
    d = digest_history([
        {"side": "customer", "text": "你好"},
        {"side": "shop", "text": "您好"},
        {"side": "buyer", "text": "这个产品支持CAN转换器吗"},
    ])
    assert d.should_reply is True
    assert d.latest_buyer_question == "这个产品支持CAN转换器吗"
    assert d.intent == "产品兼容性"


def test_engine_history_gate_does_not_repeat_shop_reply():
    class A:
        def fill_composer(self, text): return True
        def click_send(self): raise AssertionError("must not send")
        def verify_sent(self, text, timeout): return False
    e = Engine(A(), FAQStore([]), config={})
    assert e.handle_history("李涛lt99", [
        {"side": "customer", "text": "库存"},
        {"side": "shop", "text": "现货充足"},
    ]) is False


def test_direction_aliases_are_normalized():
    assert normalize_side("seller_message") == "shop"
    assert normalize_side("卖家") == "shop"
    assert normalize_side("buyer_message") == "customer"


def test_product_card_is_not_resolved_by_generic_shop_text():
    d = digest_history([
        {"side": "customer", "text": "商品卡片 USB转CAN转换器 ¥240 https://h5.m.taobao.com/item"},
        {"side": "shop", "text": "您好，请问有什么可以帮您？"},
    ])
    assert d.should_reply is True

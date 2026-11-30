import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parents[1]))

from src.service import QNService
from src.faq_loader import load_pipe_faq


class Adapter:
    def __init__(self): self.sent = []
    def current_customer(self): return "李涛lt99"
    def fill_composer(self, text): self.sent.append(("fill", text)); return True
    def click_send(self): self.sent.append(("click",)); return True
    def verify_sent(self, text, timeout): self.sent.append(("verify", text)); return True


def test_service_skips_shop_last_and_sends_buyer_once(tmp_path):
    a = Adapter()
    faq = load_pipe_faq(Path(__file__).parents[1] / "data" / "爱控电子FAQ.txt")
    s = QNService(a, faq, {"audit_log": str(tmp_path / "audit.jsonl")})
    history = [{"side": "customer", "text": "有货吗"}, {"side": "shop", "text": "主力型号现货充足，付款后当天或次日发货"}]
    assert s.process_history("李涛lt99", history) is False
    history = [{"side": "customer", "text": "有货吗"}]
    assert s.process_history("李涛lt99", history) is True
    assert s.process_history("李涛lt99", history) is False
    assert any(x[0] == "click" for x in a.sent)


def test_same_question_is_suppressed_when_history_signature_changes(tmp_path):
    a = Adapter()
    faq = load_pipe_faq(Path(__file__).parents[1] / "data" / "爱控电子FAQ.txt")
    cfg = {"audit_log": str(tmp_path / "audit.jsonl"), "reply_guard": str(tmp_path / "guard.json")}
    s = QNService(a, faq, cfg)
    assert s.process_history("buyer", [{"side": "customer", "text": "有货吗"}]) is True
    # OCR/vision may add or alter a shop bubble, but it is still the same buyer question.
    assert s.process_history("buyer", [
        {"side": "customer", "text": "有货吗"},
        {"side": "shop", "text": "正在核对"},
    ]) is False

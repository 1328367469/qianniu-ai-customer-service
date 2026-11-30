"""网页 DOM 客服状态机。

BrowserAdapter 负责页面读写；Engine 负责 30 秒 SLA、FAQ/模型和不可切换锁。
"""
from time import monotonic
from .models import ReplyJob, SessionState
from .history import digest_history


DEFAULT_SAFE_REPLY = "您好，已收到您的问题，正在为您核对相关信息，请您稍候，我们会尽快为您回复。"


class Engine:
    def __init__(self, adapter, faq, model=None, config=None, log=print):
        self.adapter = adapter
        self.faq = faq
        self.model = model
        self.config = config or {}
        self.log = log
        self.locked_customer = None

    def _deadline(self, job):
        if job.elapsed >= float(self.config.get("hard_timeout_seconds", 30)):
            job.state = SessionState.FAILED_LOCKED
            job.error_code = "SLA-001"
            self.log(f"[{job.customer_id}] SLA-001 超过30秒，保持当前会话锁定")
            return True
        return False

    def build_reply(self, job):
        answer = self.faq.match(job.question)
        has_erp = any(getattr(m, "message_id", "") == "erp" for m in job.context)
        has_product = any(getattr(m, "message_id", "") == "product" for m in job.context)
        # FAQ remains the factual baseline. Optional polishing or live ERP
        # data lets the model turn it into a contextual natural-language reply.
        polish = str(self.config.get("polish_faq", False)).lower() in ("1", "true", "yes", "on")
        if answer and self.model and (polish or has_erp or has_product):
            try:
                polished = self.model(job.question, job.context,
                                      float(self.config.get("model_timeout_seconds", 8)))
                if polished:
                    answer = polished
                    self.log(f"[{job.customer_id}] ANSWER faq+model")
            except Exception as exc:
                self.log(f"[{job.customer_id}] LLM-001 FAQ润色失败，使用标准答案: {exc}")
        if answer:
            job.reply = answer
            job.state = SessionState.ANSWER_READY
            if not (self.model and (polish or has_erp or has_product)):
                self.log(f"[{job.customer_id}] ANSWER faq")
            return True
        if self.model:
            try:
                answer = self.model(job.question, job.context,
                                    float(self.config.get("model_timeout_seconds", 8)))
            except Exception as exc:
                # A model outage must never leave the buyer without a reply.
                self.log(f"[{job.customer_id}] LLM-001 模型不可用，发送即时兜底回复: {exc}")
                answer = ""
        if not answer:
            # Never allow an empty reply or a silent human-handoff path.
            answer = (self.config.get("fallback_reply")
                      or self.config.get("handoff_reply")
                      or DEFAULT_SAFE_REPLY).strip()
        if not answer:
            answer = DEFAULT_SAFE_REPLY
        job.reply = answer
        job.state = SessionState.ANSWER_READY
        self.log(f"[{job.customer_id}] ANSWER fallback/model")
        return bool(answer)

    def handle(self, job):
        self.locked_customer = job.customer_id
        self.log(f"[{job.customer_id}] QUESTION: {job.question}")
        try:
            if self._deadline(job) or not self.build_reply(job) or self._deadline(job):
                return False
            job.state = SessionState.FILLING
            if not self.adapter.fill_composer(job.reply):
                job.state = SessionState.FAILED_LOCKED
                job.error_code = "DOM-FILL-001"
                self.log(f"[{job.customer_id}] DOM-FILL-001 输入框校验失败")
                return False
            self.log(f"[{job.customer_id}] FILLED")
            if self._deadline(job):
                return False
            job.state = SessionState.SENDING
            if not self.adapter.click_send():
                if getattr(self.adapter, "last_error_code", "") == "QN-DUPLICATE-WARN" \
                        and self.config.get("auto_duplicate_recovery", True):
                    fallback = self.config.get(
                        "duplicate_fallback_reply",
                        "您好，我已收到您的问题，正在为您核对准确信息，请稍候。"
                    )
                    if self.adapter.dismiss_duplicate_warning() \
                            and self.adapter.fill_composer(fallback) \
                            and self.adapter.click_send():
                        job.reply = fallback
                    else:
                        job.state = SessionState.FAILED_LOCKED
                        job.error_code = "QN-DUPLICATE-RECOVERY-001"
                        self.log(f"[{job.customer_id}] QN-DUPLICATE-RECOVERY-001 风控自动恢复失败，保持锁定")
                        return False
                else:
                    job.state = SessionState.FAILED_LOCKED
                    job.error_code = getattr(self.adapter, "last_error_code", "") or "SEND-BTN-001"
                    self.log(f"[{job.customer_id}] {job.error_code} 发送未确认，保持会话锁定")
                    return False
            job.state = SessionState.VERIFYING
            if not self.adapter.verify_sent(job.reply, float(self.config.get("send_verify_timeout_seconds", 3))):
                job.state = SessionState.FAILED_LOCKED
                job.error_code = "SEND-VERIFY-001"
                self.log(f"[{job.customer_id}] SEND-VERIFY-001 发送未确认，禁止切换")
                return False
            job.state = SessionState.SENT
            self.log(f"[{job.customer_id}] SENT_VERIFIED elapsed={job.elapsed:.2f}s")
            return True
        finally:
            if job.state == SessionState.SENT:
                self.locked_customer = None

    def handle_history(self, customer_id, messages):
        """从最近历史安全提取买家最后一条消息，再进入发送状态机。

        店铺侧最后一条消息直接返回 False，调用方必须保持会话但不能重复回复。
        """
        digest = digest_history(messages, self.config.get("max_context_messages", 10))
        if not digest.should_reply:
            self.log(f"[{customer_id}] HISTORY-SKIP 最后一条有效消息不是买家，禁止重复回复")
            return False
        job = ReplyJob(customer_id, digest.latest_buyer_question, digest.messages)
        return self.handle(job)

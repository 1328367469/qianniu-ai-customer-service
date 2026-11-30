"""配置管理：config.json 运行参数 + qn.env 密钥/模型参数。

- 运行参数（DRY_RUN、轮询间隔、超时、并发等）→ config.json，GUI 改完即存。
- 模型/密钥（DASHSCOPE_API_KEY、VISION_PROVIDER、VISION_MODEL、LLM_MODEL）→ qn.env，
  这样 vision_client 无需改动，直接读环境变量。
"""
import os
import json
from paths import CONFIG_PATH, ENV_PATH

DEFAULTS = {
    "dry_run": True,           # 干跑：只生成不发送
    "force_maximize": True,    # 启动最大化接待中心
    "poll_interval": 3.0,      # 列表轮询间隔（秒）
    "customer_timeout": 30,    # 单客户处理超时（秒）
    # 买家消息识别后，120 秒显示预警，150 秒强制锁定当前会话并提示人工。
    # 这是店铺 3 分钟响应考核的预留安全边际。
    "reply_sla_warning": 120,
    "reply_sla_deadline": 150,
    # 夜间无人值守：知识库与模型都不能可靠作答时，也必须给买家明确回执。
    # 客服电话由店铺在 config.json 的 handoff_reply 中自行填写，默认不虚构号码。
    "handoff_reply": "您好，您的问题我已记录，人工客服上班后会优先为您跟进并回复，感谢您的理解。",
    "send_retry_interval": 15,  # 输入/发送未确认时，只留在当前会话自动重试的间隔
    "replied_cooldown": 600,   # 同客户回复冷却（秒）
    # 千牛会话必须串行：一位客户发送确认前不能切换至下一位。
    "max_concurrent": 1,
    "faq_threshold": 0.55,     # FAQ 相似度命中阈值（0~1）
    "vision_cooldown": 8.0,    # 两次视觉识别最小间隔（秒），防 429 限流
    "vision_max_attempts": 1,  # 高峰期不在单条消息上长时间重试，交给下一轮/人工
    "list_debounce": 1.5,      # 列表稳定等待期（秒），避免抖动导致重复识别
    "list_diff_area": 500,     # 列表变化判定的最小像素面积，过滤窗口重绘/悬停等微小抖动
    "clear_draft_before_paste": True,  # 粘贴前清空输入框草稿，避免人工草稿被拼进机器人回复
    "send_btn_color_ratio": 0.30,      # 发送按钮「彩色像素占比」下限：低于此值判为白底的「关闭」按钮，禁止点击
    # 仅为兼容历史 config.json 保留；未确认发送永不自动放行。
    "unreplied_block_ttl": 0,
    "window_mode": "maximize",   # 千牛窗口策略 maximize(最大化) | split(左半屏) | none(不动)
    "send_method": "button",     # 千牛实测用按钮发送；回车可能只是换行
    "send_hotkey": "enter",      # 回车发送 enter | ctrl_enter（千牛设置里改成 Ctrl+Enter 发送时用）
    "recalibrate_on_resize": True,  # 窗口尺寸变化超过 5% 时自动重新视觉标定  # 「未回复成功」阻断客户切换的最长时间(秒)，超时自动放行防死锁
    "auto_pause": False,       # 一键暂停全部自动回复
    "auto_start": False,       # 双击启动入口后是否自动进入监控（夜间版设为 true）
    "hide_during_capture": False,  # 工作台放在第二屏时无需截图前后隐藏，避免闪烁
    "floating_mode": True,       # 小浮窗：可拖动到第二屏或千牛右侧空白区
    "forbidden_words": ["测试", "自动回复", "test", "auto reply", "机器人回复", "演示"],
    "target_title": "成都爱控电子:小艾-接待中心",  # 目标窗口标题（留空则自动匹配接待中心）
}


class Config:
    def __init__(self):
        self.path = CONFIG_PATH
        self.data = dict(DEFAULTS)
        self.load()

    def load(self):
        try:
            if os.path.exists(self.path):
                with open(self.path, encoding="utf-8") as f:
                    d = json.load(f)
                if isinstance(d, dict):
                    # 全部合并：既保证新版本新增的默认值能补上，
                    # 也保留用户自定义键（如 target_title），不会因不在 DEFAULTS 被丢弃。
                    self.data.update(d)
        except Exception:
            pass

    def save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def get(self, k, default=None):
        return self.data.get(k, default)

    def set(self, k, v):
        self.data[k] = v
        self.save()


# ---------------- qn.env 读写 ----------------
def _read_env():
    m = {}
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                m[k.strip()] = v.strip()
    return m


def get_env(key, default=""):
    return _read_env().get(key, default)


def set_env(key, value):
    m = _read_env()
    m[key] = str(value).strip()
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(f"{k}={v}" for k, v in m.items()) + "\n")
    os.environ[key] = str(value).strip()  # 立即生效


def get_api_key():
    return get_env("DASHSCOPE_API_KEY", "")


def set_api_key(key):
    set_env("DASHSCOPE_API_KEY", key)


def apply_env_to_os():
    """启动时把 qn.env 全部注入 os.environ。"""
    for k, v in _read_env().items():
        os.environ.setdefault(k, v)

"""工作台主界面（Tkinter）。四页签：控制台 / 知识库 / 配置 / 统计。

线程模型：MonitorEngine 跑后台线程；GUI 用 after() 轮询其日志队列与状态，
避免跨线程直接操作 Tk 控件。内置看门狗：引擎线程异常退出时自动重启并提示。

动画反馈系统：
  - 按下动画：所有按钮按下时凹陷(sunken)、松开恢复(raised)，让操作"有手感"。
  - 加载状态：操作期间按钮禁用 + 底部反馈条显示旋转 spinner，防重复提交。
  - 成功反馈：绿色 ✓ 提示，闪烁后停留再淡出。
  - 失败反馈：红色 ✗ 警示，闪烁后停留再淡出。
  - 开关类：切换后琥珀色 ⚠ 状态提示。
"""
import os
import datetime
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox, filedialog

from config import Config, get_api_key, set_api_key, get_env, set_env
from kb_manager import KBManager, ensure_document
from monitor import MonitorEngine
import selfcheck

# 旋转 spinner 字符（ASCII，兼容所有字体）
SPINNER = ["|", "/", "-", "\\"]

# 反馈颜色
C_LOADING = "#185FA5"   # 蓝
C_SUCCESS = "#1D9E75"   # 绿
C_ERROR = "#A32D2D"     # 红
C_WARNING = "#BA7517"   # 琥珀
C_IDLE = "#888888"


class WorkbenchApp:
    def __init__(self, root):
        self.root = root
        self.root.title("千牛AI客服工作台")
        self.config = Config()
        ensure_document()  # 首次启动即生成 kb.md 模板
        self.kb = KBManager()
        self.engine = MonitorEngine(self.config, self.kb)
        # 监控线程不能直接操作 Tk。通过 after 投递到 GUI 线程并等待完成，
        # 截图及发送期间把工作台完全隐藏，防止其遮挡千牛输入区。
        self._capture_hidden_by_engine = False
        self.engine.set_capture_hooks(self._hide_for_engine_capture,
                                      self._restore_after_engine_capture)
        self.should_run = False
        self._monitor_surface_hidden = False
        self._capture_visible = True
        # 浮窗模式：保留可拖动的原生标题栏，放到屏幕右上角；截图不再隐藏/恢复。
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        if self.config.get("floating_mode", False):
            self.root.geometry(f"420x220+{max(0, sw - 440)}+20")
            self.root.minsize(360, 160)
            # 不置顶：发送时千牛必须能抢到前台焦点，否则会出现粘贴无变化。
            # 用户仍可拖动浮窗到第二屏，避免遮挡聊天区。
            self.root.attributes("-topmost", False)
        else:
            self.root.geometry(f"{sw // 2 - 24}x{sh - 60}+{sw // 2}+0")
            self.root.minsize(sw // 3, int(sh * 0.6))

        # 动画反馈状态
        self._busy = False           # 全局防重复提交锁
        self._fb_state = "idle"      # idle | loading | flash
        self._fb_after = None        # 当前 after 定时器 id
        self._fb_text = ""
        self._fb_fg = C_IDLE

        self._build_ui()
        self._load_kb_tab()
        self._load_config_tab()
        self._poll()
        # 夜间无人值守入口：启动完成后自动进入监控；仍保留停止按钮以便白天维护。
        if self.config.get("auto_start", False):
            self.root.after(800, self.on_start)

    # ================= 动画反馈基础设施 =================
    def _cancel_fb(self):
        if self._fb_after is not None:
            try:
                self.root.after_cancel(self._fb_after)
            except Exception:
                pass
            self._fb_after = None

    def _show_loading(self, msg):
        self._cancel_fb()
        self._fb_state = "loading"
        self._fb_msg = msg
        self._fb_spin_i = 0
        self._spin()

    def _run_on_gui_thread(self, func):
        done = threading.Event()
        def wrapped():
            try:
                func()
            finally:
                done.set()
        try:
            self.root.after(0, wrapped)
            done.wait(1.0)
        except Exception:
            pass

    def _hide_for_engine_capture(self):
        def hide():
            if self.root.winfo_viewable():
                self.root.withdraw()
                self._capture_hidden_by_engine = True
        self._run_on_gui_thread(hide)

    def _restore_after_engine_capture(self):
        def restore():
            if self._capture_hidden_by_engine:
                self.root.deiconify()
                self.root.lift()
                self._capture_hidden_by_engine = False
        self._run_on_gui_thread(restore)

    def _spin(self):
        if self._fb_state != "loading":
            return
        self._fb_spin_i = (self._fb_spin_i + 1) % len(SPINNER)
        self.fb_label.config(text=f"{SPINNER[self._fb_spin_i]} {self._fb_msg} ...", fg=C_LOADING)
        self._fb_after = self.root.after(130, self._spin)

    def _show_success(self, msg):
        self._flash(f"✓ {msg}", C_SUCCESS)

    def _show_error(self, msg):
        self._flash(f"✗ {msg}", C_ERROR)

    def _show_warning(self, msg):
        self._flash(f"⚠ {msg}", C_WARNING)

    def _flash(self, text, fg, duration=2400, blinks=3):
        """闪烁 blinks 次后稳定显示 duration 毫秒，再清除。"""
        self._cancel_fb()
        self._fb_state = "flash"
        self._fb_text = text
        self._fb_fg = fg
        self._fb_total = blinks * 2        # 显示/隐藏交替的总步数
        self._fb_i = 0
        self._fb_duration = duration
        self._flash_step()

    def _flash_step(self):
        if self._fb_state != "flash":
            return
        self._fb_i += 1
        if self._fb_i <= self._fb_total:
            visible = (self._fb_i % 2 == 1)
            self.fb_label.config(text=self._fb_text if visible else "", fg=self._fb_fg)
            self._fb_after = self.root.after(170, self._flash_step)
        else:
            self.fb_label.config(text=self._fb_text, fg=self._fb_fg)
            self._fb_after = self.root.after(self._fb_duration, self._clear_fb)

    def _clear_fb(self):
        self._fb_state = "idle"
        self.fb_label.config(text="", fg=C_IDLE)

    def _make_btn(self, parent, text, command=None, **kw):
        """创建带按下动画的按钮（tk.Button，支持 relief 切换）。"""
        b = tk.Button(parent, text=text, relief="raised", bd=1,
                      bg="#f2f2f2", activebackground="#cfe3f5",
                      cursor="hand2", font=("微软雅黑", 9), padx=9, **kw)
        if command is not None:
            b.config(command=command)

        def _press(e):
            b.config(relief="sunken", bg="#d9e6f5")

        def _release(e):
            b.config(relief="raised", bg="#f2f2f2")

        b.bind("<ButtonPress-1>", _press)
        b.bind("<ButtonRelease-1>", _release)
        return b

    def _run_feedback(self, btn, loading, success, func, error_prefix="操作失败", restore=True):
        """通用操作反馈包装：禁用按钮 + 加载动画 → 执行 → 成功/失败提示 → 恢复。

        success 可为字符串或 callable(result)->str（用于动态文案）。
        restore=False 时不自动恢复按钮状态（用于启动/停止等状态切换按钮）。
        """
        if self._busy:
            return
        self._busy = True
        orig = btn.cget("text")
        btn.config(text=loading, state="disabled")
        self._show_loading(loading)

        def _exec():
            try:
                result = func()
                msg = success(result) if callable(success) else success
                self._show_success(msg)
            except Exception as e:
                self._show_error(f"{error_prefix}：{e}")
            finally:
                self._busy = False
                if restore:
                    btn.config(text=orig, state="normal")
                else:
                    btn.config(text=orig)

        self.root.after(150, _exec)

    # ================= UI 构建 =================
    def _build_ui(self):
        # 顶部状态条
        top = ttk.Frame(self.root, padding=(10, 8))
        top.pack(fill="x")
        self.lbl_dot = tk.Label(top, text="●", font=("", 16), fg="#888")
        self.lbl_dot.pack(side="left")
        self.lbl_status = ttk.Label(top, text="已停止", font=("", 11, "bold"))
        self.lbl_status.pack(side="left", padx=(6, 20))
        self.lbl_win = ttk.Label(top, text="窗口：—")
        self.lbl_win.pack(side="left", padx=(0, 20))
        self.lbl_stat = ttk.Label(top, text="今日 接待0 回复0 转人工0")
        self.lbl_stat.pack(side="left")

        # 底部反馈条（先 pack side=bottom，占住底部）
        fb = ttk.Frame(self.root, padding=(12, 4))
        fb.pack(fill="x", side="bottom")
        self.fb_label = tk.Label(fb, text="", font=("微软雅黑", 10), anchor="w", fg=C_IDLE)
        self.fb_label.pack(fill="x")

        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self.tab_console = ttk.Frame(nb); nb.add(self.tab_console, text=" 控制台 ")
        self.tab_kb = ttk.Frame(nb); nb.add(self.tab_kb, text=" 知识库 ")
        self.tab_cfg = ttk.Frame(nb); nb.add(self.tab_cfg, text=" 配置 ")
        self.tab_stat = ttk.Frame(nb); nb.add(self.tab_stat, text=" 统计 ")

        self._build_console()
        self._build_kb()
        self._build_config()
        self._build_stat()

    def _build_console(self):
        bar = ttk.Frame(self.tab_console, padding=8)
        bar.pack(fill="x")
        self.btn_start = self._make_btn(bar, "▶ 启动监控", self.on_start)
        self.btn_start.pack(side="left")
        self.btn_stop = self._make_btn(bar, "■ 停止", self.on_stop, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        self.btn_unlock = self._make_btn(bar, "解除会话锁定", self.on_unlock_session)
        self.btn_unlock.pack(side="left", padx=6)
        self.btn_selfcheck = self._make_btn(bar, "一键自检", self.on_selfcheck)
        self.btn_selfcheck.pack(side="left", padx=6)
        self._make_btn(bar, "打开日志", self.on_open_log).pack(side="left", padx=6)
        self._make_btn(bar, "打开数据目录", self.on_open_data).pack(side="left", padx=6)
        self._make_btn(bar, "隐藏到后台(机器人继续跑)", self.on_hide_to_background).pack(side="left", padx=6)
        ttk.Label(bar, text="隐藏后：再次双击 exe 即可唤回本窗口",
                  foreground="#666").pack(side="left", padx=6)
        self.var_pause = tk.BooleanVar(value=self.config.get("auto_pause", False))
        ttk.Checkbutton(bar, text="暂停全部自动回复", variable=self.var_pause,
                        command=self.on_toggle_pause).pack(side="left", padx=6)

        self.lbl_dry = tk.Label(self.tab_console, fg="#A32D2D", text="", font=("", 10))
        self.lbl_dry.pack(fill="x", padx=12)

        logf = ttk.LabelFrame(self.tab_console, text=" 实时日志 ", padding=6)
        logf.pack(fill="both", expand=True, padx=8, pady=6)
        try:
            from paths import LOG_DIR
            _p = os.path.join(LOG_DIR, datetime.datetime.now().strftime("%Y-%m-%d") + ".log")
            ttk.Label(logf, text=f"同时写入：{_p}（也可用『打开日志』按钮）",
                      foreground="#777").pack(anchor="w", pady=(0, 4))
        except Exception:
            pass
        self.txt_log = scrolledtext.ScrolledText(logf, height=24, state="disabled",
                                                 font=("Consolas", 9), wrap="word")
        self.txt_log.pack(fill="both", expand=True)

    def _build_kb(self):
        top = ttk.Frame(self.tab_kb, padding=8)
        top.pack(fill="x")
        self.btn_faq_add = self._make_btn(top, "新增 FAQ", self.on_faq_add)
        self.btn_faq_add.pack(side="left")
        self.btn_faq_edit = self._make_btn(top, "编辑", self.on_faq_edit)
        self.btn_faq_edit.pack(side="left", padx=6)
        self.btn_faq_del = self._make_btn(top, "删除", self.on_faq_del)
        self.btn_faq_del.pack(side="left", padx=6)
        self.btn_faq_import = self._make_btn(top, "导入 txt", self.on_faq_import)
        self.btn_faq_import.pack(side="left", padx=6)
        self.btn_faq_export = self._make_btn(top, "导出 txt", self.on_faq_export)
        self.btn_faq_export.pack(side="left", padx=6)
        ttk.Label(top, text="导入格式：每行 问题|答案|关键词|分类").pack(side="left", padx=10)

        faqf = ttk.LabelFrame(self.tab_kb, text=" FAQ 精确匹配库（零成本秒回） ", padding=6)
        faqf.pack(fill="both", expand=True, padx=8, pady=(0, 6))
        cols = ("id", "question", "answer", "keywords", "category")
        self.tree = ttk.Treeview(faqf, columns=cols, show="headings", height=10)
        for c, w, txt in (("id", 40, "ID"), ("question", 220, "问题"),
                          ("answer", 260, "标准答案"), ("keywords", 140, "关键词"),
                          ("category", 100, "分类")):
            self.tree.heading(c, text=txt)
            self.tree.column(c, width=w, anchor="w")
        vsb = ttk.Scrollbar(faqf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        docf = ttk.LabelFrame(self.tab_kb, text=" 文档知识库 kb.md（FAQ 未命中时喂给大模型） ", padding=6)
        docf.pack(fill="both", expand=True, padx=8, pady=6)
        self.txt_doc = scrolledtext.ScrolledText(docf, height=10, font=("微软雅黑", 10), wrap="word")
        self.txt_doc.pack(fill="both", expand=True)
        self.btn_doc_save = self._make_btn(docf, "保存文档（热加载，立即生效）", self.on_doc_save)
        self.btn_doc_save.pack(anchor="e", pady=(4, 0))

    def _build_config(self):
        f = ttk.Frame(self.tab_cfg, padding=12)
        f.pack(fill="both", expand=True)
        f.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(f, text="API Key (DashScope)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_key = ttk.Entry(f, show="*", width=52)
        self.ent_key.grid(row=row, column=1, sticky="we", pady=4)
        row += 1
        ttk.Label(f, text="视觉模式").grid(row=row, column=0, sticky="w", pady=4)
        self.cmb_provider = ttk.Combobox(f, values=["qwen-vl", "ollama"], state="readonly", width=20)
        self.cmb_provider.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="视觉模型").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_vmodel = ttk.Entry(f, width=30)
        self.ent_vmodel.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="回复模型 (LLM)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_lmodel = ttk.Entry(f, width=30)
        self.ent_lmodel.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="轮询间隔(秒)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_poll = ttk.Entry(f, width=10)
        self.ent_poll.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="客户超时(秒)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_timeout = ttk.Entry(f, width=10)
        self.ent_timeout.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="回复冷却(秒)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_cooldown = ttk.Entry(f, width=10)
        self.ent_cooldown.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="单轮最大客户数").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_concurrent = ttk.Entry(f, width=10)
        self.ent_concurrent.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="FAQ 命中阈值(0~1)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_threshold = ttk.Entry(f, width=10)
        self.ent_threshold.grid(row=row, column=1, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="视觉识别冷却(秒)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_vcooldown = ttk.Entry(f, width=10)
        self.ent_vcooldown.grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="防 429 限流，两次识别最小间隔").grid(row=row, column=2, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="列表去抖(秒)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_debounce = ttk.Entry(f, width=10)
        self.ent_debounce.grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="列表稳定后才识别").grid(row=row, column=2, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="变化面积阈值(px²)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_diffarea = ttk.Entry(f, width=10)
        self.ent_diffarea.grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="越大越不灵敏：过滤悬停高亮/重绘；还误报就加到 1500").grid(
            row=row, column=2, sticky="w", pady=4)
        row += 1
        # —— 窗口策略 / 发送方式（稳定性关键项）——
        self.var_winmode = tk.StringVar(value="maximize")
        ttk.Label(f, text="千牛窗口策略").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self.var_winmode, width=12, state="readonly",
                     values=["maximize", "split", "none"]).grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="maximize=最大化(推荐)｜split=左半屏(千牛最小宽1638，实际无效)｜none=不动").grid(
            row=row, column=2, sticky="w", pady=4)
        row += 1
        self.var_sendmethod = tk.StringVar(value="keyboard")
        ttk.Label(f, text="发送方式").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self.var_sendmethod, width=12, state="readonly",
                     values=["keyboard", "button"]).grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="keyboard=回车键发送(零误点风险，推荐)｜button=点击发送按钮").grid(
            row=row, column=2, sticky="w", pady=4)
        row += 1
        self.var_hotkey = tk.StringVar(value="enter")
        ttk.Label(f, text="回车发送键").grid(row=row, column=0, sticky="w", pady=4)
        ttk.Combobox(f, textvariable=self.var_hotkey, width=12, state="readonly",
                     values=["enter", "ctrl_enter"]).grid(row=row, column=1, sticky="w", pady=4)
        ttk.Label(f, text="千牛设置里若改成 Ctrl+Enter 发送，这里选 ctrl_enter").grid(
            row=row, column=2, sticky="w", pady=4)
        row += 1
        ttk.Label(f, text="千牛窗口标题").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_title = ttk.Entry(f, width=52)
        self.ent_title.grid(row=row, column=1, sticky="we", pady=4)
        row += 1
        ttk.Label(f, text="禁词(逗号分隔)").grid(row=row, column=0, sticky="w", pady=4)
        self.ent_forbidden = ttk.Entry(f, width=52)
        self.ent_forbidden.grid(row=row, column=1, sticky="we", pady=4)
        row += 1
        self.var_dry = tk.BooleanVar()
        ttk.Checkbutton(f, text="DRY_RUN 干跑模式（只生成不发送，上线确认后取消勾选）",
                        variable=self.var_dry, command=self.on_toggle_dry).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=6)
        row += 1
        self.var_max = tk.BooleanVar()
        ttk.Checkbutton(f, text="启动时最大化接待中心（交付客户机保持勾选）",
                        variable=self.var_max, command=self.on_toggle_max).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=2)
        row += 1
        self.btn_cfg_save = self._make_btn(f, "保存配置", self.on_cfg_save)
        self.btn_cfg_save.grid(row=row, column=0, columnspan=2, sticky="w", pady=8)

    def _build_stat(self):
        f = ttk.Frame(self.tab_stat, padding=12)
        f.pack(fill="both", expand=True)
        self.lbl_stats = ttk.Label(f, text="", font=("", 11))
        self.lbl_stats.pack(anchor="w", pady=4)
        af = ttk.LabelFrame(f, text=" 审计记录（最近发送留痕） ", padding=6)
        af.pack(fill="both", expand=True, pady=8)
        cols = ("ts", "customer", "question", "reply", "mode", "sent")
        self.audit_tree = ttk.Treeview(af, columns=cols, show="headings", height=14)
        for c, w, txt in (("ts", 120, "时间"), ("customer", 90, "客户"),
                          ("question", 240, "问题"), ("reply", 260, "回复"),
                          ("mode", 60, "方式"), ("sent", 50, "已发")):
            self.audit_tree.heading(c, text=txt)
            self.audit_tree.column(c, width=w, anchor="w")
        self.audit_tree.pack(fill="both", expand=True)

    # ================= 数据加载 =================
    def _load_kb_tab(self):
        self._refresh_faq_tree()
        self.txt_doc.delete("1.0", "end")
        self.txt_doc.insert("1.0", self.kb.get_document())

    def _refresh_faq_tree(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        for faq in self.kb.list_faqs():
            self.tree.insert("", "end", values=(faq["id"], faq["question"], faq["answer"],
                                                 faq["keywords"], faq["category"]))

    def _load_config_tab(self):
        c = self.config
        self.ent_key.delete(0, "end"); self.ent_key.insert(0, get_api_key())
        self.cmb_provider.set(get_env("VISION_PROVIDER", "qwen-vl"))
        self.ent_vmodel.delete(0, "end"); self.ent_vmodel.insert(0, get_env("VISION_MODEL", "qwen-vl-plus"))
        self.ent_lmodel.delete(0, "end"); self.ent_lmodel.insert(0, get_env("LLM_MODEL", "qwen-plus"))
        self.ent_poll.delete(0, "end"); self.ent_poll.insert(0, str(c.get("poll_interval", 3.0)))
        self.ent_timeout.delete(0, "end"); self.ent_timeout.insert(0, str(c.get("customer_timeout", 30)))
        self.ent_cooldown.delete(0, "end"); self.ent_cooldown.insert(0, str(c.get("replied_cooldown", 600)))
        self.ent_concurrent.delete(0, "end"); self.ent_concurrent.insert(0, str(c.get("max_concurrent", 5)))
        self.ent_threshold.delete(0, "end"); self.ent_threshold.insert(0, str(c.get("faq_threshold", 0.55)))
        self.ent_vcooldown.delete(0, "end"); self.ent_vcooldown.insert(0, str(c.get("vision_cooldown", 8.0)))
        self.ent_debounce.delete(0, "end"); self.ent_debounce.insert(0, str(c.get("list_debounce", 1.5)))
        self.ent_diffarea.delete(0, "end"); self.ent_diffarea.insert(0, str(c.get("list_diff_area", 500)))
        self.var_winmode.set(c.get("window_mode", "maximize"))
        self.var_sendmethod.set(c.get("send_method", "keyboard"))
        self.var_hotkey.set(c.get("send_hotkey", "enter"))
        self.ent_title.delete(0, "end"); self.ent_title.insert(0, c.get("target_title", "成都爱控电子:小艾-接待中心"))
        self.ent_forbidden.delete(0, "end"); self.ent_forbidden.insert(0, ",".join(c.get("forbidden_words", [])))
        self.var_dry.set(bool(c.get("dry_run", True)))
        self.var_max.set(bool(c.get("force_maximize", True)))

    # ================= 事件 =================
    def on_start(self):
        def _do():
            self.should_run = True
            try:
                self.engine.start()
            except Exception:
                self.root.deiconify()
                self._monitor_surface_hidden = False
                raise
            self.btn_start.config(state="disabled")
            self.btn_stop.config(state="normal")
        self._run_feedback(self.btn_start, "启动中...", "监控已启动", _do, restore=False)

    def on_stop(self):
        def _do():
            self.should_run = False
            self.engine.stop()
            if self._monitor_surface_hidden:
                self.root.deiconify()
                self.root.lift()
                self._monitor_surface_hidden = False
            self.btn_start.config(state="normal")
            self.btn_stop.config(state="disabled")
        self._run_feedback(self.btn_stop, "停止中...", "监控已停止", _do, restore=False)

    def on_unlock_session(self):
        """人工确认后才允许解除发送失败锁，避免自动切走有草稿的会话。"""
        if not messagebox.askyesno(
                "确认解除会话锁定",
                "请先确认：当前千牛会话中的草稿已人工发送或已人工清除。\n\n"
                "解除后，机器人会继续监控；不会自动补发上一条失败回复。"):
            return
        names = self.engine.clear_manual_locks()
        label = "、".join(names) if names else "无"
        self._log(f"已人工确认解除会话锁定：{label}")
        self._show_success("会话锁定已解除，监控可继续")

    def on_toggle_pause(self):
        paused = self.var_pause.get()
        self.config.set("auto_pause", paused)
        self._log(f"一键暂停 = {paused}")
        self._show_success("已暂停全部自动回复" if paused else "已恢复自动回复")

    def on_toggle_dry(self):
        self._show_warning("已勾选干跑模式（保存后生效）" if self.var_dry.get()
                           else "已关闭干跑，将真实发送（保存后生效）")

    def on_toggle_max(self):
        self._show_warning("已勾选启动最大化（保存后生效）" if self.var_max.get()
                           else "已取消启动最大化（保存后生效）")

    def on_selfcheck(self):
        self.btn_selfcheck.config(text="自检中...", state="disabled")
        self._show_loading("正在自检...")

        def _exec():
            try:
                self._log("=== 开始环境自检 ===")
                checks = selfcheck.run_selfcheck(self.config, self.kb, self.engine.find_reception)
                for c in checks:
                    mark = "✓" if c["ok"] else "✗"
                    self._log(f"[{mark}] {c['name']}: {c['detail']}")
                bad = sum(1 for c in checks if not c["ok"])
                total = len(checks)
                self._log(f"=== 自检完成：{total - bad}/{total} 项通过 ===")
                if bad == 0:
                    self._show_success(f"自检完成，全部 {total} 项通过")
                else:
                    self._show_error(f"自检完成，{bad} 项未通过（详见日志）")
            except Exception as e:
                self._show_error(f"自检失败：{e}")
            finally:
                self.btn_selfcheck.config(text="一键自检", state="normal")

        self.root.after(150, _exec)

    def on_open_log(self):
        """用系统默认程序打开今天的日志文件（logs/YYYY-MM-DD.log）。"""
        from paths import LOG_DIR
        log_file = os.path.join(LOG_DIR, datetime.datetime.now().strftime("%Y-%m-%d") + ".log")
        try:
            os.startfile(log_file)
            self._show_success("已打开日志文件")
        except Exception as e:
            self._show_error(f"打开日志失败：{e}")

    def on_hide_to_background(self):
        """隐藏工作台窗口，机器人继续在后台运行。

        为什么必须有这个按钮：实测千牛接待中心最小宽度锁死 1638px，无法与工作台
        真正分屏；工作台压在千牛上会遮挡界面，更严重的是截图用的是屏幕区域抓取，
        工作台挡住的部分会被截进去，污染识别。所以运行期应把工作台藏起来，
        日志照常落盘，需要查看时再双击 exe 唤回。
        """
        try:
            self._show_success("已隐藏到后台，机器人继续运行；再次双击 exe 可唤回")
            self.root.after(600, self.root.withdraw)
        except Exception as e:
            self._show_error(f"隐藏失败：{e}")

    def on_open_data(self):
        """打开数据目录（knowledge base / FAQ / config 都在里面）。"""
        from paths import DATA_DIR
        try:
            os.startfile(DATA_DIR)
            self._show_success("已打开数据目录")
        except Exception as e:
            self._show_error(f"打开失败：{e}")

    def on_faq_add(self):
        self._faq_dialog(None)

    def on_faq_edit(self):
        sel = self.tree.selection()
        if not sel:
            self._show_error("请先选中一条 FAQ")
            return
        fid = self.tree.item(sel[0], "values")[0]
        self._faq_dialog(int(fid))

    def _faq_dialog(self, fid):
        dlg = tk.Toplevel(self.root)
        dlg.title("编辑 FAQ" if fid else "新增 FAQ")
        dlg.geometry("520x300")
        faq = self.kb.get_faq(fid) if fid else {}
        fields = [("问题", "question"), ("标准答案", "answer"), ("关键词", "keywords"), ("分类", "category")]
        entries = {}
        for i, (label, key) in enumerate(fields):
            ttk.Label(dlg, text=label).grid(row=i, column=0, sticky="e", padx=8, pady=6)
            e = ttk.Entry(dlg, width=46)
            e.grid(row=i, column=1, sticky="we", padx=8, pady=6)
            e.insert(0, faq.get(key, ""))
            entries[key] = e
        dlg.columnconfigure(1, weight=1)

        save_btn = self._make_btn(dlg, "保存")

        def save():
            q = entries["question"].get().strip()
            a = entries["answer"].get().strip()
            if not q or not a:
                self._show_error("问题和答案不能为空")
                return
            save_btn.config(text="保存中...", state="disabled")
            dlg.after(120, lambda: _do_save(q, a))

        def _do_save(q, a):
            try:
                if fid:
                    self.kb.update_faq(fid, q, a, entries["keywords"].get(), entries["category"].get())
                else:
                    self.kb.add_faq(q, a, entries["keywords"].get(), entries["category"].get())
                self._refresh_faq_tree()
                dlg.destroy()
                self._show_success("FAQ 已保存")
                self._log("FAQ 已保存")
            except Exception as e:
                save_btn.config(text="保存", state="normal")
                self._show_error(f"FAQ 保存失败：{e}")

        save_btn.config(command=save)
        save_btn.grid(row=4, column=1, sticky="e", padx=8, pady=10)

    def on_faq_del(self):
        sel = self.tree.selection()
        if not sel:
            self._show_error("请先选中一条 FAQ")
            return
        fid = self.tree.item(sel[0], "values")[0]
        if not messagebox.askyesno("确认删除", f"确定删除 FAQ #{fid} 吗？"):
            return

        def _do():
            self.kb.delete_faq(int(fid))
            self._refresh_faq_tree()
            self._log(f"已删除 FAQ #{fid}")
        self._run_feedback(self.btn_faq_del, "删除中...", f"已删除 FAQ #{fid}", _do)

    def on_faq_import(self):
        p = filedialog.askopenfilename(filetypes=[("文本", "*.txt"), ("所有", "*.*")])
        if not p:
            return

        def _do():
            n = self.kb.import_faqs(p)
            self._refresh_faq_tree()
            self._log(f"导入 {n} 条 FAQ")
            return n
        self._run_feedback(self.btn_faq_import, "导入中...",
                           lambda n: f"已导入 {n} 条 FAQ", _do)

    def on_faq_export(self):
        p = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("文本", "*.txt")])
        if not p:
            return

        def _do():
            n = self.kb.export_faqs(p)
            self._log(f"导出 {n} 条 FAQ → {p}")
            return n
        self._run_feedback(self.btn_faq_export, "导出中...",
                           lambda n: f"已导出 {n} 条 FAQ", _do)

    def on_doc_save(self):
        def _do():
            self.kb.save_document(self.txt_doc.get("1.0", "end"))
            self._log("文档知识库已保存（热加载，监控线程立即生效）")
        self._run_feedback(self.btn_doc_save, "保存中...", "文档已保存（热加载生效）", _do)

    def on_cfg_save(self):
        def _do():
            set_api_key(self.ent_key.get().strip())
            set_env("VISION_PROVIDER", self.cmb_provider.get())
            set_env("VISION_MODEL", self.ent_vmodel.get().strip())
            set_env("LLM_MODEL", self.ent_lmodel.get().strip())
            c = self.config
            c.set("poll_interval", float(self.ent_poll.get()))
            c.set("customer_timeout", int(float(self.ent_timeout.get())))
            c.set("replied_cooldown", int(float(self.ent_cooldown.get())))
            c.set("max_concurrent", int(float(self.ent_concurrent.get())))
            c.set("faq_threshold", float(self.ent_threshold.get()))
            c.set("vision_cooldown", float(self.ent_vcooldown.get()))
            c.set("list_debounce", float(self.ent_debounce.get()))
            c.set("list_diff_area", int(float(self.ent_diffarea.get())))
            c.set("window_mode", self.var_winmode.get())
            c.set("send_method", self.var_sendmethod.get())
            c.set("send_hotkey", self.var_hotkey.get())
            c.set("target_title", self.ent_title.get().strip())
            c.set("forbidden_words", [w.strip() for w in self.ent_forbidden.get().split(",") if w.strip()])
            c.set("dry_run", self.var_dry.get())
            c.set("force_maximize", self.var_max.get())
            self._log("配置已保存并立即生效")
        self._run_feedback(self.btn_cfg_save, "保存中...", "配置已保存并生效", _do, "配置保存失败")

    # ================= 日志与轮询 =================
    def _log(self, msg):
        line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}"
        self.txt_log.config(state="normal")
        self.txt_log.insert("end", line + "\n")
        self.txt_log.see("end")
        self.txt_log.config(state="disabled")

    def _poll(self):
        # 日志
        for line in self.engine.drain_logs():
            self.txt_log.config(state="normal")
            self.txt_log.insert("end", line + "\n")
            self.txt_log.see("end")
            self.txt_log.config(state="disabled")
        # 状态
        st = self.engine.get_status()
        if st.get("running"):
            if st.get("window_found"):
                self.lbl_dot.config(fg="#1D9E75")
                self.lbl_status.config(text=f"运行中 · {st.get('phase', '')}")
            else:
                self.lbl_dot.config(fg="#EF9F27")
                self.lbl_status.config(text="运行中 · 窗口丢失")
        else:
            self.lbl_dot.config(fg="#888")
            self.lbl_status.config(text="已停止")
        self.lbl_win.config(text=f"窗口：{'已连接' if st.get('window_found') else '未连接'}")
        s = self.engine.get_stats()
        self.lbl_stat.config(text=f"接待 {s['handled']} · 回复 {s['auto_replied']} · 转人工 {s['transferred']} · FAQ {s['faq_hits']} · LLM {s['llm_replies']} · 干跑 {s['dry_run']}")
        self.lbl_dry.config(text="⚠ DRY_RUN 干跑模式已开启，只生成不发送" if self.config.get("dry_run", True) else "● 真实发送模式已开启")
        # 统计页
        self.lbl_stats.config(text=(
            f"今日接待客户：{s['handled']}   自动回复：{s['auto_replied']}   转人工：{s['transferred']}\n"
            f"FAQ 命中：{s['faq_hits']}（零成本）   LLM 回复：{s['llm_replies']}   干跑跳过：{s['dry_run']}"))
        # 看门狗
        if self.should_run and not self.engine.is_alive():
            self._log("⚠ 监控线程异常退出，尝试自动重启...")
            self.engine.start()
        self.root.after(300, self._poll)

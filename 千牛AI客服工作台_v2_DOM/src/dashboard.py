"""千牛 AI 客服工作台 GUI：状态、日志、配置和 FAQ 管理。"""
import json, os, threading, queue, datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from pathlib import Path

from .faq_loader import load_pipe_faq
from .preflight import run_preflight
from .service import QNService
from .uia_adapter import QNUIAAdapter
from .vision_history import VisionHistoryReader
from .llm_client import DeepSeekReplyClient
from .erp_client import ERPClient
from .config_paths import resolve_runtime_paths


class Dashboard(tk.Tk):
    def __init__(self, root_dir=None):
        super().__init__()
        self.root_dir = Path(root_dir or Path(__file__).parents[1])
        self.cfg_path = self.root_dir / "data" / "v2_config.json"
        self.faq_path = self.root_dir / "data" / "爱控电子FAQ.txt"
        self.cfg = resolve_runtime_paths(json.loads(self.cfg_path.read_text(encoding="utf-8")), self.root_dir)
        # Load local secrets before building the form so configured keys are
        # reflected in the UI (the value remains masked by the Entry widget).
        env_file = self.root_dir / "data" / "qn.env"
        if env_file.exists():
            for line in env_file.read_text(encoding="utf-8-sig").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())
        self.log_queue = queue.Queue()
        self.worker = None
        self.service = None
        self.title("千牛 AI 客服工作台 v2")
        self.geometry("1050x720")
        self._build()
        self.after(200, self._drain_logs)

    def _build(self):
        top = ttk.Frame(self, padding=10); top.pack(fill="x")
        self.status = tk.StringVar(value="已停止")
        ttk.Label(top, text="千牛 AI 客服工作台", font=("Microsoft YaHei", 16, "bold")).pack(side="left")
        ttk.Label(top, textvariable=self.status, foreground="#147d34").pack(side="left", padx=20)
        ttk.Button(top, text="启动监控", command=self.start).pack(side="right", padx=4)
        ttk.Button(top, text="暂停监控", command=self.pause).pack(side="right", padx=4)
        ttk.Button(top, text="一键自检", command=self.selfcheck).pack(side="right", padx=4)
        nb = ttk.Notebook(self); nb.pack(fill="both", expand=True, padx=10, pady=5)
        logtab = ttk.Frame(nb); nb.add(logtab, text="实时日志")
        self.log_text = tk.Text(logtab, wrap="word", state="disabled", font=("Consolas", 10)); self.log_text.pack(fill="both", expand=True)
        cfg = ttk.Frame(nb, padding=12); nb.add(cfg, text="模型/ERP配置")
        self.fields = {}
        rows = [("DeepSeek API地址", "deepseek_base_url", "https://api.deepseek.com"), ("DeepSeek模型", "deepseek_model", "deepseek-chat"), ("DeepSeek Key", "deepseek_api_key", ""), ("FAQ智能润色", "polish_faq", "false"), ("ERP查询地址", "erp_base_url", ""), ("ERP查询路径", "erp_lookup_path", "/customer/lookup"), ("ERP客户参数名", "erp_customer_param", "nickname"), ("ERP访问令牌", "erp_api_token", ""), ("ERP查询开关", "erp_enabled", "false"), ("商品链接浏览器解析", "product_browser_enabled", "true"), ("视觉后端", "vision_provider", "ollama")]
        for i,(label,key,default) in enumerate(rows):
            ttk.Label(cfg, text=label).grid(row=i,column=0,sticky="w",pady=5)
            raw_value = self.cfg.get(key, default)
            if key == "deepseek_api_key" and not raw_value:
                raw_value = os.environ.get("DEEPSEEK_API_KEY", "")
            if key in ("polish_faq", "erp_enabled", "product_browser_enabled"):
                raw_value = str(raw_value).lower()
            v=tk.StringVar(value=str(raw_value)); self.fields[key]=v
            if key in ("vision_provider", "polish_faq", "erp_enabled", "product_browser_enabled"):
                box=ttk.Frame(cfg); box.grid(row=i,column=1,sticky="w",pady=5)
                if key == "vision_provider":
                    options = (("Ollama本地视觉", "ollama"), ("千问云视觉", "qwen-vl"))
                else:
                    options = (("启用", "true"), ("关闭", "false"))
                for text, value in options:
                    ttk.Radiobutton(box,text=text,value=value,variable=v).pack(side="left",padx=(0,14))
            else:
                ttk.Entry(cfg,textvariable=v,width=70,show="*" if ("key" in key or "token" in key) else "").grid(row=i,column=1,sticky="ew",pady=5)
        ttk.Button(cfg,text="保存配置",command=self.save_config).grid(row=len(rows),column=1,sticky="e",pady=12)
        faqtab=ttk.Frame(nb,padding=8); nb.add(faqtab,text="FAQ知识库")
        self.faq_list=tk.Listbox(faqtab); self.faq_list.pack(side="left",fill="both",expand=True)
        edit=ttk.Frame(faqtab,padding=8); edit.pack(side="left",fill="y")
        self.q=tk.StringVar(); self.a=tk.StringVar(); self.k=tk.StringVar()
        for i,(t,var) in enumerate([("问题",self.q),("答案",self.a),("关键词",self.k)]): ttk.Label(edit,text=t).grid(row=i,column=0,sticky="w"); ttk.Entry(edit,textvariable=var,width=42).grid(row=i,column=1,pady=5)
        ttk.Button(edit,text="新增/更新FAQ",command=self.save_faq).grid(row=3,column=1,sticky="e",pady=5)
        ttk.Button(edit,text="导入FAQ文件",command=self.import_faq).grid(row=4,column=1,sticky="e",pady=5)
        ttk.Button(edit,text="刷新FAQ",command=self.load_faq_view).grid(row=5,column=1,sticky="e")
        self.load_faq_view()

    def log(self, text):
        """Write to both the visible console and a durable audit log.

        The GUI queue is intentionally best-effort (the window may be closed or
        minimized), while the file is the source of truth for unattended runs.
        """
        line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {text}"
        try:
            log_dir = self.root_dir / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / "dashboard.log").open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            # Logging must never stop the monitor.
            pass
        self.log_queue.put(line)
    def _drain_logs(self):
        try:
            while True:
                line=self.log_queue.get_nowait(); self.log_text.configure(state="normal"); self.log_text.insert("end",line+"\n"); self.log_text.see("end"); self.log_text.configure(state="disabled")
        except queue.Empty: pass
        self.after(200,self._drain_logs)

    def selfcheck(self):
        try: self.log("自检: "+str(run_preflight(QNUIAAdapter()))); messagebox.showinfo("自检通过","千牛窗口、客户、输入框和发送按钮均可访问")
        except Exception as e: self.log("SELF-CHECK-001 "+str(e)); messagebox.showerror("自检失败",str(e))

    def start(self):
        if self.worker and self.worker.is_alive(): return
        try:
            adapter=QNUIAAdapter(); adapter.refresh(); faq=load_pipe_faq(self.faq_path)
            for line in (self.root_dir / "data" / "qn.env").read_text(encoding="utf-8-sig").splitlines():
                if "=" in line and not line.lstrip().startswith("#"):
                    k,v=line.split("=",1); os.environ.setdefault(k.strip(),v.strip())
            from app.vision_client import VisionClient
            provider=self.cfg.get("vision_provider") or os.environ.get("VISION_PROVIDER", "")
            if not provider or provider == "assistant": raise RuntimeError("VISION-001: 未配置视觉后端，已安全停止")
            client=VisionClient(provider=provider, model=os.environ.get("VISION_MODEL")); client.request_timeout=int(self.cfg.get("vision_timeout_seconds",8))
            reader=VisionHistoryReader(adapter._handle(),client,capture_dir=self.root_dir/"logs"/"captures",timeout=client.request_timeout,activate=adapter._activate_window)
            llm = DeepSeekReplyClient(
                base_url=self.cfg.get("deepseek_base_url"),
                model=self.cfg.get("deepseek_model"),
                api_key=self.cfg.get("deepseek_api_key") or os.environ.get("DEEPSEEK_API_KEY", ""),
                timeout=self.cfg.get("model_timeout_seconds", 8),
            )
            erp = ERPClient(self.cfg.get("erp_base_url", ""), self.cfg.get("erp_api_token") or os.environ.get("ERP_API_TOKEN", ""),
                            self.cfg.get("erp_timeout_seconds", 3), self.cfg.get("erp_lookup_path", "/customer/lookup"),
                            self.cfg.get("erp_customer_param", "nickname"))
            self.service=QNService(adapter,faq,self.cfg,log=self.log,model=llm,erp=erp)
            self.status.set("运行中"); self.log("监控已启动（FAQ优先，视觉按需调用）")
            self.worker=threading.Thread(target=self.service.run_forever,args=(reader,),daemon=True); self.worker.start()
        except Exception as e: self.log("START-001 "+str(e)); messagebox.showerror("启动失败",str(e)); self.status.set("启动失败")

    def pause(self):
        if self.service: self.service.stop()
        self.status.set("已暂停"); self.log("监控已暂停，未完成会话保持锁定")

    def save_config(self):
        for k,v in self.fields.items(): self.cfg[k]=v.get().strip()
        self.cfg_path.write_text(json.dumps(self.cfg,ensure_ascii=False,indent=2),encoding="utf-8"); self.log("配置已保存")

    def load_faq_view(self):
        self.faq_list.delete(0,"end")
        for line in self.faq_path.read_text(encoding="utf-8-sig").splitlines():
            if line.strip(): self.faq_list.insert("end",line)

    def import_faq(self):
        """Import pipe-delimited FAQ rows and merge by question.

        The active knowledge base remains a simple UTF-8 text file so it is
        easy to back up and edit. Imported rows replace an existing row with
        the same question, while unrelated existing rows are preserved.
        """
        path = filedialog.askopenfilename(
            title="选择FAQ文件",
            filetypes=[("FAQ文本", "*.txt;*.csv"), ("所有文件", "*.*")],
        )
        if not path:
            return
        try:
            source = Path(path).read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            messagebox.showerror("导入失败", "文件必须使用 UTF-8 编码保存。错误编号 FAQ-IMPORT-001")
            self.log("FAQ-IMPORT-001 编码不是 UTF-8")
            return
        incoming = []
        invalid = 0
        for raw in source.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = [x.strip() for x in line.split("|")]
            if len(parts) < 2 or not parts[0] or not parts[1]:
                invalid += 1
                continue
            incoming.append("|".join(parts[:4]))
        if not incoming:
            messagebox.showerror("导入失败", "没有发现有效FAQ行。格式：问题|答案|关键词|分类。错误编号 FAQ-IMPORT-002")
            self.log("FAQ-IMPORT-002 没有有效FAQ")
            return
        existing = [x.strip() for x in self.faq_path.read_text(encoding="utf-8-sig").splitlines() if x.strip() and not x.startswith("#")]
        merged = {}
        for row in existing + incoming:
            merged[row.split("|", 1)[0].strip()] = row
        self.faq_path.write_text("\n".join(merged.values()) + "\n", encoding="utf-8")
        self.load_faq_view()
        msg = f"已导入 {len(incoming)} 条，当前共 {len(merged)} 条"
        if invalid:
            msg += f"，跳过 {invalid} 条无效记录"
        self.log("FAQ-IMPORT-OK " + msg)
        messagebox.showinfo("FAQ导入成功", msg)

    def save_faq(self):
        q,a,k=self.q.get().strip(),self.a.get().strip(),self.k.get().strip()
        if not q or not a: messagebox.showwarning("FAQ不完整","问题和答案不能为空"); return
        with self.faq_path.open("a",encoding="utf-8") as f: f.write(f"{q}|{a}|{k}|人工维护\n")
        self.load_faq_view(); self.log("FAQ已新增"); self.q.set(""); self.a.set(""); self.k.set("")


def main(): Dashboard().mainloop()

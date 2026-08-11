"""EPF Windows 客户端（CustomTkinter 版，v4.0）。

安装目录下三套环境：运行环境(Node/JDK/Maven) / 前后端总体项目 / Git 模块。
UI：左侧导航 + 首页/模块/构建/设置 四页；后台线程 + after 回调；业务层复用
config / boot_scan / module_env / sync / git_util / runtime / runner。
"""
import os
import sys
import json
import shutil
import time
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
if getattr(sys, "frozen", False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = HERE.parent
sys.path.insert(0, str(HERE))

import customtkinter as ctk
from tkinter import filedialog, messagebox
import queue

import config as cfg_mod
import git_util
import runtime
import project_env
import module_env
import sync
import runner
import boot_scan
import port_util
import health_check

CONFIG_PATH = BASE_DIR / "client.json"
EXAMPLE = HERE.parent / "config" / "client.json.example"

# ---------- 主题 ----------
ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

STATUS_COLOR = {
    "running": "#185FA5", "stopped": "#888780", "clean": "#3B6D11",
    "dirty": "#BA7517", "missing": "#A32D2D", "ok": "#3B6D11",
}

# 控制台/同步记录样式
CONSOLE_MAX = 800  # 控制台最大行数（超出清早段）


def load_cfg():
    if CONFIG_PATH.exists():
        return cfg_mod.AppConfig.load(CONFIG_PATH)
    if EXAMPLE.exists():
        shutil.copy(EXAMPLE, CONFIG_PATH)
        return cfg_mod.AppConfig.load(CONFIG_PATH)
    return cfg_mod.AppConfig()


class BgTask(threading.Thread):
    """通用后台任务：执行 fn，完成后把回调投递到主线程 UI 队列（线程安全）。"""

    def __init__(self, fn, ui, done_cb):
        super().__init__(daemon=True)
        self.fn = fn
        self.ui = ui
        self.done_cb = done_cb

    def run(self):
        try:
            result = self.fn()
        except Exception as e:  # noqa: BLE001
            result = e
        try:
            self.ui._ui(self.done_cb, result)
        except Exception:  # noqa: BLE001
            pass


class EPFApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("EPF 客户端")
        self.geometry("1280x820")
        self.minsize(1080, 720)

        self.cfg = load_cfg()
        self._snap_file = BASE_DIR / "config" / "sync_snap.json"
        self._sync_log_file = BASE_DIR / "config" / "sync_log.txt"
        self._snap = {}
        self._load_snap()
        self._dir_mod_types = {}
        self._be_apps = []
        self._be_profiles = []
        self._be_jars = []
        self._cur_mod = None
        self._fe_proc = None
        self._be_proc = None
        self._sync_running = False
        self._auto_sync_tick_id = None
        self._mod_buttons = {}   # name -> 模块列表按钮（高亮用）
        self._mod_btn_map = {}   # name -> (button, frame)
        self._ui_queue = queue.Queue()  # 后台线程 -> 主线程 UI 回调队列

        # 窗口图标（exe 文件图标由 PyInstaller 注入；运行时标题栏/任务栏图标用 iconbitmap）
        try:
            ico_path = Path(getattr(sys, "_MEIPASS", BASE_DIR)) / "assets" / "icon.ico"
            if ico_path.exists():
                self.iconbitmap(str(ico_path))
        except Exception:  # noqa: BLE001
            pass

        self._build_layout()
        self.after(80, self._poll_ui_queue)
        self.after(200, self.refresh_all)
        self.after(400, self._scan_be_structure)
        self.after(600, self._check_missing_modules)
        self.after(1000, self._start_auto_sync)
        self.after(1500, self._load_sync_log_ui)
        self.after(2000, self._refresh_port_status)

    # ================= UI 骨架 =================
    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        # 左侧导航
        nav = ctk.CTkFrame(self, width=170, corner_radius=0)
        nav.grid(row=0, column=0, sticky="nsw")
        nav.grid_propagate(False)
        nav.grid_columnconfigure(0, weight=1)
        title = ctk.CTkLabel(nav, text="EPF 客户端", font=ctk.CTkFont(size=18, weight="bold"))
        title.grid(row=0, column=0, padx=12, pady=(18, 8))
        sub = ctk.CTkLabel(nav, text="Windows 模块管理器", font=ctk.CTkFont(size=11), text_color="gray")
        sub.grid(row=1, column=0, pady=(0, 16))
        self._nav_buttons = {}
        for i, (key, label) in enumerate([("home", "🏠 首页"), ("mod", "📦 模块"),
                                          ("build", "🔨 构建"), ("sett", "⚙ 设置")]):
            b = ctk.CTkButton(nav, text=label, height=40, corner_radius=8,
                              anchor="w", fg_color="transparent", hover_color="#dbe4f0",
                              text_color=("gray10", "gray90"),
                              command=lambda k=key: self._show_page(k))
            b.grid(row=2 + i, column=0, padx=10, pady=4, sticky="ew")
            self._nav_buttons[key] = b
        ver = ctk.CTkLabel(nav, text="v4.0 · CustomTkinter", font=ctk.CTkFont(size=10), text_color="gray")
        ver.grid(row=8, column=0, pady=(20, 8))
        # 右侧页面容器
        self._page_host = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self._page_host.grid(row=0, column=1, sticky="nsew", padx=(0, 0), pady=0)
        self._page_host.grid_columnconfigure(0, weight=1)
        self._page_host.grid_rowconfigure(0, weight=1)
        self._pages = {
            "home": self._build_home(),
            "mod": self._build_mod(),
            "build": self._build_build(),
            "sett": self._build_settings(),
        }
        self._show_page("home")
        # 底部状态栏
        status_bar = ctk.CTkFrame(self, corner_radius=0, height=30)
        status_bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        self.set_status = ctk.CTkLabel(status_bar, text="就绪", anchor="w",
                                       font=ctk.CTkFont(size=12))
        self.set_status.grid(row=0, column=0, padx=12, pady=4, sticky="ew")
        status_bar.grid_columnconfigure(0, weight=1)

    def _show_page(self, key):
        for k, page in self._pages.items():
            page.grid_remove()
        self._pages[key].grid(row=0, column=0, sticky="nsew")
        for k, b in self._nav_buttons.items():
            b.configure(fg_color="#dbe4f0" if k == key else "transparent")

    def _toast(self, text):
        try:
            self.set_status.configure(text=text)
        except Exception:  # noqa: BLE001
            pass

    # ================= 工具：对话框 / 线程 =================
    def _ui(self, fn, *a, **kw):
        """后台线程安全投递 UI 回调：入队后由主线程轮询执行（tkinter after 跨线程不可靠）。"""
        try:
            self._ui_queue.put(lambda: fn(*a, **kw))
        except Exception:  # noqa: BLE001
            pass

    def _poll_ui_queue(self):
        try:
            while True:
                fn = self._ui_queue.get_nowait()
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
        except queue.Empty:
            pass
        try:
            self.after(80, self._poll_ui_queue)
        except Exception:  # noqa: BLE001
            pass

    def _ask_text(self, title, prompt, default=""):
        """模态输入框；返回输入字符串或 None（取消）。"""
        import tkinter as tk
        top = ctk.CTkToplevel(self)
        top.title(title)
        top.geometry("460x180")
        top.transient(self)
        top.grab_set()
        top.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(top, text=prompt).grid(row=0, column=0, padx=16, pady=(14, 6), sticky="w")
        var = tk.StringVar(value=default)
        entry = ctk.CTkEntry(top, textvariable=var)
        entry.grid(row=1, column=0, padx=16, pady=6, sticky="ew")
        result = {}

        def _ok():
            result["v"] = var.get()
            top.destroy()

        def _cancel():
            top.destroy()

        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.grid(row=2, column=0, pady=14)
        ctk.CTkButton(btns, text="确定", width=90, command=_ok).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="取消", width=90, fg_color="gray", command=_cancel).pack(side="left", padx=8)
        entry.bind("<Return>", lambda e: _ok())
        entry.focus_set()
        self.wait_window(top)
        return result.get("v")

    def _ask_choice(self, title, prompt, options):
        """模态单选；返回选中字符串或 None（取消）。"""
        import tkinter as tk
        top = ctk.CTkToplevel(self)
        top.title(title)
        top.geometry("480x240")
        top.transient(self)
        top.grab_set()
        top.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(top, text=prompt).grid(row=0, column=0, padx=16, pady=(14, 6), sticky="w")
        var = tk.StringVar(value=options[0] if options else "")
        combo = ctk.CTkOptionMenu(top, values=list(options), variable=var)
        combo.grid(row=1, column=0, padx=16, pady=6, sticky="ew")
        result = {}

        def _ok():
            result["v"] = var.get()
            top.destroy()

        def _cancel():
            top.destroy()

        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.grid(row=2, column=0, pady=14)
        ctk.CTkButton(btns, text="确定", width=90, command=_ok).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="取消", width=90, fg_color="gray", command=_cancel).pack(side="left", padx=8)
        self.wait_window(top)
        return result.get("v")

    def _ask_yes_no(self, title, msg):
        import tkinter as tk
        top = ctk.CTkToplevel(self)
        top.title(title)
        top.geometry("520x200")
        top.transient(self)
        top.grab_set()
        top.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(top, text=msg, wraplength=470, justify="left").grid(
            row=0, column=0, padx=18, pady=(16, 8), sticky="w")
        result = {}

        def _yes():
            result["v"] = True
            top.destroy()

        def _no():
            result["v"] = False
            top.destroy()

        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.grid(row=1, column=0, pady=14)
        ctk.CTkButton(btns, text="是", width=100, command=_yes).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="否", width=100, fg_color="gray", command=_no).pack(side="left", padx=8)
        self.wait_window(top)
        return result.get("v", False)

    def _warn(self, title, msg):
        try:
            messagebox.showwarning(title, msg, parent=self)
        except Exception:  # noqa: BLE001
            pass

    def _info(self, title, msg):
        try:
            messagebox.showinfo(title, msg, parent=self)
        except Exception:  # noqa: BLE001
            pass

    # ================= 首页 =================
    def _build_home(self):
        page = ctk.CTkFrame(self._page_host, corner_radius=0, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(2, weight=1)

        # 环境检测
        env = ctk.CTkFrame(page)
        env.grid(row=0, column=0, padx=14, pady=(14, 6), sticky="ew")
        env.grid_columnconfigure(0, weight=1)
        self.env_node = ctk.CTkLabel(env, text="Node: 检测中…", font=ctk.CTkFont(size=13))
        self.env_java = ctk.CTkLabel(env, text="Java: 检测中…", font=ctk.CTkFont(size=13))
        self.env_maven = ctk.CTkLabel(env, text="Maven: 检测中…", font=ctk.CTkFont(size=13))
        for i, w in enumerate((self.env_node, self.env_java, self.env_maven)):
            w.grid(row=0, column=i, padx=16, pady=12, sticky="w")
        b = ctk.CTkButton(env, text="刷新检测", width=90, command=self.refresh_env)
        b.grid(row=0, column=3, padx=12, pady=8)

        # 前端 / 后端卡片
        cards = ctk.CTkFrame(page, fg_color="transparent")
        cards.grid(row=1, column=0, padx=14, pady=6, sticky="ew")
        cards.grid_columnconfigure(0, weight=1)
        cards.grid_columnconfigure(1, weight=1)
        self.fe_card = self._program_card(cards, "fe", "前端主程序", "epf-admin-web · Vite")
        self.be_card = self._program_card(cards, "be", "后端主程序", "epf-cloud2 · SpringBoot")
        self.fe_card.grid(row=0, column=0, padx=(0, 6), sticky="nsew")
        self.be_card.grid(row=0, column=1, padx=(6, 0), sticky="nsew")

        # 底部：运行控制台 / 同步记录
        tabs = ctk.CTkTabview(page)
        tabs.grid(row=2, column=0, padx=14, pady=(6, 12), sticky="nsew")
        t_fe = tabs.add("运行控制台 · 前端")
        t_be = tabs.add("运行控制台 · 后端")
        t_sync = tabs.add("同步记录")
        self.home_fe_console = self._console(t_fe)
        self.home_be_console = self._console(t_be)
        self.sync_log = self._console(t_sync)
        return page

    def _program_card(self, parent, which, title, sub):
        card = ctk.CTkFrame(parent)
        card.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(card, text=title, font=ctk.CTkFont(size=16, weight="bold")).grid(
            row=0, column=0, padx=14, pady=(14, 0), sticky="w")
        ctk.CTkLabel(card, text=sub, font=ctk.CTkFont(size=11), text_color="gray").grid(
            row=1, column=0, padx=14, sticky="w")
        card._git = ctk.CTkLabel(card, text="仓库: -  分支: -", font=ctk.CTkFont(size=11), text_color="gray")
        card._git.grid(row=2, column=0, padx=14, pady=(8, 0), sticky="w")
        card._upd = ctk.CTkLabel(card, text="最近更新: 未克隆", font=ctk.CTkFont(size=11), text_color="gray")
        card._upd.grid(row=3, column=0, padx=14, sticky="w")
        card._st = ctk.CTkLabel(card, text="已停止", font=ctk.CTkFont(size=13), text_color=STATUS_COLOR["stopped"])
        card._st.grid(row=4, column=0, padx=14, pady=(6, 0), sticky="w")
        # 后端：运行项目选择
        if which == "be":
            sel = ctk.CTkFrame(card, fg_color="transparent")
            sel.grid(row=5, column=0, padx=14, pady=(10, 0), sticky="ew")
            sel.grid_columnconfigure(1, weight=1)
            ctk.CTkLabel(sel, text="运行项目").grid(row=0, column=0, padx=(0, 8))
            self.cb_home_be_proj = ctk.CTkComboBox(sel, values=["（扫描后端项目中…）"],
                                                   command=self._on_home_be_proj_changed,
                                                   state="readonly")
            self.cb_home_be_proj.grid(row=0, column=1, sticky="ew")
        row = 6 if which == "be" else 5
        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.grid(row=row, column=0, padx=14, pady=14, sticky="ew")
        for i, (t, cb) in enumerate([("运行", lambda: self.run_program(which)),
                                     ("停止", lambda: self.stop_program(which)),
                                     ("Git 更新", lambda: self.update_program(which))]):
            ctk.CTkButton(btns, text=t, width=88, command=cb).grid(row=0, column=i, padx=4)
        return card

    def _console(self, parent):
        box = ctk.CTkTextbox(parent, font=ctk.CTkFont(family="Consolas", size=12))
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, padx=6, pady=6)
        return box

    @staticmethod
    def _console_append(box, text):
        try:
            box.configure(state="normal")
            box.insert("end", text + "\n")
            # 控制行数，避免无限增长
            if int(box.index("end-1c").split(".")[0]) > CONSOLE_MAX + 200:
                box.delete("1.0", f"{int(box.index('end-1c').split('.')[0]) - CONSOLE_MAX}.0")
            box.see("end")
            box.configure(state="disabled")
        except Exception:  # noqa: BLE001
            pass

    # ================= 模块页 =================
    def _build_mod(self):
        page = ctk.CTkFrame(self._page_host, corner_radius=0, fg_color="transparent")
        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(0, weight=1)

        # 左：分组模块列表
        left = ctk.CTkFrame(page, width=260)
        left.grid(row=0, column=0, padx=(14, 6), pady=14, sticky="nsw")
        left.grid_propagate(False)
        left.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(left, text="模块列表", font=ctk.CTkFont(size=14, weight="bold")).grid(
            row=0, column=0, padx=10, pady=(10, 4), sticky="w")
        self.mod_list = ctk.CTkScrollableFrame(left, width=240)
        self.mod_list.grid(row=1, column=0, padx=8, pady=(0, 8), sticky="nsew")
        left.grid_rowconfigure(1, weight=1)

        # 右上：信息面板
        info = ctk.CTkFrame(page)
        info.grid(row=0, column=1, padx=(6, 14), pady=(14, 6), sticky="ew")
        info.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(info, text="模块信息", font=ctk.CTkFont(size=14, weight="bold")).grid(
            row=0, column=0, columnspan=4, padx=14, pady=(12, 6), sticky="w")
        self.md_name = ctk.CTkLabel(info, text="-", font=ctk.CTkFont(size=14, weight="bold"))
        self.md_type = ctk.CTkLabel(info, text="-")
        self.md_branch = ctk.CTkLabel(info, text="-")
        self.md_status = ctk.CTkLabel(info, text="-")
        self.md_last = ctk.CTkLabel(info, text="-")
        self.md_dirty = ctk.CTkLabel(info, text="-")
        self.md_src = ctk.CTkEntry(info, state="readonly")
        self.md_sync = ctk.CTkEntry(info, state="readonly")
        rows = [
            ("名称", self.md_name, 1, 0, 1, 1),
            ("类型", self.md_type, 1, 2, 1, 3),
            ("导入地址", self.md_src, 2, 0, 1, 3),
            ("同步地址", self.md_sync, 3, 0, 1, 3),
            ("分支", self.md_branch, 4, 0, 0, 1),
            ("Git 状态", self.md_status, 4, 2, 0, 3),
            ("最近提交", self.md_last, 5, 0, 1, 3),
            ("未提交改动", self.md_dirty, 6, 0, 1, 3),
        ]
        for label, w, r, c, *span in rows:
            ctk.CTkLabel(info, text=label, font=ctk.CTkFont(size=12), text_color="gray").grid(
                row=r, column=c, padx=(14, 6), pady=4, sticky="e")
            w.grid(row=r, column=c + 1, padx=(0, 14), pady=4, sticky="w" if isinstance(w, ctk.CTkLabel) else "ew")
            if not isinstance(w, ctk.CTkLabel):
                info.grid_columnconfigure(c + 1, weight=1)
        # 操作按钮
        btns = ctk.CTkFrame(page, fg_color="transparent")
        btns.grid(row=1, column=1, padx=(6, 14), pady=(0, 6), sticky="ew")
        acts = [
            ("刷新列表", self.refresh_modules),
            ("新增模块", self.do_add_module),
            ("导入模块", self.do_import_module),
            ("同步到总体", self.do_sync_selected),
            ("从总体拉回", self.do_pull_from_total),
            ("提交并推送", self.do_commit_selected),
            ("打开目录", self.do_open_module),
            ("读取 Git", self.do_module_read_git),
            ("同步 Git 拉取", self.do_module_pull),
            ("删除模块", self.do_delete_module),
        ]
        for i, (t, cb) in enumerate(acts):
            ctk.CTkButton(btns, text=t, width=92, height=30, command=cb).grid(
                row=i // 5, column=i % 5, padx=3, pady=3)

        # 下部：提交记录 + 生成功能
        bottom = ctk.CTkFrame(page, fg_color="transparent")
        bottom.grid(row=2, column=1, padx=(6, 14), pady=(0, 12), sticky="ew")
        bottom.grid_columnconfigure(0, weight=1)
        bottom.grid_columnconfigure(1, weight=1)
        # 提交记录
        c1 = ctk.CTkFrame(bottom)
        c1.grid(row=0, column=0, padx=(0, 6), sticky="nsew")
        ctk.CTkLabel(c1, text="提交记录", font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=10, pady=(8, 2))
        self.mod_commits = ctk.CTkTextbox(c1, height=110, font=ctk.CTkFont(size=11))
        self.mod_commits.configure(state="disabled")
        self.mod_commits.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        # 生成功能
        c2 = ctk.CTkFrame(bottom)
        c2.grid(row=0, column=1, padx=(6, 0), sticky="nsew")
        ctk.CTkLabel(c2, text="新增功能（自动生成代码）", font=ctk.CTkFont(size=13, weight="bold")).pack(
            anchor="w", padx=10, pady=(8, 2))
        g = ctk.CTkFrame(c2, fg_color="transparent")
        g.pack(fill="x", padx=8, pady=4)
        g.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(g, text="功能名").grid(row=0, column=0, padx=(0, 6))
        self.feat_name = ctk.CTkEntry(g, placeholder_text="如 合同审批")
        self.feat_name.grid(row=0, column=1, sticky="ew", pady=3)
        ctk.CTkLabel(g, text="字段").grid(row=1, column=0, padx=(0, 6))
        self.feat_fields = ctk.CTkEntry(g, placeholder_text="每行: name:string, amount:number")
        self.feat_fields.grid(row=1, column=1, sticky="ew", pady=3)
        self.btn_gen = ctk.CTkButton(g, text="生成代码", command=self.do_gen_feature)
        self.btn_gen.grid(row=2, column=1, sticky="e", pady=(6, 8))
        self.gen_result = ctk.CTkLabel(c2, text="", wraplength=380, justify="left",
                                       font=ctk.CTkFont(size=11), text_color="gray")
        self.gen_result.pack(anchor="w", padx=10, pady=(0, 8))
        return page

    def _fill_module_lists(self, merged):
        """重建分组模块列表（前端/后端标题 + 模块按钮）。"""
        for child in self.mod_list.winfo_children():
            child.destroy()
        self._mod_buttons = {}
        self._mod_btn_map = {}
        for mtype, label in (("fe", "前端模块"), ("be", "后端模块")):
            names = merged[mtype]
            h = ctk.CTkLabel(self.mod_list, text=f"━━ {label}（{len(names)}）━━",
                             font=ctk.CTkFont(size=12, weight="bold"), text_color="gray")
            h.pack(fill="x", padx=6, pady=(10, 2))
            for n in names:
                b = ctk.CTkButton(self.mod_list, text=n, height=30, corner_radius=6,
                                  anchor="w", fg_color="transparent", hover_color="#e3ecf7",
                                  text_color=("gray10", "gray90"),
                                  command=lambda nn=n: self._select_module(nn))
                b.pack(fill="x", padx=6, pady=1)
                self._mod_buttons[n] = b
                self._mod_btn_map[n] = b

    def _select_module(self, name):
        self._cur_mod = name
        for n, b in self._mod_buttons.items():
            b.configure(fg_color="#dbe4f0" if n == name else "transparent")
        self.show_module_detail(name)

    # ================= 构建页 =================
    def _build_build(self):
        page = ctk.CTkFrame(self._page_host, corner_radius=0, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(0, weight=1)

        body = ctk.CTkScrollableFrame(page)
        body.grid(row=0, column=0, padx=14, pady=14, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)

        # ---- 前端 ----
        fe = ctk.CTkFrame(body)
        fe.grid(row=0, column=0, padx=6, pady=6, sticky="ew")
        fe.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(fe, text="前端 · Node/npm", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=0, column=0, padx=12, pady=(10, 4), sticky="w")
        row_b = ctk.CTkFrame(fe, fg_color="transparent")
        row_b.grid(row=1, column=0, padx=12, sticky="w")
        for i, (act, lbl) in enumerate([("install", "安装依赖"), ("dev", "运行(dev)"),
                                        ("build", "打包(build)"), ("preview", "预览")]):
            ctk.CTkButton(row_b, text=lbl, width=92,
                          command=lambda a=act: self.run_build("fe", a)).grid(row=0, column=i, padx=4, pady=4)
        row_e = ctk.CTkFrame(fe, fg_color="transparent")
        row_e.grid(row=2, column=0, padx=12, pady=(0, 6), sticky="ew")
        row_e.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(row_e, text="环境(mode)").grid(row=0, column=0, padx=(0, 8))
        self.cb_fe_mode = ctk.CTkComboBox(row_e, values=["default"], width=220, state="readonly")
        self.cb_fe_mode.grid(row=0, column=1, sticky="w")
        self.fe_log = self._console_box(fe, 150)
        self.fe_log.grid(row=3, column=0, padx=12, pady=(0, 10), sticky="ew")

        # ---- 后端 ----
        be = ctk.CTkFrame(body)
        be.grid(row=1, column=0, padx=6, pady=6, sticky="ew")
        be.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(be, text="后端 · JDK/Maven", font=ctk.CTkFont(size=15, weight="bold")).grid(
            row=0, column=0, padx=12, pady=(10, 4), sticky="w")
        row_b2 = ctk.CTkFrame(be, fg_color="transparent")
        row_b2.grid(row=1, column=0, padx=12, sticky="w")
        for i, (act, lbl) in enumerate([("install", "安装(install)"), ("compile", "编译"), ("run", "运行(run)"), ("package", "打包(package)")]):
            ctk.CTkButton(row_b2, text=lbl, width=92,
                          command=lambda a=act: self.run_build("be", a)).grid(row=0, column=i, padx=4, pady=4)
        ctk.CTkButton(row_b2, text="启动自检", width=92,
                      command=self.run_self_check).grid(row=0, column=4, padx=4, pady=4)
        sel = ctk.CTkFrame(be, fg_color="transparent")
        sel.grid(row=2, column=0, padx=12, pady=4, sticky="ew")
        sel.grid_columnconfigure(1, weight=1)
        sel.grid_columnconfigure(3, weight=1)
        ctk.CTkLabel(sel, text="启动方式").grid(row=0, column=0, padx=(0, 6))
        self.cb_be_mode = ctk.CTkComboBox(sel, values=["源码运行 (mvn)", "Jar 包运行 (java -jar)"],
                                          width=170, command=self._on_be_mode_changed,
                                          state="readonly")
        self.cb_be_mode.grid(row=0, column=1, padx=(0, 14), sticky="w")
        ctk.CTkLabel(sel, text="启动模块").grid(row=0, column=2, padx=(0, 6))
        self.cb_be_module = ctk.CTkComboBox(sel, values=["（扫描中…）"], width=260,
                                            command=self._on_be_module_changed,
                                            state="readonly")
        self.cb_be_module.grid(row=0, column=3, sticky="w")
        row_cfg = ctk.CTkFrame(be, fg_color="transparent")
        row_cfg.grid(row=3, column=0, padx=12, pady=2, sticky="ew")
        row_cfg.grid_columnconfigure(1, weight=1)
        row_cfg.grid_columnconfigure(3, weight=1)
        ctk.CTkLabel(row_cfg, text="配置文件").grid(row=0, column=0, padx=(0, 6))
        self.cb_be_profile = ctk.CTkComboBox(row_cfg, values=["default"], width=180, state="readonly")
        self.cb_be_profile.grid(row=0, column=1, padx=(0, 14), sticky="w")
        ctk.CTkLabel(row_cfg, text="Jar 包").grid(row=0, column=2, padx=(0, 6))
        self.cb_be_jar = ctk.CTkComboBox(row_cfg, values=["（请先打包）"], width=280,
                                         command=self._on_be_jar_changed, state="readonly")
        self.cb_be_jar.grid(row=0, column=3, sticky="w")
        ctk.CTkButton(row_cfg, text="浏览…", width=70, command=self._browse_be_jar).grid(
            row=0, column=4, padx=6)
        self.btn_be_scan = ctk.CTkButton(be, text="重新扫描后端项目", width=140,
                                         command=self._scan_be_structure)
        self.btn_be_scan.grid(row=4, column=0, padx=12, pady=6, sticky="w")
        self.be_log = self._console_box(be, 220)
        self.be_log.grid(row=5, column=0, padx=12, pady=(0, 12), sticky="ew")
        return page

    def _console_box(self, parent, height):
        box = ctk.CTkTextbox(parent, height=height, font=ctk.CTkFont(family="Consolas", size=12))
        box.configure(state="disabled")
        return box

    # ================= 设置页 =================
    def _build_settings(self):
        page = ctk.CTkFrame(self._page_host, corner_radius=0, fg_color="transparent")
        body = ctk.CTkScrollableFrame(page)
        body.pack(fill="both", expand=True, padx=14, pady=14)
        body.grid_columnconfigure(1, weight=1)

        def _section(title, row):
            ctk.CTkLabel(body, text=title, font=ctk.CTkFont(size=15, weight="bold")).grid(
                row=row, column=0, columnspan=2, padx=4, pady=(12, 2), sticky="w")

        def _row(container, label, widget, r):
            ctk.CTkLabel(container, text=label).grid(row=r, column=0, padx=(0, 8), pady=4, sticky="e")
            widget.grid(row=r, column=1, sticky="ew", pady=4)

        # 前端主程序
        _section("前端主程序（epf-admin-web）", 0)
        fe_box = ctk.CTkFrame(body)
        fe_box.grid(row=1, column=0, columnspan=2, padx=4, sticky="ew")
        fe_box.grid_columnconfigure(1, weight=1)
        self.ed_fe = ctk.CTkEntry(fe_box)
        self.ed_fe_branch = ctk.CTkEntry(fe_box)
        self.ed_fe_dir = ctk.CTkEntry(fe_box, placeholder_text="留空用默认 project/epf-admin-web")
        self.ed_node = ctk.CTkEntry(fe_box)
        _row(fe_box, "仓库地址", self.ed_fe, 0)
        _row(fe_box, "分支", self.ed_fe_branch, 1)
        _row(fe_box, "本地目录", self.ed_fe_dir, 2)
        _row(fe_box, "Node 版本", self.ed_node, 3)
        self.ed_fe.insert(0, self.cfg.fe.get("gitUrl", ""))
        self.ed_fe_branch.insert(0, self.cfg.fe.get("branch", "main"))
        self.ed_fe_dir.insert(0, self.cfg.fe.get("dir", ""))
        self.ed_node.insert(0, self.cfg.node.get("version", "20.11.1"))

        # 后端主程序
        _section("后端主程序（epf-cloud2）", 2)
        be_box = ctk.CTkFrame(body)
        be_box.grid(row=3, column=0, columnspan=2, padx=4, sticky="ew")
        be_box.grid_columnconfigure(1, weight=1)
        self.ed_be = ctk.CTkEntry(be_box)
        self.ed_be_branch = ctk.CTkEntry(be_box)
        self.ed_be_dir = ctk.CTkEntry(be_box, placeholder_text="留空用默认 project/epf-cloud2")
        self.ed_jdk = ctk.CTkEntry(be_box)
        self.ed_mvn_path = ctk.CTkEntry(be_box, placeholder_text="Maven 主目录或 bin/mvn 路径")
        _row(be_box, "仓库地址", self.ed_be, 0)
        _row(be_box, "分支", self.ed_be_branch, 1)
        _row(be_box, "本地目录", self.ed_be_dir, 2)
        _row(be_box, "JDK 版本", self.ed_jdk, 3)
        _row(be_box, "Maven 路径", self.ed_mvn_path, 4)
        self.ed_be.insert(0, self.cfg.be.get("gitUrl", ""))
        self.ed_be_branch.insert(0, self.cfg.be.get("branch", "main"))
        self.ed_be_dir.insert(0, self.cfg.be.get("dir", ""))
        self.ed_jdk.insert(0, self.cfg.jdk.get("version", "17.0.10"))
        self.ed_mvn_path.insert(0, self.cfg.maven.get("path", ""))

        # 模块同步
        _section("模块同步", 4)
        sync_box = ctk.CTkFrame(body)
        sync_box.grid(row=5, column=0, columnspan=2, padx=4, sticky="ew")
        sync_box.grid_columnconfigure(1, weight=1)
        self.ed_stfe = ctk.CTkEntry(sync_box)
        self.ed_stbe = ctk.CTkEntry(sync_box)
        self.chk_auto = ctk.CTkCheckBox(sync_box, text="自动同步：主程序模块目录改动，自动同步回模块源")
        _row(sync_box, "前端模块位置", self.ed_stfe, 0)
        _row(sync_box, "后端模块位置", self.ed_stbe, 1)
        self.ed_stfe.insert(0, self.cfg.syncTargetFe)
        self.ed_stbe.insert(0, self.cfg.syncTargetBe)
        self.chk_auto.grid(row=2, column=1, sticky="w", pady=6)
        self.chk_auto.select() if self.cfg.autoSync else self.chk_auto.deselect()

        # 主程序提交排除模块：路径相对主程序根（如 contract,approval；或 src/modules/contract）
        ctk.CTkLabel(sync_box, text="提交排除模块（逗号分隔）",
                     font=ctk.CTkFont(size=12), text_color="gray").grid(
            row=3, column=0, padx=(0, 8), pady=(10, 4), sticky="e")
        self.ed_excl_fe = ctk.CTkEntry(sync_box,
                                       placeholder_text="前端模块名，如 contract,approval")
        self.ed_excl_fe.grid(row=3, column=1, sticky="ew", pady=(10, 4))
        self.ed_excl_fe.insert(0, self.cfg.feCommitExclude)
        self.ed_excl_be = ctk.CTkEntry(sync_box,
                                       placeholder_text="后端模块名，如 contract,approval")
        self.ed_excl_be.grid(row=4, column=1, sticky="ew", pady=4)
        self.ed_excl_be.insert(0, self.cfg.beCommitExclude)
        # 提示标签（放左下避免占位）
        ctk.CTkLabel(sync_box, text="↳ 提交主程序时这些模块目录改动不会进入 commit",
                     font=ctk.CTkFont(size=10), text_color="gray").grid(
            row=5, column=1, sticky="w", pady=(0, 4))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.grid(row=6, column=0, columnspan=2, pady=14)
        ctk.CTkButton(btns, text="保存设置", width=120, command=self._save_settings).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="读取 Git 信息", width=130, fg_color="gray",
                      command=self._read_git_info).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="提交前端主程序", width=130, fg_color="#2d8a4e",
                      command=lambda: self._commit_main_program("fe")).pack(side="left", padx=8)
        ctk.CTkButton(btns, text="提交后端主程序", width=130, fg_color="#2d8a4e",
                      command=lambda: self._commit_main_program("be")).pack(side="left", padx=8)
        self.git_info = ctk.CTkTextbox(body, height=90, font=ctk.CTkFont(size=11))
        self.git_info.configure(state="disabled")
        self.git_info.grid(row=7, column=0, columnspan=2, padx=4, pady=(8, 12), sticky="ew")
        return page

    # ================= 环境 / Git 信息 =================
    def refresh_env(self):
        nv = runtime.detect_node_version(BASE_DIR, self.cfg)
        jv = runtime.detect_java_version(BASE_DIR, self.cfg)
        mv = runtime.detect_maven_version(BASE_DIR, self.cfg)
        self.env_node.configure(text=f"Node: {nv} ✓" if nv else "Node: 未安装 ✗",
                                text_color=STATUS_COLOR["ok"] if nv else STATUS_COLOR["missing"])
        self.env_java.configure(text=f"Java: {jv} ✓" if jv else "Java: 未安装 ✗",
                                text_color=STATUS_COLOR["ok"] if jv else STATUS_COLOR["missing"])
        self.env_maven.configure(text=f"Maven: {mv} ✓" if mv else "Maven: 未安装 ✗",
                                 text_color=STATUS_COLOR["ok"] if mv else STATUS_COLOR["missing"])

    def _read_git_info(self):
        self._set_git_info("读取中…")

        def _go():
            out = {"fe": {}, "be": {}}
            lines = []
            for which, label in (("fe", "前端"), ("be", "后端")):
                proj = self.cfg.fe_dir(BASE_DIR) if which == "fe" else self.cfg.be_dir(BASE_DIR)
                if (Path(proj) / ".git").exists():
                    g = git_util.info(Path(proj))
                    out[which] = {"remote": g.get("remote") or "", "branch": g.get("branch") or ""}
                    lines.append(f"[{label}] 分支 {g.get('branch') or '-'} | 远端 {g.get('remote') or '-'}")
                    lines.append(f"        最近提交 {g.get('last') or '-'} | 未提交 {'有' if g.get('dirty') else '无'}")
                else:
                    lines.append(f"[{label}] 未克隆/无 git")
            out["_text"] = "\n".join(lines)
            return out

        BgTask(_go, self, self._on_git_info_done).start()

    def _on_git_info_done(self, res):
        if isinstance(res, Exception) or not isinstance(res, dict):
            self._set_git_info(str(res) if res else "读取失败")
            return
        self._set_git_info(res.get("_text", ""))
        # 回显到设置页输入框：远端地址 -> 仓库地址，分支 -> 分支（git 信息自动带出）
        for which, ed, edb in (("fe", self.ed_fe, self.ed_fe_branch),
                               ("be", self.ed_be, self.ed_be_branch)):
            info = res.get(which) or {}
            if info.get("remote"):
                ed.delete(0, "end")
                ed.insert(0, info["remote"])
            if info.get("branch"):
                edb.delete(0, "end")
                edb.insert(0, info["branch"])

    def _set_git_info(self, text):
        self.git_info.configure(state="normal")
        self.git_info.delete("1.0", "end")
        self.git_info.insert("1.0", text)
        self.git_info.configure(state="disabled")

    def refresh_program(self, which):
        card = self.fe_card if which == "fe" else self.be_card
        card._git.configure(text="仓库: 检测中…  分支: -")
        card._upd.configure(text="最近更新: 检测中…")

        def _go():
            proj = self.cfg.fe_dir(BASE_DIR) if which == "fe" else self.cfg.be_dir(BASE_DIR)
            if (Path(proj) / ".git").exists():
                g = git_util.info(Path(proj))
                return {"remote": g.get("remote", ""), "branch": g.get("branch", ""),
                        "upd": project_env.last_update(BASE_DIR, self.cfg, which)}
            return None

        BgTask(_go, self, lambda res, w=which: self._on_card_info(w, res)).start()

    def _on_card_info(self, which, info):
        card = self.fe_card if which == "fe" else self.be_card
        if info:
            remote = info.get("remote") or "-"
            if len(remote) > 38:
                remote = remote[:35] + "…"
            card._git.configure(text=f"仓库: {remote}  分支: {info.get('branch') or '-'}")
            card._upd.configure(text=f"最近更新: {info.get('upd') or '-'}")
        else:
            card._git.configure(text="仓库: -  分支: -")
            card._upd.configure(text="最近更新: 未克隆/无 git")

    def refresh_all(self):
        self.refresh_env()
        self.refresh_program("fe")
        self.refresh_program("be")
        self.refresh_modules()

    # ================= 后端项目识别 =================
    def _ensure_be_dir(self):
        d = str(self.cfg.be_dir(BASE_DIR))
        if Path(d).exists():
            return d
        base = Path(BASE_DIR)
        for _ in range(4):
            base = base.parent
            cand = base / "epf-cloud2"
            if cand.exists():
                self.cfg.be["dir"] = str(cand)
                return str(cand)
        return d

    def _scan_be_structure(self):
        proj = self._ensure_be_dir()
        if not Path(proj).exists():
            self._be_log_append(f"⚠ 后端项目目录不存在：{proj}\n   请在「设置」页填写后端本地目录，或先克隆后端项目。")
            self.cb_be_module.configure(values=["（后端目录未找到）"])
            if hasattr(self, "cb_home_be_proj"):
                self.cb_home_be_proj.configure(values=["（后端目录未找到）"])
            return
        self._be_log_append(f"⟳ 正在扫描后端启动项目（{proj}）…")

        def _go():
            return boot_scan.scan_boot_apps(proj)

        BgTask(_go, self, self._on_be_scan_done).start()

    def _on_be_scan_done(self, res):
        if isinstance(res, Exception):
            self._be_log_append(f"[扫描失败] {res}")
            return
        apps = [a for a in res if a.get("runnable")]
        skipped = len(res) - len(apps)
        if not apps:
            self._be_log_append("未发现可运行的 Spring Boot 项目（请确认后端项目已克隆，且启动类含 main 方法）")
            self.cb_be_module.configure(values=["（未检测到可运行项目）"])
            if hasattr(self, "cb_home_be_proj"):
                self.cb_home_be_proj.configure(values=["（未检测到可运行项目）"])
            return
        self._be_apps = apps
        saved = self.cfg.beStartModule or ""
        labels = [f"{a['module']} | {a['mainClass']}" for a in apps]
        idx = 0
        for i, a in enumerate(apps):
            if a["mainClass"] == saved or a["module"] == saved:
                idx = i
                break
        self.cb_be_module.configure(values=labels)
        self.cb_be_module.set(labels[idx])
        # 首页运行项目下拉
        if hasattr(self, "cb_home_be_proj"):
            home_labels = [a["module"] for a in apps]
            self.cb_home_be_proj.configure(values=home_labels)
            self.cb_home_be_proj.set(home_labels[idx])
        # 恢复启动方式（mvn/jar）
        self.cb_be_mode.set("Jar 包运行 (java -jar)" if self.cfg.beStartMode == "jar" else "源码运行 (mvn)")
        tip = f"✓ 自动识别 {len(apps)} 个可运行的 Spring Boot 项目"
        if skipped:
            tip += f"（跳过 {skipped} 个无 main 方法的启动类）"
        self._be_log_append(tip)
        self._fill_be_profiles()
        self._fill_be_jars()

    def _on_be_module_changed(self, _v):
        self._fill_be_profiles()
        self._fill_be_jars()
        self._sync_home_be_proj()

    def _on_home_be_proj_changed(self, _v):
        # 首页切换项目 -> 同步构建页启动模块
        if not self._be_apps:
            return
        name = self.cb_home_be_proj.get()
        for a in self._be_apps:
            if a["module"] == name:
                self.cb_be_module.set(f"{a['module']} | {a['mainClass']}")
                break
        self._fill_be_profiles()
        self._fill_be_jars()

    def _sync_home_be_proj(self):
        if not hasattr(self, "cb_home_be_proj") or not self._be_apps:
            return
        cur = self.cb_be_module.get()
        for a in self._be_apps:
            if f"{a['module']} | {a['mainClass']}" == cur:
                self.cb_home_be_proj.set(a["module"])
                break

    def _fill_be_profiles(self):
        a = self._be_module_current()
        if not a:
            return
        module_dir = Path(self.cfg.be_dir(BASE_DIR)) / a["module"]
        profs = boot_scan.scan_profiles(module_dir)
        self._be_profiles = profs
        labels = [f"{p['name']} ({p['file']})" for p in profs]
        saved = self.cfg.beProfile or ""
        idx = 0
        for i, p in enumerate(profs):
            if p["name"] == saved:
                idx = i
                break
        self.cb_be_profile.configure(values=labels)
        self.cb_be_profile.set(labels[idx])

    def _fill_be_jars(self):
        a = self._be_module_current()
        if not a:
            return
        module_dir = Path(self.cfg.be_dir(BASE_DIR)) / a["module"]
        jars = boot_scan.scan_module_jars(module_dir)
        self._be_jars = jars
        saved = self.cfg.beJarPath or ""
        if not jars:
            self.cb_be_jar.configure(values=["（未找到 jar，请先打包(package)）"])
            self.cb_be_jar.set("（未找到 jar，请先打包(package)）")
            return
        labels = []
        idx = 0
        for i, j in enumerate(jars):
            tag = "可执行" if j["executable"] else "普通"
            labels.append(f"[{tag}] {j['name']}")
            if saved and (j["path"] == saved or Path(j["path"]).name == Path(saved).name):
                idx = i
        self.cb_be_jar.configure(values=labels)
        self.cb_be_jar.set(labels[idx])

    def _be_module_current(self):
        cur = self.cb_be_module.get() if hasattr(self, "cb_be_module") else ""
        for a in self._be_apps:
            if f"{a['module']} | {a['mainClass']}" == cur:
                return a
        return self._be_apps[0] if self._be_apps else None

    def _be_run_params(self):
        a = self._be_module_current()
        module = a["module"] if a else ""
        main_class = a["mainClass"] if a else ""
        profile = self.cb_be_profile.get().split(" ")[0] if hasattr(self, "cb_be_profile") else ""
        mode = "jar" if self.cb_be_mode.get().startswith("Jar") else "mvn"
        jar_path = self._jar_selected_path() if mode == "jar" else ""
        # 记住选择
        if a:
            self.cfg.beStartModule = main_class
            self.cfg.beProfile = profile
            self.cfg.beStartMode = mode
            self.cfg.beJarPath = jar_path
            try:
                self.cfg.save(CONFIG_PATH)
            except Exception:  # noqa: BLE001
                pass
        return module, main_class, profile, mode, jar_path

    def _jar_index(self):
        try:
            values = list(self.cb_be_jar.cget("values"))
            cur = self.cb_be_jar.get()
            return values.index(cur) if cur in values else 0
        except Exception:  # noqa: BLE001
            return 0

    def _jar_selected_path(self):
        idx = self._jar_index()
        return self._be_jars[idx]["path"] if self._be_jars and idx < len(self._be_jars) else ""

    def _on_be_mode_changed(self, _v):
        self.cfg.beStartMode = "jar" if self.cb_be_mode.get().startswith("Jar") else "mvn"
        try:
            self.cfg.save(CONFIG_PATH)
        except Exception:  # noqa: BLE001
            pass
        if self.cb_be_mode.get().startswith("Jar"):
            self._fill_be_jars()

    def _on_be_jar_changed(self, _v):
        self.cfg.beJarPath = self._jar_selected_path()
        try:
            self.cfg.save(CONFIG_PATH)
        except Exception:  # noqa: BLE001
            pass

    def _browse_be_jar(self):
        path = filedialog.askopenfilename(title="选择后端 Jar 包", filetypes=[("Jar 包", "*.jar")])
        if not path:
            return
        labels = list(self.cb_be_jar.cget("values")) + [f"[自定义] {Path(path).name}"]
        self._be_jars.append({"name": Path(path).name, "path": path, "executable": True})
        self.cb_be_jar.configure(values=labels)
        self.cb_be_jar.set(labels[-1])
        self.cfg.beJarPath = path
        try:
            self.cfg.save(CONFIG_PATH)
        except Exception:  # noqa: BLE001
            pass

    # ================= 程序运行 =================
    def _card_st(self, which):
        return self.fe_card._st if which == "fe" else self.be_card._st

    def _log_home(self, mtype, msg):
        box = self.home_fe_console if mtype == "fe" else self.home_be_console
        self._console_append(box, msg)

    def run_program(self, which):
        proc = self._fe_proc if which == "fe" else self._be_proc
        if proc and proc.is_running():
            self._toast("已在运行")
            return
        action = "dev" if which == "fe" else "run"
        label = "前端" if which == "fe" else "后端"
        module = main_class = profile = smode = jpath = ""
        if which == "be":
            module, main_class, profile, smode, jpath = self._be_run_params()
        rp = runner.RunProcess(BASE_DIR, self.cfg, which, action,
                               module=module, main_class=main_class, profile=profile,
                               fe_mode=self.cb_fe_mode.get() if which == "fe" else "",
                               start_mode=smode, jar_path=jpath)
        rp.start(
            on_log=lambda line, w=which: self._ui(self._log_home, w, line),
            on_finished=lambda code, w=which: self._ui(self._on_program_finished, w, code),
        )
        if which == "fe":
            self._fe_proc = rp
        else:
            self._be_proc = rp
        self._log_home(which, f"▶ 启动{label} ({action})…")
        self._card_st(which).configure(text="启动中…", text_color=STATUS_COLOR["dirty"])

    def stop_program(self, which):
        proc = self._fe_proc if which == "fe" else self._be_proc
        port = self.cfg.fePort if which == "fe" else self.cfg.bePort
        if proc and proc.is_running():
            proc.stop()
            self._log_home(which, f"■ 已请求停止{'前端' if which == 'fe' else '后端'}")
        else:
            self._toast("未在运行")
        # 兜底：先杀进程树后，若端口仍被占用则按端口强杀，确保端口一定释放
        hint = self._port_hint(which)
        freed = port_util.ensure_port_free(port, hint=hint, wait=5.0)
        self._card_st(which).configure(text="已停止", text_color=STATUS_COLOR["stopped"])
        if freed:
            self._log_home(which, f"■ 端口 {port} 已释放")
        else:
            self._log_home(which, f"⚠ 端口 {port} 仍被其他进程占用（已跳过，未强行结束无关进程）")

    def _port_hint(self, which):
        """返回端口占用进程的校验关键字（项目目录名），防止误杀无关进程。"""
        proj = self.cfg.fe_dir(BASE_DIR) if which == "fe" else self.cfg.be_dir(BASE_DIR)
        name = Path(proj).name
        return name if name else ("epf-admin-web" if which == "fe" else "epf-cloud2")

    def _refresh_port_status(self):
        """定时（2s/次）按端口探测刷新首页卡片状态：端口在监听 = 运行中。"""
        try:
            for which, proc in (("fe", self._fe_proc), ("be", self._be_proc)):
                port = self.cfg.fePort if which == "fe" else self.cfg.bePort
                st = self._card_st(which)
                if port_util.port_in_use(port):
                    st.configure(text=f"运行中 · 端口 {port}", text_color=STATUS_COLOR["running"])
                elif proc and proc.is_running():
                    st.configure(text="启动中…", text_color=STATUS_COLOR["dirty"])
                else:
                    st.configure(text="已停止", text_color=STATUS_COLOR["stopped"])
        except Exception:  # noqa: BLE001
            pass
        try:
            self.after(2000, self._refresh_port_status)
        except Exception:  # noqa: BLE001
            pass

    def _on_program_finished(self, which, code):
        self._card_st(which).configure(text="已停止", text_color=STATUS_COLOR["stopped"])
        self._log_home(which, f"■ 已停止（退出码 {code}）")
        # 进程退出后若端口还挂着（僵尸 java/node），按端口兜底清理
        port = self.cfg.fePort if which == "fe" else self.cfg.bePort
        hint = self._port_hint(which)
        port_util.kill_port(port, hint=hint)

    def run_build(self, which, action):
        box = self.fe_log if which == "fe" else self.be_log
        module = main_class = profile = smode = jpath = ""
        if which == "be":
            module, main_class, profile, smode, jpath = self._be_run_params()
            # —— 后端启动前自检：毒类阻止 / 源码时效警告 ——
            if action == "run" and not self._pre_run_check(box):
                return
        rp = runner.RunProcess(BASE_DIR, self.cfg, which, action,
                               module=module, main_class=main_class, profile=profile,
                               fe_mode=self.cb_fe_mode.get() if which == "fe" else "",
                               start_mode=smode, jar_path=jpath)
        rp.start(
            on_log=lambda line, c=box: self._ui(self._console_append, c, line),
            on_finished=lambda code, w=which, a=action, c=box: self._on_build_finished(w, a, code, c),
        )
        extra = ""
        if which == "be":
            extra = f"  [{module or '?'}]"
            if smode == "jar" and jpath:
                extra += f" jar={Path(jpath).name}"
            elif main_class:
                extra += f" (mvn {main_class})"
            if profile and profile != "default":
                extra += f" profile={profile}"
        self._console_append(box, f"▶ {which} {action}…{extra}")
        # 后端启动后：后台轮询端口，确认真正就绪
        if which == "be" and action == "run":
            threading.Thread(target=self._wait_be_ready, args=(box,), daemon=True).start()

    # ================= 后端启动自检（毒类 / 时效 / 就绪） =================
    def _pre_run_check(self, box):
        """后端 run 前：毒类 → 阻止启动；源码比 jar 新 → 警告（可继续）。True=允许启动。"""
        try:
            poisoned = health_check.scan_poison(self.cfg, BASE_DIR)
        except Exception as e:  # noqa: BLE001
            self._console_append(box, f"[自检] 毒类扫描异常：{e}（放行启动）")
            poisoned = []
        if poisoned:
            names = ", ".join(f"{p['module']}({p['count']})" for p in poisoned)
            self._console_append(box, f"[自检] ✘ 检测到编译残留错误（poison class）：{names}")
            self._warn("启动自检未通过",
                       "依赖模块 .m2 jar 中存在编译残留错误（Unresolved compilation problem），"
                       "相关接口启动后必然 500。\n\n请先修复源码（如缺 import），"
                       "再点「安装(install)」重新编译，然后启动。")
            return False
        self._console_append(box, "[自检] ✔ .m2 依赖 jar 无编译残留错误")
        try:
            stale = health_check.check_staleness(self.cfg, BASE_DIR)
        except Exception as e:  # noqa: BLE001
            self._console_append(box, f"[自检] 时效对比异常：{e}（放行启动）")
            stale = []
        if stale:
            names = ", ".join(s["module"] for s in stale)
            self._console_append(box, f"[自检] ⚠ 源码比已安装 jar 新：{names}（启动将运行旧版本）")
            if not self._ask_yes_no("检测到源码未安装",
                                    f"以下模块源码比 .m2 里的 jar 新：{names}\n\n"
                                    "直接启动将运行【旧版本】代码。\n建议先点「安装(install)」再启动。\n\n仍要直接启动吗？"):
                return False
        return True

    def _on_build_finished(self, which, action, code, box):
        """构建结束后钩子：install 成功 → 后台复核 .m2 jar 是否干净。"""
        if which == "be" and action == "install" and code == 0:
            BgTask(lambda: health_check.scan_poison(self.cfg, BASE_DIR, include_execute=True), self,
                   lambda res: self._after_install_check(res, box)).start()

    def _after_install_check(self, poisoned, box):
        if isinstance(poisoned, Exception):
            self._console_append(box, f"[自检] install 后复核异常：{poisoned}")
            return
        if poisoned:
            names = ", ".join(f"{p['module']}({p['count']})" for p in poisoned)
            self._console_append(box,
                                 f"[自检] ⚠ install 完成，但检测到编译残留错误（poison class）：{names}\n"
                                 "       存在编译错误的类，相关接口会 500。请检查源码（如缺 import）后重新安装。")
        else:
            self._console_append(box, "[自检] ✔ install 产物无编译残留错误（poison class）")

    def _wait_be_ready(self, box):
        ok = health_check.wait_backend(self.cfg)
        port = health_check.be_port(self.cfg)
        msg = f"✅ 后端已就绪：http://localhost:{port}/epf-admin/（可刷新浏览器）" if ok \
              else f"⚠ 后端启动超时（{port} 未响应），请查看上方日志排查"
        self._ui(self._console_append, box, msg)

    def run_self_check(self):
        """手动「启动自检」：毒类（全量）+ 时效 + 端口状态。"""
        def _go():
            lines = ["──── 后端启动自检 ────"]
            try:
                poisoned = health_check.scan_poison(self.cfg, BASE_DIR, include_execute=True)
            except Exception as e:  # noqa: BLE001
                poisoned = None
                lines.append(f"[自检错误] 毒类扫描失败：{e}")
            if poisoned is None:
                pass
            elif not poisoned:
                lines.append("✔ .m2 依赖 jar 无编译残留错误（poison class）")
            else:
                for p in poisoned:
                    lines.append(f"✘ 毒类 {p['count']} 处：{Path(p['jar']).name}（模块 {p['module']}）")
                lines.append("  → 存在编译错误残留，请修复源码后重新「安装(install)」")
            try:
                stale = health_check.check_staleness(self.cfg, BASE_DIR)
            except Exception as e:  # noqa: BLE001
                stale = None
                lines.append(f"[自检错误] 时效对比失败：{e}")
            if stale:
                for s in stale:
                    lines.append(f"⚠ 源码比 jar 新：{s['module']} → 先「安装(install)」再启动")
            elif stale is not None:
                lines.append("✔ 依赖模块源码未超出已安装 jar")
            port = health_check.be_port(self.cfg)
            up = port_util.port_in_use(port)
            lines.append(("✔ 后端端口 %d 已在监听" % port) if up else ("○ 后端端口 %d 空闲（未启动）" % port))
            lines.append("──── 自检完成 ────")
            return "\n".join(lines)

        def _done(text):
            self._ui(self._console_append, self.be_log, text)

        BgTask(_go, self, _done).start()

    def _be_log_append(self, text):
        self._console_append(self.be_log, text)

    # ================= 模块操作 =================
    def refresh_modules(self):
        merged = self._collect_modules()
        self._fill_module_lists(merged)
        fe_n, be_n = len(merged["fe"]), len(merged["be"])
        self._toast(f"模块列表已刷新：前端 {fe_n} 个，后端 {be_n} 个")

    def _collect_modules(self):
        dir_mods = module_env.scan_dir_modules(BASE_DIR, self.cfg)
        self._dir_mod_types = {m["name"]: m["type"] for m in dir_mods}
        cfg_names = {m["name"]: m.get("type", "fe") for m in self.cfg.modules}
        merged = {"fe": [], "be": []}
        for mtype in ("fe", "be"):
            names = [n for n, t in cfg_names.items() if t == mtype]
            names += [m["name"] for m in dir_mods if m["type"] == mtype and m["name"] not in cfg_names]
            merged[mtype] = names
        return merged

    def _selected_module(self):
        return self._cur_mod

    def _cur_or_selected(self):
        return self._cur_mod

    def show_module_detail(self, name):
        self._cur_mod = name
        if not name:
            return
        rec = self.cfg.module_record(name)
        mtype = (rec.get("type") if rec else None) or self._dir_mod_types.get(name, "fe")
        self.md_name.configure(text=name)
        self.md_type.configure(text=mtype)
        if rec:
            addr = rec.get("gitUrl") or ""
            if not addr:
                src_path = rec.get("srcPath") or str(self.cfg.module_dir_resolve(BASE_DIR, name))
                addr = "本地: " + src_path
        else:
            addr = "-"
        self._set_entry(self.md_src, addr)
        try:
            if mtype == "fe":
                tgt_dir = Path(self.cfg.fe_dir(BASE_DIR)) / "src" / "modules"
            else:
                tgt_dir = Path(self.cfg.be_dir(BASE_DIR)) / "epf-admin" / "modules"
            self._set_entry(self.md_sync, str(tgt_dir / name))
        except Exception:  # noqa: BLE001
            self._set_entry(self.md_sync, "-")
        self.md_branch.configure(text=(rec.get("branch") or "-") if rec else "-")
        self.do_module_read_git(silent=True)

        def _go():
            try:
                return module_env.module_commits(BASE_DIR, self.cfg, name, 10)
            except Exception as e:  # noqa: BLE001
                return [f"[读取失败] {e}"]

        BgTask(_go, self, lambda res, n=name: self._on_commits(n, res)).start()

    def _on_commits(self, name, res):
        if name != self._cur_mod:
            return
        text = "\n".join(res) if res and not isinstance(res, Exception) else "无提交记录"
        self.mod_commits.configure(state="normal")
        self.mod_commits.delete("1.0", "end")
        self.mod_commits.insert("1.0", text)
        self.mod_commits.configure(state="disabled")

    @staticmethod
    def _set_entry(entry, text):
        entry.configure(state="normal")
        entry.delete(0, "end")
        entry.insert(0, text)
        entry.configure(state="readonly")

    def do_module_read_git(self, silent=False):
        name = self._cur_mod
        if not name:
            if not silent:
                self._warn("提示", "请先选择一个模块")
            return
        d = self.cfg.module_dir_resolve(BASE_DIR, name)
        if not (d / ".git").exists():
            self.md_status.configure(text="本地模块（无 Git）")
            self.md_last.configure(text="-")
            self.md_dirty.configure(text="-")
            return
        BgTask(lambda: git_util.info(d), self,
               lambda res, n=name: self._on_mod_git(n, res)).start()

    def _on_mod_git(self, name, res):
        if name != self._cur_mod or isinstance(res, Exception) or not res:
            if name == self._cur_mod:
                self.md_status.configure(text="读取失败")
            return
        self.md_branch.configure(text=res.get("branch") or "-")
        remote = res.get("remote") or ""
        if remote:
            self._set_entry(self.md_src, remote)
        self.md_status.configure(text="Git 仓库")
        self.md_last.configure(text=res.get("last") or "-")
        self.md_dirty.configure(text="有" if res.get("dirty") else "无")

    def do_module_pull(self):
        name = self._cur_mod
        if not name:
            self._warn("提示", "请先选择一个模块")
            return
        d = self.cfg.module_dir_resolve(BASE_DIR, name)
        if not (d / ".git").exists():
            self._warn("提示", "该模块不是 Git 仓库，无法拉取")
            return
        branch = (self.cfg.module_record(name) or {}).get("branch") or None

        def _go():
            return git_util.pull(str(d), branch=branch)

        BgTask(_go, self, lambda res, n=name: self._on_mod_pull(n, res)).start()
        self._toast(f"正在拉取 {name}…")

    def _on_mod_pull(self, name, res):
        if isinstance(res, Exception) or res is False:
            self._warn("拉取失败", f"{name}: {res}")
        else:
            self._toast(f"已拉取 {name}")
            self.do_module_read_git(silent=True)

    def do_sync_selected(self):
        name = self._cur_mod
        if not name:
            self._warn("提示", "请先选择一个模块")
            return

        def _go():
            sync.sync_module(BASE_DIR, self.cfg, name)
            self._update_snap(name)
            self._save_snap()
            return "ok"

        BgTask(_go, self, lambda res: self._toast(
            f"同步完成 {name}" if res == "ok" else f"同步失败 {name}: {res}")).start()

    def do_pull_from_total(self):
        name = self._cur_mod
        if not name:
            self._warn("提示", "请先选择一个模块")
            return
        if not self.cfg.module_dir_resolve(BASE_DIR, name).exists():
            self._warn("提示", "模块源文件夹不存在，无法拉回")
            return

        def _go():
            snap = self._snap.get(name, {"src": {}, "tgt": {}})
            return module_env.sync_module_pull(BASE_DIR, self.cfg, name,
                                               snap["src"], snap["tgt"], self._log_sync)

        BgTask(_go, self, lambda res, n=name: self._on_pull_done(n, res)).start()
        self._toast(f"正在从主程序同步回模块源 {name}…")

    def _on_pull_done(self, name, res):
        if isinstance(res, Exception):
            self._warn("同步失败", f"{name}: {res}")
            return
        if isinstance(res, tuple) and len(res) == 2:
            self._snap[name] = {"src": res[0], "tgt": res[1]}
        self._save_snap()
        self._toast(f"已从主程序同步回模块源 {name}")
        self.show_module_detail(name)

    def do_commit_selected(self):
        name = self._cur_mod
        if not name:
            self._warn("提示", "请先选择一个模块")
            return
        d = self.cfg.module_dir_resolve(BASE_DIR, name)
        if not (d / ".git").exists():
            self._warn("提示", f"模块「{name}」是本地文件夹导入的，不是 Git 仓库，无法提交/推送。\n"
                              "如需提交，请改用「拉取 Git 项目」方式导入，或在该目录手动 git init。")
            return
        msg = self._ask_text("提交并推送", "提交信息：")
        if not msg or not msg.strip():
            return
        m = msg.strip()

        def _go():
            return module_env.commit_push(BASE_DIR, self.cfg, name, m)

        BgTask(_go, self, lambda res, n=name: self._on_commit_done(n, res)).start()

    def _on_commit_done(self, name, res):
        if isinstance(res, Exception):
            self._warn("提交失败", f"{name}: {res}")
        else:
            self._toast(f"已提交并推送 {name}")
            self.show_module_detail(name)

    def do_add_module(self):
        name = self._ask_text("新增模块", "模块名（英文，如 contract-approval）：")
        if not name or not name.strip():
            return
        name = name.strip()
        if self.cfg.module_record(name):
            self._warn("提示", f"模块已存在: {name}")
            return
        mtype = self._ask_choice("模块类型", "选择类型", ["fe", "be"])
        if not mtype:
            return
        url = self._ask_text("Git 地址", "Git 仓库地址（留空则仅创建本地目录）：")
        if url is None:
            return
        url = url.strip()
        branch = self._ask_text("分支", "分支（默认 main）：", "main") or "main"

        def _go():
            if url:
                module_env.add_module(BASE_DIR, self.cfg, name, mtype, url, branch)
            else:
                d = self.cfg.module_dir(BASE_DIR, name)
                d.mkdir(parents=True, exist_ok=True)
                self.cfg.modules.append({"name": name, "type": mtype, "gitUrl": "", "branch": branch})
            return "ok"

        BgTask(_go, self, lambda res, n=name: self._on_add_done(n, res)).start()
        self._toast(f"正在新增模块 {name}…")

    def do_import_module(self):
        mtype = self._ask_choice("导入模块", "该模块导入到前端还是后端？", ["前端 (fe)", "后端 (be)"])
        if not mtype:
            return
        mtype = "fe" if mtype.startswith("前端") else "be"
        src = self._ask_choice("导入模块", "选择导入方式", ["导入本地文件夹", "拉取 Git 项目"])
        if not src:
            return
        if src == "导入本地文件夹":
            self._import_local_folder(mtype)
        else:
            self._import_git_project(mtype)

    def _import_git_project(self, preset_type=None):
        name = self._ask_text("拉取 Git 项目", "模块名（英文，如 contract-approval）：")
        if not name or not name.strip():
            return
        name = name.strip()
        if self.cfg.module_record(name):
            self._warn("提示", f"模块已存在: {name}")
            return
        mtype = preset_type
        if not mtype:
            mtype = self._ask_choice("模块类型", "选择类型", ["fe", "be"])
            if not mtype:
                return
        url = self._ask_text("Git 地址", "Git 仓库地址：")
        if not url or not url.strip():
            return
        url = url.strip()
        branch = self._ask_text("分支", "分支（默认 main）：", "main") or "main"

        def _go():
            module_env.add_module(BASE_DIR, self.cfg, name, mtype, url, branch)
            return "ok"

        BgTask(_go, self, lambda res, n=name: self._on_add_done(n, res)).start()
        self._toast(f"正在拉取 Git 项目 {name}…")

    def _import_local_folder(self, preset_type=None):
        folder = filedialog.askdirectory(title="选择模块文件夹", initialdir=str(BASE_DIR))
        if not folder:
            return
        folder = Path(folder)
        name = self._ask_text("导入本地文件夹", "模块名（英文，默认用文件夹名）：", folder.name)
        if not name or not name.strip():
            return
        name = name.strip()
        if self.cfg.module_record(name):
            self._warn("提示", f"模块已存在: {name}")
            return
        mtype = preset_type
        if not mtype:
            mtype = self._ask_choice("模块类型", "选择类型", ["fe", "be"])
            if not mtype:
                return

        def _go():
            self.cfg.modules.append({"name": name, "type": mtype, "gitUrl": "", "branch": "",
                                     "local": True, "srcPath": str(folder)})
            return "ok"

        BgTask(_go, self, lambda res, n=name: self._on_add_done(n, res)).start()
        self._toast(f"正在导入本地文件夹 {name}…")

    def _on_add_done(self, name, res):
        if isinstance(res, Exception):
            self._warn("新增失败", f"模块 {name} 创建失败: {res}")
            return
        self.cfg.save(CONFIG_PATH)
        self.refresh_modules()
        self._rebuild_snap()
        self._toast(f"模块 {name} 已添加")

    def do_open_module(self):
        name = self._cur_mod
        if not name:
            return
        d = self.cfg.module_dir_resolve(BASE_DIR, name)
        if d.exists():
            git_util.open_dir(d)
        else:
            self._warn("提示", f"模块目录不存在: {name}")

    def do_delete_module(self):
        name = self._cur_mod
        if not name:
            self._warn("提示", "请先选择一个模块")
            return
        yes = self._ask_yes_no("删除模块", f"确定删除模块「{name}」？\n\n勾选「同时删除文件夹」可一并清理模块目录（含同步目标）。\n当前为安全模式：仅移除记录，不删除文件夹。")
        if not yes:
            return
        self.cfg.modules = [m for m in self.cfg.modules if m["name"] != name]
        self._snap.pop(name, None)
        self._save_snap()
        self.cfg.save(CONFIG_PATH)
        self.refresh_modules()
        self._rebuild_snap()
        self._toast(f"模块 {name} 已删除（记录）")

    # ================= 新增功能（生成代码）=================
    def do_gen_feature(self):
        name = self._cur_mod
        if not name:
            self._warn("提示", "请先在模块列表选择一个模块")
            return
        fname = self.feat_name.get().strip()
        if not fname:
            self._warn("提示", "请填写功能名")
            return
        fields_text = self.feat_fields.get()
        fields = []
        for line in fields_text.splitlines():
            line = line.strip()
            if not line:
                continue
            if ":" not in line:
                self._warn("提示", f"字段格式应为 name:string 每行一个，出错行: {line}")
                return
            k, v = line.split(":", 1)
            fields.append((k.strip(), v.strip()))

        def _go():
            return module_env.gen_feature(BASE_DIR, self.cfg, name, fname, fields)

        BgTask(_go, self, lambda res: self._on_gen_done(res)).start()
        self.gen_result.configure(text="正在生成…")

    def _on_gen_done(self, res):
        if isinstance(res, Exception):
            self.gen_result.configure(text=f"生成失败：{res}", text_color=STATUS_COLOR["missing"])
        else:
            self.gen_result.configure(text=str(res), text_color=STATUS_COLOR["ok"])

    # ================= 同步记录 / 自动同步 =================
    def _log_sync(self, mtype, msg):
        # 子线程调用 -> 主线程显示
        self._ui(self._on_log_sync, mtype, msg)

    def _on_log_sync(self, mtype, msg):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self._console_append(self.sync_log, line)
        try:
            self._sync_log_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self._sync_log_file, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:  # noqa: BLE001
            pass
        self._log_home(mtype, msg)

    def _load_sync_log_ui(self):
        try:
            if self._sync_log_file.exists():
                for ln in self._sync_log_file.read_text(encoding="utf-8").splitlines()[-200:]:
                    self._console_append(self.sync_log, ln)
        except Exception:  # noqa: BLE001
            pass

    def _start_auto_sync(self):
        self._auto_sync_tick()

    def _auto_sync_tick(self):
        # 每 5 秒轮询：主程序模块目录改动 -> 同步回模块源（替代原 QFileSystemWatcher 的准实时方案）
        if self.cfg.autoSync and not self._sync_running:
            names = [m["name"] for m in self.cfg.modules if m.get("auto_sync", True)]
            if names:
                self._sync_running = True
                BgTask(lambda: self._auto_sync_all_go(names), self, self._on_auto_done).start()
        self._auto_sync_tick_id = self.after(5000, self._auto_sync_tick)

    def _auto_sync_all_go(self, names):
        changed = False
        for name in names:
            snap = self._snap.get(name, {"src": {}, "tgt": {}})
            try:
                ns, nt = module_env.sync_module_pull(BASE_DIR, self.cfg, name,
                                                     snap["src"], snap["tgt"], self._log_sync)
            except Exception:  # noqa: BLE001
                continue
            if ns != snap.get("src") or nt != snap.get("tgt"):
                changed = True
            self._snap[name] = {"src": ns, "tgt": nt}
        return changed

    def _on_auto_done(self, changed):
        self._sync_running = False
        self._save_snap()

    def _update_snap(self, name):
        src = self.cfg.module_dir_resolve(BASE_DIR, name)
        tgt = self.cfg.sync_target(BASE_DIR, name)
        self._snap[name] = {"src": module_env._snap_dir(src), "tgt": module_env._snap_dir(tgt)}

    def _rebuild_snap(self):
        for m in self.cfg.modules:
            self._update_snap(m["name"])
        self._save_snap()

    def _load_snap(self):
        try:
            if self._snap_file.exists():
                data = json.loads(self._snap_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._snap = data
        except Exception:  # noqa: BLE001
            pass

    def _save_snap(self):
        try:
            self._snap_file.parent.mkdir(parents=True, exist_ok=True)
            self._snap_file.write_text(json.dumps(self._snap, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    # ================= 更新 / 缺失检查 =================
    def update_program(self, which):
        proj = self.cfg.fe_dir(BASE_DIR) if which == "fe" else self.cfg.be_dir(BASE_DIR)
        pc = self.cfg.fe if which == "fe" else self.cfg.be
        label = "前端" if which == "fe" else "后端"
        branch = pc.get("branch") or "main"
        self._log_home(which, f"⟳ Git 更新 {label}（fetch + 落后检查）…")

        def _go():
            out = []
            try:
                out.append(("fetch", git_util.fetch(Path(proj))))
            except git_util.GitError as e:
                return [("fetch_err", str(e))]
            behind, ahead = git_util.ahead_behind(Path(proj), branch=branch)
            out.append(("status", f"落后 {behind} 个提交 / 领先 {ahead} 个（远端 origin/{branch}）"))
            if behind > 0:
                try:
                    pull_msg = git_util.pull(Path(proj), branch=branch)
                    out.append(("pull", pull_msg))
                except git_util.GitError as e:
                    out.append(("pull_err", str(e)))
            else:
                out.append(("pull_skip", "已是最新，无需 pull"))
            return out

        BgTask(_go, self, lambda res, w=which, l=label: self._on_update_done(w, l, res)).start()

    def _on_update_done(self, which, label, res):
        if isinstance(res, Exception):
            self._log_home(which, f"[更新失败] {res}")
        elif isinstance(res, list):
            for tag, msg in res:
                if tag == "fetch_err":
                    self._log_home(which, f"[fetch 失败] {msg}")
                elif tag == "status":
                    self._log_home(which, f"  {msg}")
                elif tag == "pull":
                    self._log_home(which, f"✓ 已拉取更新：{msg}".strip() or "✓ 已拉取更新")
                elif tag == "pull_skip":
                    self._log_home(which, f"✓ {msg}")
                elif tag == "pull_err":
                    self._log_home(which, f"[pull 失败] {msg}")
        self.refresh_program(which)

    def _check_missing_modules(self):
        missing = [m for m in self.cfg.modules
                   if not self.cfg.module_dir_resolve(BASE_DIR, m["name"]).exists()]
        if not missing:
            return
        items = "\n".join(f"• {m['name']} ({m.get('type', '?')})" for m in missing)
        if self._ask_yes_no("模块文件夹缺失",
                            f"以下 {len(missing)} 个模块的文件夹不存在（可能已被移动或删除）：\n{items}\n\n"
                            "是否删除这些模块记录？（不会删除其它文件）"):
            miss = {m["name"] for m in missing}
            self.cfg.modules = [m for m in self.cfg.modules if m["name"] not in miss]
            self.cfg.save(CONFIG_PATH)
            self.refresh_modules()
            self._rebuild_snap()
            self._toast(f"已清理 {len(miss)} 个缺失模块的记录")

    # ================= 设置保存 =================
    def _save_settings(self):
        self.cfg.fe["gitUrl"] = self.ed_fe.get().strip()
        self.cfg.fe["branch"] = self.ed_fe_branch.get().strip() or "main"
        self.cfg.fe["dir"] = self.ed_fe_dir.get().strip()
        self.cfg.be["gitUrl"] = self.ed_be.get().strip()
        self.cfg.be["branch"] = self.ed_be_branch.get().strip() or "main"
        self.cfg.be["dir"] = self.ed_be_dir.get().strip()
        self.cfg.node["version"] = self.ed_node.get().strip() or "20.11.1"
        self.cfg.jdk["version"] = self.ed_jdk.get().strip() or "17.0.10"
        self.cfg.maven["path"] = self.ed_mvn_path.get().strip()
        self.cfg.syncTargetFe = self.ed_stfe.get().strip()
        self.cfg.syncTargetBe = self.ed_stbe.get().strip()
        self.cfg.autoSync = bool(self.chk_auto.get())
        self.cfg.feCommitExclude = self.ed_excl_fe.get().strip()
        self.cfg.beCommitExclude = self.ed_excl_be.get().strip()
        try:
            self.cfg.save(CONFIG_PATH)
            self._toast("设置已保存")
        except Exception as e:  # noqa: BLE001
            self._warn("保存失败", str(e))
        self.refresh_all()

    def _commit_main_program(self, which):
        """提交主程序并推送：自动排除配置的模块目录。"""
        proj = Path(self.cfg.fe_dir(BASE_DIR)) if which == "fe" else Path(self.cfg.be_dir(BASE_DIR))
        label = "前端" if which == "fe" else "后端"
        excl_str = self.cfg.feCommitExclude if which == "fe" else self.cfg.beCommitExclude
        exclude_names = [n.strip() for n in excl_str.split(",") if n.strip()]
        # 排除路径相对主程序根：同步目标 + 模块名（保留 .git 让 git 处理子模块标记）
        if which == "fe":
            sync_target = self.cfg.syncTargetFe.strip()
        else:
            sync_target = self.cfg.syncTargetBe.strip()
        excludes = []
        if sync_target:
            for name in exclude_names:
                excludes.append(f"{sync_target.rstrip('/')}/{name}")
        if not (proj / ".git").exists():
            self._warn("提示", f"{label}主程序不是 Git 仓库：{proj}")
            return
        msg = self._ask_text(f"提交{label}主程序", "提交信息（提交并推送）：")
        if not msg or not msg.strip():
            return
        m = msg.strip()
        branch = (self.cfg.fe if which == "fe" else self.cfg.be).get("branch") or "main"

        def _go():
            return git_util.add_commit_push_exclude(
                str(proj), m, excludes=excludes, branch=branch
            )

        self._toast(f"正在提交{label}主程序并推送（排除 {len(excludes)} 个模块）…")
        BgTask(_go, self, lambda res, l=label: self._on_commit_main_done(l, res)).start()

    def _on_commit_main_done(self, label, res):
        if isinstance(res, Exception):
            self._warn("提交失败", f"{label}主程序: {res}")
        else:
            self._toast(f"✓ 已提交并推送 {label}主程序")

    # ================= 关闭 =================
    def on_close(self):
        try:
            if self._fe_proc and self._fe_proc.is_running():
                self._fe_proc.stop()
            if self._be_proc and self._be_proc.is_running():
                self._be_proc.stop()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()


def main():
    app = EPFApp()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()


if __name__ == "__main__":
    main()

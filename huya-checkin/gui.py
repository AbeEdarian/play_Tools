# -*- coding: utf-8 -*-
"""虎牙每日打卡小工具 · 桌面界面

- 只做「每日打卡领福利」（免费签到），范围说明常驻界面
- 「预览粉丝团清单」后名单直接显示在表格里，打卡时原地更新状态
- 扫码登录二维码内嵌在工具窗口
"""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import tkinter as tk
from datetime import date, datetime
from tkinter import messagebox, scrolledtext, ttk

from huya_core import (
    RESULT_DIR,
    SCOPE_EXCLUDED,
    SCOPE_TITLE,
    CONFIG_LIMITS,
    HuyaCheckin,
    clamp_config,
    get_excluded_pids,
    toggle_excluded_pid,
    load_clubs_cache,
    load_config,
    load_result,
    load_sign_status_cache,
    logout,
    save_config,
)

# ---------------- 视觉常量 ----------------
BG = "#11131A"
CARD = "#1B1F28"
CARD2 = "#232936"
CARD3 = "#181C24"
BORDER = "#2E3543"
FG = "#ECEFF5"
FG2 = "#A8B1C1"
FG3 = "#737D8E"
ACCENT = "#FF7A2F"
ACCENT_H = "#FF9250"
GREEN = "#43DD8B"
RED = "#FF6F6F"
BLUE = "#62AEFF"
GREY = "#8B94A5"
AMBER = "#FFC46B"

FONT = ("Microsoft YaHei UI", 10)
FONT_SM = ("Microsoft YaHei UI", 9)
FONT_B = ("Microsoft YaHei UI", 10, "bold")
FONT_H1 = ("Microsoft YaHei UI", 17, "bold")
FONT_NUM = ("Microsoft YaHei UI", 17, "bold")
# 日志里大量是中文：Consolas 等西文等宽字体不含中文字形，小字号会回退到
# 宋体点阵字，在深色背景上发虚。改用微软雅黑 UI，并提亮前景色。
LOG_FONT_FAMILY = "Microsoft YaHei UI"
LOG_FONT_DEFAULT = 11
LOG_FONT_MIN, LOG_FONT_MAX = 9, 18
LOG_FG = "#E4EAF4"
LOG_BG = "#0E1118"

STATUS_TEXT = {
    "ok": "✓ 打卡成功",
    "done": "今日已打卡",
    "skip": "⏭ 跳过",
    "fail": "✗ 失败",
    "list": "待打卡",
    "excluded": "⊘ 不打卡",
}

RISK_TEXT = """本工具只会在「你自己已登录的虎牙网页会话」中，完成粉丝团的
每日打卡领福利（免费签到，额外亲密度 +5）。

【任务范围 · 硬约束】
· 唯一执行：每日打卡领福利 —— 免费，不产生任何消费
· 绝不执行：每周首送加成（需送礼）、成为超粉（付费开通）
· 页面调用被白名单锁死，只有清单查询 / 状态查询 / 打卡提交三个方法

【使用前请了解】
1. 自动化代替人工操作，可能违反《虎牙直播用户服务协议》中关于禁止
   使用脚本、外挂或非正常方式使用服务的条款，存在账号被限制、功能
   回收或封禁的风险。是否使用、以及由此产生的后果，由你自行判断承担。

2. 登录方式：
   · 「扫码登录」在工具窗口内显示虎牙官方登录页的二维码；
   · 「浏览器登录」打开虎牙官方登录页，可用扫码 / 账号密码 / 短信；
   · 工具不接触、不保存账号密码，也不对接私有登录接口。

3. 工具不导出 Cookie、不上传任何数据、不修改虎牙桌面客户端安装目录，
   也不破解或伪造任何接口签名。

4. 相邻两次打卡之间会等待一段随机间隔（默认 0.5~1.0 秒，可在设置里
   调成更保守的档位）。间隔越短请求越密，被平台限流的概率越高；
   请勿把间隔调到 500 毫秒以下，也不要用于批量账号、代练、刷量等用途。

5. 若虎牙页面结构更新导致工具失效，请停止使用，不要尝试绕过风控。

点击「我了解并继续使用」表示你已阅读并接受上述说明。"""


def setup_style(root: tk.Tk) -> ttk.Style:
    st = ttk.Style(root)
    try:
        st.theme_use("clam")
    except Exception:
        pass
    st.configure(".", background=BG, foreground=FG, font=FONT,
                 bordercolor=BORDER, relief="flat")
    st.configure("TFrame", background=BG)
    st.configure("TLabel", background=BG, foreground=FG, font=FONT)
    st.configure("Muted.TLabel", background=BG, foreground=FG3, font=FONT_SM)
    st.configure("TButton", background=CARD2, foreground=FG, borderwidth=0,
                 padding=(13, 7), font=FONT, relief="flat")
    st.map("TButton",
           background=[("active", "#2D3544"), ("disabled", "#1A1E27")],
           foreground=[("disabled", FG3)])
    st.configure("Accent.TButton", background=ACCENT, foreground="#FFFFFF",
                 borderwidth=0, padding=(24, 10),
                 font=("Microsoft YaHei UI", 11, "bold"), relief="flat")
    st.map("Accent.TButton",
           background=[("active", ACCENT_H), ("disabled", "#6D4A32")],
           foreground=[("disabled", "#DCC7B7")])
    # 单行工具条用的紧凑按钮。
    # clam 主题默认给 TButton 设了 width=-11（最小 11 字符），会让「设置」也被撑到 110px；
    # 显式置 0 才能按文字自适应，保证所有按钮 + 开关能稳定排在同一行。
    st.configure("Compact.TButton", background=CARD2, foreground=FG,
                 borderwidth=0, padding=(10, 6), font=FONT, width=0, relief="flat")
    st.map("Compact.TButton",
           background=[("active", "#2D3544"), ("disabled", "#1A1E27")],
           foreground=[("disabled", FG3)])
    st.configure("Compact.Accent.TButton", background=ACCENT, foreground="#FFFFFF",
                 borderwidth=0, padding=(14, 6), width=0,
                 font=("Microsoft YaHei UI", 10, "bold"), relief="flat")
    st.map("Compact.Accent.TButton",
           background=[("active", ACCENT_H), ("disabled", "#6D4A32")],
           foreground=[("disabled", "#DCC7B7")])
    st.configure("Compact.Danger.TButton", background="#3A2530", foreground="#FF9C9C",
                 borderwidth=0, padding=(10, 6), font=FONT, width=0, relief="flat")
    st.map("Compact.Danger.TButton",
           background=[("active", "#4A2C39"), ("disabled", "#1F1B20")],
           foreground=[("disabled", FG3)])
    st.configure("Danger.TButton", background="#3A2530", foreground="#FF9C9C",
                 borderwidth=0, padding=(13, 7), font=FONT, relief="flat")
    st.map("Danger.TButton",
           background=[("active", "#4A2C39"), ("disabled", "#1F1B20")],
           foreground=[("disabled", FG3)])
    st.configure("TCheckbutton", background=BG, foreground=FG2, font=FONT_SM,
                 indicatorcolor=CARD2, borderwidth=0, padding=(2, 2))
    st.map("TCheckbutton",
           indicatorcolor=[("selected", ACCENT)],
           foreground=[("active", FG)])
    st.configure("TEntry", fieldbackground="#151922", foreground=FG,
                 insertcolor=FG, bordercolor=BORDER, borderwidth=1, padding=6)
    st.configure("TProgressbar", background=ACCENT, troughcolor="#252B38",
                 borderwidth=0, thickness=6)
    st.configure("Treeview", background=CARD, fieldbackground=CARD,
                 foreground=FG, rowheight=30, borderwidth=0, font=FONT)
    st.configure("Treeview.Heading", background="#252B38", foreground=FG2,
                 font=FONT_SM, relief="flat", padding=(10, 9))
    st.map("Treeview.Heading", background=[("active", "#2D3544")])
    st.map("Treeview",
           background=[("selected", "#5A3A22")],
           foreground=[("selected", "#FFFFFF")])
    st.configure("Vertical.TScrollbar", background=CARD2, troughcolor=BG,
                 bordercolor=BG, arrowcolor=FG2, relief="flat")
    st.configure("Horizontal.TScrollbar", background=CARD2, troughcolor=BG,
                 bordercolor=BG, arrowcolor=FG2, relief="flat")
    return st


def card(parent, **kw):
    """带细边框的深色卡片，返回 (外框, 内容框)。"""
    f = tk.Frame(parent, bg=CARD, highlightbackground=BORDER,
                 highlightthickness=1, bd=0, **kw)
    inner = tk.Frame(f, bg=CARD)
    inner.pack(fill=tk.BOTH, expand=True, padx=16, pady=12)
    return f, inner


def dark_check(parent, text, variable, command=None, bg=BG):
    """深色复选框（ttk 在 Windows/clam 下的 indicator 会强制显示白块，故用 tk 原生）。"""
    return tk.Checkbutton(
        parent, text=text, variable=variable, command=command,
        bg=bg, fg=FG2, font=FONT_SM, selectcolor=CARD2,
        activebackground=bg, activeforeground=FG,
        bd=0, highlightthickness=0, relief="flat", anchor=tk.W,
    )


def pick_log_font_family(root) -> str:
    """挑一个确实含中文字形的字体，避免中文回退到宋体点阵字而发虚。"""
    try:
        from tkinter import font as tkfont
        fams = set(tkfont.families(root))
    except Exception:
        return LOG_FONT_FAMILY
    for name in (LOG_FONT_FAMILY, "Microsoft YaHei", "PingFang SC",
                 "DengXian", "SimHei", "Arial Unicode MS"):
        if name in fams:
            return name
    return LOG_FONT_FAMILY


class QRWindow(tk.Toplevel):
    """独立二维码窗口：完整显示官方 300×300 原图，白底大静区，可放大 / 置顶 / 拉伸。

    主窗口的清单区域要保持够大，扫码时优先用这个窗口让手机对焦。
    这里刻意不设 Label 的 width/height —— 固定尺寸会把放大后的二维码裁掉。
    """

    WHITE = "#FFFFFF"

    def __init__(self, parent, on_close=None):
        super().__init__(parent)
        self.title("虎牙扫码登录 · 二维码")
        self.configure(bg=self.WHITE)
        self.geometry("460x560")
        self.minsize(380, 460)
        self.resizable(True, True)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self._cb = on_close
        self._path = ""
        self._zoom = 1
        self.qr_image = None

        head = tk.Frame(self, bg=self.WHITE)
        head.pack(fill=tk.X, padx=20, pady=(16, 4))
        tk.Label(head, text="虎牙扫码登录", bg=self.WHITE, fg="#1B1F28",
                 font=("Microsoft YaHei UI", 14, "bold")).pack(anchor=tk.W)
        self.lbl_hint = tk.Label(
            head, text="打开虎牙 App →「我的」→ 扫一扫，扫码后在手机上确认",
            bg=self.WHITE, fg="#5A6474", font=FONT_SM, wraplength=410,
            justify=tk.LEFT)
        self.lbl_hint.pack(anchor=tk.W, pady=(5, 0))

        stage = tk.Frame(self, bg=self.WHITE)
        stage.pack(fill=tk.BOTH, expand=True, padx=20, pady=10)
        self.lbl_qr = tk.Label(stage, text="正在获取二维码…", bg=self.WHITE,
                               fg="#5A6474", font=FONT)
        self.lbl_qr.pack(expand=True)

        foot = tk.Frame(self, bg=self.WHITE)
        foot.pack(fill=tk.X, padx=20, pady=(0, 14))
        self.var_top = tk.BooleanVar(value=False)
        tk.Checkbutton(foot, text="窗口置顶", variable=self.var_top,
                       command=self._apply_topmost, bg=self.WHITE, fg="#3A4252",
                       font=FONT_SM, selectcolor=self.WHITE,
                       activebackground=self.WHITE, activeforeground="#1B1F28",
                       bd=0, highlightthickness=0, anchor=tk.W).pack(side=tk.LEFT)
        ttk.Button(foot, text="放大 / 还原", style="Compact.TButton",
                   command=self._toggle_zoom).pack(side=tk.RIGHT)
        self.lift()

    def _apply_topmost(self):
        try:
            self.attributes("-topmost", bool(self.var_top.get()))
        except Exception:
            pass

    def _toggle_zoom(self):
        self._zoom = 3 if self._zoom == 1 else 1   # 3/2 倍，仍是最近邻，边缘不糊
        if self._path:
            self.set_image(self._path)
        self.geometry("620x720" if self._zoom == 3 else "460x560")

    def set_image(self, path: str):
        self._path = path
        try:
            img = tk.PhotoImage(file=path)
            if self._zoom == 3:
                img = img.zoom(3, 3).subsample(2, 2)   # 450×450
            self.qr_image = img                        # 保引用，防止被 GC
            self.lbl_qr.configure(image=img, text="")
        except Exception as e:
            self.lbl_qr.configure(image="", text=f"二维码加载失败\n{e}")

    def set_hint(self, text: str):
        if text:
            self.lbl_hint.configure(text=text)

    def reset(self, text: str = "正在获取二维码…"):
        self._path = ""
        self.qr_image = None
        self.lbl_qr.configure(image="", text=text)

    def _close(self):
        cb, self._cb = self._cb, None
        self.destroy()
        if cb:
            cb()


class App:
    # 日志区尺寸约束（像素）
    LOG_MIN = 90
    LOG_DEFAULT = 170
    TABLE_MIN = 170
    SASH_H = 22  # 把手 + 上下留白

    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        self.q: queue.Queue = queue.Queue()
        self._task_q: queue.Queue = queue.Queue()
        self.busy = False
        self.login_mode = False
        self.stop_event = threading.Event()
        self.login_event = threading.Event()
        self.refresh_event = threading.Event()
        self.qr_image = None
        self.qr_win: QRWindow | None = None
        self.last_auto_day: str | None = None
        self.clubs_updated_at = ""
        self._log_h = self.LOG_DEFAULT
        self._drag = None
        self._quiet_task = False      # 启动预查：静默，不弹框、不拦按钮
        self._pending = None          # 预查期间用户点的任务，排队等预查结束
        self._runner_instance = None  # 长驻执行器：复用浏览器会话，配置改动即时可见
        # Playwright 同步 API 绑定创建它的线程：所有浏览器任务固定在一条常驻线程上跑，
        # 启动预查与一键打卡才能安全复用同一个 Edge 会话（否则会 TargetClosedError）。
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker_thread.start()
        self._log_font_size = max(
            LOG_FONT_MIN,
            min(LOG_FONT_MAX, int(self.cfg.get("log_font_size", LOG_FONT_DEFAULT))))

        root.title("虎牙 · 每日打卡")
        root.geometry("1280x960")
        root.minsize(1040, 620)
        root.resizable(True, True)
        root.configure(bg=BG)
        setup_style(root)
        self._log_font_family = pick_log_font_family(root)
        self._build_ui()
        self._load_cached_clubs()
        root.after(120, self._drain)
        root.after(250, self._initial_split)
        # 无窗口自检时不启动预查：它会在后台线程打开真实浏览器，干扰布局测量
        if os.environ.get("HUYA_SMOKE") != "1":
            root.after(700, self._startup_prefetch)
        root.after(20_000, self._tick_auto)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._refresh_status()
        if not self.cfg.get("risk_acknowledged"):
            root.after(300, self._risk_gate)

    # ---------------- UI ----------------
    def _build_ui(self):
        main = ttk.Frame(self.root, padding=(20, 16, 20, 12))
        main.pack(fill=tk.BOTH, expand=True)

        # 底部提示行先占位：无论窗口怎么缩放都不会被挤出屏幕
        foot = tk.Frame(main, bg=BG)
        foot.pack(side=tk.BOTTOM, fill=tk.X)
        tk.Label(foot, text="自动化操作可能违反虎牙用户协议并带来账号风险，请低频、仅本人账号使用 · 详见 README.md",
                 bg=BG, fg=FG3, font=FONT_SM).pack(side=tk.LEFT)
        self.lbl_today = tk.Label(foot, text="", bg=BG, fg=FG3, font=FONT_SM)
        self.lbl_today.pack(side=tk.RIGHT)

        # ===== 顶部标题 =====
        header = tk.Frame(main, bg=BG)
        header.pack(fill=tk.X, pady=(0, 14))
        logo = tk.Frame(header, bg=ACCENT, width=42, height=42)
        logo.pack_propagate(False)
        logo.pack(side=tk.LEFT, padx=(0, 12))
        tk.Label(logo, text="虎", bg=ACCENT, fg="#FFFFFF",
                 font=("Microsoft YaHei UI", 18, "bold")).pack(expand=True)
        titles = tk.Frame(header, bg=BG)
        titles.pack(side=tk.LEFT)
        tk.Label(titles, text="虎牙 · 每日打卡", bg=BG, fg=FG, font=FONT_H1).pack(anchor=tk.W)
        tk.Label(titles, text="只做免费的每日打卡领福利 · 不送礼 · 不开通超粉",
                 bg=BG, fg=FG3, font=FONT_SM).pack(anchor=tk.W, pady=(2, 0))
        self.lbl_badge = tk.Label(header, text="● 待机", bg=CARD2, fg=GREEN,
                                  font=FONT_B, padx=14, pady=6)
        self.lbl_badge.pack(side=tk.RIGHT, anchor=tk.N)

        # ===== 任务范围（紧凑单行）=====
        scope, si = card(main)
        scope.configure(highlightbackground=ACCENT)
        self.scope_card = scope
        scope.pack(fill=tk.X, pady=(0, 10))
        si.pack_configure(padx=12, pady=7)
        sr = tk.Frame(si, bg=CARD)
        sr.pack(fill=tk.X)
        tk.Label(sr, text="任务范围", bg=CARD, fg=FG2, font=FONT_B).pack(side=tk.LEFT, padx=(0, 12))
        tk.Label(sr, text="✓ 每日打卡领福利", bg=CARD, fg=GREEN,
                 font=FONT_B).pack(side=tk.LEFT, padx=(0, 5))
        tk.Label(sr, text="免费签到 · 唯一执行项", bg=CARD, fg=GREEN,
                 font=FONT_SM).pack(side=tk.LEFT, padx=(0, 18))
        tk.Label(sr, text="⊘ 每周首送加成 · 不执行", bg=CARD, fg=FG3,
                 font=FONT_SM).pack(side=tk.LEFT, padx=(0, 16))
        tk.Label(sr, text="⊘ 成为超粉 · 不执行", bg=CARD, fg=FG3,
                 font=FONT_SM).pack(side=tk.LEFT, padx=(0, 16))
        tk.Label(sr, text="✓ 不会产生任何消费", bg=CARD, fg=FG2,
                 font=FONT_SM).pack(side=tk.RIGHT)

        # ===== 操作卡片：所有按钮 + 开关全部一行 =====
        act, ai = card(main)
        act.pack(fill=tk.X, pady=(0, 10))
        ai.pack_configure(padx=12, pady=8)
        self.action_card = act
        bar = tk.Frame(ai, bg=CARD)
        bar.pack(fill=tk.X)

        self.btn_run = ttk.Button(bar, text="▶  一键打卡全部",
                                  style="Compact.Accent.TButton", command=self.on_run)
        self.btn_run.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_list = ttk.Button(bar, text="② 预览粉丝团清单",
                                   style="Compact.TButton", command=self.on_list)
        self.btn_list.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_login = ttk.Button(bar, text="① 扫码登录",
                                    style="Compact.TButton", command=self.on_login_qr)
        self.btn_login.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_browser = ttk.Button(bar, text="浏览器登录",
                                      style="Compact.TButton", command=self.on_login_browser)
        self.btn_browser.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_stop = ttk.Button(bar, text="中止", style="Compact.Danger.TButton",
                                   command=self.on_stop, state=tk.DISABLED)
        self.btn_stop.pack(side=tk.LEFT, padx=(0, 12))
        self.btn_settings = ttk.Button(bar, text="设置", style="Compact.TButton",
                                       command=self.on_settings)
        self.btn_settings.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_diagnose = ttk.Button(bar, text="环境诊断", style="Compact.TButton",
                                       command=self.on_diagnose)
        self.btn_diagnose.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_results = ttk.Button(bar, text="结果目录", style="Compact.TButton",
                                      command=self.open_results)
        self.btn_results.pack(side=tk.LEFT, padx=(0, 8))
        # 退出登录放在最右：与常用操作拉开距离，避免误点
        self.btn_logout = ttk.Button(bar, text="退出登录", style="Compact.Danger.TButton",
                                     command=self.on_logout)
        self.btn_logout.pack(side=tk.RIGHT, padx=(10, 0))

        self.var_force = tk.BooleanVar(value=False)
        dark_check(bar, "强制重跑", self.var_force, bg=CARD).pack(side=tk.LEFT, padx=(0, 8))
        self.var_headless = tk.BooleanVar(value=bool(self.cfg.get("headless", True)))
        dark_check(bar, "后台无窗口", self.var_headless,
                   command=self.on_headless_toggle, bg=CARD).pack(side=tk.LEFT)

        # ===== 内嵌扫码登录面板（默认隐藏）=====
        lp, li = card(main)
        self.login_panel = lp
        tk.Label(li, text="扫码登录 · 二维码来自虎牙官方登录页（工具不接触账号密码）",
                 bg=CARD, fg=FG2, font=FONT_B).pack(anchor=tk.W, pady=(0, 10))
        lr = tk.Frame(li, bg=CARD)
        lr.pack(fill=tk.X)
        # 白色容器固定 304×304：完整容纳 300×300 原图 + 白边，绝不裁剪定位角
        qr_box = tk.Frame(lr, bg="#FFFFFF", width=304, height=304, bd=0,
                          highlightthickness=0)
        qr_box.pack(side=tk.LEFT, padx=(0, 18))
        qr_box.pack_propagate(False)
        self.qr_box = qr_box
        self.qr_label = tk.Label(qr_box, text="等待二维码…", bg="#FFFFFF",
                                 fg="#333333", font=FONT_SM)
        self.qr_label.pack(expand=True)
        right = tk.Frame(lr, bg=CARD)
        right.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tk.Label(
            right,
            text="1. 打开虎牙 App →「我的」→ 扫一扫\n"
                 "2. 扫描左侧二维码，并在手机上确认登录\n"
                 "3. 工具会自动检测登录状态，无需另开浏览器\n\n"
                 "二维码会同时弹出独立窗口，可放大 / 置顶，扫码更方便。\n"
                 "过期？点「刷新二维码」。想用账号密码 / 短信？点上方「浏览器登录」。",
            bg=CARD, fg=FG2, font=FONT_SM, justify=tk.LEFT,
        ).pack(anchor=tk.W)
        btns = tk.Frame(right, bg=CARD)
        btns.pack(anchor=tk.W, pady=(10, 0))
        self.btn_qr_refresh = ttk.Button(btns, text="刷新二维码",
                                         command=lambda: self.refresh_event.set(),
                                         state=tk.DISABLED)
        self.btn_qr_refresh.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_login_done = ttk.Button(btns, text="我已完成登录",
                                         command=lambda: self.login_event.set(),
                                         state=tk.DISABLED)
        self.btn_login_done.pack(side=tk.LEFT, padx=(0, 6))
        self.btn_qr_window = ttk.Button(btns, text="放大二维码",
                                        command=self._ensure_qr_window)
        self.btn_qr_window.pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btns, text="收起", command=lambda: self._toggle_login_panel(False)).pack(side=tk.LEFT)

        # ===== 统计卡片 =====
        stats = tk.Frame(main, bg=BG)
        stats.pack(fill=tk.X, pady=(0, 10))
        self.stat_labels = {}
        for key, label, color in (
            ("total", "粉丝团总数", BLUE),
            ("ok", "打卡成功", GREEN),
            ("done", "今日已打卡", GREY),
            ("skip", "跳过（超时/异常）", AMBER),
            ("fail", "失败", RED),
        ):
            self.stat_labels[key] = self._stat_card(stats, label, color)

        # ===== 进度 =====
        prog = tk.Frame(main, bg=BG)
        prog.pack(fill=tk.X, pady=(0, 8))
        self.pb = ttk.Progressbar(prog, mode="determinate", maximum=100)
        self.pb.pack(fill=tk.X, side=tk.LEFT, expand=True)
        self.lbl_state = tk.Label(prog, text="准备就绪", bg=BG, fg=FG2,
                                  font=FONT_SM, anchor=tk.E)
        self.lbl_state.pack(side=tk.RIGHT, padx=(12, 0))

        # ===== 清单 / 结果表格 + 日志：显式橙色把手，随手拖、双击切 =====
        split = tk.Frame(main, bg=BG)
        split.pack(fill=tk.BOTH, expand=True, pady=(0, 12))
        self.split = split

        tbl, ti = card(split)
        ti.pack_configure(padx=12, pady=8)
        # 先创建全部部件，最后统一 pack（顺序见下方注释）
        th = tk.Frame(ti, bg=CARD)
        th.pack(fill=tk.X, pady=(0, 8))
        tk.Label(th, text="粉丝团清单 / 打卡结果", bg=CARD, fg=FG, font=FONT_B).pack(side=tk.LEFT)
        tk.Label(th, text="点「不打卡」列 ☐/☑ 可排除单个主播，默认全部打卡",
                 bg=CARD, fg=FG3, font=FONT_SM).pack(side=tk.LEFT, padx=(12, 0))
        self.lbl_table_meta = tk.Label(th, text="共 0 个", bg=CARD, fg=FG3, font=FONT_SM)
        self.lbl_table_meta.pack(side=tk.RIGHT)

        body = tk.Frame(ti, bg=CARD)
        body.pack(fill=tk.BOTH, expand=True)
        # 第一列是「不打卡」勾选：☐ = 默认打卡，☑ = 排除、不自动打卡
        cols = ("skip", "idx", "nick", "badge", "level", "status", "message")
        self.tree = ttk.Treeview(body, columns=cols, show="headings", height=8)
        for key, text, width, anchor in (
            ("skip", "不打卡", 68, tk.CENTER), ("idx", "#", 44, tk.CENTER),
            ("nick", "主播", 175, tk.W),
            ("badge", "勋章", 150, tk.W), ("level", "等级", 66, tk.CENTER),
            ("status", "状态", 120, tk.CENTER), ("message", "说明", 340, tk.W),
        ):
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor=anchor,
                             stretch=(key == "message"))
        vs = ttk.Scrollbar(body, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vs.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.tag_configure("even", background=CARD)
        self.tree.tag_configure("odd", background=CARD3)
        self.tree.tag_configure("ok", foreground=GREEN)
        self.tree.tag_configure("done", foreground=GREY)
        self.tree.tag_configure("skip", foreground=AMBER)
        self.tree.tag_configure("fail", foreground=RED)
        self.tree.tag_configure("list", foreground=FG2)
        self.tree.tag_configure("excluded", foreground=FG3)

        # 可拖拽分隔条：宽度整行、颜色醒目，事件同时绑到子 Label 上
        handle = tk.Frame(split, bg=ACCENT, height=16, cursor="sb_v_double_arrow")
        handle.pack_propagate(False)
        self.sash = handle
        grip = tk.Label(handle, text="≡  按住拖动调整「粉丝团清单 / 运行日志」高度 · 双击快速切换",
                        bg=ACCENT, fg="#FFFFFF", font=("Microsoft YaHei UI", 8))
        grip.pack(expand=True)
        for w in (handle, grip):
            w.configure(cursor="sb_v_double_arrow")
            w.bind("<ButtonPress-1>", self._on_sash_press)
            w.bind("<B1-Motion>", self._on_sash_motion)
            w.bind("<ButtonRelease-1>", self._on_sash_release)
            w.bind("<Double-Button-1>", self._toggle_log_size)

        lg, lgi = card(split)
        lgi.pack_configure(padx=12, pady=8)
        lg.configure(height=self._log_h)
        lg.pack_propagate(False)
        self.log_card = lg
        lh = tk.Frame(lgi, bg=CARD)
        lh.pack(fill=tk.X, pady=(0, 6))
        tk.Label(lh, text="运行日志", bg=CARD, fg=FG2, font=FONT_B).pack(side=tk.LEFT)
        self.lbl_log_size = tk.Label(lh, text="", bg=CARD, fg=FG3, font=FONT_SM)
        self.lbl_log_size.pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(lh, text="清空", style="Compact.TButton",
                   command=self._clear_log).pack(side=tk.RIGHT)
        ttk.Button(lh, text="放大 / 还原日志", style="Compact.TButton",
                   command=self._toggle_log_size).pack(side=tk.RIGHT, padx=(0, 6))
        ttk.Button(lh, text="A+", width=3, style="Compact.TButton",
                   command=lambda: self._change_log_font(1)).pack(side=tk.RIGHT, padx=(0, 6))
        ttk.Button(lh, text="A−", width=3, style="Compact.TButton",
                   command=lambda: self._change_log_font(-1)).pack(side=tk.RIGHT, padx=(0, 4))
        self.txt_log = scrolledtext.ScrolledText(
            lgi, height=5, font=(self._log_font_family, self._log_font_size),
            bg=LOG_BG, fg=LOG_FG, insertbackground=FG,
            relief="flat", highlightthickness=0, bd=0,
            state=tk.DISABLED, wrap=tk.WORD,
            padx=10, pady=8, spacing1=2, spacing3=3,
            selectbackground="#3A4A63", selectforeground="#FFFFFF",
        )
        self.txt_log.pack(fill=tk.BOTH, expand=True)
        self.txt_log.tag_configure("warn", foreground=AMBER)
        self.txt_log.tag_configure("error", foreground=RED)
        self._apply_log_font()
        try:
            self.txt_log.vbar.config(bg=CARD2, troughcolor=BG, bd=0,
                                     highlightthickness=0, activebackground=ACCENT)
        except Exception:
            pass

        # 关键：底部「日志」与「把手」先占位，空间不足时只压缩表格，
        # 否则 pack 会把日志区裁到 0 高、文本控件根本不映射（拖不出来）。
        lg.pack(side=tk.BOTTOM, fill=tk.X)
        handle.pack(side=tk.BOTTOM, fill=tk.X, pady=(5, 5))
        tbl.pack(side=tk.TOP, fill=tk.BOTH, expand=True)

        self._refresh_stats()

    # ---------------- 分隔条：显式高度控制，不依赖 PanedWindow sash ----------------
    def _set_log_height(self, h: int):
        total = max(self.split.winfo_height() - self.SASH_H,
                    self.LOG_MIN + self.TABLE_MIN)
        upper = max(self.LOG_MIN, total - self.TABLE_MIN)
        self._log_h = int(max(self.LOG_MIN, min(int(h), upper)))
        self.log_card.configure(height=self._log_h)
        self.log_card.pack_propagate(False)
        self.log_card.update_idletasks()

    def _initial_split(self):
        """窗口显示后按可用高度分配：清单占大头，日志占约 1/4。
        用户若已经手动拖过，就不再覆盖。"""
        if self._drag is not None or self._log_h != self.LOG_DEFAULT:
            return
        total = self.split.winfo_height()
        if total > 320:
            self._set_log_height(max(self.LOG_MIN, int(total * 0.23)))

    def _on_sash_press(self, e):
        self._drag = (e.y_root, self._log_h)

    def _on_sash_motion(self, e):
        if not self._drag:
            return
        start_y, start_h = self._drag
        # 往下拖：清单变大、日志变小；往上拖：日志变大
        self._set_log_height(start_h - (e.y_root - start_y))

    def _on_sash_release(self, e):
        self._drag = None

    def _toggle_log_size(self, e=None):
        total = max(self.split.winfo_height() - self.SASH_H,
                    self.LOG_MIN + self.TABLE_MIN)
        big = max(self.LOG_MIN + 30, int(total * 0.55))
        self._set_log_height(self.LOG_MIN if self._log_h >= big * 0.8 else big)

    def _stat_card(self, parent, label, color):
        f = tk.Frame(parent, bg=CARD, highlightbackground=BORDER,
                     highlightthickness=1, bd=0)
        f.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 10))
        inner = tk.Frame(f, bg=CARD)
        inner.pack(fill=tk.BOTH, padx=12, pady=6)
        v = tk.Label(inner, text="0", bg=CARD, fg=color, font=FONT_NUM)
        v.pack(anchor=tk.W)
        tk.Label(inner, text=label, bg=CARD, fg=FG3, font=FONT_SM).pack(anchor=tk.W)
        return v

    # ---------------- 事件 ----------------
    def _risk_gate(self):
        ok = messagebox.askokcancel("使用前须知（请读完）", RISK_TEXT,
                                    icon="warning", default="cancel")
        if not ok:
            self.root.destroy()
            return
        self.cfg["risk_acknowledged"] = True
        save_config(self.cfg)

    def on_headless_toggle(self):
        self.cfg["headless"] = bool(self.var_headless.get())
        save_config(self.cfg)
        if self.var_headless.get():
            self._log("[界面] 已开启「后台无窗口」：运行时不显示浏览器。"
                      "若某次因页面未加载打卡接口而失败，可临时取消勾选再试。")
        else:
            self._log("[界面] 已关闭「后台无窗口」：运行时会显示浏览器窗口。")

    def on_login_qr(self):
        self._toggle_login_panel(True)
        self.qr_label.configure(image="", text="正在获取二维码…")
        self.qr_image = None
        # 独立窗口先弹出，二维码到达后由 _show_qr 同步填进去
        win = self._ensure_qr_window()
        win.reset()
        win.set_hint("打开虎牙 App →「我的」→ 扫一扫，扫码后在手机上确认")
        self._start(
            "扫码登录",
            lambda: self._login_then_prefetch(
                lambda: self._runner().login_embedded(
                    on_qr=lambda p: self.q.put(("qr", p)),
                    on_status=lambda s: self.q.put(("status", s)),
                )),
            login_mode=True, allow_refresh=True,
        )

    def on_login_browser(self):
        self._toggle_login_panel(True)
        self._close_qr_window()   # 浏览器登录不显示二维码，别留着旧窗口
        self.qr_label.configure(image="", text="浏览器登录模式\n\n请在打开的虎牙窗口里\n"
                                              "完成登录\n（扫码 / 账号密码 / 短信）")
        self.qr_image = None
        self._start("浏览器中登录",
                    lambda: self._login_then_prefetch(
                        lambda: self._runner().login_in_browser()),
                    login_mode=True, allow_refresh=False)

    def on_list(self):
        self._start("预查清单与打卡状态",
                    lambda: self._runner().prefetch_status(),
                    clear_table=True)

    def on_run(self):
        if self.cfg.get("scope_confirm", True):
            excluded_ids = get_excluded_pids(self.cfg, self._current_uid())
            total = len(self.tree.get_children())
            excluded = sum(1 for iid in self.tree.get_children()
                           if iid.startswith("p") and int(iid[1:]) in excluded_ids)
            dlg = ScopeConfirm(self.root, total - excluded, excluded)
            self.root.wait_window(dlg)
            if not dlg.confirmed:
                return
            if dlg.skip_future:
                self.cfg["scope_confirm"] = False
                save_config(self.cfg)
        self._start("一键打卡",
                    lambda: self._runner().run("checkin", force=self.var_force.get()),
                    reset_table=True)

    def on_diagnose(self):
        self._start("环境诊断", lambda: self._runner().diagnose())

    def on_stop(self):
        self.stop_event.set()
        self._log("[界面] 已请求中止，正在收尾…")

    def on_logout(self):
        """清除本机登录态，之后才能扫码登录另一个虎牙账号。"""
        if self.busy:
            messagebox.showinfo("正在忙", "已有任务在运行，请先等待完成或点「中止」，再退出登录。")
            return
        cache = load_clubs_cache() or {}
        uid = cache.get("uid") or 0
        who = f"\n当前清单缓存所属账号：UID {uid}\n" if uid else "\n"
        text = (
            "确定要退出当前虎牙账号吗？" + who +
            "\n· 清除本机保存的登录态，下次需要重新扫码\n"
            "· 清空粉丝团清单缓存，避免显示上一个账号的数据\n"
            "· 归档当天的打卡记录，避免换号后被误判「今天已完成」\n"
            "· 只清除本地数据，不影响虎牙账号本身，也不产生任何消费\n\n"
            "退出后点「① 扫码登录」即可登录其他账号。"
        )
        if not messagebox.askyesno("退出登录 / 切换账号", text, default=messagebox.NO):
            return

        # 先释放长驻浏览器占用的 profile/，否则登录态目录删不掉
        self._close_browser_session()
        r = logout()
        if not r.get("ok"):
            self._log("[ERROR] 退出登录失败：" + (r.get("message") or "未知原因"))
            messagebox.showwarning("退出登录失败", r.get("message") or "未知原因")
            return

        # 界面复位：表格、统计、进度、状态都回到「未登录」
        self._clear_table()
        self.clubs_updated_at = ""
        self._refresh_stats()
        self.pb["value"] = 0
        self._toggle_login_panel(False)
        self._close_qr_window()
        self.qr_label.configure(image="", text="等待二维码…")
        self.qr_image = None
        self.lbl_badge.config(text="● 未登录", fg=GREY)
        self.lbl_state.config(text="已退出登录 · 请点「① 扫码登录」", fg=AMBER)
        self.lbl_today.config(text="")
        self._log("[界面] 已退出登录，本地登录态已清除；现在可以扫码登录其他账号")
        for note in (r.get("data") or {}).get("notes", []):
            self._log("[界面] " + note)
        if self.cfg.get("auto_daily"):
            self._log("[WARN] 已开启每日自动打卡：请尽快重新登录，否则到点会提示「需要登录」")
        messagebox.showinfo("已退出登录", r.get("message"))

    def on_settings(self):
        SettingsWindow(self.root, self.cfg, self._on_settings_saved)

    def _on_settings_saved(self, note: str = ""):
        # 设置改动即时生效：self.cfg 与运行中的 HuyaCheckin 是同一个 dict，
        # 因此下一次请求直接读到新节流 / 超时 / 并发参数，无需重启程序。
        self.var_headless.set(bool(self.cfg.get("headless", True)))
        size = max(LOG_FONT_MIN, min(LOG_FONT_MAX,
                                     int(self.cfg.get("log_font_size", LOG_FONT_DEFAULT))))
        if size != self._log_font_size:
            self._log_font_size = size
            self._apply_log_font()
        self._refresh_status()
        self._log("[界面] 设置已自动保存并即时生效：%s" %
                  (note or ("载体直播间 " + (self.cfg.get("carrier_room") or "自动"))))

    def open_results(self):
        RESULT_DIR.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.Popen(["explorer", str(RESULT_DIR)])
        except Exception as e:
            messagebox.showwarning("打不开目录", str(e))

    # ---------------- 后台任务 ----------------
    def _runner(self) -> HuyaCheckin:
        if self._runner_instance is None:
            self._runner_instance = HuyaCheckin(
                self.cfg,
                on_log=lambda s: self.q.put(("log", s)),
                on_progress=lambda c, t, x: self.q.put(("progress", c, t, x)),
                on_status=lambda s: self.q.put(("status", s)),
                on_row=lambda i, row: self.q.put(("row", i, row)),
                stop_event=self.stop_event,
                login_event=self.login_event,
                refresh_event=self.refresh_event,
            )
        return self._runner_instance

    def _start(self, name: str, fn, login_mode: bool = False, allow_refresh: bool = False,
               clear_table: bool = False, reset_table: bool = False, quiet: bool = False):
        if self.busy:
            # 静默预查期间用户点了别的任务：排队，预查结束后立刻执行，
            # 而不是直接拒绝（也不允许两个任务同时打开同一个浏览器 profile）。
            if self._quiet_task and not quiet and self._pending is None:
                self._pending = (name, fn, dict(
                    login_mode=login_mode, allow_refresh=allow_refresh,
                    clear_table=clear_table, reset_table=reset_table))
                self._log(f"[界面] 启动预查还在进行，已排队：{name}（预查结束后立即执行）")
                self.lbl_state.config(text=f"正在预查状态，随后立即{name}…", fg=AMBER)
                return
            if not quiet:
                messagebox.showinfo("正在忙", "已有任务在运行，请先等待或点「中止」。")
            return
        self.busy = True
        self._quiet_task = quiet
        self.login_mode = login_mode
        self.stop_event.clear()
        self.login_event.clear()
        self.refresh_event.clear()
        # 静默预查不拦按钮；用户随时可以点其它按钮（会被排队）或「中止」
        self._set_controls(bool(quiet), login_mode, allow_refresh)
        if quiet:
            self.btn_stop.config(state=tk.NORMAL)
        self.pb["value"] = 0
        if clear_table:
            self._clear_table()
        elif reset_table:
            self._reset_table_for_run()
        self.q.put(("status", f"正在{name}…"))
        self.lbl_badge.config(text="● 运行中", fg=ACCENT)
        self._log(f"[界面] 启动任务：{name}")

        # 投递给常驻工作线程，保证所有 Playwright 调用都在同一线程，
        # 长驻浏览器会话才不会因跨线程而 TargetClosedError。
        self._task_q.put((name, fn))

    def _worker_loop(self):
        while True:
            item = self._task_q.get()
            if item is None:
                return
            _, fn = item
            try:
                r = fn()
            except Exception as e:
                r = {"ok": False, "message": f"{type(e).__name__}: {e}"}
            self.q.put(("done", r))

    def _set_controls(self, enabled: bool, login_mode: bool = False,
                      allow_refresh: bool = False):
        for b in (self.btn_login, self.btn_browser, self.btn_list, self.btn_run,
                  self.btn_settings, self.btn_diagnose, self.btn_results,
                  self.btn_logout):
            b.config(state=tk.NORMAL if enabled else tk.DISABLED)
        self.btn_stop.config(state=tk.DISABLED if enabled else tk.NORMAL)
        self.btn_qr_refresh.config(
            state=tk.NORMAL if (not enabled and allow_refresh) else tk.DISABLED)
        self.btn_login_done.config(
            state=tk.NORMAL if (not enabled and login_mode) else tk.DISABLED)

    def _drain(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._log(item[1])
                elif kind == "status":
                    self.lbl_state.config(text=item[1], fg=FG2)
                    if self.qr_win is not None and self.qr_win.winfo_exists():
                        self.qr_win.set_hint(item[1])
                elif kind == "progress":
                    cur, total, text = item[1], item[2], item[3]
                    self.pb["value"] = (cur / total * 100) if total else 0
                    self.lbl_state.config(text=f"{cur}/{total} · {text}", fg=FG2)
                elif kind == "row":
                    self._add_row(item[1], item[2])
                elif kind == "qr":
                    self._show_qr(item[1])
                elif kind == "close_qr":
                    # 登录一成功就关掉二维码窗口，别在后面的预查阶段留着过期码
                    self._close_qr_window()
                elif kind == "done":
                    self._on_done(item[1])
        except queue.Empty:
            pass
        self.root.after(120, self._drain)

    def _on_done(self, r: dict):
        was_login = self.login_mode
        quiet = self._quiet_task
        self._quiet_task = False
        self.busy = False
        self.login_mode = False
        self._set_controls(True, False)
        # 登录任务结束（成功 / 失败 / 中止）后窗口里的二维码都已失效，关掉免得误导
        if was_login:
            self._close_qr_window()
        msg = r.get("message") or ("完成" if r.get("ok") else "未完成")
        data = r.get("data") or {}

        if r.get("ok") and data.get("steps"):
            self._show_diagnose(data)
        elif data.get("results") and (not self.tree.get_children() or r.get("skipped")):
            for i, row in enumerate(data["results"], 1):
                self._add_row(i, row)

        if data.get("list_only"):
            self._finalize_prefetch(data)
            self.tree.yview_moveto(0.0)

        ok = bool(r.get("ok"))
        self.lbl_badge.config(text="● 已完成" if ok else "● 未完成",
                              fg=GREEN if ok else RED)
        self.lbl_state.config(text=msg[:70], fg=FG2 if ok else RED)
        self._log("[界面] " + msg)
        if r.get("skipped"):
            self.lbl_badge.config(text="● 今日已完成", fg=GREY)
        if ok and not r.get("skipped") and data.get("summary") and not data.get("list_only"):
            self.pb["value"] = 100
        if ok and "无需重新扫码" in msg:
            self._toggle_login_panel(False)

        if r.get("need_login"):
            if quiet:
                self._log("[界面] 本机登录态不可用，已跳过启动预查；请点「① 扫码登录」")
            else:
                messagebox.showinfo("需要登录", msg + "\n\n请点「① 扫码登录」。若你之前已登录过，登录态仍在本地，"
                                                  "也可能只是载体页面没加载好，可点「环境诊断」确认。")
        elif r.get("need_carrier"):
            if not quiet:
                messagebox.showinfo("载体页不可用", msg)
        elif not ok and not r.get("aborted"):
            if quiet:
                self._log("[WARN] 启动预查未完成：" + msg +
                          "（不影响打卡，稍后可点「预览粉丝团清单」重试）")
            else:
                messagebox.showwarning("任务未完成", msg)
        if quiet:
            self.lbl_badge.config(text="● 待机", fg=GREY)
        self._refresh_status()

        # 静默预查期间排队的任务，等预查彻底收尾后再启动（浏览器不会并发）
        if self._pending:
            pending, self._pending = self._pending, None
            self.root.after(150, lambda p=pending: self._start(p[0], p[1], **p[2]))

    def _tick_auto(self):
        self.root.after(20_000, self._tick_auto)
        if not self.cfg.get("auto_daily") or self.busy:
            return
        if datetime.now().strftime("%H:%M") != str(self.cfg.get("daily_time", "09:30")):
            return
        today = date.today().isoformat()
        if self.last_auto_day == today:
            return
        prev = load_result(today)
        if prev and prev.get("total", 0) > 0 and prev.get("summary", {}).get("fail", 0) == 0:
            self.last_auto_day = today
            return
        self.last_auto_day = today
        self._log("[定时] 到点自动执行每日打卡（仅免费签到）")
        self._start("定时打卡", lambda: self._runner().run("checkin"), reset_table=True)

    def _close_browser_session(self, wait: bool = True):
        """在常驻工作线程里关闭长驻浏览器，避免跨线程操作 Playwright 对象。"""
        done = threading.Event()

        def _task():
            try:
                if self._runner_instance is not None:
                    self._runner_instance.close()
            finally:
                done.set()

        self._task_q.put(("__close__", _task))
        if wait:
            done.wait(timeout=10)

    def _on_close(self):
        if self.busy and not messagebox.askokcancel("仍在运行", "任务还没结束，确定要退出吗？"):
            return
        self.stop_event.set()
        self._close_browser_session(wait=False)
        self._task_q.put(None)
        self._worker_thread.join(timeout=5)
        self._close_qr_window()
        self.root.destroy()

    # ---------------- 表格 / 统计 ----------------
    def _current_uid(self) -> int:
        """当前清单所属虎牙 UID；用于把不打卡名单按账号隔离。"""
        cache = load_clubs_cache()
        return int(cache.get("uid") or 0) if cache else 0

    def _on_tree_click(self, event):
        """点第一列「不打卡」勾选框：切换该主播的排除状态并立即写盘。"""
        if self.busy:
            self._log("[界面] 任务运行中，暂不修改不打卡名单；请等本次结束后再点")
            return
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if col != "#1" or not iid or not iid.startswith("p"):
            return
        try:
            pid = int(iid[1:])
        except ValueError:
            return
        uid = self._current_uid()
        excluded = toggle_excluded_pid(self.cfg, uid, pid)
        vals = list(self.tree.item(iid, "values"))
        while len(vals) < 7:
            vals.append("")
        idx = vals[1]
        name = vals[2]
        vals[0] = "☑" if excluded else "☐"
        if excluded:
            vals[5], vals[6] = STATUS_TEXT["excluded"], "已勾选「不打卡」"
            tag = "excluded"
        else:
            snap = load_sign_status_cache(uid)
            done = bool(snap and (snap.get("status") or {}).get(str(pid)) == "done")
            vals[5] = STATUS_TEXT["done"] if done else STATUS_TEXT["list"]
            vals[6] = ""
            tag = "done" if done else "list"
        parity = "odd" if (str(idx).isdigit() and int(idx) % 2) else "even"
        self.tree.item(iid, values=vals, tags=(parity, tag))
        self._refresh_stats()
        action = "加入不打卡名单（自动打卡会跳过）" if excluded else "移出不打卡名单（恢复默认打卡）"
        self._log(f"[界面] 已把「{name}」{action}，设置已自动保存")

    def _refresh_stats(self):
        counts = {"ok": 0, "done": 0, "skip": 0, "fail": 0, "list": 0,
                  "excluded": 0}
        total = 0
        for iid in self.tree.get_children():
            total += 1
            tags = self.tree.item(iid, "tags") or ()
            st = next((t for t in tags if t in counts), "list")
            counts[st] += 1
        for key in ("total", "ok", "done", "skip", "fail"):
            self.stat_labels[key].config(text=str(total if key == "total" else counts[key]))
        suffix = f" · 清单更新于 {self.clubs_updated_at}" if self.clubs_updated_at else ""
        if counts["excluded"]:
            suffix = f" · 不打卡 {counts['excluded']} 个" + suffix
        self.lbl_table_meta.config(text=f"共 {total} 个{suffix}")

    def _clear_table(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        self._refresh_stats()

    def _reset_table_for_run(self):
        """打卡前把预览行状态复位为「待打卡」，保留顺序，随后逐行原地更新；排除项保持「不打卡」。"""
        excluded_ids = get_excluded_pids(self.cfg, self._current_uid())
        for idx, iid in enumerate(self.tree.get_children(), 1):
            vals = list(self.tree.item(iid, "values"))
            while len(vals) < 7:
                vals.append("")
            pid = int(iid[1:]) if iid.startswith("p") else 0
            is_excluded = pid in excluded_ids
            vals[0] = "☑" if is_excluded else "☐"
            vals[1], vals[5], vals[6] = idx, (
                STATUS_TEXT["excluded"] if is_excluded else STATUS_TEXT["list"]), (
                "已勾选「不打卡」" if is_excluded else "")
            tag = "excluded" if is_excluded else "list"
            self.tree.item(iid, values=vals,
                           tags=("odd" if idx % 2 else "even", tag))
        self._refresh_stats()

    def _add_row(self, idx: int, row: dict):
        status = row.get("status", "list")
        pid = row.get("pid") or 0
        iid = f"p{pid}" if pid else f"row{idx}"
        excluded_ids = get_excluded_pids(self.cfg, self._current_uid())
        is_excluded = int(pid) in excluded_ids
        values = (
            "☑" if is_excluded else "☐",
            idx,
            row.get("nick") or "-",
            row.get("badge") or "-",
            f"Lv.{row.get('level', 0)}",
            STATUS_TEXT["excluded"] if is_excluded else STATUS_TEXT.get(status, status),
            "已勾选「不打卡」" if is_excluded else row.get("message", ""),
        )
        tag = "excluded" if is_excluded else status
        tags = ("odd" if idx % 2 else "even", tag)
        if self.tree.exists(iid):
            self.tree.item(iid, values=values, tags=tags)
        else:
            self.tree.insert("", tk.END, iid=iid, values=values, tags=tags)
        self._refresh_stats()

    def _load_cached_clubs(self):
        """启动时把上次预览的清单直接填进表格（不联网、不打卡），
        并贴上当天状态快照里已确认「今日已打卡」的标记。"""
        cache = load_clubs_cache()
        if not cache or not cache.get("clubs"):
            return
        self.clubs_updated_at = cache.get("updated_at", "")
        for i, c in enumerate(cache["clubs"], 1):
            self._add_row(i, dict(c, status="list", message=""))
        self.tree.yview_moveto(0.0)
        snap = load_sign_status_cache(int(cache.get("uid") or 0))
        if snap:
            self._apply_cached_status(snap)

    def _apply_cached_status(self, snap: dict):
        """把本地当天快照里的「今日已打卡」贴到表格行上（纯本地，零网络请求）。"""
        smap = snap.get("status") or {}
        excluded_ids = get_excluded_pids(self.cfg, self._current_uid())
        for i, iid in enumerate(self.tree.get_children(), 1):
            if not iid.startswith("p") or int(iid[1:]) in excluded_ids:
                continue
            if smap.get(iid[1:]) != "done":
                continue
            vals = list(self.tree.item(iid, "values"))
            while len(vals) < 7:
                vals.append("")
            vals[5], vals[6] = STATUS_TEXT["done"], ""
            self.tree.item(iid, values=vals,
                           tags=("odd" if i % 2 else "even", "done"))
        self._refresh_stats()

    def _startup_prefetch(self):
        """打开程序当天首次启动：已有登录态时后台只读预查一遍打卡状态。"""
        if not self.cfg.get("prefetch_on_login", True) or self.busy:
            return
        cache = load_clubs_cache()
        if not cache or not cache.get("clubs"):
            return          # 从没登录过 / 刚退出登录，不打扰用户
        uid = int(cache.get("uid") or 0)
        if load_sign_status_cache(uid):
            self._log("[界面] 已载入今日打卡状态快照（本地缓存，本次不联网）")
            return
        self._log("[界面] 检测到本机登录态，正在后台预查今日打卡状态（只读，不打卡）")
        self._start("启动预查状态", lambda: self._runner().prefetch_status(), quiet=True)

    def _login_then_prefetch(self, login_fn) -> dict:
        """登录 + 状态预查在同一个后台线程里串行执行。

        Playwright 的持久用户目录不能并发打开两个浏览器实例，所以绝不能
        「登录任务结束后另起一个并行任务」；串在同一线程最稳，也不会出现
        预查和打卡抢 profile 的情况。
        """
        r = login_fn()
        if not r.get("ok"):
            return r
        self.q.put(("close_qr",))
        if not self.cfg.get("prefetch_on_login", True):
            return r
        self.q.put(("status", "登录成功，正在预查今日打卡状态…"))
        self.q.put(("log", "[界面] 登录成功，接着只读预查今日打卡状态（不打卡）"))
        try:
            pr = self._runner().prefetch_status()
            if pr.get("ok"):
                r["prefetched"] = True
                r["message"] = (r.get("message") or "登录成功") + "；" + (pr.get("message") or "状态已预查")
            else:
                self.q.put(("log", "[WARN] 登录后状态预查未完成：" + (pr.get("message") or "未知原因")
                            + "（不影响登录，点「预览粉丝团清单」可重试）"))
        except Exception as e:
            self.q.put(("log", f"[WARN] 登录后状态预查异常：{type(e).__name__}: {e}（不影响登录）"))
        return r

    def _finalize_prefetch(self, data: dict):
        """预查结束后：清掉不在新清单里的旧行、刷新统计、写一条汇总日志。"""
        rows = data.get("results") or []
        wanted = {f"p{r.get('pid')}" for r in rows if r.get("pid")}
        if wanted:
            for iid in self.tree.get_children():
                if iid.startswith("p") and iid not in wanted:
                    self.tree.delete(iid)
        cache = load_clubs_cache()
        if cache:
            self.clubs_updated_at = cache.get("updated_at", "")
        self._refresh_stats()
        s = data.get("status_summary") or {}
        if s:
            self._log(f"[界面] 今日状态：已打卡 {s.get('done', 0)} 个 · "
                      f"待打卡 {s.get('pending', 0)} 个 · 未查到 {s.get('unknown', 0)} 个"
                      + (f" · 不打卡 {s.get('excluded', 0)} 个" if s.get('excluded') else "")
                      + "（已缓存，一键打卡会直接跳过已打卡项）")

    # ---------------- 小工具 ----------------
    def _apply_log_font(self):
        self.txt_log.configure(font=(self._log_font_family, self._log_font_size))
        self.lbl_log_size.configure(text=f"字号 {self._log_font_size}")

    def _change_log_font(self, delta: int):
        size = max(LOG_FONT_MIN, min(LOG_FONT_MAX, self._log_font_size + delta))
        if size == self._log_font_size:
            return
        self._log_font_size = size
        self._apply_log_font()
        self.cfg["log_font_size"] = size
        save_config(self.cfg)
        self._log(f"[界面] 日志字号已调整为 {size}（已记住，下次打开保持）")

    def _log(self, line: str):
        self.txt_log.config(state=tk.NORMAL)
        tags = ("error",) if "[ERROR]" in line else ("warn",) if "[WARN]" in line else ()
        self.txt_log.insert(tk.END, line + "\n", *tags)
        # 控制日志长度，避免长时间运行内存增长
        if int(self.txt_log.index("end-1c").split(".")[0]) > 600:
            self.txt_log.delete("1.0", "200.0")
        self.txt_log.see(tk.END)
        self.txt_log.config(state=tk.DISABLED)

    def _clear_log(self):
        self.txt_log.config(state=tk.NORMAL)
        self.txt_log.delete("1.0", tk.END)
        self.txt_log.config(state=tk.DISABLED)

    def _toggle_login_panel(self, show: bool):
        mapped = bool(self.login_panel.winfo_ismapped())
        if show and not mapped:
            self.login_panel.pack(fill=tk.X, pady=(0, 12), after=self.action_card)
        elif not show and mapped:
            self.login_panel.pack_forget()

    def _show_qr(self, path: str):
        try:
            img = tk.PhotoImage(file=path)
            self.qr_image = img  # 保持引用，防止被 GC
            # 关键：不再设 width/height=200。之前把 161×161 截图 zoom(2) 到 322×322
            # 后塞进固定 200×200 的 Label，四周被裁掉 61px，三个定位角全没了。
            # 现在 Label 按图片实际尺寸完整显示，容器 304×304 已留白色静区。
            self.qr_label.configure(image=img, text="")
            self._log(f"[界面] 二维码已更新（原图 {img.width()}×{img.height()}，完整显示不裁剪）")
        except Exception as e:
            self.qr_label.configure(image="", text=f"二维码加载失败\n{e}")
            return
        try:
            self._ensure_qr_window().set_image(path)
        except Exception as e:
            self._log(f"[WARN] 独立二维码窗口更新失败：{e}")

    def _ensure_qr_window(self) -> QRWindow:
        """独立二维码窗口：已开就置前，被关掉就重建。"""
        if self.qr_win is not None and self.qr_win.winfo_exists():
            self.qr_win.lift()
            return self.qr_win
        self.qr_win = QRWindow(self.root, on_close=self._qr_window_closed)
        return self.qr_win

    def _qr_window_closed(self):
        self.qr_win = None

    def _close_qr_window(self):
        w, self.qr_win = self.qr_win, None
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass

    def _show_diagnose(self, data: dict):
        lines = []
        for i, s in enumerate(data.get("steps", []), 1):
            if s.get("hasTTP"):
                structs = s.get("structs", {})
                ok = bool(structs) and all(v == "function" for v in structs.values())
                lines.append(
                    f"{i}. {s.get('url')}\n"
                    f"   TTP 就绪 ✅ | uid={s.get('uid')} | "
                    f"打卡结构体 {'✅' if ok else '❌'} | sendWup2 {'✅' if s.get('hasSendWup2') else '❌'}")
            else:
                lines.append(f"{i}. {s.get('url')}\n   TTP 未加载 ❌  {s.get('message', '')}")
        lines.append(f"\nCookie 共 {len(data.get('cookies', []))} 项")
        lines.append(f"\n任务范围：{SCOPE_TITLE}（不执行 {' / '.join(SCOPE_EXCLUDED)}）")
        for line in lines:
            self._log("[诊断] " + line.replace("\n", " "))
        messagebox.showinfo("环境诊断", "\n".join(lines))

    def _refresh_status(self):
        prev = load_result()
        auto = f" · 每日 {self.cfg.get('daily_time')} 自动" if self.cfg.get("auto_daily") else ""
        self.root.title(f"虎牙 · 每日打卡{auto}")
        if prev:
            s = prev.get("summary", {})
            self.lbl_today.config(
                text=f"今日 {prev.get('date', '')}：成功 {s.get('ok', 0)} · "
                     f"已打 {s.get('done', 0)} · 跳过 {s.get('skip', 0)} · 失败 {s.get('fail', 0)}")


class ScopeConfirm(tk.Toplevel):
    """打卡前的范围确认：明确只做免费签到，不碰两项付费任务。"""

    def __init__(self, parent, count: int, excluded: int = 0):
        super().__init__(parent)
        self.confirmed = False
        self.skip_future = False
        self.title("确认任务范围")
        self.configure(bg=BG)
        self.resizable(True, True)
        self.minsize(480, 380)
        self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self.destroy)

        f = tk.Frame(self, bg=BG)
        f.pack(fill=tk.BOTH, expand=True, padx=22, pady=20)
        tk.Label(f, text="即将执行", bg=BG, fg=FG3, font=FONT_SM).pack(anchor=tk.W)
        okc, oki = card(f)
        okc.configure(highlightbackground=ACCENT)
        okc.pack(fill=tk.X, pady=(6, 14))
        tk.Label(oki, text="✓  每日打卡领福利", bg=CARD, fg=GREEN,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(anchor=tk.W)
        hint = (f"免费签到 · 亲密度 +5 · 本次将打卡 {count} 个粉丝团"
                + (f"（另有 {excluded} 个已勾选「不打卡」，将跳过）" if excluded else "")) if count else \
               "免费签到 · 亲密度 +5 · 名下全部粉丝团"
        tk.Label(oki, text=hint, bg=CARD, fg=FG2, font=FONT_SM).pack(anchor=tk.W, pady=(5, 0))

        tk.Label(f, text="不会执行", bg=BG, fg=FG3, font=FONT_SM).pack(anchor=tk.W)
        noc, noi = card(f)
        noc.pack(fill=tk.X, pady=(6, 0))
        for name, desc in (("⊘  每周首送加成", "需送礼物 · 本工具没有调用入口"),
                           ("⊘  成为超粉 / 开通超粉", "付费开通 · 本工具没有调用入口")):
            line = tk.Frame(noi, bg=CARD)
            line.pack(fill=tk.X, pady=3)
            tk.Label(line, text=name, bg=CARD, fg=FG2, font=FONT_B).pack(side=tk.LEFT)
            tk.Label(line, text=desc, bg=CARD, fg=FG3, font=FONT_SM).pack(side=tk.RIGHT)
        tk.Label(noi, text="页面调用被方法白名单锁死 · 不会产生任何消费",
                 bg=CARD, fg=GREEN, font=FONT_SM).pack(anchor=tk.W, pady=(8, 0))

        self.var_skip = tk.BooleanVar(value=False)
        dark_check(f, "以后不再提示", self.var_skip).pack(anchor=tk.W, pady=(14, 0))
        btns = tk.Frame(f, bg=BG)
        btns.pack(fill=tk.X, pady=(14, 0))
        ttk.Button(btns, text="取消", command=self.destroy).pack(side=tk.RIGHT, padx=(8, 0))
        ttk.Button(btns, text="确认开始", style="Accent.TButton",
                   command=self._ok).pack(side=tk.RIGHT)

        self.update_idletasks()
        w, h = 500, self.winfo_reqheight() + 20
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 3)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _ok(self):
        self.confirmed = True
        self.skip_future = bool(self.var_skip.get())
        self.destroy()


class SettingsWindow(tk.Toplevel):
    """全参数设置：改动即自动校验、自动保存、即时生效，无需点保存或重启程序。"""

    NUM_FIELDS = [
        ("min_delay_ms", "每个粉丝团最小间隔（毫秒）", "speed"),
        ("max_delay_ms", "每个粉丝团最大间隔（毫秒）", "speed"),
        ("adaptive_min_delay_ms", "自适应加速下限（毫秒）", "speed"),
        ("adaptive_streak", "连续成功多少次后开始加速", "speed"),
        ("adaptive_cooldown_ms", "异常后冷却时长（毫秒）", "speed"),
        ("call_timeout_ms", "单个接口超时（毫秒，超时即跳过）", "speed"),
        ("status_scan_concurrency", "只读预查并发数（仅查询，不提交）", "scan"),
        ("status_scan_pause_ms", "预查请求间隔（毫秒）", "scan"),
        ("status_scan_timeout_ms", "预查单条超时（毫秒）", "scan"),
        ("status_scan_batch", "预查每批数量", "scan"),
        ("status_cache_max_age_min", "状态快照有效期（分钟）", "scan"),
        ("clubs_cache_max_age_min", "清单缓存有效期（分钟）", "scan"),
        ("log_font_size", "运行日志字号", "misc"),
    ]
    BOOL_FIELDS = [
        ("adaptive_throttle", "自适应节流（连续成功提速，异常自动退避）", "speed"),
        ("prefetch_on_login", "启动 / 登录时预查当天状态", "scan"),
        ("use_status_cache", "使用状态快照，跳过重复查询", "scan"),
        ("reuse_clubs_cache", "预查后复用粉丝团清单", "scan"),
        ("auto_daily", "开启每日自动打卡（需保持本窗口运行）", "misc"),
        ("skip_if_done_today", "今天已全部完成则跳过重复执行", "misc"),
        ("headless", "后台无窗口运行", "misc"),
        ("scope_confirm", "打卡前显示任务范围确认", "misc"),
    ]
    TEXT_FIELDS = [
        ("carrier_room", "载体直播间房间号（纯数字，留空自动）", "misc"),
        ("daily_time", "每天自动打卡时间（HH:MM）", "misc"),
    ]
    FIELD_LABELS = {k: lab for k, lab, _ in NUM_FIELDS + BOOL_FIELDS + TEXT_FIELDS}

    def __init__(self, parent, cfg: dict, on_save):
        super().__init__(parent)
        self.cfg = cfg
        self.on_save = on_save
        self.title("设置 · 自动保存即时生效")
        self.configure(bg=BG)
        self.resizable(True, True)
        self.minsize(640, 500)
        self.transient(parent)
        self._save_job = None

        # 所有参数绑定到同一个 cfg；HuyaCheckin 持有它的引用，改动立即被下一次请求读取
        self.vars: dict[str, tk.Variable] = {}
        for key, _, _ in self.NUM_FIELDS + self.TEXT_FIELDS:
            self.vars[key] = tk.StringVar(value=str(cfg.get(key, "")))
        for key, _, _ in self.BOOL_FIELDS:
            self.vars[key] = tk.BooleanVar(value=bool(cfg.get(key)))

        root = ttk.Frame(self, padding=(16, 14))
        root.pack(fill=tk.BOTH, expand=True)
        nb = ttk.Notebook(root)
        nb.pack(fill=tk.BOTH, expand=True)
        pages = {}
        for key, title in (("speed", "速度与节流"), ("scan", "预查与缓存"), ("misc", "定时与界面")):
            p = ttk.Frame(nb, padding=14)
            p.columnconfigure(1, weight=1)
            nb.add(p, text=title)
            pages[key] = p

        row_idx = {k: 0 for k in pages}
        for key, label, tab in self.NUM_FIELDS:
            p = pages[tab]
            r = row_idx[tab]
            ttk.Label(p, text=label).grid(row=r, column=0, sticky=tk.W, pady=5)
            ttk.Entry(p, textvariable=self.vars[key], width=14).grid(
                row=r, column=1, sticky=tk.W, pady=5)
            lo, hi = CONFIG_LIMITS[key]
            ttk.Label(p, text=f"范围 {lo} ~ {hi}", style="Muted.TLabel").grid(
                row=r, column=2, sticky=tk.W, padx=(10, 0), pady=5)
            row_idx[tab] += 1

        for key, label, tab in self.TEXT_FIELDS:
            p = pages[tab]
            r = row_idx[tab]
            ttk.Label(p, text=label).grid(row=r, column=0, sticky=tk.W, pady=5)
            ttk.Entry(p, textvariable=self.vars[key], width=22).grid(
                row=r, column=1, sticky=tk.W, pady=5)
            row_idx[tab] += 1

        for key, label, tab in self.BOOL_FIELDS:
            p = pages[tab]
            r = row_idx[tab]
            dark_check(p, label, self.vars[key], command=self._apply_now).grid(
                row=r, column=0, columnspan=3, sticky=tk.W, pady=4)
            row_idx[tab] += 1

        # 速度档位：点一下即写入并自动保存
        sp = ttk.Frame(pages["speed"])
        sp.grid(row=row_idx["speed"], column=0, columnspan=3, sticky=tk.W, pady=(12, 4))
        ttk.Label(sp, text="一键档位：", style="Muted.TLabel").pack(side=tk.LEFT)
        for label, lo, hi in (("极速 0.3~0.5s", 300, 500),
                              ("快速 0.5~1.0s", 500, 1000),
                              ("均衡 0.8~1.6s", 800, 1600),
                              ("保守 1.5~3.5s", 1500, 3500)):
            ttk.Button(
                sp, text=label, style="Compact.TButton", width=0,
                command=lambda a=lo, b=hi: self._set_speed(a, b, label),
            ).pack(side=tk.LEFT, padx=3)
        ttk.Label(
            pages["speed"],
            text="提交始终串行；自适应节流在连续成功后自动加速，遇到超时/异常立即退避并冷却。\n"
                 "间隔越小速度越快，但被平台限流的概率也越高。",
            style="Muted.TLabel", wraplength=560, justify=tk.LEFT,
        ).grid(row=row_idx["speed"] + 1, column=0, columnspan=3, sticky=tk.W, pady=(6, 2))

        scope_box = tk.Frame(pages["misc"], bg=CARD,
                             highlightbackground=BORDER, highlightthickness=1)
        scope_box.grid(row=row_idx["misc"], column=0, columnspan=3, sticky=tk.EW, pady=(12, 4))
        tk.Label(scope_box, text=f"任务范围（不可修改）：{SCOPE_TITLE}",
                 bg=CARD, fg=GREEN, font=FONT_SM).pack(anchor=tk.W, padx=10, pady=(8, 2))
        tk.Label(scope_box, text="不执行：" + " / ".join(SCOPE_EXCLUDED),
                 bg=CARD, fg=FG3, font=FONT_SM).pack(anchor=tk.W, padx=10, pady=(0, 2))
        tk.Label(scope_box,
                 text="虎牙只在真实直播间加载打卡接口；载体房间号留空则用内置兜底房间。",
                 bg=CARD, fg=AMBER, font=FONT_SM).pack(anchor=tk.W, padx=10, pady=(0, 8))

        # 输入变更延迟 400ms 自动校验保存，避免输入中间态误判
        for var in self.vars.values():
            if isinstance(var, tk.StringVar):
                var.trace_add("write", lambda *_: self._schedule_save())

        foot = ttk.Frame(root)
        foot.pack(fill=tk.X, pady=(12, 0))
        self.lbl_status = tk.Label(foot, text="自动保存已开启 · 修改任意项即时生效",
                                   bg=BG, fg=GREEN, font=FONT_SM)
        self.lbl_status.pack(side=tk.LEFT)
        ttk.Button(foot, text="关闭", command=self._on_close,
                   style="Compact.TButton").pack(side=tk.RIGHT)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.update_idletasks()
        w, h = 680, 580
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - w) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - h) // 3)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _status(self, text: str, err: bool = False):
        self.lbl_status.config(text=text, fg=RED if err else GREEN)

    def _schedule_save(self):
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
        self._save_job = self.after(400, self._on_debounce)

    def _on_debounce(self):
        self._save_job = None
        self._apply_now()

    def _set_speed(self, lo: int, hi: int, label: str):
        self.vars["min_delay_ms"].set(str(lo))
        self.vars["max_delay_ms"].set(str(hi))
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
            self._save_job = None
        self._apply_now(note=f"速度档位：{label}")

    def _sync_from_cfg(self):
        for key, var in self.vars.items():
            if isinstance(var, tk.StringVar):
                var.set(str(self.cfg.get(key, "")))
            else:
                var.set(bool(self.cfg.get(key)))

    def _apply_now(self, note: str = "") -> bool:
        new: dict = {}
        for key, _, _ in self.NUM_FIELDS:
            lo, hi = CONFIG_LIMITS[key]
            raw = str(self.vars[key].get()).strip()
            try:
                val = int(raw)
                if not lo <= val <= hi:
                    raise ValueError
            except ValueError:
                self._status(f"「{self.FIELD_LABELS[key]}」须为 {lo}~{hi} 的整数，已保留上次有效值", True)
                return False
            new[key] = val
        if new["max_delay_ms"] < new["min_delay_ms"]:
            self._status("最大间隔不能小于最小间隔，已保留上次有效值", True)
            return False
        t = str(self.vars["daily_time"].get()).strip()
        try:
            datetime.strptime(t, "%H:%M")
        except ValueError:
            self._status("自动打卡时间格式须为 HH:MM，已保留上次有效值", True)
            return False
        room = str(self.vars["carrier_room"].get()).strip()
        if room and not room.isdigit():
            self._status("房间号只能是数字，已保留上次有效值", True)
            return False
        new["daily_time"] = t
        new["carrier_room"] = room
        for key, _, _ in self.BOOL_FIELDS:
            new[key] = bool(self.vars[key].get())

        changed = [k for k, v in new.items() if self.cfg.get(k) != v]
        if not changed:
            self._status("自动保存已开启 · 修改任意项即时生效")
            return True
        self.cfg.update(new)
        self.cfg["task_scope"] = "daily_checkin_only"
        clamp_config(self.cfg)
        save_config(self.cfg)
        desc = note or "、".join(self.FIELD_LABELS[k] for k in changed[:3])
        if len(changed) > 3 and not note:
            desc += " 等"
        self.on_save(desc)
        self._status("已自动保存并即时生效 · " + datetime.now().strftime("%H:%M:%S"))
        return True

    def _on_close(self):
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
            self._save_job = None
        if not self._apply_now():
            self._sync_from_cfg()
        self.destroy()


def main():
    import json
    import os
    import sys
    from pathlib import Path

    root = tk.Tk()
    app = App(root)
    if os.environ.get("HUYA_SMOKE") == "1":
        _exe_base = Path(sys.executable if getattr(sys, "frozen", False)
                         else __file__).resolve().parent
        _real_snap = _exe_base / "sign_status_cache.json"
        _snap_before = _real_snap.exists()
        # 无窗口自检：把窗口设为全透明后测量布局，验证按钮同行与分隔条可调
        try:
            root.attributes("-alpha", 0.0)
        except Exception:
            pass
        root.deiconify()
        root.update_idletasks()
        root.update()
        app._initial_split()
        bar = app.btn_run.master
        info = {
            "geometry": root.geometry(),
            "headless_default": bool(app.var_headless.get()),
            "bar_width": bar.winfo_width(),
            "bar_children": len(bar.winfo_children()),
            "bar_overflow_px": max(
                w.winfo_x() + w.winfo_width() for w in bar.winfo_children()
            ) - bar.winfo_width(),
            "bar_all_mapped": all(w.winfo_ismapped() for w in bar.winfo_children()),
            "logout_button_text": str(app.btn_logout.cget("text")),
            "logout_button_same_row": app.btn_logout.winfo_y() == app.btn_run.winfo_y(),
            "prefetch_defaults": {
                "prefetch_on_login": bool(app.cfg.get("prefetch_on_login")),
                "use_status_cache": bool(app.cfg.get("use_status_cache")),
                "max_age_min": int(app.cfg.get("status_cache_max_age_min", 30)),
                "scan_batch": int(app.cfg.get("status_scan_batch", 8)),
            },
            "gui_prefetch_hooks": all(hasattr(app, n) for n in (
                "_startup_prefetch", "_login_then_prefetch", "_finalize_prefetch")),
            "scope_card_height": app.scope_card.winfo_height(),
            "all_buttons_in_one_row": all(
                b.winfo_y() == app.btn_run.winfo_y()
                for b in (app.btn_list, app.btn_login, app.btn_browser,
                          app.btn_stop, app.btn_settings, app.btn_diagnose,
                          app.btn_results)),
            "table_height": app.tree.winfo_height(),
            "log_text_height": app.txt_log.winfo_height(),
            "log_font": str(app.txt_log.cget("font")),
            "log_font_color": str(app.txt_log.cget("fg")),
            "split_height": app.split.winfo_height(),
            "log_h_initial": app._log_h,
        }
        # 二维码显示：造一张 300×300 测试图，验证「完整显示不裁剪」+ 独立窗口可放大
        try:
            import struct
            import tempfile
            import zlib

            def _ck(t, d):
                return (struct.pack(">I", len(d)) + t + d
                        + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff))

            rows = [b"".join(b"\x00\x00\x00" if ((x // 9) + (y // 9)) % 2 == 0
                             else b"\xff\xff\xff" for x in range(300))
                    for y in range(300)]
            fake = Path(tempfile.gettempdir()) / "huya_qr_smoke_300.png"
            fake.write_bytes(
                b"\x89PNG\r\n\x1a\n"
                + _ck(b"IHDR", struct.pack(">IIBBBBB", 300, 300, 8, 2, 0, 0, 0))
                + _ck(b"IDAT", zlib.compress(b"".join(b"\x00" + r for r in rows), 9))
                + _ck(b"IEND", b""))
            app._show_qr(str(fake))
            w = app.qr_win
            if w:
                try:
                    w.attributes("-alpha", 0.0)
                except Exception:
                    pass
            root.update_idletasks()
            box_w, box_h = int(app.qr_box.cget("width")), int(app.qr_box.cget("height"))
            info["qr_label_fixed_wh"] = (app.qr_label.cget("width"), app.qr_label.cget("height"))
            info["qr_img_size"] = (app.qr_image.width(), app.qr_image.height())
            info["qr_box_size"] = (box_w, box_h)
            info["qr_not_cropped"] = (
                app.qr_label.cget("width") == 0 and app.qr_label.cget("height") == 0
                and app.qr_image.width() <= box_w and app.qr_image.height() <= box_h)
            info["qr_window_open"] = bool(w and w.winfo_exists())
            if w:
                info["qr_window_img_size"] = (w.qr_image.width(), w.qr_image.height())
                w._toggle_zoom()
                info["qr_window_zoom_size"] = (w.qr_image.width(), w.qr_image.height())
            app._close_qr_window()
            try:
                fake.unlink()
            except Exception:
                pass
        except Exception as e:
            info["qr_display_error"] = f"{type(e).__name__}: {e}"
        app._toggle_log_size()
        # 启动一次 Playwright driver（不联网、不开浏览器），确认打包后依赖完整
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright():
                info["playwright_driver"] = "ok"
        except Exception as e:
            info["playwright_driver_error"] = f"{type(e).__name__}: {e}"
        # 退出登录：在冻结环境里用临时目录跑一遍，验证 shutil / 路径常量可用。
        # 绝不调用真实 BASE 上的 logout()，否则会清掉用户已登录的账号。
        try:
            import tempfile
            import huya_core as _core
            with tempfile.TemporaryDirectory(prefix="huya-exe-logout-") as td:
                tmp = Path(td)
                saved = (_core.BASE, _core.PROFILE_DIR, _core.CLUBS_CACHE,
                         _core.RESULT_DIR, _core.QR_DIR, _core.SIGN_STATUS_CACHE)
                _core.BASE = tmp
                _core.PROFILE_DIR = tmp / "profile"
                _core.CLUBS_CACHE = tmp / "clubs_cache.json"
                _core.RESULT_DIR = tmp / "results"
                _core.QR_DIR = tmp / "qr"
                # 必须一起隔离状态快照：logout() 会清它，漏掉这一步会误删用户真实缓存
                _core.SIGN_STATUS_CACHE = tmp / "sign_status_cache.json"
                try:
                    (_core.PROFILE_DIR / "Default").mkdir(parents=True)
                    (_core.PROFILE_DIR / "Default" / "Cookies").write_bytes(b"fake")
                    _core.CLUBS_CACHE.write_text('{"uid":1,"clubs":[{"pid":1}]}', encoding="utf-8")
                    r = _core.logout()
                    info["logout_in_exe"] = (
                        "ok" if r.get("ok") and not list(_core.PROFILE_DIR.iterdir())
                        and not _core.CLUBS_CACHE.exists() else "fail")
                finally:
                    (_core.BASE, _core.PROFILE_DIR, _core.CLUBS_CACHE,
                     _core.RESULT_DIR, _core.QR_DIR, _core.SIGN_STATUS_CACHE) = saved
        except Exception as e:
            info["logout_in_exe_error"] = f"{type(e).__name__}: {e}"
        # 模拟退出登录只在临时目录里进行，绝不能删掉用户的真实状态快照
        info["real_status_cache_untouched"] = _real_snap.exists() == _snap_before
        # 状态快照 + 只读预查：冻结环境里用临时目录验证，绝不碰真实登录态 / 缓存
        try:
            import tempfile
            import huya_core as _core2
            with tempfile.TemporaryDirectory(prefix="huya-exe-status-") as td:
                saved = _core2.SIGN_STATUS_CACHE
                _core2.SIGN_STATUS_CACHE = Path(td) / "sign_status_cache.json"
                try:
                    _core2.save_sign_status_cache(123, {"1": "done", "2": "pending"}, 2)
                    c = _core2.load_sign_status_cache(123, 30)
                    _core2.merge_sign_status_cache(123, {"2": "done"})
                    m = _core2.load_sign_status_cache(123, 30, ignore_fresh=True)
                    info["status_cache_in_exe"] = (
                        "ok" if c and c["status"]["1"] == "done" and c["fresh"]
                        and m["status"]["2"] == "done"
                        and _core2.load_sign_status_cache(999, 30) is None else "fail")
                finally:
                    _core2.SIGN_STATUS_CACHE = saved
            exe_base = Path(sys.executable if getattr(sys, "frozen", False)
                            else __file__).resolve().parent
            js_file = exe_base / "checkin.js"
            if not js_file.exists():
                js_file = Path(getattr(sys, "_MEIPASS", exe_base)) / "checkin.js"
            js_src = js_file.read_text(encoding="utf-8")
            seg = js_src.split("action === 'scanStatus'")[1].split("action === 'peekOne'")[0]
            info["scan_status_readonly"] = (
                "getFansSign" in seg and "setFansSign" not in seg
                and "read_only: true" in seg)
        except Exception as e:
            info["status_cache_in_exe_error"] = f"{type(e).__name__}: {e}"
        # 设置窗口全参数自动保存：临时目录隔离，绝不改动用户真实 config.json
        try:
            import tempfile
            import huya_core as _core3
            with tempfile.TemporaryDirectory(prefix="huya-exe-settings-") as td:
                saved_cfg_path = _core3.CONFIG_PATH
                _core3.CONFIG_PATH = Path(td) / "config.json"
                try:
                    test_cfg = _core3.load_config()
                    sw = SettingsWindow(root, test_cfg, lambda note: None)
                    sw.update_idletasks()
                    sw.vars["min_delay_ms"].set("300")
                    sw.vars["max_delay_ms"].set("500")
                    sw.vars["status_scan_concurrency"].set("7")
                    ok = sw._apply_now()
                    info["settings_autosave"] = (
                        "ok" if ok and test_cfg["min_delay_ms"] == 300
                        and test_cfg["max_delay_ms"] == 500
                        and test_cfg["status_scan_concurrency"] == 7
                        and _core3.CONFIG_PATH.exists() else "fail")
                    sw.vars["min_delay_ms"].set("10")
                    bad = sw._apply_now()
                    info["settings_invalid_rejected"] = (
                        "ok" if not bad and test_cfg["min_delay_ms"] == 300 else "fail")
                    sw._on_close()
                finally:
                    _core3.CONFIG_PATH = saved_cfg_path
        except Exception as e:
            info["settings_autosave_error"] = f"{type(e).__name__}: {e}"
        # 不打卡名单：勾选切换、按 UID 隔离、自动写盘（临时目录隔离，不碰真实配置）
        try:
            import tempfile
            import huya_core as _core4
            with tempfile.TemporaryDirectory(prefix="huya-exclude-") as td:
                saved_cfg = _core4.CONFIG_PATH
                saved_clubs = _core4.CLUBS_CACHE
                saved_app_cfg = app.cfg
                _core4.CONFIG_PATH = Path(td) / "config.json"
                _core4.CLUBS_CACHE = Path(td) / "clubs_cache.json"
                try:
                    test_cfg = _core4.load_config()
                    _core4.save_clubs_cache(
                        4242, [{"pid": 1001, "nick": "主播甲"},
                               {"pid": 1002, "nick": "主播乙"}])
                    app.cfg = test_cfg
                    app._clear_table()
                    for k, c in enumerate(_core4.load_clubs_cache()["clubs"], 1):
                        app._add_row(k, c)
                    orig_ic, orig_ir = app.tree.identify_column, app.tree.identify_row
                    app.tree.identify_column = lambda x: "#1"
                    app.tree.identify_row = lambda y: "p1001"
                    try:
                        class _E:
                            x = 10
                            y = 10
                        app._on_tree_click(_E())
                    finally:
                        app.tree.identify_column, app.tree.identify_row = orig_ic, orig_ir
                    re_cfg = _core4.load_config()
                    v1, v2 = app.tree.item("p1001", "values"), app.tree.item("p1002", "values")
                    info["exclude_toggle"] = (
                        "ok" if (v1[0] == "☑" and v2[0] == "☐"
                                 and v1[5] == STATUS_TEXT["excluded"]
                                 and 1001 in _core4.get_excluded_pids(re_cfg, 4242)
                                 and 1001 not in _core4.get_excluded_pids(re_cfg, 999)
                                 and "不打卡 1 个" in app.lbl_table_meta.cget("text"))
                        else "fail")
                    # 再点一次取消排除
                    app.tree.identify_column = lambda x: "#1"
                    app.tree.identify_row = lambda y: "p1001"
                    try:
                        app._on_tree_click(_E())
                    finally:
                        app.tree.identify_column, app.tree.identify_row = orig_ic, orig_ir
                    info["exclude_untoggle"] = (
                        "ok" if (app.tree.item("p1001", "values")[0] == "☐"
                                 and not _core4.get_excluded_pids(_core4.load_config(), 4242))
                        else "fail")
                finally:
                    _core4.CONFIG_PATH, _core4.CLUBS_CACHE = saved_cfg, saved_clubs
                    app.cfg = saved_app_cfg
        except Exception as e:
            info["exclude_toggle_error"] = f"{type(e).__name__}: {e}"
        info["log_h_after_toggle"] = app._log_h
        app._set_log_height(120)
        info["log_h_after_drag"] = app._log_h
        info["log_resizable"] = info["log_h_after_toggle"] != info["log_h_after_drag"]
        app._log_font_size = 14
        app._apply_log_font()
        info["log_font_after_plus"] = str(app.txt_log.cget("font"))
        app._log_font_size = 11
        app._apply_log_font()
        base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
        p = base / "logs" / "smoke.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        root.destroy()
        return
    root.mainloop()


if __name__ == "__main__":
    main()

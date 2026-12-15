import argparse
import base64
import io
import queue
import re
import sqlite3
import sys
import time
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from .model import ChatStore
from .outbox import Outbox
from .history import HistoryCache, date_filters, utc_timestamp
from .chat_widgets import (PrivateAlert, ScrollingTitle, RoundedButton, RoundedFrame,
                           RoundedEntry, CircleCheck, SmoothScrollbar, ConversationList, MessageBubble, Tooltip, WheelScroller)
from .wire import packet_for, user_info, history_message, local_time
from .protocol import request
from .transport import DemoTransport, TcpTransport, stamp
from .experience import ExperienceMixin
from .replies import ReplyMixin
from .social import SocialMixin
from .transcript import ChatTranscript, MessageRow
from .i18n import SystemStringVar, CATALOGS
from .search import matches

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None
    ImageTk = None

BG = "#F3F5FA"
INK = "#1C2941"
MUTED = "#74829A"
BLUE = "#4665E9"
BLUE_HOVER = "#3854D0"
NAV = "#19263E"
LINE = "#E5EAF3"
WHITE = "#FFFFFF"
SURFACE = "#F8F9FD"
APP_USER_MODEL_ID = "Exkenshi.AIChatroom"

# M7：VIP 样式。颜色与 server/styles.py 的调色板保持一致；客户端只做展示，权限由服务端判定。
VIP_COLORS = [
    ("玫瑰", "#E11D48"), ("橙", "#EA580C"), ("琥珀", "#B45309"), ("绿", "#15803D"),
    ("青", "#0E7490"), ("蓝", "#1D4ED8"), ("紫", "#7C3AED"), ("粉", "#DB2777"),
    ("金", "#A16207"),
]
# 效果可多选：加粗 / 斜体 / 发光底 / 渐变
VIP_EFFECTS = {"bold": "加粗", "italic": "斜体", "glow": "发光底", "gradient": "渐变"}
VIP_EFFECT_ORDER = ("bold", "italic", "glow", "gradient")
GRADIENT_PARTNER = {
    "#E11D48": "#7C3AED", "#EA580C": "#DB2777", "#B45309": "#A16207",
    "#15803D": "#0E7490", "#0E7490": "#1D4ED8", "#1D4ED8": "#7C3AED",
    "#7C3AED": "#DB2777", "#DB2777": "#EA580C", "#334155": "#0E7490",
    "#A16207": "#EA580C",
}


def style_effects(style):
    """取出效果列表，兼容旧消息里的单个 effect 字段。"""
    if not isinstance(style, dict):
        return []
    effects = style.get("effects")
    if isinstance(effects, list):
        return [effect for effect in VIP_EFFECT_ORDER if effect in effects]
    legacy = style.get("effect")
    return [legacy] if legacy in VIP_EFFECT_ORDER else []


def _rgb(color):
    color = color.lstrip("#")
    return tuple(int(color[i : i + 2], 16) for i in (0, 2, 4))


def _mix(first, second, ratio):
    """两色线性插值，ratio=0 取 first。颜色量化到 16 级，避免生成过多文本标签。"""
    a, b = _rgb(first), _rgb(second)
    ratio = round(max(0.0, min(1.0, ratio)) * 16) / 16
    return "#" + "".join(f"{round(x + (y - x) * ratio):02X}" for x, y in zip(a, b))


def _tint(color, strength=0.86):
    """与白色混合，得到浅色底（用于发光效果）。"""
    a = _rgb(color)
    return "#" + "".join(f"{round(c + (255 - c) * strength):02X}" for c in a)


def dpi_scale(root):
    """系统 DPI 相对 96 的倍数；Tk 在 DPI 感知模式下按该倍数放大字体与控件。"""
    try:
        return max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
    except (tk.TclError, ValueError):
        return 1.0


def window_geometry(root, base=(1240, 800), minimum=(1020, 700)):
    """按 DPI 放大窗口，并保证不超过屏幕可用区域。

    Windows 开启 DPI 感知后，geometry 用的是物理像素，而字体已按 125%/150% 放大；
    若仍写死 1240x800，右侧栏与底部控件会被窗口边缘裁掉。
    """
    scale = dpi_scale(root)
    width = min(int(base[0] * scale), max(900, root.winfo_screenwidth() - 60))
    height = min(int(base[1] * scale), max(600, root.winfo_screenheight() - 90))
    return width, height, min(int(minimum[0] * scale), width), min(int(minimum[1] * scale), height)


def set_windows_app_user_model_id():
    if sys.platform != "win32":
        return
    import ctypes

    set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    set_app_id.argtypes = [ctypes.c_wchar_p]
    set_app_id.restype = ctypes.c_long
    result = set_app_id(APP_USER_MODEL_ID)
    if result != 0:
        raise OSError(f"Could not set Windows taskbar app identity (HRESULT 0x{result & 0xFFFFFFFF:08X}).")


class ChatApp(ReplyMixin, SocialMixin, ExperienceMixin):
    def __init__(self, root):
        self.root = root
        self.initialize_experience()
        self.initialize_replies()
        root.title("AI-Chatroom")
        self.app_icon_images = self.configure_app_icon()
        width, height, min_w, min_h = window_geometry(root)
        root.geometry(f"{width}x{height}")
        root.minsize(min_w, min_h)
        root.configure(bg=BG)
        root.option_add("*Font", ("Microsoft YaHei UI", 10))
        self.style = ttk.Style(root)
        self.style.theme_use("clam")
        self.style.configure("TEntry", padding=9, fieldbackground=WHITE, bordercolor=LINE,
                             lightcolor=LINE, darkcolor=LINE)
        self.style.map("TEntry", bordercolor=[("focus", BLUE)], lightcolor=[("focus", BLUE)],
                       darkcolor=[("focus", BLUE)])
        self.style.configure("TCombobox", padding=7, fieldbackground=WHITE, bordercolor=LINE)
        self.style.configure("Vertical.TScrollbar", background="#E7EBF3", troughcolor=BG,
                             bordercolor=BG, arrowcolor=MUTED)
        self.transport = None
        self.pending = {}
        self.outbox = None
        self.history_cache = None
        self.history_to_sync = []
        self.search_request_id = None
        self.search_results = None
        self.store = ChatStore()
        self.user = {}
        self.users = []
        self.conversations = []
        self.current = None
        self.unread = {}
        self.private_alert = PrivateAlert(root, self.switch_conversation, translate=self.tr)
        self.drafts = {}
        self.loaded = set()
        self.agent_states = {}
        self.phase = "offline"
        self.screen = "login"
        self.mode = tk.StringVar(value=self.tr("小组服务器"))
        self.host = tk.StringVar(value="127.0.0.1")
        self.port = tk.StringVar(value="8888")
        self.username = tk.StringVar()
        self.password = tk.StringVar()
        self.notice = SystemStringVar(root, self.tr)
        self.connection = SystemStringVar(root, self.tr, value="尚未连接")
        self.agent_text = SystemStringVar(root, self.tr, value="等待任务")
        # M7：VIP 样式状态（服务端登录响应里的 vip 决定是否展示样式栏）
        self.vip = False
        self.style_color = tk.StringVar(value="")
        self.style_effect_vars: dict[str, tk.BooleanVar] = {}
        self.style_label = SystemStringVar(root, self.tr, value="无样式")
        self._style_tags: set[str] = set()
        self._swatches: dict[str, tk.Button] = {}
        self._effect_buttons: dict[str, tk.Button] = {}
        self.closed = False
        self.auth_action = "login"
        self.registering = False
        self.session_password = ""
        self.demo_history = {}
        self.mention_window = None
        self.mention_list = None
        self.anonymous_mode = tk.BooleanVar(value=False)
        self.anonymous_mode.trace_add('write', self.anonymous_style_changed)
        self.profile_avatar_images = {}
        self.profile_cache = {}
        self.group_avatar_members = {}
        self.avatar_requests = set()
        self.bubble_rows = []
        self.bubble_cache = {}
        self.live_message_ids = {}
        self.conversation_previews = {}
        if Image is not None:
            from .avatar_assets import AvatarFactory
            self.avatar_factory = AvatarFactory(root)
        self.show_login()
        root.bind("<FocusIn>", self.read_visible_chat, add="+")
        self.poll_id = root.after(50, self.poll)
        root.protocol("WM_DELETE_WINDOW", self.close)

    def label(self, parent, text="", size=10, fg=INK, bg=None, bold=False, **kw):
        return tk.Label(parent, text=text, font=("Microsoft YaHei UI", size, "bold" if bold else "normal"),
                        fg=fg, bg=bg or parent.cget("bg"), **kw)

    def configure_app_icon(self):
        assets = Path(__file__).resolve().parent / "assets"
        icon_path = assets / "app_icon.png"
        if Image is not None and ImageTk is not None:
            with Image.open(icon_path) as source:
                source = source.convert("RGBA")
                icons = {
                    "small": ImageTk.PhotoImage(
                        source.resize((32, 32), Image.Resampling.LANCZOS), master=self.root
                    ),
                    "large": ImageTk.PhotoImage(
                        source.resize((64, 64), Image.Resampling.LANCZOS), master=self.root
                    ),
                }
        else:
            source = tk.PhotoImage(master=self.root, file=str(icon_path))
            icons = {
                "small": source.subsample(max(1, source.width() // 32), max(1, source.height() // 32)),
                "large": source.subsample(max(1, source.width() // 64), max(1, source.height() // 64)),
            }
        self.root.iconphoto(True, icons["small"], icons["large"])
        if sys.platform == "win32":
            self.root.iconbitmap(str(assets / "app_icon.ico"))
        return icons

    def button(self, parent, text, command, primary=False, **kw):
        return RoundedButton(parent, text=self.tr(text), command=command,
                             bg=BLUE if primary else "#EEF1F8", fg=WHITE if primary else INK,
                             activebackground=BLUE_HOVER if primary else "#E3E8F3", **kw)

    def clear(self):
        if self.search_job is not None:
            self.root.after_cancel(self.search_job)
            self.search_job = None
        for widget in self.root.winfo_children():
            widget.destroy()

    def show_login(self):
        self.show_glass_login()

    def fit_login_window(self):
        """窗口高度不足时自动加高，避免按钮与提示条被裁切。"""
        try:
            self.root.update_idletasks()
            shell = self.root.winfo_children()[0]
            needed = shell.winfo_reqheight() + 24 * 2 + 16
            current = max(self.root.winfo_height(), 1)
            if needed <= current:
                return
            width = max(1240, self.root.winfo_width())
            height = min(needed, self.root.winfo_screenheight() - 90)
            if height > current:
                self.root.geometry(f"{width}x{height}")
        except (tk.TclError, IndexError):
            pass

    def toggle_registration(self):
        self.registering = not self.registering
        if self.registering:
            self.mode.set(self.tr("小组服务器"))
        self.notice.set("")
        self.show_login()
        self.username_entry.focus_set()

    def toggle_mode(self, event=None):
        state = "disabled" if self.is_demo else "normal"
        self.settings_button.configure(state=state)
        if self.settings_open.get() and not self.is_demo:
            self.address_fields.pack(fill="x", pady=(0, 8))
        else:
            self.address_fields.pack_forget()
        self.host_entry.configure(state=state)
        self.port_entry.configure(state=state)

    @property
    def is_demo(self):
        return self.mode.get().startswith("演示") or self.mode.get() in {catalog.get('演示模式 · 无需服务器') for catalog in CATALOGS.values()}

    def set_auth_busy(self, busy):
        for widget in (self.login_button, self.register_button, self.username_entry, self.password_entry):
            widget.configure(state="disabled" if busy else "normal")
        self.mode_box.configure(state="disabled" if busy or self.registering else "readonly")
        if busy:
            self.settings_button.configure(state="disabled")
            self.host_entry.configure(state="disabled")
            self.port_entry.configure(state="disabled")
        else:
            self.toggle_mode()

    def authenticate(self, action):
        if self.phase in ("connecting", "authenticating"):
            return
        name = self.username.get().strip()
        if self.is_demo and not name:
            self.username.set("演示同学")
            name = self.username.get()
        numbered_registration = action == 'register' and self.registering
        if not name or len(name) > 32:
            self.notice.set(self.tr('昵称长度应为 1～24 个字符。' if numbered_registration else '请使用数字账号和密码登录'))
            return
        if numbered_registration and not 1 <= len(name) <= 24:
            self.notice.set(self.tr('昵称长度应为 1～24 个字符。'))
            return
        if not self.is_demo and not numbered_registration and (not 2 <= len(name) <= 24 or not name.isascii() or not name.isdecimal()):
            self.notice.set(self.tr('请使用数字账号和密码登录'))
            self.username_entry.focus_set()
            return
        if not self.is_demo and not 6 <= len(self.password.get()) <= 128:
            self.notice.set(f"密码需要 6–128 个字符，当前 {len(self.password.get())} 个。")
            self.password_entry.focus_set()
            self.password_entry.select_range(0, "end")
            return
        try:
            port = 0 if self.is_demo else int(self.port.get())
            if not self.is_demo and (not 1 <= port <= 65535 or not self.host.get().strip()):
                raise ValueError
        except ValueError:
            self.settings_open.set(True)
            self.toggle_mode()
            self.notice.set("请填写有效地址和 1–65535 范围内的端口。")
            return
        self.release_transport()
        self.auth_action = action
        self.start_connection(port)

    def start_connection(self, port):
        self.transport = DemoTransport(self.demo_history, self.demo_social_db) if self.is_demo else TcpTransport()
        if self.is_demo:
            self.demo_social_db = self.transport.social_db
        self.phase = "connecting"
        self.auth_deadline = time.monotonic() + 8
        if self.screen == "login":
            self.set_auth_busy(True)
        else:
            self.connection.set("正在重连…")
            self.update_enabled()
        self.notice.set("正在连接…")
        self.transport.connect(self.host.get().strip(), port)

    def reconnect(self):
        if self.screen != "chat" or self.phase != "offline":
            return
        self.auth_action = "login"
        self.start_connection(0 if self.is_demo else int(self.port.get()))

    def send_request(self, kind, *, request_id=None, **data):
        item = request(kind, **data)
        if request_id:
            item["request_id"] = request_id
        self.transport.send(item if self.is_demo else packet_for(item))
        self.pending[item["request_id"]] = {"kind": kind, "started": time.monotonic(),
                                             "conversation_id": data.get("conversation_id"),
                                             "offset": data.get('offset', 0),
                                             "social_revision": self.social_revision}
        return item["request_id"]

    def show_chat(self):
        self.clear()
        self.screen = "chat"
        self.workspace = 'messages'
        # 展示层采用导航 / 会话 / 聊天 / 信息四栏；继续使用原有控件和业务回调。
        scale = dpi_scale(self.root)
        px = lambda value: round(value * scale)
        chat_bg = "#F5F6F8"
        sidebar_bg = "#E9EDF2"
        rail_bg = "#DCE8F4"
        self.root.configure(bg=chat_bg)
        shell = tk.Frame(self.root, bg=chat_bg)
        shell.pack(fill="both", expand=True)
        shell.rowconfigure(0, weight=1)
        shell.columnconfigure(2, weight=1)

        navigation = tk.Frame(shell, bg=rail_bg, width=px(72))
        navigation.grid(row=0, column=0, sticky="ns")
        navigation.pack_propagate(False)
        self.account_avatar_label = tk.Label(navigation, bg=rail_bg, cursor="hand2")
        self.account_avatar_label.pack(pady=(22, 8))
        self.account_avatar_label.bind("<Button-1>", lambda event: self.open_profile())
        self.refresh_account_avatar()
        self.account_name_label = self.label(navigation, self.user.get("name", ""), 10,
                                             wraplength=px(62), justify="center")
        self.account_name_label.pack(fill="x", padx=4, pady=(0, 24))

        def navigation_button(text, command, selected=False, image=None):
            button = RoundedButton(
                navigation, text=self.tr(text), command=command, image=image,
                bg="#C6DCF7" if selected else rail_bg, fg=BLUE if selected else "#62758B",
                activebackground="#C6DCF7", activeforeground=BLUE,
                cursor="hand2", font=("Microsoft YaHei UI", 10), pady=14,
            )
            button.pack(fill="x", padx=7, pady=3)
            return button

        self.navigation_buttons = {}
        for key, text in (('messages', '消息'), ('contacts', '联系人'), ('notifications', '通知'), ('online_users', '在线'), ('groups', '群聊')):
            self.navigation_buttons[key] = navigation_button(self.tr(text), lambda value=key: self.show_workspace(value), selected=key == 'messages')
        Tooltip(self.navigation_buttons['online_users'], self.tr('在线用户列表'))
        self.update_notification_badge()
        self.assistant_button = navigation_button("助手", self.open_assistant, image=self.app_icon_images["small"])
        footer = tk.Frame(navigation, bg=rail_bg)
        footer.pack(side="bottom", fill="x", pady=14)
        for text, command in (("个人资料", self.open_profile), ("设置", self.open_settings)):
            RoundedButton(footer, text=self.tr(text), command=command,
                      bg=rail_bg, fg="#62758B", activebackground="#C6DCF7",
                      cursor="hand2", font=("Microsoft YaHei UI", 9), pady=9).pack(fill="x", padx=6)

        sidebar = tk.Frame(shell, bg=sidebar_bg, width=px(270))
        sidebar.grid(row=0, column=1, sticky="ns")
        sidebar.pack_propagate(False)
        identity = tk.Frame(sidebar, bg=sidebar_bg)
        identity.pack(fill="x", padx=16, pady=(20, 12))
        self.sidebar_heading = self.label(identity, self.tr('消息'), 17, bold=True)
        self.sidebar_heading.pack(side='left')
        self.sidebar_action_button = self.button(identity, '+', self.open_chat_actions)
        self.sidebar_action_button.pack(side='right')
        Tooltip(self.sidebar_action_button, self.tr('发起群聊 / 发起私聊 / 添加好友'))
        self.search_expanded = False
        self.sidebar_query = tk.StringVar(self.root)
        self.sidebar_search = RoundedEntry(sidebar, textvariable=self.sidebar_query, search_icon=True,
                                           placeholder=self.tr("查找记录/聊天对象"), width=1)
        self.sidebar_search.pack(fill="x", padx=12, pady=(0, 16))
        self.sidebar_search.bind('<Return>', self.sidebar_search_submit)
        Tooltip(self.sidebar_search, self.tr('输入名字筛选聊天对象；按 Enter 查找当前会话记录'))
        self.sidebar_query.trace_add('write', self.schedule_global_search)
        self.sidebar_list_label = self.label(sidebar, self.tr("会话列表"), 9, MUTED)
        self.sidebar_list_label.pack(anchor="w", padx=18, pady=(0, 6))
        conversation_area = tk.Frame(sidebar, bg=sidebar_bg)
        conversation_area.pack(fill="both", expand=True, padx=8)
        conversation_area.rowconfigure(0, weight=1)
        conversation_area.columnconfigure(0, weight=1)
        self.conversation_list = ConversationList(conversation_area, self.sidebar_item_selected, sidebar_bg)
        self.conversation_list.empty_text = self.tr('没有匹配的结果')
        self.conversation_list.bind('<Button-3>', self.conversation_context_menu)
        self.conversation_list.grid(row=0, column=0, sticky='nsew')
        conversation_scroll = SmoothScrollbar(conversation_area, command=self.conversation_list.yview)
        conversation_scroll.grid(row=0, column=1, sticky='ns')
        self.conversation_list.configure(yscrollcommand=conversation_scroll.set)

        main = tk.Frame(shell, bg=chat_bg)
        self.chat_main = main
        main.grid(row=0, column=2, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=1)
        top = tk.Frame(main, bg=chat_bg, padx=20, pady=17,
                       highlightbackground=LINE, highlightthickness=1)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        self.chat_title = tk.StringVar(value="选择一个会话")
        self.chat_subtitle = SystemStringVar(self.root, self.tr)
        titlebox = tk.Frame(top, bg=chat_bg)
        titlebox.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.label(titlebox, textvariable=self.chat_title, size=16, bold=True,
                   wraplength=px(310), justify="left").pack(anchor="w")
        self.label(titlebox, textvariable=self.chat_subtitle, size=9, fg=MUTED).pack(anchor="w", pady=(4, 0))

        rail_shell = tk.Frame(shell, bg=WHITE, width=px(218),
                              highlightbackground=LINE, highlightthickness=1)
        rail_shell.grid(row=0, column=3, sticky="ns")
        self.info_rail = rail_shell
        self.directory_panel = tk.Frame(shell, bg='#F8F9FC')
        rail_shell.pack_propagate(False)
        rail_header = tk.Frame(rail_shell, bg=WHITE, padx=12, pady=16)
        rail_header.pack(fill='x')
        self.info_menu_button = self.button(rail_header, '☰', self.toggle_info_menu, padx=8, pady=5)
        self.info_menu_button.pack(side='right')
        Tooltip(self.info_menu_button, self.tr('会话选项'))
        self.label(rail_header, self.tr("会话信息"), 11, bold=True, anchor='w').pack(side='left')
        tk.Frame(rail_shell, bg=LINE, height=1).pack(fill="x")
        self.members_card = tk.Frame(rail_shell, bg=WHITE, height=px(240))
        self.members_card.pack(side='bottom', fill='x')
        self.members_card.pack_propagate(False)
        self.label(self.members_card, self.tr('成员列表'), 9, MUTED, bold=True, padx=14, pady=10).pack(anchor='w')
        self.member_query = tk.StringVar(self.root)
        self.member_search = RoundedEntry(self.members_card, textvariable=self.member_query,
            search_icon=True, placeholder=self.tr('搜索群成员/账号'), width=1)
        self.member_search.pack(fill='x', padx=10, pady=(0, 5))
        self.member_search_info = self.label(self.members_card, '', 8, MUTED, padx=12)
        self.member_search_info.pack(anchor='w', pady=(0, 4))
        self.member_query.trace_add('write', self.refresh_members)
        members_area = tk.Frame(self.members_card, bg=WHITE)
        members_area.pack(fill='both', expand=True, padx=(8, 4), pady=(0, 8))
        members_area.rowconfigure(0, weight=1)
        members_area.columnconfigure(0, weight=1)
        self.member_canvas = tk.Canvas(members_area, bg=WHITE, bd=0, highlightthickness=0, width=px(190))
        self.member_canvas.grid(row=0, column=0, sticky='nsew')
        member_scroll = SmoothScrollbar(members_area, command=self.member_canvas.yview)
        member_scroll.grid(row=0, column=1, sticky='ns')
        self.member_canvas.configure(yscrollcommand=member_scroll.set)
        self.member_wheel = WheelScroller(self.member_canvas)
        self.member_box = tk.Frame(self.member_canvas, bg=WHITE)
        member_window = self.member_canvas.create_window(0, 0, window=self.member_box, anchor='nw')
        self.member_box.bind('<Configure>', lambda event: self.member_canvas.configure(scrollregion=self.member_canvas.bbox('all')))
        self.member_canvas.bind('<Configure>', lambda event: self.member_canvas.itemconfigure(member_window, width=event.width))
        self.member_wheel.bind_tree(self.member_canvas)
        def fit_members(event):
            height = max(1, round(event.height * .4))
            if int(self.members_card.cget('height')) != height:
                self.members_card.configure(height=height)
        rail_shell.bind('<Configure>', fit_members)
        self.member_signature = None
        rail_area = tk.Frame(rail_shell, bg=WHITE)
        rail_area.pack(fill='both', expand=True)
        rail_canvas = tk.Canvas(rail_area, bg=WHITE, highlightthickness=0, width=px(200))
        rail_area.rowconfigure(0, weight=1)
        rail_area.columnconfigure(0, weight=1)
        rail_scroll = SmoothScrollbar(rail_area, command=rail_canvas.yview)
        rail_scroll.grid(row=0, column=1, sticky='ns')
        rail_canvas.grid(row=0, column=0, sticky='nsew')
        rail_canvas.configure(yscrollcommand=rail_scroll.set)
        self.rail_wheel = WheelScroller(rail_canvas)
        rail = tk.Frame(rail_canvas, bg=WHITE)
        rail_id = rail_canvas.create_window(0, 0, window=rail, anchor="nw")
        rail.bind("<Configure>", lambda e: rail_canvas.configure(scrollregion=rail_canvas.bbox("all")))
        rail_canvas.bind("<Configure>", lambda e: rail_canvas.itemconfigure(rail_id, width=e.width))
        center = tk.Frame(main, bg=chat_bg)
        center.grid(row=1, column=0, sticky="nsew")
        center.columnconfigure(0, weight=1)
        center.rowconfigure(2, weight=1)
        searchbar = self.searchbar = tk.Frame(center, bg=WHITE, padx=14, pady=10)
        searchbar.grid(row=0, column=0, sticky="ew")
        self.search = tk.StringVar()
        self.search_entry = RoundedEntry(searchbar, textvariable=self.search, width=1, placeholder=self.tr('输入聊天记录关键词'))
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.search_entry.bind("<Return>", lambda e: self.search_history())
        self.search_button = self.button(searchbar, "查找", self.search_history)
        self.search_button.pack(side="left", padx=(8, 0))
        self.button(searchbar, "清除", self.clear_search).pack(side="left", padx=(6, 0))
        filters = self.search_filters = tk.Frame(center, bg=WHITE, padx=14)
        filters.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        dates = tk.Frame(filters, bg=WHITE)
        dates.pack(fill="x")
        self.search_start = tk.StringVar()
        self.search_end = tk.StringVar()
        self.label(dates, self.tr("日期"), 8, MUTED).pack(side="left")
        for variable, label in ((self.search_start, "至"), (self.search_end, "")):
            entry = RoundedEntry(dates, textvariable=variable, width=10)
            entry.pack(side="left", padx=5)
            entry.bind("<Return>", lambda e: self.search_history())
            if label:
                self.label(dates, label, 8, MUTED).pack(side="left")
        self.label(dates, self.tr("YYYY-MM-DD，可留空"), 8, MUTED).pack(side="left")
        self.search_info = SystemStringVar(self.root, self.tr, value="查找当前会话 · 联网查服务器 / 离线查本机")
        self.label(filters, textvariable=self.search_info, size=8, fg=MUTED, anchor="w").pack(fill="x", pady=(5, 0))
        searchbar.grid_remove()
        filters.grid_remove()
        transcript = tk.Frame(center, bg=chat_bg)
        transcript.grid(row=2, column=0, sticky="nsew")
        self.transcript = ChatTranscript(transcript, wrap="word", bg=chat_bg, fg=INK, bd=0,
                                  padx=20, pady=10, cursor="arrow", state="disabled", spacing1=4,
                                  font=("Microsoft YaHei UI", 10), highlightthickness=0, height=4, width=1)
        transcript.rowconfigure(0, weight=1)
        transcript.columnconfigure(0, weight=1)
        scroll = SmoothScrollbar(transcript, command=self.transcript.yview)
        scroll.grid(row=0, column=1, sticky='ns')
        self.transcript.grid(row=0, column=0, sticky='nsew')
        self.transcript.configure(yscrollcommand=scroll.set)
        self.transcript.bind("<Button-3>", self.show_message_context_menu)
        self.transcript.tag_configure("meta", foreground=MUTED, font=("Microsoft YaHei UI", 9), spacing1=10, spacing3=5)
        self.transcript.tag_configure("body", lmargin1=10, lmargin2=10, rmargin=20, spacing3=12)
        self.transcript.tag_configure("mine_meta", foreground=BLUE, justify="right", spacing1=10, spacing3=5,
                                      font=("Microsoft YaHei UI", 9))
        self.transcript.tag_configure("mine", foreground="#2D448A", background="#EEF2FF", justify="right",
                                      lmargin1=35, lmargin2=35, rmargin=10, spacing3=12)
        self.transcript.tag_configure("agent", foreground="#4455A7", background="#F1F2FF",
                                      lmargin1=10, lmargin2=10, rmargin=10, spacing3=12)
        self.transcript.tag_configure("agent_meta", foreground="#6676B8",
                                      font=("Microsoft YaHei UI", 9), spacing1=10, spacing3=5)
        self.transcript.tag_configure("system", foreground=MUTED, justify="center", spacing1=12, spacing3=14)
        self.transcript.tag_configure("empty", foreground=MUTED, justify="center", spacing1=40)
        compose_shell = RoundedFrame(center, fill=WHITE, padding=12)
        compose_shell.grid(row=4, column=0, sticky="ew", padx=16, pady=(8, 10))
        compose = compose_shell.body
        toolbar = tk.Frame(compose, bg=WHITE)
        toolbar.pack(fill="x", pady=(0, 8))
        toolbar_buttons = []
        for text, command, hint in (("表情", self.open_emoji_picker, '选择表情（可导入仓库中的 emoji 素材）'),
                                    ("搜索记录", self.toggle_search, '按关键词与日期搜索当前会话'),
                                    ("刷新记录", self.sync_records, '从服务器同步当前会话记录'),
                                    ('帮我回复', self.open_reply_helper, '读取上下文，生成可编辑的回复草稿')):
            action = self.button(toolbar, text, command, padx=8, pady=4)
            toolbar_buttons.append(action)
            Tooltip(action, self.tr(hint))
            if text == '搜索记录':
                self.search_toggle = action
        def fit_toolbar(event):
            x, y, row_height = 0, 0, 0
            for action in toolbar_buttons:
                width, height = action.winfo_reqwidth(), action.winfo_reqheight()
                if x and x + width > event.width:
                    x, y, row_height = 0, y + row_height + 4, 0
                action.place(x=x, y=y, width=width, height=height)
                x += width + 5
                row_height = max(row_height, height)
            height = y + row_height
            if int(toolbar.cget('height')) != height:
                toolbar.configure(height=height)
        toolbar.bind('<Configure>', fit_toolbar)
        self._style_tags = set()
        # 每次重建聊天页都会重建控件引用，避免指向已销毁的 widget
        self._swatches = {}
        self._effect_buttons = {}
        self.style_effect_vars = {}
        self.transcript.tag_configure("vip_badge", foreground="#A16207",
                                      font=("Microsoft YaHei UI", 8, "bold"))
        self.vip_style_expanded = False
        if self.vip:
            vip_area = tk.Frame(compose, bg=WHITE)
            vip_area.pack(fill="x", pady=(0, 6))
            vip_header = tk.Frame(vip_area, bg=WHITE)
            vip_header.pack(fill="x")
            self.vip_style_toggle = RoundedButton(
                vip_header, text=self.tr("VIP 字体样式  ▸"), command=self.toggle_vip_style,
                relief="flat", bd=0, bg=WHITE, fg="#A16207", activebackground="#EEF1F8",
                cursor="hand2", font=("Microsoft YaHei UI", 9, "bold"), padx=0, pady=2,
            )
            self.vip_style_toggle.pack(side="left")
            self.label(vip_header, textvariable=self.style_label, size=8, fg=MUTED).pack(side="right")
            bar = self.style_bar = tk.Frame(vip_area, bg=WHITE)
            colors = tk.Frame(bar, bg=WHITE)
            colors.pack(fill="x")

            self._swatches = {}
            for _, color in VIP_COLORS:
                swatch = RoundedButton(colors, text='  ', bg=color, activebackground=color,
                                   fg=WHITE, padx=7, pady=2,
                                   font=("Microsoft YaHei UI", 9, "bold"),
                                   command=lambda value=color: self.pick_color(value))
                swatch.pack(side="left", padx=(5, 0), pady=2)
                self._swatches[color] = swatch

            effects = tk.Frame(bar, bg=WHITE)
            effects.pack(fill="x", pady=(4, 0))
            self._effect_buttons = {}
            self.style_effect_vars = {}
            for effect, label in VIP_EFFECTS.items():
                var = tk.BooleanVar(value=False)
                self.style_effect_vars[effect] = var
                button = RoundedButton(effects, text=self.tr(label), bg='#EEF1F8', fg=INK, padx=8, pady=3,
                    font=('Microsoft YaHei UI', 8), command=lambda variable=var: (
                        variable.set(not variable.get()), self.update_style_label()))
                button.pack(side="left", padx=2)
                self._effect_buttons[effect] = button

            self.button(effects, "清除", self.clear_style).pack(side="left", padx=(8, 0))
        self.editor = tk.Text(compose, height=5, wrap="word", bd=0, bg=WHITE, fg=INK,
                              insertbackground=BLUE, padx=0, pady=4, highlightthickness=0,
                              highlightbackground="#DDE3EF", highlightcolor=BLUE, undo=True, width=1)
        self.editor.pack(fill="x")
        self.editor.bind("<Return>", self.enter_send)
        self.editor.bind("<KeyRelease>", self.editor_key_release)
        self.editor.bind("<Escape>", lambda event: self.dismiss_mentions())
        actions = tk.Frame(compose, bg=WHITE)
        actions.pack(fill="x", pady=(9, 0))
        actions.columnconfigure(0, weight=1)
        self.counter = SystemStringVar(self.root, self.tr, value="Enter 发送 · Shift+Enter 换行")
        self.counter_label = self.label(actions, textvariable=self.counter, size=8, fg=MUTED,
                                         width=1, justify='left', anchor='w')
        self.counter_label.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        self.anonymous_check = CircleCheck(
            actions,
            text=self.tr("匿名发送"),
            variable=self.anonymous_mode,
            bg=WHITE,
            fg=MUTED,
        )
        self.anonymous_check.grid(row=0, column=1, sticky='e', padx=(4, 8))
        self.send_button = self.button(actions, "发送", self.send_message, True, padx=14, pady=5)
        self.send_button.grid(row=0, column=2, sticky='e')
        def fit_actions(event=None):
            check_width = self.anonymous_check.winfo_reqwidth() if self.anonymous_check.winfo_manager() else 0
            self.counter_label.configure(wraplength=max(70, actions.winfo_width() - check_width - self.send_button.winfo_reqwidth() - 28))
        actions.bind('<Configure>', fit_actions)
        self.editor.bind('<<Modified>>', self.editor_modified)
        self.editor.edit_modified(False)
        card = self.card(rail, "AGENT / 讨论助手", accent=True)
        self.agent_card = card
        self.label(card, self.tr("会话任务"), 11, bold=True, wraplength=180, justify="left").pack(anchor="w", pady=(6, 8))
        hint = ("本地演示：Agent 结果为样例文本。" if self.is_demo
                else "在输入框发送 @Agent 任务，或点下方快捷任务。")
        self.label(card, hint, 9, MUTED,
                   wraplength=px(165), justify="left").pack(anchor="w", pady=(0, 12))
        self.agent_buttons = []
        for text in ("总结当前讨论", "提取待办事项"):
            button = self.button(card, text, lambda t=text: self.agent_prompt(t))
            button.pack(fill="x", pady=4)
            self.agent_buttons.append(button)
        self.label(card, textvariable=self.agent_text, size=9, fg=BLUE,
                   wraplength=px(165), justify="left").pack(anchor="w", pady=(10, 0))
        if self.is_demo:
            self.agent_failure = tk.BooleanVar(value=False)
            CircleCheck(card, text=self.tr("模拟 Agent 不可用"), variable=self.agent_failure, bg=card.cget('bg'),
                         fg=MUTED, command=self.toggle_agent_failure).pack(anchor="w", pady=(8, 0))
        network = self.card(rail, "连接观察")
        self.label(network, textvariable=self.connection, size=9, bold=True,
                   wraplength=px(165), justify="left").pack(anchor="w")
        self.link_button = self.button(network, "模拟断线", self.simulate_disconnect)
        self.link_button.pack(fill="x", pady=(12, 0))
        if self.is_demo:
            self.label(network, self.tr("本地演示 · 消息和 AI 回复为样例"), 8, "#805B25",
                       wraplength=px(165), justify="left").pack(anchor="w", pady=(12, 0))
        self.rail_wheel.bind_tree(rail_canvas)
        self.label(main, textvariable=self.notice, size=8, fg="#8D6045", anchor="w", padx=18,
                   wraplength=px(420), justify="left").grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.refresh_conversations()
        self.refresh_members()
        self.update_enabled()
        if self.conversations:
            visible = [c for c in self.conversations if c['id'] not in self.account_settings.get('hidden', [])]
            if visible:
                self.switch_conversation(visible[0]['id'], restore=False)

    def card(self, parent, title, accent=False):
        section = tk.Frame(parent, bg=WHITE)
        section.pack(fill="x")
        if accent:
            frame = RoundedFrame(section, fill='#F0F3FF', border='#CBD6F4', padding=12)
            frame.pack(fill='x', padx=8, pady=8)
            card = frame.body
            tk.Label(card, image=self.app_icon_images['small'], bg=card.cget('bg')).pack(anchor='w', pady=(0, 7))
        else:
            card = tk.Frame(section, bg=WHITE, padx=14, pady=16)
            card.pack(fill="x")
        tk.Frame(section, bg=LINE, height=1).pack(fill="x")
        self.label(card, self.tr(title), 11 if accent else 9, BLUE if accent else MUTED, bold=True,
                   wraplength=round(168 * dpi_scale(self.root)), justify='left').pack(anchor="w")
        return card

    def toggle_vip_style(self):
        if not self.vip or self.anonymous_mode.get():
            return
        self.vip_style_expanded = not self.vip_style_expanded
        if self.vip_style_expanded:
            self.style_bar.pack(fill="x", pady=(8, 0))
            self.vip_style_toggle.configure(text=self.tr("VIP 字体样式  ▾"))
        else:
            self.style_bar.pack_forget()
            self.vip_style_toggle.configure(text=self.tr("VIP 字体样式  ▸"))

    def anonymous_style_changed(self, *args):
        toggle = getattr(self, 'vip_style_toggle', None)
        if not self.vip or toggle is None or not toggle.winfo_exists():
            return
        blocked = self.anonymous_mode.get()
        if blocked:
            self.vip_style_expanded = False
            self.style_bar.pack_forget()
        toggle.configure(state='disabled' if blocked else 'normal', text=self.tr(
            '匿名发送不使用字体样式' if blocked else 'VIP 字体样式  ▾' if self.vip_style_expanded else 'VIP 字体样式  ▸'))
        for control in [*self._swatches.values(), *self._effect_buttons.values()]:
            control.configure(state='disabled' if blocked else 'normal')
        self.update_style_label()

    def refresh_conversations(self):
        if self.screen != 'chat' or not hasattr(self, 'conversation_list'):
            return
        profiles = {u['id']: u for u in self.users}
        profiles[self.user.get('id')] = self.user
        self.profile_cache.update(profiles)
        online_ids = {u['id'] for u in self.users if u.get('online')}
        rows = []
        for conv in self.conversations:
            cid = conv['id']
            messages = self.store.messages[cid]
            if not messages and self.is_demo:
                messages = self.demo_history.get(cid, [])
            candidates = ([messages[-1]] if messages else []) + ([self.conversation_previews[cid]] if cid in self.conversation_previews else [])
            last = max(candidates, key=lambda message: message.get('timestamp', '')) if candidates else None
            name = conv['name']
            if cid.startswith('dm:') and cid != 'dm:u_agent' and cid[3:] not in online_ids:
                name += self.tr('（离线）')
            if cid == 'dm:u_agent':
                avatar = self.app_icon_images['small']
            elif cid.startswith('group:'):
                member_ids = self.group_avatar_members.get(cid, [])
                members = [self.profile_cache.get(uid, {'id': uid, 'name': '友'}) for uid in member_ids[:9]]
                avatar = self.avatar_factory.group(members) if Image is not None else self.app_icon_images['small']
            else:
                profile = self.profile_cache.get(cid[3:], {'id': cid[3:], 'name': conv['name']})
                if last and last.get('sender_id') == cid[3:] and last.get('kind') not in ('anonymous', 'recalled'):
                    profile = {**profile, **{key: last['sender_' + key] for key in ('avatar_type', 'avatar_key', 'avatar_data') if 'sender_' + key in last}}
                avatar = self.avatar_factory.photo(profile, 44) if Image is not None else self.avatar_photo_for_profile(profile, 44)
            preview = ((self.tr('我：') if last.get('sender_id') == self.user.get('id') else '') + last['content']) if last else self.tr('直接向 Agent 提问' if cid == 'dm:u_agent' else '暂无聊天记录')
            count = self.unread.get(cid, 0)
            rows.append(dict(id=cid, text=name, preview=preview, avatar=avatar, count=count,
                             agent=cid == 'dm:u_agent', search_text=' '.join(m['content'] for m in messages)))
        query = self.sidebar_query.get() if hasattr(self, 'sidebar_query') else ''
        self.present_sidebar(rows, query)

    def viewing_chat(self):
        if self.workspace != 'messages':
            return False
        focus = self.root.focus_displayof()
        return self.root.winfo_viewable() and focus is not None and focus.winfo_toplevel() == self.root

    def read_visible_chat(self, event=None):
        if self.screen == "chat" and self.unread.get(self.current) and self.viewing_chat():
            self.unread[self.current] = 0
            self.refresh_conversations()

    def refresh_members(self, *args):
        if not hasattr(self, 'member_box') or not self.member_box.winfo_exists():
            return
        cid = self.current or ''
        if cid.startswith('group:'):
            people = self.group_member_cache.get(cid, [])
            if not people and self.is_demo:
                ids = self.group_avatar_members.get(cid, [])
                people = [user for user in self.users if user['id'] in ids]
            people = [*people, {'id': 'u_agent', 'name': self.tr('讨论助手'),
                       'online': self.group_agent_online.get(cid, self.is_demo and getattr(self.transport, 'agent_available', True)),
                       'agent': True}]
        elif cid.startswith('dm:'):
            uid = cid[3:]
            peer = next((row for row in self.users if row['id'] == uid), self.profile_cache.get(uid, {'id': uid, 'name': self.chat_title.get(), 'online': False}))
            if uid == 'u_agent':
                peer = {'id': uid, 'name': self.tr('讨论助手'), 'online': True, 'agent': True}
            people = [self.user, peer]
        else:
            people = []
        people = [{**row, **{key: self.profile_cache.get(row['id'], {}).get(key, row.get(key, ''))
                            for key in ('name', 'avatar_type', 'avatar_key', 'avatar_data')}} if not row.get('agent') else row for row in people]
        query = self.member_query.get().strip()
        total = len(people)
        people = [row for row in people if matches(query, row.get('name'), row.get('account_number'),
                  row.get('username'), 'Agent' if row.get('agent') else '')]
        loading = cid.startswith('group:') and cid not in self.group_member_cache and not self.is_demo and self.phase == 'online'
        self.member_search_info.configure(text=self.tr('正在加载成员列表…') if loading else self.tr(
            '匹配 {count} 位成员' if query else '成员：{count}', count=len(people) if query else total))
        signature = (cid, self.phase, query, tuple((row['id'], row.get('name'), row.get('online'),
                      row.get('avatar_type'), row.get('avatar_key'), row.get('avatar_data')) for row in people))
        if signature == self.member_signature:
            return
        self.member_signature = signature
        for w in self.member_box.winfo_children():
            w.destroy()
        self.member_rows = {}
        if query and not people and not loading:
            self.label(self.member_box, self.tr('未找到匹配的成员'), 9, MUTED, wraplength=170).pack(anchor='w', padx=6, pady=10)
        for user in people:
            uid, agent = user['id'], user.get('agent', False)
            online = (user.get('online', False) or uid == self.user.get('id')) and self.phase == 'online'
            bg = '#EEF2FF' if agent else WHITE
            row = tk.Frame(self.member_box, bg=bg, pady=3)
            row.pack(fill='x', pady=2)
            self.member_rows[uid] = row
            photo = self.app_icon_images['small'] if agent else self.avatar_factory.photo(user, 24)
            avatar = tk.Label(row, image=photo, bg=bg, cursor='hand2')
            avatar.image = photo
            avatar.pack(side='left', padx=(0, 6))
            avatar.bind('<Button-1>', lambda event, uid=uid, agent=agent: self.switch_conversation('dm:u_agent') if agent else self.open_public_profile(uid))
            self.label(row, user.get('name') or self.tr('未知用户'), 10, BLUE if agent else INK,
                       bold=agent, wraplength=round(105 * dpi_scale(self.root)), justify='left').pack(side='left')
            dot = tk.Canvas(row, width=12, height=14, bg=bg, bd=0, highlightthickness=0)
            dot.pack(side='left', padx=(4, 0))
            dot.create_oval(3, 4, 10, 11, fill='#20A46B' if online else '#9AA3AF', outline='', tags='presence')
            Tooltip(dot, self.tr('在线' if online else '离线'))
            self.member_wheel.bind_tree(row)

    def request_group_members(self, cid=None, *, force=False, offset=0):
        cid = cid or self.current
        if not cid or not cid.startswith('group:') or self.phase != 'online' or self.transport is None:
            return
        if any(item['kind'] == 'members' and item['conversation_id'] == cid for item in self.pending.values()):
            return
        if not offset and not force and time.monotonic() - self.members_requested_at.get(cid, 0) < 20:
            return
        self.members_requested_at[cid] = time.monotonic()
        rid = self.send_request('members', conversation_id=cid, offset=offset)
        self.pending[rid]['member_offset'] = offset

    def choose_conversation(self, event=None):
        selected = self.conversation_list.selection()
        if selected and selected[0] != self.current:
            self.switch_conversation(selected[0])

    def switch_conversation(self, cid, *, restore=True):
        if restore:
            self.restore_conversation(cid)
            if self.sidebar_query.get():
                self.sidebar_query.set('')
        if self.workspace != 'messages':
            self.show_workspace('messages')
        if self.private_alert.cid == cid:
            self.private_alert.dismiss()
        if self.current:
            self.drafts[self.current] = self.editor.get("1.0", "end-1c")
        self.current = cid
        self.unread[cid] = 0
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", self.drafts.get(cid, ""))
        self.search.set("")
        self.reset_search()
        self.highlight_query = ''
        conv = next(c for c in self.conversations if c["id"] == cid)
        self.chat_title.set(conv["name"])
        self.member_query.set('')
        self.refresh_members()
        self.request_group_members()
        self.apply_chat_background()
        self.chat_subtitle.set("群聊空间 · 共同讨论与 Agent 协作" if conv.get("kind") == "group" else "私聊空间 · 消息按会话独立显示")
        self.agent_text.set(self.agent_states.get(cid, "等待任务"))
        self.refresh_conversations()
        self.restore_history(cid)
        self.render_messages(True)
        self.update_count()
        self.update_enabled()
        if cid not in self.loaded:
            self.load_history()

    def find_private_contact(self):
        if self.phase != "online":
            self.notice.set("请先重新连接服务器。")
            return
        name = simpledialog.askstring(self.tr("发起私聊"), self.tr('请输入对方的数字账号'), parent=self.root)
        if name and name.strip() and self.phase == "online":
            try:
                if not name.strip().isascii() or not name.strip().isdecimal():
                    self.notice.set(self.tr('请输入对方的数字账号'))
                    return
                self.send_request("lookup", account_number=name.strip())
            except ConnectionError as exc:
                self.notice.set(str(exc))

    def open_profile(self):
        if self.phase != "online":
            self.show_public_profile_dialog(self.cached_profile(self.user.get('id')))
            return
        try:
            rid = self.send_request("profile_get")
            self.pending[rid]["profile_dialog"] = True
        except (ConnectionError, ValueError) as exc:
            self.notice.set(str(exc))

    def open_public_profile(self, user_id):
        if user_id == self.user.get('id'):
            self.open_profile()
            return
        if not user_id:
            return
        if self.phase != "online":
            self.show_public_profile_dialog(self.cached_profile(user_id))
            return
        try:
            rid = self.send_request("profile_get", user_id=user_id)
            self.pending[rid]["public_profile"] = True
        except (ConnectionError, ValueError) as exc:
            self.notice.set(str(exc))

    def cached_profile(self, user_id):
        profile = self.user if user_id == self.user.get('id') else self.profile_cache.get(user_id, {})
        name = profile.get('username') or profile.get('name') or '未知用户'
        return {**profile, 'user_id': user_id or '', 'username': name,
                'display_name': profile.get('display_name') or profile.get('name') or name}

    def receive_profile(self, data, pending):
        uid = data['user_id']
        self.profile_cache[uid] = {**data, 'id': uid, 'name': data.get('display_name') or data['username']}
        self.users = [{**user, **self.profile_cache[uid]} if user['id'] == uid else user for user in self.users]
        self.refresh_members()
        for conversation in self.conversations:
            if conversation['id'] == 'dm:' + uid:
                conversation['name'] = self.profile_cache[uid]['name']
        if pending.get('directory_profile'):
            self.refresh_conversations()
            if self.workspace in ('contacts', 'online_users', 'groups') and self.directory_selected == pending['directory_profile']:
                self.draw_directory_detail(self.directory_selected)
        elif pending.get('avatar_only'):
            self.refresh_conversations()
            if self.workspace in ('contacts', 'online_users', 'groups') and self.directory_selected:
                self.draw_directory_detail(self.directory_selected)
        elif pending.get('public_profile'):
            self.show_public_profile_dialog(data)
        else:
            self.show_profile_dialog(data)

    def request_group_avatars(self):
        if self.phase != 'online':
            return
        for member_ids in self.group_avatar_members.values():
            for uid in member_ids[:9]:
                if uid not in self.profile_cache and uid not in self.avatar_requests:
                    self.avatar_requests.add(uid)
                    rid = self.send_request('profile_get', user_id=uid)
                    self.pending[rid]['avatar_only'] = True

    def show_public_profile_dialog(self, profile):
        win = tk.Toplevel(self.root)
        win.title(self.tr("个人资料" if profile['user_id'] == self.user.get('id') else "用户资料"))
        win.transient(self.root)
        win.resizable(False, False)
        win.configure(bg=WHITE)
        body = tk.Frame(win, bg=WHITE, padx=18, pady=18)
        body.pack(fill="both", expand=True)
        photo = self.avatar_factory.photo(profile, 72) if Image is not None else self.avatar_photo_for_profile(profile, size=72)
        avatar = tk.Label(body, image=photo, bg=WHITE)
        if photo:
            self.profile_avatar_images["public:" + profile["user_id"]] = photo
        avatar.image = photo
        avatar.pack(anchor="w", pady=(0, 10))
        self.label(body, profile.get("display_name") or profile["username"], 12, INK, bold=True).pack(anchor="w")
        self.label(body, self.tr('账号：{account}', account=profile.get('account_number') or profile['username']), 9, MUTED).pack(anchor="w", pady=(4, 8))
        intro = profile.get("bio") or "暂无简介"
        self.label(body, self.tr('简介：') + intro, 9, MUTED, wraplength=320, justify="left").pack(anchor="w")
        if profile['user_id'] not in (self.user.get('id'), 'u_agent') and profile['user_id'] not in self.friends:
            self.button(body, '添加好友', lambda: self.request_friend(profile['user_id']), True).pack(anchor='w', pady=14)
        self.button(body, "关闭", win.destroy).pack(anchor="e", pady=(14, 0))

    def refresh_account_avatar(self):
        if not hasattr(self, "account_avatar_label"):
            return
        profile = self.user
        if Image is not None:
            self.profile_avatar_images['account'] = self.avatar_factory.photo(profile, 48)
            self.account_avatar_label.configure(image=self.profile_avatar_images['account'], text='')
            return
        if profile.get("avatar_type") == "upload" and profile.get("avatar_data"):
            photo = self.avatar_photo_from_data(profile["avatar_data"], size=48)
            if photo:
                self.profile_avatar_images["account"] = photo
                self.account_avatar_label.configure(image=photo, text="")
                return
        key = profile.get("avatar_key") or "avatar_1"
        colors = {
            "avatar_1": "#6C63FF", "avatar_2": "#36A39B", "avatar_3": "#EE8A5B",
            "avatar_4": "#E5B84A", "avatar_5": "#5B8DEF", "avatar_6": "#D46A92",
            "avatar_7": "#7A9E56", "avatar_8": "#A46BD5", "avatar_9": "#4BA3C7",
            "avatar_10": "#C98262", "avatar_11": "#68769F", "avatar_12": "#55A86B",
        }
        photo = self.avatar_photo_from_preset(key, colors.get(key, "#6C63FF"), size=48)
        self.profile_avatar_images["account"] = photo
        self.account_avatar_label.configure(image=photo, text="")

    def encode_avatar_file(self, path):
        if Image is None:
            self.notice.set("缺少 Pillow；请先安装 requirements.txt 后再上传头像。")
            return None
        try:
            with Image.open(path) as source:
                source = source.convert("RGBA")
                source.thumbnail((256, 256), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", source.size, (255, 255, 255, 255))
                canvas.alpha_composite(source)
                output = io.BytesIO()
                canvas.convert("RGB").save(output, format="PNG", optimize=True)
            data = base64.b64encode(output.getvalue()).decode("ascii")
            return data if len(data) <= 450000 else None
        except (OSError, ValueError):
            return None

    def avatar_photo_from_data(self, data, size=24):
        try:
            raw = base64.b64decode(data, validate=True)
            photo = tk.PhotoImage(master=self.root, data=base64.b64encode(raw).decode("ascii"))
            scale = max(1, max(photo.width(), photo.height()) // size)
            if scale > 1:
                photo = photo.subsample(scale, scale)
            return photo
        except (tk.TclError, ValueError):
            return None

    def avatar_photo_from_preset(self, key, color, size=24):
        photo = tk.PhotoImage(master=self.root, width=size, height=size)
        for y in range(size):
            for x in range(size):
                dx = x - size / 2
                dy = y - size / 2
                photo.put(
                    color if dx * dx + dy * dy <= (size / 2 - 1) ** 2 else "#FFFFFF",
                    to=(x, y),
                )
        return photo

    def avatar_photo_for_profile(self, profile, size=24):
        if Image is not None:
            return self.avatar_factory.photo(profile, size)
        if profile.get("avatar_type") == "upload" and profile.get("avatar_data"):
            photo = self.avatar_photo_from_data(profile["avatar_data"], size=size)
            if photo:
                return photo
        key = profile.get("avatar_key") or "avatar_1"
        colors = {
            "avatar_1": "#6C63FF", "avatar_2": "#36A39B", "avatar_3": "#EE8A5B",
            "avatar_4": "#E5B84A", "avatar_5": "#5B8DEF", "avatar_6": "#D46A92",
            "avatar_7": "#7A9E56", "avatar_8": "#A46BD5", "avatar_9": "#4BA3C7",
            "avatar_10": "#C98262", "avatar_11": "#68769F", "avatar_12": "#55A86B",
        }
        return self.avatar_photo_from_preset(key, colors.get(key, "#6C63FF"), size=size)

    def avatar_photo_for_message(self, msg):
        if msg.get("kind") == "anonymous":
            return None
        if msg.get("sender_avatar_type") == "upload" and msg.get("sender_avatar_data"):
            photo = self.avatar_photo_from_data(msg["sender_avatar_data"], size=24)
            if photo:
                cache_key = "msg:" + str(msg.get("message_id")) + ":24"
                self.profile_avatar_images[cache_key] = photo
                return photo
        key = msg.get("sender_avatar_key") or "avatar_1"
        colors = {
            "avatar_1": "#6C63FF", "avatar_2": "#36A39B", "avatar_3": "#EE8A5B",
            "avatar_4": "#E5B84A", "avatar_5": "#5B8DEF", "avatar_6": "#D46A92",
            "avatar_7": "#7A9E56", "avatar_8": "#A46BD5", "avatar_9": "#4BA3C7",
            "avatar_10": "#C98262", "avatar_11": "#68769F", "avatar_12": "#55A86B",
        }
        photo = self.avatar_photo_from_preset(key, colors.get(key, "#6C63FF"), size=24)
        cache_key = "preset:" + key
        self.profile_avatar_images[cache_key] = photo
        return photo

    def show_profile_dialog(self, profile):
        win = tk.Toplevel(self.root)
        win.title(self.tr("个人资料"))
        win.transient(self.root)
        win.resizable(False, False)
        win.configure(bg=WHITE)

        display_name = tk.StringVar(value=profile.get("display_name") or self.user.get("name", ""))
        bio = tk.StringVar(value=profile.get("bio") or "")
        avatar_type = tk.StringVar(value=profile.get("avatar_type") or "preset")
        avatar_key = tk.StringVar(value=profile.get("avatar_key") or "avatar_1")
        avatar_data = tk.StringVar(value=profile.get("avatar_data") or "")

        body = tk.Frame(win, bg=WHITE, padx=18, pady=18)
        body.pack(fill="both", expand=True)
        self.label(body, self.tr('账号：{account}', account=profile.get('account_number') or profile.get('username', '')), 11, bold=True).pack(anchor='w', pady=(0, 12))
        self.label(body, self.tr("昵称"), 9, MUTED).pack(anchor="w")
        RoundedEntry(body, textvariable=display_name, width=32).pack(fill="x", pady=(4, 10))
        self.label(body, self.tr("简介（最多 200 字）"), 9, MUTED).pack(anchor="w")
        bio_shell = RoundedFrame(body, fill='#F7F8FC', padding=8)
        bio_shell.pack(fill='x', pady=(4, 10))
        bio_entry = tk.Text(bio_shell.body, width=32, height=4, wrap="word", padx=0, pady=0,
                            bg="#F7F8FC", fg=INK, relief="flat", highlightthickness=0)
        bio_entry.insert("1.0", bio.get())
        bio_entry.pack(fill="x")

        preview = tk.Label(body, text="", width=48, height=48, bg="#EEF1F8")
        preview.pack(anchor="w", pady=(0, 10))

        preset_frame = tk.Frame(body, bg=WHITE)
        preset_frame.pack(fill="x")
        preset_colors = (
            ("avatar_1", "#6C63FF"), ("avatar_2", "#36A39B"), ("avatar_3", "#EE8A5B"),
            ("avatar_4", "#E5B84A"), ("avatar_5", "#5B8DEF"), ("avatar_6", "#D46A92"),
            ("avatar_7", "#7A9E56"), ("avatar_8", "#A46BD5"), ("avatar_9", "#4BA3C7"),
            ("avatar_10", "#C98262"), ("avatar_11", "#68769F"), ("avatar_12", "#55A86B"),
        )

        def refresh_preview(*args):
            preview.configure(image="", text="")
            if Image is not None:
                photo = self.avatar_factory.photo(dict(name=display_name.get(), avatar_type=avatar_type.get(),
                    avatar_key=avatar_key.get(), avatar_data=avatar_data.get()), 48)
                self.profile_avatar_images['profile_preview'] = photo
                preview.configure(image=photo)
                return
            if avatar_type.get() == "upload" and avatar_data.get():
                photo = self.avatar_photo_from_data(avatar_data.get(), size=48)
                if photo:
                    self.profile_avatar_images["profile_preview"] = photo
                    preview.configure(image=photo)
            else:
                color = dict(preset_colors).get(avatar_key.get(), "#6C63FF")
                photo = self.avatar_photo_from_preset(avatar_key.get(), color, size=48)
                self.profile_avatar_images["profile_preview"] = photo
                preview.configure(image=photo)

        for key, color in preset_colors:
            button = RoundedButton(
                preset_frame,
                text="",
                padx=10,
                pady=10,
                bg=color,
                command=lambda k=key: (avatar_type.set("preset"), avatar_key.set(k), refresh_preview()),
            )
            button.pack(side="left", padx=3)

        def choose_upload():
            path = filedialog.askopenfilename(
                parent=win,
                title="选择头像",
                filetypes=[("图片", "*.png *.jpg *.jpeg"), ("所有文件", "*.*")],
            )
            if not path:
                return
            data = self.encode_avatar_file(path)
            if data is None:
                self.notice.set("头像仅支持 PNG/JPG，且处理后不能超过约 300 KB。")
                return
            avatar_type.set("upload")
            avatar_key.set("")
            avatar_data.set(data)
            refresh_preview()

        self.button(body, "上传头像", choose_upload).pack(anchor="w", pady=(0, 12))
        refresh_preview()

        def submit_profile():
            display = display_name.get().strip()
            intro = bio_entry.get("1.0", "end-1c").strip()
            if not display or len(display) > 24:
                self.notice.set("昵称长度应为 1～24 个字符。")
                return
            if len(intro) > 200:
                self.notice.set("简介不能超过 200 个字符。")
                return
            rid = self.send_request(
                "profile_update",
                display_name=display,
                bio=intro,
                avatar_type=avatar_type.get(),
                avatar_key=avatar_key.get(),
                avatar_data=avatar_data.get(),
            )
            self.pending[rid]["profile_window"] = win

        actions = tk.Frame(body, bg=WHITE)
        actions.pack(fill="x")
        self.button(actions, "取消", win.destroy).pack(side="right", padx=(6, 0))
        self.button(actions, "保存资料", submit_profile, True).pack(side="right")

    def restore_history(self, cid):
        try:
            records = self.demo_history.get(cid, []) if self.is_demo else (
                self.history_cache.read(cid) if self.history_cache else [])
            for msg in records:
                self.store.add(msg)
        except (sqlite3.Error, ValueError) as exc:
            self.notice.set(f"本机聊天记录读取失败：{exc}")

    def cache_history(self, cid, messages):
        if self.history_cache:
            try:
                self.history_cache.save(cid, messages)
            except sqlite3.Error as exc:
                self.notice.set(f"聊天记录未能保存到本机：{exc}")
                return False
        return self.history_cache is not None

    def load_history(self, cid=None):
        cid = cid or self.current
        if not cid:
            return
        if self.phase != "online":
            if cid == self.current:
                self.restore_history(cid)
                self.render_messages()
                self.notice.set("当前离线，显示本机已有记录。重连后会同步最近的聊天记录。")
            return
        if any(p["kind"] == "history" and p["conversation_id"] == cid for p in self.pending.values()):
            return
        try:
            self.send_request("history", conversation_id=cid, limit=100)
            if cid == self.current:
                self.notice.set("正在加载历史记录…")
        except (ConnectionError, ValueError) as exc:
            self.notice.set(str(exc))

    def render_messages(self, force_bottom=False):
        old_view = self.transcript.yview()
        bottom = old_view[1] >= .98
        for row, bubble in self.bubble_rows:
            if row.winfo_exists():
                self.transcript.window_configure(str(row), window='')
        self.bubble_rows = []
        self.transcript.configure(state='normal')
        self.transcript.delete('1.0', 'end')
        self.transcript.tag_configure('source_text', elide=True)
        records = self.search_results if self.search_results is not None else (self.store.messages[self.current] if self.current else [])
        self.message_tags = {}
        previous_cache, self.bubble_cache = self.bubble_cache, {}
        background = self.transcript.cget('bg')
        width = max(240, self.transcript.winfo_width() - 42)
        if not records:
            self.transcript.insert('end', self.tr('没有匹配的消息' if self.search_results is not None else '从一句问候开始这段对话。'), 'empty')
        for msg in records:
            kind, content = msg.get('kind', 'text'), msg['content']
            if kind in ('system', 'recalled'):
                self.transcript.insert('end', self.tr(content) + '\n', 'system')
                continue
            mine = msg.get('sender_id') == self.user.get('id')
            status = {'waiting': '等待发送' if self.phase == 'online' else '等待联网', 'pending': '发送中',
                      'accepted': '服务端已确认', 'queued': '已保存离线留言', 'failed': '发送失败',
                      'unknown': '结果未知'}.get(msg.get('status'), '')
            header = msg.get('sender_name', self.tr('未命名')) + '  ·  ' + msg.get('timestamp', '').replace('T', ' ')[:19]
            if mine and status:
                header += '  /  ' + self.tr(status)
            style = None if kind == 'anonymous' else msg.get('style')
            if style:
                header += '  VIP'
            self.transcript.insert('end', header + '\n' + content + '\n', 'source_text')
            key = (self.current, msg.get('message_id'))
            signature = (content, str(style), kind, msg.get('sender_name'), self.highlight_query,
                         msg.get('sender_avatar_key'), hash(msg.get('sender_avatar_data') or ''),
                         self.avatar_factory.signature(self.user) if mine and Image is not None else None)
            cached = previous_cache.pop(key, None)
            if cached and cached[0] == signature and cached[1].winfo_exists():
                _, row, bubble, caption = cached
                caption.configure(text=header)
                row.configure(width=width)
                row.layout()
                self.transcript.window_create('end', window=row)
                self.transcript.insert('end', '\n')
                self.bubble_rows.append((row, bubble))
                self.bubble_cache[key] = cached
                continue
            if cached and cached[1].winfo_exists():
                cached[1].destroy()
            if kind == 'agent':
                photo = self.app_icon_images['small']
            elif kind == 'anonymous':
                photo = self.avatar_factory.photo({'id': 'anonymous:' + msg.get('sender_name', ''),
                    'name': msg.get('sender_name') or '匿', 'avatar_key': 'anonymous'}, 32)
            else:
                profile = self.profile_cache.get(msg.get('sender_id'), {})
                profile = {**profile, 'name': msg.get('sender_name', '友'), **{
                    field: msg['sender_' + field] for field in ('avatar_type', 'avatar_key', 'avatar_data', 'bio') if 'sender_' + field in msg}}
                if mine:
                    profile = self.user
                elif msg.get('sender_id'):
                    self.profile_cache[msg['sender_id']] = {**profile, 'id': msg['sender_id']}
                photo = self.avatar_factory.photo(profile, 32) if Image is not None else self.avatar_photo_for_message(msg)
            def populate(widget, text=content, style=style):
                self.insert_styled(text, (), style, widget)
                self.highlight_message(widget, text)
            def avatar_click(event, uid=msg.get('sender_id'), category=kind):
                if category == 'anonymous':
                    return 'break'
                if category == 'agent':
                    self.open_assistant()
                elif uid == self.user.get('id'):
                    self.open_profile()
                else:
                    self.open_public_profile(uid)
            row = MessageRow(self.transcript, width=width, background=background, mine=mine, header=header,
                photo=photo, on_avatar=avatar_click, populate=populate,
                on_context=lambda event, selected=msg: self.show_message_context_menu(event, selected),
                on_scroll=self.transcript.on_mousewheel)
            self.transcript.window_create('end', window=row)
            self.transcript.insert('end', '\n')
            self.bubble_rows.append((row, row.bubble))
            self.bubble_cache[key] = (signature, row, row.bubble, row.caption)
        for cached in previous_cache.values():
            if cached[1].winfo_exists():
                cached[1].destroy()
        self.transcript.configure(state='disabled')
        self.refresh_conversations()
        if force_bottom or bottom:
            self.transcript.see('end')
            self.transcript.after_idle(self.scroll_bubbles_to_bottom)
        else:
            self.transcript.yview_moveto(old_view[0])

    def resize_bubbles(self, event=None):
        self.transcript.schedule_flow()

    def scroll_bubbles_to_bottom(self):
        if self.screen == 'chat' and self.transcript.winfo_exists():
            self.transcript.see('end')

    def show_message_context_menu(self, event, msg=None):
        """在本人已发送的普通聊天消息上右键，显示撤回操作。"""
        if self.screen != "chat" or not hasattr(self, "message_tags"):
            return "break"
        if msg is None:
            index = self.transcript.index(f"@{event.x},{event.y}")
            tags = self.transcript.tag_names(index)
            msg = next((self.message_tags[tag] for tag in tags if tag in self.message_tags), None)
        if msg is None:
            return "break"
        if (
            msg.get("sender_id") != self.user.get("id")
            or msg.get("kind") not in ("text", "anonymous")
            or msg.get("is_recalled")
            or str(msg.get("message_id", "")).startswith("local:")
            or self.phase != "online"
        ):
            return "break"
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(
            label=self.tr("撤回这条消息"),
            command=lambda selected=dict(msg): self.request_recall(selected),
        )
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def request_recall(self, msg):
        if self.phase != "online":
            self.notice.set("请连接服务器后再撤回消息。")
            return
        if not messagebox.askyesno(self.tr("撤回消息"), self.tr("确定撤回这条消息吗？撤回后，其他成员也会看到撤回提示。"), parent=self.root):
            return
        try:
            self.send_request(
                "recall",
                conversation_id=msg["conversation_id"],
                message_id=msg["message_id"],
            )
            self.notice.set("已提交撤回请求，等待服务器确认。")
        except (ConnectionError, ValueError) as exc:
            self.notice.set(f"撤回请求未发送：{exc}")

    def sidebar_search_submit(self, event=None):
        query = self.sidebar_query.get().strip()
        if not query:
            return
        if self.search_job is not None:
            self.root.after_cancel(self.search_job)
            self.search_job = None
        if self.global_search_query != query:
            self.start_global_search()
        else:
            self.refresh_conversations()
        if self.conversation_list.rows:
            self.sidebar_item_selected(next(iter(self.conversation_list.rows)))

    def sync_records(self):
        if self.phase == 'online' and not self.is_demo:
            kinds = {item['kind'] for item in self.pending.values()}
            if 'groups' not in kinds:
                self.send_request('groups')
            if 'people' not in kinds:
                self.send_request('people')
        self.load_history()

    def open_emoji_picker(self):
        if getattr(self, 'emoji_picker', None) is not None and self.emoji_picker.winfo_exists():
            self.emoji_picker.lift()
            return
        win = self.emoji_picker = tk.Toplevel(self.root)
        win.title(self.tr('表情'))
        win.transient(self.root)
        win.configure(bg=WHITE)
        body = tk.Frame(win, bg=WHITE, padx=12, pady=12)
        body.pack()
        for index, emoji in enumerate(('😀', '😊', '😂', '🥰', '😎', '🤔', '👍', '👏', '🎉', '❤️', '🌻', '✅')):
            def insert(value=emoji):
                self.editor.insert('insert', value)
                self.update_count()
                self.editor.focus_set()
                win.destroy()
            self.button(body, emoji, insert, padx=10, pady=8).grid(row=index // 6, column=index % 6, padx=3, pady=3)
        self.label(body, self.tr('自定义表情将在素材就绪后加入'), 9, MUTED).grid(row=2, column=0, columnspan=6, pady=(10, 0))

    def toggle_search(self):
        self.search_expanded = not self.search_expanded
        if self.search_expanded:
            self.searchbar.grid()
            self.search_filters.grid()
            self.search_toggle.configure(text=self.tr("收起搜索"))
            self.search_entry.focus_set()
        else:
            self.searchbar.grid_remove()
            self.search_filters.grid_remove()
            self.search_toggle.configure(text=self.tr("搜索记录"))
            self.clear_search()
            self.editor.focus_set()

    def clear_search(self):
        self.search.set("")
        self.reset_search()
        if self.current:
            self.restore_history(self.current)
        self.render_messages(True)

    def reset_search(self):
        self.search_request_id = None
        self.search_results = None
        self.search_start.set("")
        self.search_end.set("")
        self.search_info.set("查找当前会话 · 联网查服务器 / 离线查本机")

    def search_history(self):
        if not self.current:
            return
        try:
            filters = date_filters(self.search_start.get().strip(), self.search_end.get().strip())
            keyword = self.search.get().strip()
            if len(keyword) > 5000:
                raise ValueError("搜索关键词最多 5000 个字符。")
            self.search_request_id = None
            if self.phase == "online" and not self.is_demo:
                rid = self.send_request("history_search", conversation_id=self.current,
                                        keyword=keyword, limit=500, **filters)
                self.search_request_id = rid
                self.search_info.set("正在搜索服务器记录…")
                return
            records = self.history_cache.read(self.current, keyword=keyword, **filters) if self.history_cache else []
            self.search_results = records
            source = "本机已保存记录"
            if self.is_demo:
                self.search_results = [m for m in self.demo_history.get(self.current, [])
                                       if keyword.casefold() in m["content"].casefold()
                                       and (not filters.get("start_time") or utc_timestamp(m["timestamp"]) >= filters["start_time"])
                                       and (not filters.get("end_time") or utc_timestamp(m["timestamp"]) <= filters["end_time"])][-500:]
                source = "本地演示记录"
            self.search_info.set(f"{source} · 最近 {len(self.search_results)} 条匹配 · 最多 500 条")
            self.render_messages(True)
        except (ValueError, sqlite3.Error, ConnectionError) as exc:
            self.notice.set(f"搜索未完成：{exc}")

    def enter_send(self, event):
        if event.state & 0x0001:
            return None
        if self.mention_window is not None and self.mention_window.winfo_exists():
            self.choose_mention()
            return "break"
        self.send_message()
        return "break"

    # ---- M7：VIP 样式 ----
    def pick_color(self, color):
        """点一次选中；再点同色取消，便于快速回到无样式。"""
        if self.anonymous_mode.get():
            return
        self.style_color.set("" if self.style_color.get() == color else color)
        self._refresh_swatches()
        self.update_style_label()

    def selected_effects(self):
        return [effect for effect in VIP_EFFECT_ORDER
                if effect in self.style_effect_vars and self.style_effect_vars[effect].get()]

    def clear_style(self):
        self.style_color.set("")
        for var in self.style_effect_vars.values():
            var.set(False)
        self._refresh_swatches()
        self.update_style_label()

    def _refresh_swatches(self):
        """选中的色块显示 ✓ 并加粗描边，未选中显示纯色。"""
        chosen = self.style_color.get()
        for color, button in list(self._swatches.items()):
            try:
                selected = color == chosen
                button.configure(text="✓" if selected else "  ")
            except tk.TclError:
                # 控件已随页面销毁（例如退出登录后），忽略即可
                continue

    def update_style_label(self):
        if self.anonymous_mode.get():
            self.style_label.set('匿名发送不使用字体样式')
            return
        color = self.style_color.get()
        effects = self.selected_effects()
        for effect, button in self._effect_buttons.items():
            try:
                button.configure(bg='#4A5360' if effect in effects else '#EEF1F8',
                                 fg=WHITE if effect in effects else INK)
            except tk.TclError:
                pass
        if not color:
            self.style_label.set("无样式")
            return
        names = "+".join(VIP_EFFECTS[effect] for effect in effects) or "纯色"
        self.style_label.set(f"{names} · {color}")

    def current_style(self):
        if self.anonymous_mode.get():
            return None
        color = self.style_color.get()
        if not color:
            return None
        return {"color": color, "effects": self.selected_effects()}

    def _vip_tag(self, style, widget=None):
        """按 (颜色, 效果组合) 懒加载文本标签，相同组合复用。"""
        color = str(style.get("color") or "#334155")
        effects = tuple(style_effects(style))
        tag = "vip_" + ("+".join(effects) if effects else "plain") + "_" + color.lstrip("#")
        widget = widget or self.transcript
        if tag in widget.tag_names():
            return tag
        options = {"foreground": color}
        weight = "bold" if ("bold" in effects or "glow" in effects) else "normal"
        slant = "italic" if "italic" in effects else "roman"
        if weight == "bold" and slant == "italic":
            options["font"] = ("Microsoft YaHei UI", 10, "bold italic")
        elif weight == "bold":
            options["font"] = ("Microsoft YaHei UI", 10, "bold")
        elif slant == "italic":
            options["font"] = ("Microsoft YaHei UI", 10, "italic")
        if "glow" in effects:
            options["background"] = _tint(color)
        widget.tag_configure(tag, **options)
        self._style_tags.add(tag)
        return tag

    def insert_styled(self, content, base_tags, style, widget=None):
        """插入消息正文；多效果可叠加，渐变按字符着色（限 400 字）。"""
        widget = widget or self.transcript
        if isinstance(base_tags, str):
            base_tags = (base_tags,)
        if not style:
            widget.insert("end", content + "\n", base_tags)
            return
        effects = style_effects(style)
        color = str(style.get("color") or "#334155")
        if "gradient" in effects and 1 <= len(content) <= 400:
            end = GRADIENT_PARTNER.get(color.upper(), "#DB2777")
            others = [effect for effect in effects if effect != "gradient"]
            for index, char in enumerate(content):
                ratio = index / max(1, len(content) - 1)
                tag = self._vip_tag({"color": _mix(color, end, ratio), "effects": others}, widget)
                widget.insert("end", char, (*base_tags, tag))
            widget.insert("end", "\n", base_tags)
            return
        widget.insert("end", content + "\n", (*base_tags, self._vip_tag(style, widget)))

    def update_count(self, event=None):
        count = len(self.editor.get("1.0", "end-1c"))
        self.counter.set(f"{count}/5000 字  ·  Enter 发送 / Shift+Enter 换行")
        self.update_send_state()

    def update_send_state(self):
        if self.screen == 'chat' and hasattr(self, 'send_button'):
            self.send_button.configure(state='normal' if self.current and self.editor.get('1.0', 'end-1c').strip() else 'disabled')

    def editor_modified(self, event=None):
        if self.editor.edit_modified():
            self.editor.edit_modified(False)
            self.update_count()

    def editor_key_release(self, event=None):
        self.update_count(event)
        if event is not None and event.keysym in ("Escape", "Return"):
            return
        if event is not None and event.keysym in ("Up", "Down") and self.mention_window is not None:
            if self.mention_list is not None:
                size = self.mention_list.size()
                if size:
                    current = self.mention_list.curselection()
                    index = current[0] if current else 0
                    index = (index - 1 if event.keysym == "Up" else index + 1) % size
                    self.mention_list.selection_clear(0, "end")
                    self.mention_list.selection_set(index)
                    self.mention_list.activate(index)
            return
        self.update_mentions()

    def update_mentions(self):
        text = self.editor.get("1.0", "insert")
        match = re.search(r"@([^\s@]*)$", text)
        if not match:
            self.dismiss_mentions()
            return

        query = match.group(1).casefold()
        candidates = (
            ("@Agent", "@Agent"),
            ("@Agent 总结当前讨论", "@Agent 总结当前讨论"),
            ("@Agent 提取待办事项", "@Agent 提取待办事项"),
            ("@Agent 聊天问答", "@Agent "),
        )
        filtered = [item for item in candidates if query in item[0].casefold()]
        if not filtered:
            self.dismiss_mentions()
            return

        if self.mention_window is None or not self.mention_window.winfo_exists():
            self.mention_window = tk.Toplevel(self.root)
            self.mention_window.wm_overrideredirect(True)
            self.mention_window.attributes("-topmost", True)
            self.mention_list = tk.Listbox(
                self.mention_window,
                height=min(4, len(filtered)),
                bd=0,
                activestyle="none",
                bg=WHITE,
                fg=INK,
                selectbackground="#E9EEFF",
                selectforeground=BLUE,
                font=("Microsoft YaHei UI", 10),
                highlightthickness=1,
                highlightbackground=LINE,
            )
            self.mention_list.pack(fill="both", expand=True)
            self.mention_list.bind("<ButtonRelease-1>", lambda event: self.choose_mention())

        self.mention_list.configure(height=min(4, len(filtered)))
        self.mention_list.delete(0, "end")
        for label, _ in filtered:
            self.mention_list.insert("end", label)
        self.mention_list.selection_clear(0, "end")
        self.mention_list.selection_set(0)
        self.mention_list.activate(0)
        self._mention_candidates = filtered

        x = self.editor.winfo_rootx()
        y = self.editor.winfo_rooty() - 138
        y = max(0, y)
        self.mention_window.geometry(f"260x{len(filtered) * 30 + 8}+{x}+{y}")
        self.mention_window.deiconify()

    def choose_mention(self):
        if self.mention_window is None or self.mention_list is None:
            return
        selection = self.mention_list.curselection()
        if not selection:
            return
        _, replacement = self._mention_candidates[selection[0]]
        text = self.editor.get("1.0", "insert")
        match = re.search(r"@[^\s@]*$", text)
        if not match:
            self.dismiss_mentions()
            return
        start = f"1.0 + {match.start()} chars"
        self.editor.delete(start, "insert")
        self.editor.insert(start, replacement)
        self.editor.mark_set("insert", f"{start} + {len(replacement)} chars")
        self.dismiss_mentions()
        self.editor.focus_set()
        self.update_count()

    def dismiss_mentions(self, event=None):
        if self.mention_window is not None and self.mention_window.winfo_exists():
            self.mention_window.destroy()
        self.mention_window = None
        self.mention_list = None

    def send_message(self):
        if not self.current:
            return
        content = self.editor.get("1.0", "end-1c").strip()
        if not content or len(content) > 5000:
            self.notice.set("消息不能为空，最多 5000 个字符。")
            return
        agent_match = re.match(r"^\s*@agent(?:\b|[\s:：,，、-])", content, re.IGNORECASE)
        is_agent_private = self.current == "dm:u_agent"
        is_agent = bool(agent_match) or is_agent_private
        if is_agent and self.phase != "online":
            self.notice.set("Agent 任务需要联网。重新连接后可发送这条指令。")
            return
        agent_body = re.sub(r"^\s*@agent\b[\s:：,，、-]*", "", content, count=1, flags=re.IGNORECASE).strip()
        if is_agent_private:
            agent_body = content
        if is_agent and not agent_body:
            self.notice.set("请在 @Agent 后输入任务。")
            return
        if is_agent and any(p["kind"] == "agent_request" and p["conversation_id"] == self.current for p in self.pending.values()):
            self.notice.set("当前会话已有 Agent 任务，请等待结果后再试。")
            return
        try:
            if is_agent:
                rid = self.send_request("agent_request", conversation_id=self.current, content=content if self.current.startswith("group:") else agent_body)
                self.store.add(dict(message_id="local:" + rid, client_request_id=rid, conversation_id=self.current,
                                    sender_id=self.user["id"], sender_name=self.user["name"], content=content,
                                    timestamp=stamp(), status="pending", kind="text"))
            else:
                self.open_outbox()
                anonymous = bool(
                    self.current.startswith("group:")
                    and self.anonymous_mode.get()
                )
                item = self.outbox.add(
                    uuid.uuid4().hex,
                    self.current,
                    self.chat_title.get(),
                    content,
                    stamp(),
                    anonymous=anonymous,
                    style=self.current_style(),
                )
                self.show_waiting(item)
        except (ConnectionError, ValueError, sqlite3.Error, OSError) as exc:
            self.notice.set(f"消息未提交，内容已保留在输入框。{exc}")
            return
        self.editor.delete("1.0", "end")
        self.drafts[self.current] = ""
        self.restore_conversation(self.current)
        self.refresh_conversations()
        self.cancel_auto_reply(self.current)
        self.search.set("")
        self.reset_search()
        self.update_count()
        self.render_messages(True)
        if is_agent:
            self.notice.set("已提交 Agent 任务。")
            self.set_agent(self.current, "正在处理…")
        else:
            self.notice.set("等待服务端确认。" if self.phase == "online" else "已加入待发队列，重连后自动发送。")
            self.flush_outbox()

    def open_outbox(self):
        if self.outbox is None:
            server = "demo" if self.is_demo else f"{self.host.get().strip().lower()}:{int(self.port.get())}"
            from .local_storage import open_storage
            self.outbox, self.history_cache, self.extra_history_db = open_storage(server, self.user['id'],
                keep_pending=self.account_settings.get('keep_pending', True), keep_history=self.account_settings.get('keep_history', True), demo=self.is_demo)
            restore = True
        else:
            restore = self.history_cache is None
        if restore:
            if self.history_cache is None:
                self.history_cache = HistoryCache(self.outbox.db, self.outbox.owner)
            for conv in self.history_cache.conversations():
                self.add_conversation(conv["id"], conv["name"], conv["kind"])
            for conv in self.conversations:
                self.history_cache.save_conversation(conv["id"], conv["name"], conv["kind"])
            for item in self.outbox.items.values():
                cid = item["conversation_id"]
                self.add_conversation(cid, item["name"], "private" if cid.startswith("dm:") else "group")
                self.show_waiting(item)

    def show_waiting(self, item):
        rid = item["request_id"]
        self.store.add(dict(message_id="local:" + rid, client_request_id=rid,
                            conversation_id=item["conversation_id"], sender_id=self.user["id"],
                            sender_name="匿名昵称待分配" if item.get("anonymous") else self.user["name"],
                            content=item["content"],
                            timestamp=item["timestamp"], status="waiting",
                            kind="anonymous" if item.get("anonymous") else "text",
                            style=Outbox.style_of(item)))

    def flush_outbox(self):
        if self.phase != "online" or not self.outbox or not self.outbox.items:
            return
        rid, item = next(iter(self.outbox.items.items()))
        if rid in self.pending:
            return
        try:
            self.send_request("chat_send", request_id=rid, conversation_id=item["conversation_id"],
                              content=item["content"], anonymous=bool(item.get("anonymous")),
                              style=Outbox.style_of(item))
        except ConnectionError as exc:
            self.disconnect(str(exc))
            return
        self.store.status(rid, "pending")
        if item["conversation_id"] == self.current:
            self.render_messages()

    def finish_outgoing(self, rid):
        if self.outbox and rid in self.outbox.items:
            self.outbox.remove(rid)

    def agent_prompt(self, text):
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", "@Agent " + self.tr(text))
        self.editor.focus_set()
        self.update_count()

    def set_agent(self, cid, text):
        self.agent_states[cid] = text
        if cid == self.current:
            self.agent_text.set(text)

    def toggle_agent_failure(self):
        if isinstance(self.transport, DemoTransport):
            self.transport.agent_available = not self.agent_failure.get()
            for cid in self.group_agent_online:
                self.group_agent_online[cid] = self.transport.agent_available
            self.refresh_members()

    def update_enabled(self):
        if self.phase == "offline":
            self.link_button.configure(text=self.tr("重新连接"), command=self.reconnect, state="normal")
        elif self.phase == "online":
            self.link_button.configure(text=self.tr("模拟断线"), command=self.simulate_disconnect, state="normal")
        else:
            self.link_button.configure(text=self.tr("正在重连…"), state="disabled")
        online = self.phase == "online" and bool(self.current)
        self.update_send_state()
        for button in self.agent_buttons:
            button.configure(state="normal" if online else "disabled")
        in_group = bool(
            online
            and self.current
            and self.current.startswith("group:")
        )
        if in_group:
            self.anonymous_check.configure(state="normal")
            self.anonymous_check.grid(row=0, column=1, sticky='e', padx=(4, 8))
        else:
            self.anonymous_check.configure(state="disabled")
            self.anonymous_check.grid_remove()
            self.anonymous_mode.set(False)
        self.anonymous_style_changed()

    def add_conversation(self, cid, name, kind):
        if self.history_cache:
            try:
                self.history_cache.save_conversation(cid, name, kind)
            except sqlite3.Error as exc:
                self.notice.set(f"会话未能保存到本机：{exc}")
        for conv in self.conversations:
            if conv["id"] == cid:
                conv["name"] = name
                return
        self.conversations.append({"id": cid, "name": name, "kind": kind})

    def ensure_agent_conversation(self):
        self.add_conversation("dm:u_agent", self.tr("Agent（私聊助手）"), "private")

    def handle_server(self, packet):
        kind, data, rid = packet["type"], packet["payload"], packet["request_id"]
        pending = self.pending.get(rid)
        action = data.get("action")
        if self.receive_social(kind, data, rid, pending):
            return

        def deliver(event_type, **fields):
            self.handle({"type": event_type, "request_id": rid, "data": fields})

        if kind == "system.error":
            deliver("error", message=data.get("message", "请求失败"), code=data.get("code"))
        elif kind == "system.success" and action == "auth.register":
            deliver("register_result", ok=True, message="注册成功，可以登录了。", account_number=data.get('user', {}).get('account_number'))
        elif kind == "system.success" and action == "auth.login":
            if not pending or pending["kind"] != "login":
                return
            user = user_info(data["user"])
            deliver("login_result", ok=True, user=user, users=[user], conversations=[])
            if self.phase != "online":
                return
            self.send_request("groups")
            self.send_request("people")
            self.sync_social()
        elif kind == "system.success" and action == "profile.update":
            profile = data["user"]
            self.user = user_info(profile)
            win = pending.get("profile_window") if pending else None
            if win is not None and win.winfo_exists():
                win.destroy()
            self.pending.pop(rid, None)
            self.notice.set("个人资料已保存。")
            if hasattr(self, "account_name_label"):
                self.account_name_label.configure(text=self.user["name"])
            self.refresh_account_avatar()
            self.refresh_conversations()
        elif kind == "user.profile" and pending and pending["kind"] == "profile_get":
            self.pending.pop(rid, None)
            self.receive_profile(data, pending)
        elif kind == "system.success" and action == "chat.private":
            deliver("ack", message_id=data["message_id"], delivery=data.get("delivery"))
        elif kind == "system.success" and action == "chat.recall":
            deliver("recall_ack", message_id=data.get("message_id"),
                    already_recalled=data.get("already_recalled", False))
        elif kind == "user.lookup" and pending and pending["kind"] == "lookup":
            self.pending.pop(rid)
            cid = "dm:" + data["user_id"]
            self.profile_cache[data['user_id']] = user_info(data)
            self.add_conversation(cid, data.get("display_name") or data["username"], "private")
            self.sidebar_query.set('')
            self.switch_conversation(cid)
        elif kind == "group.list" and pending and pending["kind"] == "groups":
            self.pending.pop(rid)
            for group in data["groups"]:
                self.add_conversation("group:" + group["group_id"], group["name"], "group")
                self.group_avatar_members['group:' + group['group_id']] = group.get('avatar_member_ids', [])
                self.group_details['group:' + group['group_id']] = group
                self.history_to_sync.append("group:" + group["group_id"])
            self.request_group_avatars()
            self.refresh_conversations()
            if not self.current and self.conversations:
                visible = [c for c in self.conversations if c['id'] not in self.account_settings.get('hidden', [])]
                if visible:
                    first = next((c for c in visible if c['kind'] == 'group'), visible[0])
                    self.switch_conversation(first['id'], restore=False)
            self.request_group_members(force=True)
        elif kind == 'group.members' and pending and pending['kind'] == 'members':
            if pending['conversation_id'] != 'group:' + str(data.get('group_id')):
                raise ValueError('成员列表与请求的群聊不符')
            deliver('members_result', conversation_id=pending['conversation_id'],
                    members=[user_info(row) for row in data.get('members', [])],
                    next_offset=data.get('next_offset'), total=data.get('total', 0),
                    agent_online=data.get('agent', {}).get('online', False))
        elif kind == 'reply.suggestion':
            self.receive_reply_suggestion(rid, data)
        elif kind in ("system.user_joined", "system.user_left", "user.list"):
            if kind == "user.list":
                if not pending or pending["kind"] != "people":
                    return
                self.pending.pop(rid)
                self.users = [user_info(row) for row in data["users"]]
                self.history_to_sync.extend("dm:" + peer["user_id"] for peer in data.get("private_contacts", []))
                for peer in data.get("private_contacts", []):
                    self.add_conversation(
                        "dm:" + peer["user_id"],
                        peer.get("display_name") or peer["username"],
                        "private",
                    )
            else:
                person = user_info(data["user"])
                person["online"] = kind == "system.user_joined"
                self.users = [u for u in self.users if u["id"] != person["id"]] + [person]
            online_ids = {user['id'] for user in self.users if user.get('online')}
            for members in self.group_member_cache.values():
                for member in members:
                    member['online'] = member['id'] in online_ids
            for user in self.users:
                for conv in self.conversations:
                    if conv['id'] == 'dm:' + user['id']:
                        conv['name'] = user['name']
            for peer in data.get('private_contacts', []):
                self.profile_cache[peer['user_id']] = user_info(peer)
                if peer.get('avatar_pending') and peer['user_id'] not in self.avatar_requests:
                    self.profile_queue.append(peer['user_id'])
            self.refresh_members()
            self.refresh_conversations()
            self.request_group_avatars()
            if kind != 'user.list' and not any(item['kind'] == 'groups' for item in self.pending.values()):
                self.send_request('groups')
        elif kind == 'chat.search' and pending and pending['kind'] == 'search_all':
            self.pending.pop(rid, None)
            if rid == self.global_search_request and pending.get('keyword') == self.sidebar_query.get().strip():
                self.server_search_hits = [dict(history_message(row, self.user['id'], row['conversation_id']), conversation_name=row.get('conversation_name', '')) for row in data.get('messages', [])]
                self.render_global_results()
        elif kind == "chat.history" and pending and pending["kind"] in ("history", "history_search"):
            cid = pending["conversation_id"]
            messages = [history_message(row, self.user["id"], cid) for row in data["messages"]]
            deliver("search_result" if pending["kind"] == "history_search" else "history_result",
                    conversation_id=cid, messages=messages, has_more=data.get("has_more", False))
        elif kind == "agent.status":
            # 服务端 Agent 任务开始执行时的进度事件（M5-05）。
            if pending and pending["kind"] == "agent_request":
                deliver("agent_status", status=data.get("status", "running"))
        elif kind == "chat.recalled":
            target = packet.get("target") or {}
            sender = user_info(packet.get("sender") or {})
            if target.get("type") == "group":
                cid = "group:" + str(target.get("id", ""))
            elif target.get("type") == "user":
                target_user_id = target.get("id")
                if sender["id"] == self.user["id"]:
                    cid = "dm:" + str(target_user_id)
                elif target_user_id == self.user["id"]:
                    cid = "dm:" + sender["id"]
                else:
                    raise ValueError("撤回通知与当前账号无关")
            else:
                raise ValueError("撤回通知缺少有效会话目标")
            if not any(conv["id"] == cid for conv in self.conversations):
                raise ValueError("撤回通知属于未知会话")
            deliver(
                "message_recalled",
                message_id=data.get("message_id"),
                conversation_id=cid,
                sender_id=sender["id"],
                sender_name=sender["name"],
                # Keep the original message time so a recall does not move the
                # message to the end of the conversation timeline.
                timestamp=local_time(data.get("created_at") or packet["timestamp"]),
                content=data.get("content", "该消息已撤回"),
                kind="recalled",
                is_recalled=True,
                recalled_at=data.get("recalled_at") or packet["timestamp"],
            )
        elif kind in ("chat.broadcast", "chat.private", "agent.response"):
            target, sender = packet["target"], user_info(packet["sender"])
            mine = sender["id"] == self.user["id"]
            if target["type"] == "group":
                cid = "group:" + target["id"]
                if not any(c["id"] == cid for c in self.conversations):
                    self.add_conversation(cid, target["id"], "group")
            elif target["type"] == "user" and (mine or target["id"] == self.user["id"]):
                if kind == "agent.response" and pending:
                    cid = pending["conversation_id"]
                else:
                    peer = target["id"] if mine else sender["id"]
                    cid = "dm:" + peer
                    if not mine:
                        self.add_conversation(cid, sender["name"], "private")
            else:
                raise ValueError("消息目标与当前账号不匹配")
            msg = dict(message_id=data.get("message_id") or ("agent:" + rid),
                       conversation_id=cid, sender_id=sender["id"], sender_name=sender["name"],
                       timestamp=local_time(data.get("created_at") or packet["timestamp"]), content=data["content"],
                       style=data.get("style") if isinstance(data.get("style"), dict) else None,
                       kind=data.get("kind", "agent" if kind == "agent.response" else "text"),
                       sender_bio=sender.get("bio", ""),
                       sender_avatar_type=sender.get("avatar_type", "preset"),
                       sender_avatar_key=sender.get("avatar_key", "avatar_1"),
                       sender_avatar_data=sender.get("avatar_data", ""))
            if mine and kind == "chat.broadcast":
                msg["client_request_id"] = rid
            deliver("agent_result" if kind == "agent.response" else "message", **msg)
            if kind == "chat.private" and not mine and data.get("receipt_requested"):
                self.transport.send(packet_for(request("receipt", message_id=msg["message_id"])))
        else:
            self.notice.set(f"收到未处理的服务端消息：{kind}")

    def handle(self, event):
        if self.is_demo and event.get('type') in ('user.profile', 'system.success', 'group.list', 'user.lookup'):
            self.handle_server({'type': event['type'], 'request_id': event.get('request_id', ''), 'payload': event.get('data', {})})
            return
        if "payload" in event and not self.is_demo:
            self.handle_server(event)
            return
        kind, data, rid = event.get("type"), event.get("data", {}), event.get("request_id", "")
        if not isinstance(data, dict):
            raise ValueError("响应 data 不是对象")
        pending = self.pending.get(rid)
        if self.is_demo and self.receive_social(kind, data, rid, pending):
            return
        if kind == "connected":
            self.phase = "authenticating"
            self.auth_deadline = time.monotonic() + 12
            self.notice.set("已连接，正在验证账号…")
            password = self.session_password if self.screen == "chat" else self.password.get()
            details = dict(username=self.username.get().strip(), password=password)
            if self.auth_action == 'register' and self.registering:
                details.update(account_mode=True, display_name=self.username.get().strip())
            self.send_request(self.auth_action, **details)
        elif kind in ("login_result", "register_result"):
            if not pending or pending["kind"] + "_result" != kind:
                return
            self.pending.pop(rid, None)
            if not data.get("ok"):
                self.disconnect(data.get("message", "账号验证失败"))
                return
            if kind == "register_result":
                if data.get('account_number'):
                    self.username.set(data['account_number'])
                    self.registered_account = data['account_number']
                self.auth_action = "login"
                self.notice.set("注册成功，正在登录…")
                self.auth_deadline = time.monotonic() + 12
                self.send_request("login", username=self.username.get().strip(), password=self.password.get())
                return
            if self.screen == "chat":
                if self.user["id"] != data["user"]["id"]:
                    self.disconnect("账号身份已变更，请退出后重新登录")
                    return
                self.loaded.clear()
                self.users = data.get("users", [])
                self.phase = "online"
                self.connection.set("● 演示连接" if self.is_demo else "● 已连接服务器")
                self.notice.set("已重新连接，正在同步当前会话。")
                self.update_enabled()
                self.refresh_members()
                self.ensure_agent_conversation()
                self.refresh_conversations()
                self.load_history()
                if self.is_demo:
                    self.sync_social()
                return
            self.user = data["user"]
            self.bind_account_preferences()
            self.vip = bool(self.user.get("vip"))
            self.conversations = data["conversations"]
            self.users = data.get("users", [])
            self.profile_cache = {u['id']: u for u in self.users}
            self.avatar_requests.clear()
            self.live_message_ids.clear()
            self.conversation_previews.clear()
            self.group_avatar_members = {c['id']: c.get('avatar_member_ids', []) for c in self.conversations if c.get('kind') == 'group'}
            if not isinstance(self.user.get("id"), str) or not isinstance(self.user.get("name"), str):
                raise ValueError("登录用户字段无效")
            if not isinstance(self.conversations, list) or not all(isinstance(c, dict) and isinstance(c.get("id"), str)
                    and isinstance(c.get("name"), str) and c.get("kind") in ("group", "private") for c in self.conversations):
                raise ValueError("会话列表格式无效")
            self.session_password = self.password.get()
            self.registering = False
            self.password.set("")
            self.phase = "online"
            self.connection.set("● 演示连接" if self.is_demo else "● 已连接服务器")
            self.notice.set("当前为独立演示；AI 示例不代表真实工具执行。" if self.is_demo else "已登录。消息确认不等于对方已读。")
            try:
                self.open_outbox()
            except (OSError, sqlite3.Error) as exc:
                self.notice.set(f"无法打开本机待发队列：{exc}")
            self.show_chat()
            if getattr(self, 'registered_account', None):
                self.notice.set(self.tr('已登录 · 账号：{account}', account=self.user.get('account_number', self.registered_account)))
            self.ensure_agent_conversation()
            self.refresh_conversations()
            if self.is_demo:
                self.sync_social()
        elif kind == "search_result":
            if not pending or pending["kind"] != "history_search":
                return
            cid = pending["conversation_id"]
            messages = data["messages"]
            if data["conversation_id"] != cid or any(m["conversation_id"] != cid for m in messages):
                raise ValueError("搜索响应与会话不符")
            self.cache_history(cid, messages)
            self.pending.pop(rid, None)
            if rid == self.search_request_id and cid == self.current:
                self.search_request_id = None
                self.search_results = messages
                suffix = "内容较多，请缩小日期或关键词范围" if data.get("has_more") else "最多 500 条"
                self.search_info.set(f"服务器记录 · 最近 {len(messages)} 条匹配 · {suffix}")
                self.render_messages(True)
        elif kind == "history_result":
            if not pending or pending["kind"] != "history":
                return
            cid = pending["conversation_id"]
            if data.get("conversation_id") != cid or not isinstance(data.get("messages"), list):
                raise ValueError("历史响应与请求会话不匹配")
            messages = data["messages"]
            if any(msg.get("conversation_id") != cid for msg in messages):
                raise ValueError("历史响应包含其他会话消息")
            if messages:
                self.conversation_previews[cid] = max(messages, key=lambda message: message.get('timestamp', ''))
            cached = self.cache_history(cid, messages)
            # Background sync should not turn a later incoming private push into an already-viewed message.
            if cid == self.current or not cached:
                for msg in messages:
                    self.store.add(msg)
            self.pending.pop(rid, None)
            self.loaded.add(cid)
            if cid == self.current:
                self.render_messages()
                self.notice.set("历史记录已加载。" + ("内容较多，可用关键词和日期查找更早的记录。" if data.get("has_more") else ""))
            else:
                self.refresh_conversations()
        elif kind in ("message", "agent_result"):
            cid = data.get("conversation_id")
            if cid not in {c["id"] for c in self.conversations}:
                raise ValueError("收到未知会话消息")
            if kind == "agent_result" and pending and pending["conversation_id"] != cid:
                raise ValueError("Agent 结果返回到了错误会话")
            if kind == "agent_result":
                data = {**data, "kind": "agent"}
                self.pending.pop(rid, None)
                self.store.status(rid, "accepted")
                self.set_agent(cid, "演示结果已返回" if self.is_demo else "任务已完成")
            elif data.get("client_request_id"):
                self.finish_outgoing(data["client_request_id"])
                if pending and pending["kind"] == "agent_request":
                    pending["message_sent"] = True
                else:
                    self.pending.pop(data["client_request_id"], None)
                data = {**data, "status": "accepted"}
            self.store.add(data)
            self.cache_history(cid, [data])
            # A history response can arrive before the live offline-delivery push.
            # Count each live delivery once even when history already cached the row.
            delivery_key = (cid, data.get('message_id'))
            first_delivery = delivery_key not in self.live_message_ids
            if first_delivery:
                self.restore_conversation(cid)
            self.live_message_ids[delivery_key] = None
            if len(self.live_message_ids) > 5000:
                self.live_message_ids.pop(next(iter(self.live_message_ids)))
            self.refresh_conversations()
            incoming = first_delivery and data.get("sender_id") != self.user["id"]
            if incoming:
                self.schedule_auto_reply(data)
            elif data.get('sender_id') == self.user['id']:
                self.cancel_auto_reply(cid)
            if incoming and (cid != self.current or not self.viewing_chat()):
                self.unread[cid] = self.unread.get(cid, 0) + 1
                self.refresh_conversations()
            if cid == self.current:
                self.render_messages()
            if incoming and cid.startswith("dm:") and kind == "message" and data.get("kind", "text") == "text":
                self.private_alert.show(cid, data["sender_name"], data["content"])
        elif kind == "message_recalled":
            cid = data.get("conversation_id")
            message_id = data.get("message_id")
            if not isinstance(message_id, str) or not message_id:
                raise ValueError("撤回通知缺少 message_id")
            if cid not in {conv["id"] for conv in self.conversations}:
                raise ValueError("撤回通知属于未知会话")
            recalled = {
                "message_id": message_id,
                "conversation_id": cid,
                "sender_id": data.get("sender_id"),
                "sender_name": data.get("sender_name", "未命名"),
                "timestamp": data.get("timestamp", stamp()),
                "content": data.get("content", "该消息已撤回"),
                "kind": "recalled",
                "is_recalled": True,
                "recalled_at": data.get("recalled_at"),
            }
            self.store.add(recalled)
            if self.search_results is not None and cid == self.current:
                self.search_results = [
                    recalled if item.get("message_id") == message_id else item
                    for item in self.search_results
                ]
            self.cache_history(cid, [recalled])
            if self.conversation_previews.get(cid, {}).get('message_id') == message_id:
                self.conversation_previews[cid] = recalled
            self.refresh_conversations()
            if cid == self.current:
                self.render_messages()
            self.notice.set("消息已撤回。")
        elif kind == "recall_ack":
            if pending and pending["kind"] == "recall":
                self.pending.pop(rid, None)
            if data.get("already_recalled"):
                self.notice.set("这条消息此前已经撤回。")
            else:
                self.notice.set("撤回成功。")
        elif kind == "ack":
            # An acknowledgement means server acceptance, never a read receipt.
            if not pending or pending["kind"] != "chat_send":
                return
            state = "queued" if data.get("delivery") == "queued" else "accepted"
            item = self.outbox.items.get(rid) if self.outbox else None
            if item and data.get("message_id"):
                self.cache_history(item["conversation_id"], [dict(
                    message_id=data["message_id"], client_request_id=rid, conversation_id=item["conversation_id"],
                    sender_id=self.user["id"], sender_name=self.user["name"], content=item["content"],
                    timestamp=item["timestamp"], status=state, kind="text")])
            self.finish_outgoing(rid)
            self.pending.pop(rid, None)
            self.store.status(rid, state, data.get("message_id"))
            if state == "queued":
                self.notice.set("离线留言已保存，对方上线后会收到。")
            self.render_messages()
        elif kind == "agent_status":
            if pending and pending["kind"] == "agent_request":
                self.set_agent(pending["conversation_id"], "Agent 正在处理…")
        elif kind == "users":
            self.users = data["users"]
            self.refresh_members()
            self.refresh_conversations()
        elif kind == 'reply_suggestion':
            self.receive_reply_suggestion(rid, data)
        elif kind == 'members_result':
            if not pending or pending['kind'] != 'members':
                return
            self.pending.pop(rid, None)
            cid = pending['conversation_id']
            if data.get('conversation_id') != cid:
                raise ValueError('成员列表与请求的群聊不符')
            offset = pending.get('member_offset', 0)
            if not offset:
                self.group_member_pages[cid] = []
            self.group_member_pages.setdefault(cid, []).extend(data.get('members', []))
            next_offset = data.get('next_offset')
            if next_offset is not None:
                if type(next_offset) is not int or next_offset <= offset:
                    raise ValueError('成员列表分页无效')
                self.request_group_members(cid, offset=next_offset)
            else:
                self.group_member_cache[cid] = self.group_member_pages.pop(cid, [])
                self.group_agent_online[cid] = bool(data.get('agent_online'))
                for person in self.group_member_cache[cid]:
                    uid = person['id']
                    self.profile_cache[uid] = {**self.profile_cache.get(uid, {}), **{
                        key: value for key, value in person.items() if key != 'avatar_data' or value}}
                    if person.get('avatar_type') == 'upload' and not self.profile_cache[uid].get('avatar_data'):
                        self.profile_queue.append(uid)
                if cid == self.current:
                    self.refresh_members()
        elif kind == "error":
            self.group_create_error(pending, data.get('message', self.tr('创建群聊失败')))
            self.group_invite_error(pending, data.get('message', self.tr('操作未完成，请重试。')))
            self.reply_error(pending, data.get('message', self.tr('生成回复失败')))
            if pending and pending["kind"] == "chat_send" and data.get("code") == "INTERNAL_ERROR":
                self.disconnect("服务器暂时无法保存消息，待发消息已保留，重连后继续发送。")
                return
            if rid == self.search_request_id:
                self.search_request_id = None
                self.search_info.set("搜索失败，可修改条件后重试")
            if pending and pending["kind"] == "chat_send":
                self.finish_outgoing(rid)
            self.pending.pop(rid, None)
            if pending and pending['kind'] in ('friends', 'notifications'):
                self.social_refresh_needed = False
            if self.workspace == 'notifications':
                self.draw_notification_detail()
            self.notice.set(data.get("message", "服务端处理失败"))
            if pending:
                if not pending.get("message_sent"):
                    self.store.status(rid, "failed")
                if pending["kind"] == "agent_request":
                    self.set_agent(pending["conversation_id"], "任务失败 · 普通聊天可继续")
                if pending["kind"] in ("login", "register"):
                    self.disconnect(data.get("message", "认证失败"))
                    if self.screen == "login" and self.registering and pending["kind"] == "login":
                        self.registering = False
                        self.notice.set("账号已创建。请登录：" + data.get("message", "自动登录失败"))
                        self.show_login()
                elif self.screen == "chat":
                    self.render_messages()
        elif kind == "disconnected":
            reason = data.get("reason", "连接已断开")
            if self.phase == "connecting" and not self.is_demo:
                reason = f"无法连接 {self.host.get()}:{self.port.get()}。请先在服务器电脑运行 START_SERVER.cmd，再重试。"
            self.disconnect(reason)
        else:
            self.notice.set(f"收到尚未支持的消息类型：{kind}")

    def disconnect(self, reason):
        self.cancel_auto_reply()
        if self.search_request_id:
            self.search_request_id = None
            self.search_info.set("搜索已中断，可点查找搜索本机记录")
        self.release_transport()
        self.phase = "offline"
        self.connection.set("○ 已断开连接")
        self.notice.set(reason + ("  点击「重新连接」重试。" if self.screen == "chat" else ""))
        if self.screen == "login":
            self.set_auth_busy(False)
        else:
            self.update_enabled()
            self.refresh_members()
            self.render_messages()

    def simulate_disconnect(self):
        if self.phase == "online":
            self.disconnect("已断开当前客户端连接。")

    def release_transport(self):
        self.history_to_sync.clear()
        if self.transport:
            self.transport.close()
        self.transport = None
        for rid, pending in self.pending.items():
            if not pending.get("message_sent"):
                self.store.status(rid, "waiting" if pending["kind"] == "chat_send" else "unknown")
            if pending["kind"] == "agent_request":
                self.set_agent(pending["conversation_id"], "连接中断 · 任务结果未知")
        self.pending.clear()
        self.avatar_requests.clear()

    def poll(self):
        if self.closed:
            return
        for _ in range(100):
            if not self.transport:
                break
            try:
                event = self.transport.events.get_nowait()
            except queue.Empty:
                break
            try:
                self.handle(event)
            except sqlite3.Error as exc:
                self.disconnect(f"本机待发队列暂不可用（{exc}）")
                break
            except (ValueError, KeyError, TypeError, AttributeError, ConnectionError) as exc:
                self.disconnect(f"服务器报文不符合约定（{exc}）")
                break
        now = time.monotonic()
        if self.phase in ("connecting", "authenticating") and now > self.auth_deadline:
            self.disconnect("连接或账号验证超时")
        for rid, pending in list(self.pending.items()):
            wait_seconds = (135 if pending["kind"] == "agent_request" else
                            45 if pending["kind"] == 'reply_suggest' else 12)
            if now - pending["started"] <= wait_seconds:
                continue
            if pending["kind"] == "chat_send":
                self.disconnect("消息确认超时，重连后会继续发送。")
                break
            if pending['kind'] == 'search_all':
                self.pending.pop(rid, None)
                continue
            self.pending.pop(rid, None)
            self.reply_error(pending, self.tr('生成回复超时，请重试'))
            self.group_create_error(pending, self.tr('创建群聊超时，请同步群聊列表确认结果'))
            self.group_invite_error(pending, self.tr('请求超时，请刷新通知确认结果'))
            if rid == self.search_request_id:
                self.search_request_id = None
                self.search_info.set("搜索超时，请重试")
            if not pending.get("message_sent"):
                self.store.status(rid, "unknown")
            self.notice.set("请求超时，结果未知；未自动重发，以免产生重复消息。")
            if pending["kind"] == "agent_request":
                self.set_agent(pending["conversation_id"], "任务超时 · 普通聊天可继续")
            if self.workspace == 'notifications':
                self.draw_notification_detail()
            if self.screen == "chat":
                self.render_messages()
        self.flush_outbox()
        if self.phase == "online" and self.history_to_sync and not any(
                p["kind"] == "history" for p in self.pending.values()):
            cid = self.history_to_sync.pop(0)
            if cid not in self.loaded:
                self.load_history(cid)
        self.drain_profile_queue()
        if self.screen == 'chat' and self.phase == 'online' and now - self.social_synced_at >= 20:
            self.sync_social()
        if self.screen == 'chat' and self.workspace == 'messages':
            self.request_group_members()
        self.poll_id = self.root.after(50, self.poll)

    def logout(self):
        self.cancel_auto_reply()
        self.private_alert.dismiss()
        self.release_transport()
        if self.demo_social_db:
            self.demo_social_db.close()
            self.demo_social_db = None
        if self.extra_history_db is not None:
            self.extra_history_db.close()
            self.extra_history_db = None
        if self.outbox:
            self.outbox.close()
            self.outbox = None
        self.phase = "offline"
        self.store = ChatStore()
        self.current = None
        self.history_cache = None
        self.conversations = []
        self.search_request_id = None
        self.search_results = None
        self.users = []
        self.loaded.clear()
        self.unread.clear()
        self.drafts.clear()
        self.agent_states.clear()
        self.vip = False
        self.clear_style()
        self.demo_history = {}
        self.session_password = ""
        self.password.set("")
        self.registering = False
        self.registered_account = None
        self.workspace = 'messages'
        self.initialize_social()
        self.directory_selected = None
        self.group_details.clear()
        self.group_member_cache.clear()
        self.group_member_pages.clear()
        self.group_agent_online.clear()
        self.members_requested_at.clear()
        self.profile_queue.clear()
        self.server_search_hits = []
        self.global_search_request = None
        self.global_search_query = ''
        self.preferences.owner = None
        self.account_settings = self.preferences.account()
        self.notice.set("已退出登录。")
        self.show_login()

    def close(self):
        self.cancel_auto_reply()
        self.private_alert.dismiss()
        self.closed = True
        self.session_password = ""
        self.release_transport()
        if self.demo_social_db:
            self.demo_social_db.close()
            self.demo_social_db = None
        if self.extra_history_db is not None:
            self.extra_history_db.close()
            self.extra_history_db = None
        if self.outbox:
            self.outbox.close()
        self.root.after_cancel(self.poll_id)
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description="AI-Chatroom 客户端")
    parser.add_argument("--demo", action="store_true", help="直接进入本地演示")
    args = parser.parse_args()
    set_windows_app_user_model_id()
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    app = ChatApp(root)
    if args.demo:
        app.mode.set(app.tr("演示模式 · 无需服务器"))
        root.after(100, lambda: app.authenticate("login"))
    root.mainloop()


if __name__ == "__main__":
    main()


"""桌面界面。业务操作由 App 提供。"""
import tkinter as tk
from tkinter import font, scrolledtext, ttk

from accounts import DEFAULT_ACCOUNT
from edition import IS_LIGHT

if IS_LIGHT:
    BG, CARD, INK, MUTED, LINE = "#f3f5f9", "#ffffff", "#182234", "#5d687a", "#e1e6ee"
    ACCENT, SOFT, SIDEBAR, WARN = "#205bcc", "#e6efff", "#edf1f7", "#895324"
    BUTTON, HOVER, ROW, HEADING, SELECT = "#edf1f7", "#e4ebf8", "#f8faff", "#f3f6fb", "#dfeaff"
    BRAND, DONE, OUTLINE, FONT_SIZE = "#244a9a", "#247052", "#dde3ed", 11
else:
    BG, CARD, INK, MUTED, LINE = "#f2f0eb", "#fbfaf7", "#292c28", "#5f6058", "#e3dfd6"
    ACCENT, SOFT, SIDEBAR, WARN = "#2e6149", "#dce2d5", "#eae7df", "#884d2b"
    BUTTON, HOVER, ROW, HEADING, SELECT = "#f1eee8", "#e8e5db", "#f7f5ef", "#f0ede5", "#e4e8da"
    BRAND, DONE, OUTLINE, FONT_SIZE = "#33493b", "#376446", "#dcd8cc", 10


def rounded_points(x, y, width, height, radius):
    right, bottom = x + width, y + height
    return (x + radius, y, right - radius, y, right, y, right, y + radius,
            right, bottom - radius, right, bottom, right - radius, bottom,
            x + radius, bottom, x, bottom, x, bottom - radius, x, y + radius, x, y)


class CourseProgress(tk.Canvas):
    """原生画布只画课程进度数据，容器变宽时重绘。"""

    def __init__(self, parent, family):
        super().__init__(parent, height=66 if IS_LIGHT else 38, background=CARD, highlightthickness=0, bd=0)
        self.family = family
        self.states = ()
        self.count = 0
        self.bind("<Configure>", lambda _: self._draw())

    def paint(self, states, count):
        self.states, self.count = tuple(states), count
        self._draw()

    def _draw(self):
        self.delete("all")
        width = self.winfo_width()
        if width < 40:
            return
        total = len(self.states)
        if IS_LIGHT:
            ratio = self.count / total if total else 0
            center = width / 2
            box = (center - 28, 7, center + 28, 63)
            self.create_oval(*box, outline=BUTTON, width=5)
            if ratio >= 1:
                self.create_oval(*box, outline=ACCENT, width=5)
            elif ratio:
                self.create_arc(*box, start=90, extent=-360 * ratio, style="arc", width=5, outline=ACCENT)
            self.create_text(center, 34, text=f"{ratio:.0%}", fill=INK, font=(self.family, 12, "bold"))
            return
        if not total:
            self.create_rectangle(1, 12, width - 1, 23, fill=LINE, outline="")
            return
        colors = {"done": ACCENT, "pending": "#d9d9cc", "locked": "#ac8b69", "unknown": "#e5e0d6"}
        step = (width - 2) / total
        gap = 1 if step >= 4 else 0
        for index, value in enumerate(self.states):
            start = 1 + step * index
            self.create_rectangle(start, 12, start + step - gap, 24, fill=colors.get(value, LINE), outline="")
        self.create_text(1, 34, anchor="w", text="1", fill=MUTED, font=(self.family, 8))
        self.create_text(width - 1, 34, anchor="e", text=str(total), fill=MUTED, font=(self.family, 8))


NAV_PATHS = {
    "course": (((3, 3), (14, 3), (14, 14), (3, 14), (3, 3)), ((6, 7), (11, 7)), ((6, 10), (11, 10))),
    "accounts": (((5, 3), (8, 3), (9, 5), (8, 7), (5, 7), (4, 5), (5, 3)),
                 ((2, 14), (2, 12), (5, 10), (8, 10), (11, 12), (11, 14)),
                 ((11, 4), (13, 4), (14, 6), (13, 8), (11, 8)),
                 ((13, 10), (15, 12), (15, 14))),
    "connect": (((2, 4), (15, 4), (15, 12), (2, 12), (2, 4)), ((6, 15), (11, 15)), ((8, 12), (8, 15))),
    "api": (((5, 5), (2, 8), (5, 11)), ((12, 5), (15, 8), (12, 11)), ((10, 3), (7, 13))),
    "logs": (((4, 2), (12, 2), (14, 4), (14, 15), (4, 15), (4, 2)), ((7, 7), (11, 7)), ((7, 11), (11, 11))),
    "settings": (((3, 4), (14, 4)), ((3, 8), (14, 8)), ((3, 12), (14, 12)),
                 ((6, 2), (6, 6)), ((11, 6), (11, 10)), ((7, 10), (7, 14))),
}


def nav_icon(parent, key):
    icon = tk.PhotoImage(master=parent, width=18, height=18)
    for path in NAV_PATHS[key]:
        for (x1, y1), (x2, y2) in zip(path, path[1:]):
            length = max(abs(x2 - x1), abs(y2 - y1), 1)
            for index in range(length + 1):
                x = round(x1 + (x2 - x1) * index / length)
                y = round(y1 + (y2 - y1) * index / length)
                icon.put(BRAND, (x, y))
    return icon


class DesktopView:
    def _build(self):
        root = self.root
        root.title(f"CXHelper · {self.edition_label} · {self.account_name}")
        width = min(1180, max(950, root.winfo_screenwidth() - 80))
        height = min(790, max(650, root.winfo_screenheight() - 90))
        root.geometry(f"{width}x{height}")
        root.minsize(950, 650)
        root.configure(bg=BG)
        available = set(font.families(root))
        family = next((name for name in ("PingFang SC", "Microsoft YaHei UI", "Noto Sans CJK SC")
                       if name in available), "TkDefaultFont")
        self.family = family
        self._style()
        root.grid_columnconfigure(1, weight=1)
        root.grid_rowconfigure(0, weight=1)

        self.nav = tk.Frame(root, background=SIDEBAR, width=208 if IS_LIGHT else 212)
        self.nav.grid(row=0, column=0, sticky="nsew")
        self.nav.grid_propagate(False)
        self.nav.grid_columnconfigure(0, weight=1)
        self.nav.grid_rowconfigure(7, weight=1)
        brand = tk.Frame(self.nav, background=SIDEBAR)
        brand.grid(row=0, column=0, sticky="ew", padx=20, pady=(28, 24))
        self._label(brand, "CXHelper", bg=SIDEBAR, fg=INK, size=16,
                    weight="bold" if IS_LIGHT else "normal").pack(anchor="w")
        self._label(brand, self.account_name, bg=SIDEBAR, fg=MUTED, size=9, anchor="w",
                    wraplength=160, justify="left").pack(fill="x", pady=(4, 0))

        self.nav_buttons = {}
        self.nav_icons = {}
        self.pages = {}
        self.page_titles = {
            "course": "课程工作台", "accounts": "多账号", "connect": "登录与课程", "api": "AI 与 API 设置",
            "logs": "运行日志", "settings": "应用设置",
        }
        for index, (key, label) in enumerate(self.page_titles.items(), 1):
            self.nav_icons[key] = nav_icon(self.nav, key)
            button = tk.Button(self.nav, text="  " + label, image=self.nav_icons[key], compound="left",
                               anchor="w", padx=12, pady=8, cursor="hand2", font=(family, FONT_SIZE),
                               borderwidth=0, relief="flat", highlightthickness=1, highlightcolor=ACCENT,
                               highlightbackground=SIDEBAR, foreground=MUTED, activeforeground=INK,
                               background=SIDEBAR, activebackground=SOFT,
                               command=lambda k=key: self.show_page(k))
            button.grid(row=index, column=0, sticky="ew", padx=12, pady=2)
            self.nav_buttons[key] = button
        self._label(self.nav, "Ctrl/⌘+F 搜索", bg=SIDEBAR, fg=MUTED, size=9).grid(
            row=8, column=0, sticky="w", padx=20, pady=(0, 6))
        self._label(self.nav, f"{self.edition_label}  ·  {self.version}", bg=SIDEBAR, fg=MUTED, size=9).grid(
            row=9, column=0, sticky="w", padx=20, pady=(0, 20))

        self.content = tk.Frame(root, background=BG)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)
        for key in self.nav_buttons:
            page = tk.Frame(self.content, background=BG)
            page.grid(row=0, column=0, sticky="nsew", padx=28 if IS_LIGHT else 24, pady=(24, 12))
            self.pages[key] = page
        self.status = tk.StringVar(value="就绪")
        self._label(root, variable=self.status, anchor="w", fg=MUTED, bg=HEADING,
                    padx=16, pady=6, size=9).grid(row=1, column=0, columnspan=2, sticky="ew")
        self._build_settings(self.pages["settings"])
        self._build_course(self.pages["course"])
        self._build_accounts(self.pages["accounts"])
        self._build_connect(self.pages["connect"])
        self._build_api(self.pages["api"])
        self._build_logs(self.pages["logs"])
        self.show_page("course")

    def _style(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        common = (self.family, FONT_SIZE)
        style.configure(".", font=common)
        style.configure("TButton", background=BUTTON, foreground=INK, bordercolor=LINE,
                        lightcolor=BUTTON, darkcolor=BUTTON, padding=(12, 7), focuscolor=ACCENT)
        style.map("TButton", background=[("pressed", HOVER), ("active", HOVER)],
                  foreground=[("disabled", MUTED)])
        primary = ACCENT if IS_LIGHT else INK
        style.configure("Primary.TButton", background=primary, foreground="#ffffff", bordercolor=primary,
                        lightcolor=primary, darkcolor=primary, padding=(16, 8), focuscolor="#ffffff")
        style.map("Primary.TButton", background=[("disabled", LINE),
                                                  ("active", "#194aab" if IS_LIGHT else "#42473d")],
                  foreground=[("disabled", MUTED)])
        style.configure("TEntry", padding=(8, 6), foreground=INK, fieldbackground=CARD, bordercolor=LINE)
        style.configure("TCombobox", padding=(7, 5), foreground=INK, fieldbackground=CARD,
                        background=BUTTON, bordercolor=LINE, arrowcolor=MUTED)
        style.map("TCombobox", fieldbackground=[("readonly", CARD), ("disabled", BUTTON)],
                  foreground=[("readonly", INK)], selectbackground=[("readonly", CARD)],
                  selectforeground=[("readonly", INK)])
        style.configure("TSpinbox", padding=(6, 5), foreground=INK, fieldbackground=CARD, bordercolor=LINE)
        style.configure("TCheckbutton", background=CARD, foreground=INK, padding=(0, 5))
        style.map("TCheckbutton", background=[("active", CARD)])
        style.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                        rowheight=38 if IS_LIGHT else 32, borderwidth=0, font=common)
        style.configure("Treeview.Heading", background=HEADING, foreground=MUTED, relief="flat",
                        padding=(8, 8), font=(self.family, 9))
        style.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", INK)])
        style.configure("TScrollbar", background=LINE, troughcolor=ROW, bordercolor=CARD,
                        arrowcolor=MUTED)

    def _label(self, parent, text="", *, variable=None, bg=BG, fg=INK, size=10, weight="normal", **kwargs):
        return tk.Label(parent, text=text, textvariable=variable, background=bg, foreground=fg,
                        font=(self.family, size, weight), **kwargs)

    def _card(self, parent, padding=16):
        if IS_LIGHT:
            shell = tk.Frame(parent, background=BG)
            surface = tk.Canvas(shell, bg=BG, highlightthickness=0, bd=0)
            surface.place(x=0, y=0, relwidth=1, relheight=1)

            def draw(event):
                if min(event.width, event.height) < 28:
                    return
                surface.delete("all")
                surface.create_polygon(rounded_points(1, 1, event.width - 2, event.height - 2, 14),
                                       smooth=True, splinesteps=18, fill=CARD, outline=OUTLINE)
            surface.bind("<Configure>", draw)
        else:
            shell = tk.Frame(parent, background=CARD, highlightbackground=LINE, highlightthickness=1)
        body = tk.Frame(shell, background=CARD)
        inset = max(12, padding)
        body.pack(fill="both", expand=True, padx=inset, pady=inset)
        return shell, body

    def _heading(self, page, key, detail):
        bar = tk.Frame(page, background=BG)
        bar.pack(fill="x", pady=(0, 15))
        copy = tk.Frame(bar, background=BG)
        copy.pack(side="left", fill="x", expand=True)
        self._label(copy, self.page_titles[key], size=26 if IS_LIGHT else 24,
                    weight="bold" if IS_LIGHT else "normal", anchor="w").pack(fill="x")
        self._label(copy, detail, fg=MUTED, anchor="w", justify="left").pack(fill="x", pady=(4, 0))
        return bar

    def show_page(self, key):
        self.pages[key].tkraise()
        self.current_page = key
        for label, widget in self.nav_buttons.items():
            widget.configure(background=SOFT if label == key else SIDEBAR,
                             foreground=BRAND if label == key else MUTED,
                             highlightbackground=SOFT if label == key else SIDEBAR)
        if key == "logs":
            self.refresh_full_log()
        elif key == "accounts":
            self.refresh_accounts()

    def _build_accounts(self, page):
        header = self._heading(page, "accounts", "每个账号使用独立浏览器，可分别安排课程和开始或停止学习。")
        ttk.Button(header, text="新增账号", style="Primary.TButton", command=self.on_add_account).pack(side="right")
        shell, card = self._card(page, 16)
        shell.pack(fill="both", expand=True)
        table_area = tk.Frame(card, background=CARD)
        table_area.pack(fill="both", expand=True)
        columns = ("name", "status", "course", "progress")
        self.account_table = ttk.Treeview(table_area, columns=columns, show="headings", selectmode="browse")
        for key, label, width, stretch in (
            ("name", "账号备注", 160, True), ("status", "工作台状态", 115, False),
            ("course", "当前课程", 220, True), ("progress", "本轮进度", 90, False),
        ):
            self.account_table.heading(key, text=label, anchor="w")
            self.account_table.column(key, width=width, minwidth=width, stretch=stretch)
        scrollbar = ttk.Scrollbar(table_area, orient="vertical", command=self.account_table.yview)
        self.account_table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.account_table.pack(side="left", fill="both", expand=True)
        actions = tk.Frame(card, background=CARD)
        actions.pack(fill="x", pady=(12, 0))
        self._label(actions, "首次使用某个账号时，请在该工作台启动浏览器并单独登录。",
                    bg=CARD, fg=MUTED, anchor="w", size=9).pack(side="left", fill="x", expand=True)
        self.open_account_button = ttk.Button(actions, text="打开工作台", command=self.on_open_account, state="disabled")
        self.open_account_button.pack(side="right")
        self.account_table.bind("<<TreeviewSelect>>",
                                lambda _: self.open_account_button.configure(
                                    state="normal" if self.account_table.selection() else "disabled"))
        self.account_table.bind("<Double-1>", lambda event: self.on_open_account(event)
                                if self.account_table.identify_row(event.y) else None)
        self.account_table.bind("<Return>", self.on_open_account)

    def _build_course(self, page):
        header = self._heading(page, "course", "查找章节、同步平台进度，再安排本轮学习")
        self.btn_start = ttk.Button(header, text="开始学习", style="Primary.TButton", command=self.on_start)
        self.btn_start.pack(side="right", padx=(9, 0))
        self.btn_stop = ttk.Button(header, text="停止", command=self.on_stop, state="disabled")
        self.btn_stop.pack(side="right")

        profile, profile_body = self._card(page, 16)
        profile.pack(fill="x", pady=(0, 12))
        bar = tk.Frame(profile_body, background=CARD)
        bar.pack(fill="x")
        self._label(bar, "当前课程", bg=CARD, fg=MUTED).pack(side="left", padx=(0, 12))
        self.course_picker = ttk.Combobox(bar, state="readonly", width=16)
        self.course_picker.pack(side="left", fill="x", expand=True, padx=(0, 12))
        self.course_picker.bind("<<ComboboxSelected>>", self.on_switch_course)
        self.sync_btn = ttk.Button(bar, text="同步进度", command=self.on_sync_progress)
        self.sync_btn.pack(side="right")
        self.open_course_btn = ttk.Button(bar, text="打开课程", command=self.on_open_course)
        self.open_course_btn.pack(side="right", padx=(0, 8))
        ttk.Button(bar, text="添加课程", command=lambda: self.show_page("connect")).pack(side="right", padx=(0, 8))
        metadata = tk.Frame(profile_body, background=CARD)
        metadata.pack(fill="x", pady=(8, 0))
        self.course_total = tk.StringVar()
        self._label(metadata, variable=self.course_total, bg=CARD, fg=MUTED, size=9).pack(side="left")
        self.sync_label = tk.StringVar()
        self._label(metadata, variable=self.sync_label, bg=CARD, fg=MUTED, size=9).pack(side="left", padx=12)

        grid = tk.Frame(page, background=BG)
        grid.pack(fill="both", expand=True)
        grid.grid_rowconfigure(0, weight=1)
        grid.grid_columnconfigure(0, weight=1)
        table, content = self._card(grid, 16 if IS_LIGHT else 12)
        table.grid(row=0, column=0, sticky="nsew")
        filters = tk.Frame(content, background=CARD)
        filters.pack(fill="x", pady=(0, 12))
        self._label(filters, "搜索", bg=CARD, fg=MUTED).pack(side="left", padx=(0, 8))
        self.search = tk.StringVar()
        self.search_entry = ttk.Entry(filters, textvariable=self.search, width=18)
        self.search_entry.pack(side="left", fill="x", expand=True)
        self.filter_chapters = ttk.Combobox(filters, state="readonly", width=11,
                                            values=("全部章节", "未完成", "已完成", "需要处理", "已勾选"))
        self.filter_chapters.current(0)
        self.filter_chapters.pack(side="left", padx=(8, 0))
        self.search.trace_add("write", lambda *_: self.render_chapters())
        self.filter_chapters.bind("<<ComboboxSelected>>", lambda _: self.render_chapters())

        box = tk.Frame(content, background=CARD)
        box.pack(fill="both", expand=True)
        self.chapter_tree = ttk.Treeview(box, columns=("select", "title", "status"), show="headings",
                                         selectmode="browse", height=5)
        self.chapter_tree.heading("select", text="选择", anchor="center")
        self.chapter_tree.heading("title", text="章节目录", anchor="w")
        self.chapter_tree.heading("status", text="状态", anchor="center")
        self.chapter_tree.column("select", width=56, minwidth=50, stretch=False, anchor="center")
        self.chapter_tree.column("title", width=270, minwidth=120)
        self.chapter_tree.column("status", width=93, minwidth=75, stretch=False, anchor="center")
        self.chapter_tree.tag_configure("alternate", background=ROW)
        self.chapter_tree.tag_configure("done", foreground=MUTED if not IS_LIGHT else DONE)
        self.chapter_tree.tag_configure("pending", foreground=WARN)
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.chapter_tree.yview)
        self.chapter_tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.chapter_tree.pack(side="left", fill="both", expand=True)
        self.chapter_tree.bind("<Button-1>", self.on_chapter_click)
        self.chapter_tree.bind("<space>", self.on_chapter_space)
        self.chapter_tree.bind("<<TreeviewSelect>>", self.on_chapter_focus)
        self.empty_chapters = self._label(box, bg=CARD, fg=MUTED, size=10, justify="center")

        actions = tk.Frame(content, background=CARD)
        actions.pack(fill="x", pady=(12, 0), side="bottom", before=box)
        self.chapter_count = tk.StringVar()
        self._label(actions, variable=self.chapter_count, bg=CARD, fg=MUTED, size=9).pack(side="left")
        self.selection_clear = ttk.Button(actions, text="取消勾选", command=self.clear_selection)
        self.selection_clear.pack(side="right")
        self.selection_all = ttk.Button(actions, text="勾选结果", command=self.select_visible)
        self.selection_all.pack(side="right", padx=8)
        self.selection_from = ttk.Button(actions, text="从当前节起", command=self.select_from_current)
        self.selection_from.pack(side="right")

        side = tk.Frame(grid, background=BG, width=244 if IS_LIGHT else 232)
        side.grid(row=0, column=1, padx=(12, 0), sticky="nsew")
        side.pack_propagate(False)
        self.btn_course_logs = ttk.Button(side, text="查看运行日志", command=lambda: self.show_page("logs"))
        self.btn_course_logs.pack(fill="x", side="bottom", pady=(8, 0))
        run_card, run = self._card(side, 16)
        run_card.pack(fill="x")
        self._label(run, "本轮设置", bg=CARD, size=12, weight="bold" if IS_LIGHT else "normal").pack(anchor="w")
        self._label(run, "运行范围", bg=CARD, fg=MUTED, size=9).pack(anchor="w", pady=(12, 4))
        self.phase = ttk.Combobox(run, values=("全部未完成章节", "仅勾选章节", "必修章节", "选修章节"),
                                  state="readonly")
        self.phase.current(0)
        self.phase.pack(fill="x")
        self.phase.bind("<<ComboboxSelected>>", lambda _: self.update_selection_label())
        hours_row = tk.Frame(run, background=CARD)
        hours_row.pack(fill="x", pady=(12, 0))
        self._label(hours_row, "最长时长（小时）", bg=CARD, fg=MUTED, size=9).pack(side="left")
        self.hours = ttk.Spinbox(hours_row, from_=1, to=48, width=5)
        self.hours.set(20)
        self.hours.pack(side="right")
        self.prefer_double_speed = tk.BooleanVar(value=self.cfg.get("preferDoubleSpeed") is True)
        ttk.Checkbutton(run, text="优先 2× 播放", variable=self.prefer_double_speed,
                        command=self.on_toggle_double_speed).pack(anchor="w", pady=(4, 0))
        self.queue_summary = tk.StringVar()
        self._label(run, variable=self.queue_summary, bg=CARD, fg=BRAND, anchor="w", size=9,
                    wraplength=216, justify="left").pack(fill="x", pady=(8, 0))

        progress, detail = self._card(side, 16)
        progress.pack(fill="x", pady=(12, 0))
        self.run_state = tk.StringVar(value="就绪")
        self._label(detail, "学习进度" if IS_LIGHT else "目录进度", bg=CARD, size=12,
                    weight="bold" if IS_LIGHT else "normal").pack(anchor="w")
        self.course_progress = CourseProgress(detail, self.family)
        self.course_progress.pack(fill="x", pady=(4, 0))
        self.course_progress_text = tk.StringVar()
        self._label(detail, variable=self.course_progress_text, bg=CARD, fg=MUTED, size=9).pack(
            anchor="center" if IS_LIGHT else "w")
        tk.Frame(detail, background=LINE, height=1).pack(fill="x", pady=12)
        self._label(detail, variable=self.run_state, bg=CARD, fg=BRAND, weight="bold" if IS_LIGHT else "normal",
                    wraplength=205, anchor="w", justify="left").pack(fill="x")
        self.run_current = tk.StringVar()
        self._label(detail, variable=self.run_current, bg=CARD, fg=MUTED, size=9,
                    wraplength=205, justify="left", anchor="w").pack(fill="x", pady=(5, 6))
        for sequence in ("<Control-f>", "<Command-f>"):
            try:
                self.root.bind(sequence, self.focus_chapter_search)
            except tk.TclError:
                pass

    def focus_chapter_search(self, _event=None):
        self.show_page("course")
        self.search_entry.focus_set()
        return "break"

    def _build_connect(self, page):
        self._heading(page, "connect", "扫码登录后，在专用浏览器打开课程章节页。")
        shell, card = self._card(page, 18)
        shell.pack(fill="x", pady=(0, 12))
        self._label(card, "连接学习通", bg=CARD, size=13, weight="bold").pack(anchor="w")
        self._label(card, "在浏览器中打开一节课，再读取参数并抓取目录。之后可在工作台切换课程。",
                    bg=CARD, fg=MUTED, anchor="w", wraplength=700, justify="left").pack(fill="x", pady=(5, 12))
        row = tk.Frame(card, background=CARD)
        row.pack(fill="x")
        self.btn_browser = ttk.Button(row, text="启动专用浏览器", command=self.on_browser)
        self.btn_read = ttk.Button(row, text="读取课程并抓取", style="Primary.TButton", command=self.on_read_course)
        self.btn_init = ttk.Button(row, text="刷新当前目录", command=self.on_init_course)
        self.btn_login = ttk.Button(row, text="检查登录", command=self.on_check_login)
        for widget in (self.btn_browser, self.btn_read, self.btn_init, self.btn_login):
            widget.pack(side="left", padx=(0, 8))
        self.lb_login = self._label(card, "登录状态未知", bg=CARD, fg=MUTED)
        self.lb_login.pack(anchor="w", pady=(12, 0))
        log, content = self._card(page, 13)
        log.pack(fill="both", expand=True)
        self._label(content, "浏览器与抓取记录", bg=CARD, weight="bold").pack(anchor="w", pady=(0, 8))
        self.t2out = self._text(content, height=8)

    def _build_api(self, page):
        self._heading(page, "api", "填写 API Key 可启用 AI 答题。留空时，选择题使用本地答题。")
        shell, card = self._card(page, 20)
        shell.pack(fill="x")
        card.grid_columnconfigure(1, weight=1)
        self.api_vars = {}
        for row, (key, label) in enumerate((("llmBase", "API 地址"), ("llmModel", "模型"), ("llmKey", "API Key"))):
            variable = tk.StringVar(value=self.cfg[key])
            self.api_vars[key] = variable
            self._label(card, label, bg=CARD, anchor="w", weight="bold").grid(
                row=row, column=0, sticky="w", padx=(0, 16), pady=6)
            entry = ttk.Entry(card, textvariable=variable, show="•" if key == "llmKey" else "")
            entry.grid(row=row, column=1, sticky="ew", pady=6)
            if key == "llmKey":
                self.key_field = entry
        self.key_button = ttk.Button(card, text="显示", command=self.toggle_api_key)
        self.key_button.grid(row=2, column=2, padx=(9, 0))
        self._label(card, self.secret_note, bg=CARD, fg=MUTED, anchor="w", wraplength=650,
                    justify="left", size=9).grid(row=3, column=1, columnspan=2, sticky="w", pady=(4, 14))
        self.review_on_answer_error = tk.BooleanVar(value=self.cfg.get("reviewOnAnswerError") is True)
        ttk.Checkbutton(card, text="答题异常时人工核对", variable=self.review_on_answer_error).grid(
            row=4, column=1, sticky="w")
        self._label(card, "默认自动重试。开启后，异常时会保留浏览器当前页面。",
                    bg=CARD, fg=MUTED, size=9).grid(row=5, column=1, sticky="w", pady=(0, 12))
        buttons = tk.Frame(card, background=CARD)
        buttons.grid(row=6, column=1, sticky="w")
        ttk.Button(buttons, text="保存 API 设置", command=self.on_save_api,
                   style="Primary.TButton").pack(side="left")
        self.api_test = ttk.Button(buttons, text="测试连接", command=self.on_test_api)
        self.api_test.pack(side="left", padx=9)
        self.api_status = tk.StringVar()
        self._label(card, variable=self.api_status, bg=CARD, fg=BRAND, size=9,
                    wraplength=620, justify="left").grid(row=7, column=1, sticky="w", pady=(9, 0))

    def toggle_api_key(self):
        hidden = bool(self.key_field.cget("show"))
        self.key_field.configure(show="" if hidden else "•")
        self.key_button.configure(text="隐藏" if hidden else "显示")

    def _build_settings(self, page):
        self._heading(page, "settings", "管理专用浏览器、课程参数和本机数据位置。")
        shell, card = self._card(page, 17)
        shell.pack(fill="x")
        card.grid_columnconfigure(1, weight=1)
        self.vars = {}
        fields = (("workdir", "数据目录"), ("edgePath", "浏览器路径"),
                  ("moocHost", "课程主机"), ("courseId", "课程 ID"), ("clazzid", "班级 ID"),
                  ("enc", "课程校验参数"), ("cpi", "cpi"), ("checkChapterId", "检测章节 ID"),
                  ("courseHomeUrl", "课程主页"))
        for row, (key, label) in enumerate(fields):
            self.vars[key] = tk.StringVar(value=str(self.cfg.get(key, "")))
            self._label(card, label, bg=CARD, fg=MUTED).grid(row=row, column=0, sticky="w", padx=(0, 13), pady=3)
            managed_path = key == "workdir" and self.account_id != DEFAULT_ACCOUNT
            ttk.Entry(card, textvariable=self.vars[key], show="•" if key in ("enc", "courseHomeUrl") else "",
                      state="readonly" if managed_path else "normal").grid(row=row, column=1, sticky="ew", pady=3)
            if key in ("workdir", "edgePath") and not managed_path:
                ttk.Button(card, text="浏览…", command=lambda k=key: self._pick_path(k)).grid(
                    row=row, column=2, padx=(8, 0))
        row = tk.Frame(card, background=CARD)
        row.grid(row=len(fields), column=1, sticky="w", pady=(9, 0))
        ttk.Button(row, text="保存应用设置", command=self.on_save, style="Primary.TButton").pack(side="left")
        ttk.Button(row, text="打开数据目录", command=self.on_open_workdir).pack(side="left", padx=8)
        self.import_button = None
        if self.account_id == DEFAULT_ACCOUNT:
            self.import_button = ttk.Button(row, text="导入上一版设置", command=self.on_import_legacy)
            self.import_button.pack(side="left")

    def _build_logs(self, page):
        header = self._heading(page, "logs", "查看本机处理记录，复制当前筛选结果或打开完整日志。")
        ttk.Button(header, text="打开日志文件", command=self.on_open_log).pack(side="right")
        ttk.Button(header, text="复制日志", command=self.copy_visible_log).pack(side="right", padx=8)
        shell, content = self._card(page, 13)
        shell.pack(fill="both", expand=True)
        row = tk.Frame(content, background=CARD)
        row.pack(fill="x", pady=(0, 8))
        self.log_filter = ttk.Combobox(row, state="readonly", width=13, values=("全部记录", "异常与重试"))
        self.log_filter.current(0)
        self.log_filter.pack(side="left")
        self.log_filter.bind("<<ComboboxSelected>>", lambda _: self.refresh_full_log())
        ttk.Button(row, text="刷新", command=self.refresh_full_log).pack(side="left", padx=7)
        self.full_log = self._text(content, height=14)

    def _text(self, parent, height):
        area = scrolledtext.ScrolledText(parent, height=height, state="disabled", wrap="word",
                                         font=(self.family, 9), background=ROW, foreground=INK,
                                         relief="flat", padx=9, pady=8, highlightthickness=0)
        area.pack(fill="both", expand=True)
        return area

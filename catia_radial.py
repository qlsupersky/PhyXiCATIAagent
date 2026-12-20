"""Foreground CATIA quick menu, with Win32 hotkey notification and mouse gestures."""
import math
import threading
import time


DIRECTIONS = {"Up": "note", "Right": "datum", "Down": "dimension", "Left": "section"}


def is_frame(name):
    return name.startswith("CATDlgDocument [ l_CATDlgMfcDocumentMDI")


def release_action(trigger, target, duration):
    if target:
        return target
    if trigger == "key" and duration < .45:
        return "keyboard"
    return None


class Hotkey:
    """Deliver even very short Alt+Q presses to the Tk message loop, only over CATIA."""
    def __init__(self, gui):
        import ctypes
        from ctypes import wintypes
        import win32api
        self.gui = gui
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
        self.user.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
        self.pending = None
        self.frame = None
        self.registered = False
        self.instance = win32api.GetModuleHandle(None)
        wc = gui.WNDCLASS()
        wc.hInstance = self.instance
        wc.lpszClassName = "PhyXiRadial" + str(id(self))
        wc.lpfnWndProc = {0x0312: self.receive}
        self.atom = gui.RegisterClass(wc)
        self.window = gui.CreateWindow(self.atom, "", 0, 0, 0, 0, 0, 0, 0, self.instance, None)

    def receive(self, hwnd, message, key, flags):
        if self.frame and self.gui.GetForegroundWindow() == self.frame:
            self.pending = self.frame
        return 0

    def watch(self, frame):
        if frame != self.frame:
            if self.registered:
                self.user.UnregisterHotKey(self.window, 1)
            self.frame = frame
            self.pending = None
            # MOD_ALT | MOD_NOREPEAT
            self.registered = bool(frame and self.user.RegisterHotKey(self.window, 1, 0x4001, 0x51))
        return self.registered

    def close(self):
        self.watch(None)
        self.gui.DestroyWindow(self.window)
        self.gui.UnregisterClass(self.atom, self.instance)


def sector(dx, dy):
    if math.hypot(dx, dy) < 31:
        return None
    if abs(dx) > abs(dy):
        return "datum" if dx > 0 else "section"
    return "dimension" if dy > 0 else "note"


def gesture(alt, q, middle, ctrl=False, shift=False):
    if alt and not ctrl:
        if middle:
            return "mouse"
        if q and not shift:
            return "key"
    return None


class Radial:
    def __init__(self, backend, standalone=False):
        self.backend = backend
        self.standalone = standalone
        self.lock = threading.Lock()
        self.mutex = None
        self.detail = "快捷菜单未启动"
        self.last_action = None
        self.enabled = threading.Event()
        self.closed = threading.Event()
        self.ready = threading.Event()
        self.thread = None
        self.error = None

    def enable(self, yes):
        with self.lock:
            if yes and not self.enabled.is_set():
                import win32api
                import win32event
                self.mutex = win32event.CreateMutex(None, False, r"Local\PhyXiCATIARadialV1")
                if win32api.GetLastError() == 183:
                    self.mutex.Close()
                    self.mutex = None
                    self.detail = "已有快捷菜单在运行，请直接切回 CATIA 使用"
                    raise ValueError(self.detail)
            try:
                return self._enable(yes)
            finally:
                if not self.enabled.is_set() and self.mutex:
                    self.mutex.Close()
                    self.mutex = None

    def _enable(self, yes):
        if yes:
            if not self.thread:
                self.thread = threading.Thread(target=self.start, daemon=True)
                self.thread.start()
            if not self.ready.wait(4) or self.error or not self.thread.is_alive():
                raise ValueError("快捷菜单启动失败，请检查 Windows、Tk 和 pywin32 环境")
            self.detail = "已启动，等待 CATIA 主窗口"
            self.enabled.set()
        else:
            self.enabled.clear()
            self.detail = "快捷菜单已关闭"
        return {"enabled": self.enabled.is_set(), "detail": self.detail}

    def close(self):
        self.closed.set()
        self.enable(False)
        if self.thread:
            self.thread.join(3)

    def start(self):
        import gc
        try:
            self.window()
        except Exception as error:
            self.error = type(error).__name__ + ": " + str(error)[:150]
            self.detail = "启动失败 " + self.error
        finally:
            self.enabled.clear()
            # Tcl objects belong to this thread, including callbacks in reference cycles.
            gc.collect()
            self.ready.set()

    def window(self):
        import tkinter as tk
        from tkinter import ttk
        import win32api
        import win32gui

        root = tk.Tk()
        hotkey = Hotkey(win32gui)
        root.withdraw()
        root.title("CATIA 快捷标注")
        root.attributes("-topmost", True)
        menu = tk.Toplevel(root)
        menu.withdraw()
        menu.overrideredirect(True)
        menu.attributes("-topmost", True)
        menu.attributes("-transparentcolor", "#ff00ff")
        canvas = tk.Canvas(menu, width=270, height=270, bg="#ff00ff", highlightthickness=0)
        canvas.pack()
        labels = {"note": "批注", "datum": "基准", "dimension": "尺寸", "section": "剖切"}
        active = hovered = owner = None
        held = False
        started = 0
        manual = False
        keyboard = False
        last_point = None
        origin = (0, 0)
        status = tk.StringVar(master=root)
        panel = ttk.Frame(root, padding=16)
        panel.pack(fill="both", expand=True)
        title = ttk.Label(panel, font=("Microsoft YaHei UI", 11, "bold"))
        title.pack(anchor="w")
        line = ttk.Label(panel, textvariable=status, wraplength=310)
        line.pack(anchor="w", pady=8)
        controls = ttk.Frame(panel)
        controls.pack(fill="x")

        def hide(event=None):
            root.withdraw()
            if owner and win32gui.IsWindow(owner):
                try:
                    win32gui.SetForegroundWindow(owner)
                except Exception:
                    pass

        root.protocol("WM_DELETE_WINDOW", hide)
        root.bind("<Escape>", hide)
        if self.standalone:
            controller = tk.Toplevel(root)
            controller.title("CATIA 快捷菜单")
            controller.resizable(False, False)
            box = ttk.Frame(controller, padding=18)
            box.pack()
            ttk.Label(box, text="CATIA  /  快捷标注", font=("Microsoft YaHei UI", 13, "bold")).pack(anchor="w")
            indicator = ttk.Label(box, text="正在启动…", foreground="#087c72", wraplength=360)
            indicator.pack(anchor="w", pady=9)
            ttk.Label(box, text="切回 CATIA，短按 Alt + Q，再按方向键和 Enter。\n"
                      "也可按住 Alt + Q 或 Alt + 中键，滑向目标后松开。\n"
                      "↑ 批注    → 基准    ↓ 尺寸与公差    ← 视口剖切\n"
                      "标注前请在已保存的 CATPart 中选中几何对象。").pack(anchor="w")
            row = ttk.Frame(box)
            row.pack(fill="x", pady=(14, 0))
            def direct(which):
                nonlocal origin
                frames = []
                def collect(hwnd, _):
                    if is_frame(win32gui.GetClassName(hwnd)) and win32gui.IsWindowVisible(hwnd):
                        frames.append(hwnd)
                win32gui.EnumWindows(collect, None)
                if len(frames) != 1:
                    from tkinter import messagebox
                    messagebox.showinfo("CATIA 快捷菜单", "请保留一个 CATIA 主窗口并激活已保存的 CATPart。", parent=controller)
                    return
                origin = win32api.GetCursorPos()
                show(which, frames[0])

            for key, label in labels.items():
                ttk.Button(row, text=label, width=8, command=lambda k=key: direct(k)).pack(side="left", padx=2)
            row = ttk.Frame(box)
            row.pack(fill="x", pady=(10, 0))
            ttk.Button(row, text="最小化", command=controller.iconify).pack(side="left")
            ttk.Button(row, text="退出快捷菜单", command=self.closed.set).pack(side="right")
            controller.protocol("WM_DELETE_WINDOW", self.closed.set)

        def show(which, frame):
            nonlocal owner
            owner = frame
            self.last_action = which
            for child in controls.winfo_children():
                child.destroy()
            title.config(text="CATIA  /  " + labels[which])
            status.set("正在读取活动文档与选择集…")
            x, y = origin
            root.geometry(f"390x295+{max(0,min(x-145,root.winfo_screenwidth()-405))}+{max(0,min(y-95,root.winfo_screenheight()-350))}")
            root.deiconify()
            root.lift()
            root.focus_force()
            root.update_idletasks()
            try:
                path = self.backend.radial_document()
                if which == "section":
                    view = self.backend.review({"document_id": path, "action": "clip"})
                    options = ({"mode": 0} if view["mode"] else
                               {"mode": 1, "near": view["focus"], "far": view["far"]})
                    result = self.backend.review({"document_id": path, "action": "clip", **options})
                    status.set("已开启视口裁剪" if result["mode"] else "已关闭视口裁剪")
                    return
                data = self.backend.pmi({"document_id": path, "action": "selection"})
                if not data["count"]:
                    status.set("请先在 CATIA 中选择几何对象，再呼出菜单。")
                    return
            except Exception as exc:
                status.set(str(exc)[:150])
                return
            types = "、".join(i["type"] for i in data["items"])
            status.set(types + " · 修改后请在 CATIA 保存")
            choices = {"note": {"原生三维批注": "note", "本地批注": "comment"},
                       "datum": {"原生基准": "datum"},
                       "dimension": {"直径": "diameter", "半径": "radius", "两对象距离": "distance", "仅测量": "measure"}}[which]
            choice = ttk.Combobox(controls, state="readonly", values=list(choices))
            choice.current(2 if which == "dimension" and data["count"] == 2 else 0)
            choice.pack(fill="x")
            entry = ttk.Entry(controls)
            entry.pack(fill="x", pady=5)
            if which == "dimension":
                ttk.Label(controls, text="选填对称公差 ± mm，留空不设置").pack(anchor="w")
            if which == "datum":
                entry.insert(0, "A")
            root.lift()
            entry.focus_force()
            entry.selection_range(0, "end")
            button = ttk.Button(controls, text="执行   Enter")
            button.pack(anchor="e")

            def submit(event=None):
                if button.instate(["disabled"]) or not self.enabled.is_set():
                    return
                button.state(["disabled"])
                op = choices[choice.get()]
                request = {"document_id": path, "action": op, "token": data["token"]}
                try:
                    if which != "dimension":
                        request["text"] = entry.get()
                    elif op != "measure" and entry.get().strip():
                        request["tolerance"] = float(entry.get())
                    result = self.backend.pmi(request)
                    value = result.get("value", result.get("text", result.get("datum", "")))
                    if op == "measure":
                        value = str({k: round(v, 4) for k,v in result.items() if k.endswith("_mm")})
                    status.set("已完成  " + str(value) + "    Esc 返回 CATIA")
                except Exception as exc:
                    status.set("请核对结果，未重发。 " + str(exc)[:120])
            button.configure(command=submit)
            entry.bind("<Return>", submit)
            entry.bind("<KP_Enter>", submit)
            choice.bind("<Return>", submit)

        def draw(target):
            canvas.delete("all")
            for i, key in enumerate(labels):
                angle = 90 - 90*i
                canvas.create_arc(6,6,264,264,start=angle-44,extent=88,fill="#087c72" if key==target else "#183646",
                                  outline="#92bbbd")
                a = math.radians(angle)
                canvas.create_text(135+84*math.cos(a),135-84*math.sin(a),text=labels[key],
                                   fill="white",font=("Microsoft YaHei UI",12,"bold"))
            canvas.create_oval(104,104,166,166,fill="#eff6f6",outline="")
            canvas.create_text(135,135,text="Enter" if target else "方向键" if keyboard else "取消",fill="#35545d")

        def down(key):
            return bool(win32api.GetAsyncKeyState(key) & 0x8000)

        def dismiss(target=None):
            nonlocal active, keyboard, manual
            if not active:
                return
            active = None
            menu.withdraw()
            keyboard = manual = False
            if target:
                show(target, owner)
            else:
                hide()

        def arrow(key):
            nonlocal hovered, manual
            hovered = DIRECTIONS[key]
            manual = True
            draw(hovered)
            return "break"

        def choose(event=None):
            if hovered:
                dismiss(hovered)
            return "break"

        def pick(event):
            dismiss(sector(event.x - 135, event.y - 135))

        menu.bind("<Escape>", lambda e: dismiss())
        menu.bind("<Button-3>", lambda e: dismiss())
        menu.bind("<Return>", choose)
        menu.bind("<KP_Enter>", choose)
        for key in DIRECTIONS:
            menu.bind("<" + key + ">", lambda e, k=key: arrow(k))
        canvas.bind("<Button-1>", pick)

        def place(interactive):
            x, y = origin
            menu.geometry("270x270+0+0")
            menu.update_idletasks()
            hwnd = win32gui.GetParent(menu.winfo_id()) or menu.winfo_id()
            flags = win32gui.GetWindowLong(hwnd, -20)
            mask = 0x08000000 | 0x20
            win32gui.SetWindowLong(hwnd, -20, flags & ~mask if interactive else flags | mask)
            if interactive:
                # Keep all four sectors visible near corners and on a secondary display.
                monitor = win32api.MonitorFromPoint(origin, 2)
                left, top, right, bottom = win32api.GetMonitorInfo(monitor)["Work"]
                x = min(max(left + 135, x), right - 135)
                y = min(max(top + 135, y), bottom - 135)
            menu.deiconify()
            win32gui.SetWindowPos(hwnd, -1, x-135, y-135, 270, 270, 0x0010 | 0x0040)
            if interactive:
                menu.lift()
                menu.focus_force()

        def tick():
            nonlocal active, held, origin, hovered, owner, keyboard, manual, started, last_point
            if self.closed.is_set():
                return
            frame = win32gui.GetForegroundWindow()
            try:
                foreground = frame and is_frame(win32gui.GetClassName(frame))
            except Exception:
                foreground = False
            enabled = self.enabled.is_set()
            registered = hotkey.watch(frame if foreground and enabled else None)
            if enabled:
                self.detail = ("菜单已打开 · 方向键选择，Enter 确认" if active else
                               "已就绪 · Alt + Q 或 Alt + 鼠标中键" if registered else
                               "Alt + Q 注册失败，按住组合键或使用 Alt + 中键" if foreground else
                               "监听中 · 请切回 CATIA 主窗口")
            if self.standalone and indicator.cget("text") != self.detail:
                indicator.configure(text=self.detail)
            # Keep the short-press menu alive while it owns the focus.
            popup = active and frame in (menu.winfo_id(), win32gui.GetParent(menu.winfo_id()))
            if not enabled or not (foreground or popup) or (active and frame != owner and not popup):
                if active:
                    menu.withdraw()
                    active = None
                    keyboard = manual = False
                if not enabled:
                    root.withdraw()
                held = False
                return
            if keyboard:
                if time.monotonic() - started > 15:
                    dismiss()
                return
            alt, q, middle = down(18), down(81), down(4)
            trigger = gesture(alt, q, middle, down(17), down(16))
            notified = hotkey.pending == frame
            hotkey.pending = None
            if active:
                point = win32api.GetCursorPos()
                if point != last_point:
                    manual = False
                    last_point = point
                for vk, key in enumerate(("Left", "Up", "Right", "Down"), 37):
                    if down(vk):
                        arrow(key)
                        break
                target = hovered if manual else sector(point[0]-origin[0], point[1]-origin[1])
                if down(27) or down(2):
                    dismiss()
                elif (active == "mouse" and not middle) or (active == "key" and not (alt and q)):
                    action = release_action(active, target, time.monotonic()-started)
                    if action == "keyboard":
                        keyboard = True
                        draw(None)
                        place(True)
                    else:
                        dismiss(action)
                elif hovered != target:
                    hovered = target
                    draw(target)
            elif (notified or trigger) and not held:
                origin = last_point = win32api.GetCursorPos()
                owner = frame
                active = trigger or "key"
                started = time.monotonic()
                hovered = None
                manual = keyboard = False
                draw(None)
                place(False)
            held = bool(trigger)

        def poll():
            try:
                tick()
            except Exception as exc:
                self.error = type(exc).__name__ + ": " + str(exc)[:120]
                self.detail = "快捷菜单异常 " + self.error
                self.enabled.clear()
                menu.withdraw()
                hotkey.watch(None)
                if self.standalone:
                    indicator.configure(text=self.detail)
            if not self.closed.is_set():
                root.after(14 if self.enabled.is_set() else 90, poll)
            else:
                root.quit()

        self.ready.set()
        root.after(30, poll)
        try:
            root.mainloop()
        finally:
            hotkey.close()
            root.destroy()
        # Drop nested callbacks before the UI thread exits.
        del status, line, title, panel, controls, canvas, menu, root, tick, hide, show, draw

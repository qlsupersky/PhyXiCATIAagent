"""Optional foreground-only CATIA quick menu. No global hooks, no intercepted input."""
import math
import threading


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
    def __init__(self, backend):
        self.backend = backend
        self.enabled = threading.Event()
        self.closed = threading.Event()
        self.ready = threading.Event()
        self.thread = None
        self.error = None

    def enable(self, yes):
        if yes:
            if not self.thread:
                self.thread = threading.Thread(target=self.start, daemon=True)
                self.thread.start()
            if not self.ready.wait(4) or self.error or not self.thread.is_alive():
                raise ValueError("快捷菜单启动失败，请检查 Windows、Tk 和 pywin32 环境")
            self.enabled.set()
        else:
            self.enabled.clear()
        return {"enabled": self.enabled.is_set()}

    def close(self):
        self.closed.set()
        if self.thread:
            self.thread.join(3)

    def start(self):
        import gc
        try:
            self.window()
        except Exception as error:
            self.error = type(error).__name__
        finally:
            # Tcl objects belong to this thread, including callbacks in reference cycles.
            gc.collect()
            self.ready.set()

    def window(self):
        import tkinter as tk
        from tkinter import ttk
        import win32api
        import win32gui

        root = tk.Tk()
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

        def show(which, frame):
            nonlocal owner
            owner = frame
            for child in controls.winfo_children():
                child.destroy()
            title.config(text="CATIA  /  " + labels[which])
            status.set("正在读取活动文档与选择集…")
            x, y = origin
            root.geometry(f"350x230+{max(0,min(x-145,root.winfo_screenwidth()-360))}+{max(0,min(y-95,root.winfo_screenheight()-250))}")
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
            entry.focus_set()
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
            canvas.create_text(135,135,text="取消",fill="#35545d")

        def down(key):
            return bool(win32api.GetAsyncKeyState(key) & 0x8000)

        def tick():
            nonlocal active, held, origin, hovered, owner
            if self.closed.is_set():
                root.destroy()
                return
            frame = win32gui.GetForegroundWindow()
            try:
                foreground = frame and win32gui.GetClassName(frame).startswith("CATDlgDocument [ l_CATDlgMfcDocumentMDI")
            except Exception:
                foreground = False
            if not self.enabled.is_set() or not foreground:
                if active:
                    menu.withdraw()
                    active = None
                if not self.enabled.is_set():
                    root.withdraw()
                held = False
                root.after(90, tick)
                return
            alt = down(0x12)
            trigger = gesture(alt, down(0x51), down(4), down(17), down(16))
            if active:
                x,y = win32api.GetCursorPos()
                target = sector(x-origin[0], y-origin[1])
                cancel = down(27) or down(2) or owner != frame
                if cancel or (active == "mouse" and not down(4)) or (active == "key" and not (alt and down(0x51))):
                    active = None
                    menu.withdraw()
                    if target and not cancel:
                        show(target, frame)
                elif hovered != target:
                    hovered = target
                    draw(target)
            elif trigger and not held:
                origin = win32api.GetCursorPos()
                owner = frame
                active = trigger
                hovered = None
                draw(None)
                menu.geometry("270x270+0+0")
                menu.update_idletasks()
                hwnd = win32gui.GetParent(menu.winfo_id())
                win32gui.SetWindowLong(hwnd, -20, win32gui.GetWindowLong(hwnd,-20) | 0x08000000 | 0x20)
                menu.deiconify()
                win32gui.SetWindowPos(hwnd,-1,origin[0]-135,origin[1]-135,270,270,0x0010|0x0040)
            held = bool(trigger)
            root.after(26,tick)

        self.ready.set()
        root.after(50, tick)
        root.mainloop()
        # Drop nested callbacks before the UI thread exits.
        del status, line, title, panel, controls, canvas, menu, root, tick, hide, show, draw

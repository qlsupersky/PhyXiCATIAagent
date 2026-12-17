"""Out-of-context title-change notification for CATIA's MDI frame only."""
import ctypes
import sys
import threading
import time
from ctypes import wintypes as w


class WindowEvents:
    def __init__(self, state):
        self.state = state
        self.stop = threading.Event()
        self.thread = None
        self.lock = threading.Lock()

    def start(self):
        if sys.platform != "win32":
            return
        with self.lock:
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self.watch, daemon=True)
                self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=2)

    def watch(self):
        import win32gui
        import win32process
        user = ctypes.WinDLL("user32")
        callback = ctypes.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
        install = user.SetWinEventHook
        install.argtypes = (w.DWORD, w.DWORD, w.HMODULE, callback, w.DWORD, w.DWORD, w.DWORD)
        install.restype = w.HANDLE
        user.UnhookWinEvent.argtypes = [w.HANDLE]
        pending = 0

        @callback
        def changed(hook, event, hwnd, obj, child, tid, tick):
            nonlocal pending
            if hwnd and obj == 0 and child == 0:
                pending = time.monotonic()

        def match(hwnd, frames):
            if win32gui.GetClassName(hwnd).startswith("CATDlgDocument [ l_CATDlgMfcDocumentMDI"):
                frames.append(hwnd)

        while not self.stop.is_set():
            frames = []
            win32gui.EnumWindows(match, frames)
            if len(frames) != 1:
                self.stop.wait(3)
                continue
            frame = frames[0]
            thread, pid = win32process.GetWindowThreadProcessId(frame)
            # Only EVENT_OBJECT_NAMECHANGE for this one application thread.
            hook = install(0x800C, 0x800C, None, changed, pid, thread, 0)
            if not hook:
                return
            try:
                pending = 0
                title = win32gui.GetWindowText(frame)
                while win32gui.IsWindow(frame) and not self.stop.wait(.15):
                    win32gui.PumpWaitingMessages()
                    if pending and time.monotonic() - pending > .3:
                        pending = 0
                        current = win32gui.GetWindowText(frame)
                        if current == title:
                            continue
                        title = current
                        with self.state.transaction() as db:
                            self.state.emit(db, "", "catia_window", {"reason": "frame_title_changed"})
            finally:
                user.UnhookWinEvent(hook)

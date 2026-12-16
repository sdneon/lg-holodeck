"""Show native frames full-screen on a Looking Glass display attached as a monitor (desktop mode).

Plain Win32 through ctypes, pixels copied 1:1 (no scaling). `Viewer` runs its window on its own thread
so an app can swap frames and close it from elsewhere; `show()` is the blocking one-shot used by
`holo.py go` (Left / Right pages, Esc / q / click closes).
"""
import ctypes
import ctypes.wintypes as w
import threading

user32, gdi32, kernel32 = ctypes.windll.user32, ctypes.windll.gdi32, ctypes.windll.kernel32
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # physical pixels, so 1:1 really is 1:1
except OSError:
    pass

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.restype = w.HWND
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
user32.BeginPaint.restype = w.HDC
user32.BeginPaint.argtypes = [w.HWND, ctypes.c_void_p]
user32.EndPaint.argtypes = [w.HWND, ctypes.c_void_p]
user32.InvalidateRect.argtypes = [w.HWND, ctypes.c_void_p, w.BOOL]
user32.DestroyWindow.argtypes = [w.HWND]
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.SetCursor.argtypes = [w.HANDLE]
gdi32.SetDIBitsToDevice.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD, w.DWORD, ctypes.c_int,
                                    ctypes.c_int, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
gdi32.PatBlt.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.DWORD]
kernel32.GetModuleHandleW.restype = w.HMODULE

WM_DESTROY, WM_CLOSE, WM_PAINT, WM_ERASEBKGND, WM_SETCURSOR = 0x0002, 0x0010, 0x000F, 0x0014, 0x0020
WM_KEYDOWN, WM_LBUTTONDOWN = 0x0100, 0x0201
KEYS = {0x1B: 'esc', 0x51: 'q', 0x25: 'left', 0x27: 'right', 0x20: 'space'}


WM_INPUT, RIDEV_INPUTSINK, RID_INPUT, RIDI_DEVICENAME = 0x00FF, 0x100, 0x10000003, 0x20000007
GO_HID = 'VID_05DF&PID_16C0'                 # the Go's button controller (HID, consumer page)
GO_BUTTONS = {0xB5: 'right', 0xB6: 'left', 0xCD: 'space'}   # next / previous / play-pause


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [('usUsagePage', w.USHORT), ('usUsage', w.USHORT), ('dwFlags', w.DWORD), ('hwndTarget', w.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [('dwType', w.DWORD), ('dwSize', w.DWORD), ('hDevice', w.HANDLE), ('wParam', w.WPARAM)]


user32.GetRawInputData.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT), w.UINT]
user32.GetRawInputDeviceInfoW.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT)]


GEN1_HID = 'VID_04D8&PID_EF7E'               # 1st-gen Looking Glass (8.9", 15.6" Large): joystick page
# its 4 buttons as a bit mask in the report's first byte after the id: ■ ◀ ▶ ● (order confirmed on the Large,
# 2026-12-16: ◀ previous, ▶ next, ● play/pause; ■ = Compare with default, on / off: app.go_key)
GEN1_BUTTONS = {0x01: 'square', 0x02: 'left', 0x04: 'right', 0x08: 'space'}
_gen1_mask = [0]


def listen_go_buttons(hwnd):
    """The Go's Next / Play-Pause / Previous buttons (consumer page) and a 1st-gen unit's four buttons
    (joystick) arrive as WM_INPUT at hwnd, even unfocused."""
    rids = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(0x0C, 0x01, RIDEV_INPUTSINK, hwnd),
                                RAWINPUTDEVICE(0x01, 0x04, RIDEV_INPUTSINK, hwnd))
    return bool(user32.RegisterRawInputDevices(rids, 2, ctypes.sizeof(RAWINPUTDEVICE)))


def go_button(lparam):
    """'right' | 'left' | 'space' for a press of a Go button in this WM_INPUT, else None (other
    devices' media keys and button releases are ignored)."""
    hs = ctypes.sizeof(RAWINPUTHEADER)
    sz = w.UINT()
    user32.GetRawInputData(lparam, RID_INPUT, None, ctypes.byref(sz), hs)
    buf = ctypes.create_string_buffer(sz.value)
    if user32.GetRawInputData(lparam, RID_INPUT, buf, ctypes.byref(sz), hs) != sz.value:
        return None
    hdr = RAWINPUTHEADER.from_buffer_copy(buf)
    if hdr.dwType != 2:                                     # RIM_TYPEHID
        return None
    n = w.UINT(512)
    name = ctypes.create_unicode_buffer(512)
    user32.GetRawInputDeviceInfoW(hdr.hDevice, RIDI_DEVICENAME, name, ctypes.byref(n))
    dev = name.value.upper()
    size, count = ctypes.cast(ctypes.addressof(buf) + hs, ctypes.POINTER(w.DWORD))[0:2]
    data = buf.raw[hs + 8: hs + 8 + size * count]
    if GEN1_HID in dev:
        # every report carries the whole mask (also the answers to calibration reads): act on new presses
        pressed = None
        for i in range(0, len(data) - 1, max(1, size)):
            mask = data[i + 1] & 0x0F
            new = mask & ~_gen1_mask[0]
            _gen1_mask[0] = mask
            for bit, nm in GEN1_BUTTONS.items():
                if new & bit:
                    pressed = nm
        return pressed
    if GO_HID not in dev:
        return None
    if len(data) < 3:
        return None
    return GO_BUTTONS.get(data[1] | data[2] << 8)            # report: id, usage (16 bit), 0 = released


class WNDCLASSW(ctypes.Structure):
    _fields_ = [('style', w.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', ctypes.c_int),
                ('cbWndExtra', ctypes.c_int), ('hInstance', w.HINSTANCE), ('hIcon', w.HICON),
                ('hCursor', w.HANDLE), ('hbrBackground', w.HBRUSH), ('lpszMenuName', w.LPCWSTR),
                ('lpszClassName', w.LPCWSTR)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [('hdc', w.HDC), ('fErase', w.BOOL), ('rcPaint', w.RECT), ('fRestore', w.BOOL),
                ('fIncUpdate', w.BOOL), ('rgbReserved', ctypes.c_byte * 32)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', w.DWORD), ('biWidth', w.LONG), ('biHeight', w.LONG), ('biPlanes', w.WORD),
                ('biBitCount', w.WORD), ('biCompression', w.DWORD), ('biSizeImage', w.DWORD),
                ('biXPelsPerMeter', w.LONG), ('biYPelsPerMeter', w.LONG), ('biClrUsed', w.DWORD),
                ('biClrImportant', w.DWORD)]


def monitors():
    """[(left, top, width, height)] in physical pixels."""
    out = []
    cb = ctypes.WINFUNCTYPE(ctypes.c_int, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)(
        lambda h, d, r, l: out.append((r.contents.left, r.contents.top, r.contents.right - r.contents.left,
                                       r.contents.bottom - r.contents.top)) or 1)
    user32.EnumDisplayMonitors(None, None, cb, 0)
    return out


def find_monitor(width, height):
    for m in monitors():
        if m[2] == width and m[3] == height:
            return m
    return None


class MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', w.DWORD), ('rcMonitor', w.RECT), ('rcWork', w.RECT), ('dwFlags', w.DWORD)]


user32.MonitorFromWindow.restype = w.HMONITOR
user32.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
user32.MonitorFromPoint.restype = w.HMONITOR
user32.MonitorFromPoint.argtypes = [w.POINT, w.DWORD]
user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT]
user32.IsZoomed.argtypes = [w.HWND]
user32.IsWindowVisible.argtypes = [w.HWND]
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
# console windows also carry the app's title (start.bat): never move those
NOT_BROWSER = ('ConsoleWindowClass', 'CASCADIA_HOSTING_WINDOW_CLASS', 'PdmGoView')


def _find_window(title_prefix):
    import os
    found = []

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return 1
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        if not buf.value.startswith(title_prefix):
            return 1
        user32.GetClassNameW(hwnd, buf, 256)
        pid = w.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if buf.value not in NOT_BROWSER and pid.value != os.getpid():
            found.append(hwnd)
            return 0
        return 1
    user32.EnumWindows(ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(cb), 0)
    return found[0] if found else None


def move_to_primary(title_prefix, timeout=20):
    """Waits for a browser window whose title starts with title_prefix; if it is not on the primary
    monitor, moves it there (keeping maximized). Returns 'moved', 'ok' (already there) or None."""
    import time
    end = time.time() + timeout
    hwnd = None
    while time.time() < end and not hwnd:
        hwnd = _find_window(title_prefix)
        if not hwnd:
            time.sleep(0.3)
    if not hwnd:
        return None
    primary = user32.MonitorFromPoint(w.POINT(0, 0), 1)          # MONITOR_DEFAULTTOPRIMARY
    if user32.MonitorFromWindow(hwnd, 2) == primary:               # MONITOR_DEFAULTTONEAREST
        return 'ok'
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(primary, ctypes.byref(mi))
    work = mi.rcWork
    maximized = user32.IsZoomed(hwnd)
    user32.ShowWindow(hwnd, 9)                                      # SW_RESTORE
    r = w.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    ww = min(r.right - r.left, work.right - work.left)
    wh = min(r.bottom - r.top, work.bottom - work.top)
    x = work.left + (work.right - work.left - ww) // 2
    y = work.top + (work.bottom - work.top - wh) // 2
    user32.SetWindowPos(hwnd, None, x, y, ww, wh, 0x0004 | 0x0010)  # SWP_NOZORDER | SWP_NOACTIVATE
    if maximized:
        user32.ShowWindow(hwnd, 3)                                  # SW_MAXIMIZE
    user32.SetForegroundWindow(hwnd)
    return 'moved'


_class_lock = threading.Lock()
_class_done = False
STEP_BITS = 4
STEPS = 1 << STEP_BITS          # sway: blended frames per pixel of shift (8 looked stepped at ±1 px)


def _hshift(img, n):
    """img moved n pixels to the right (edge columns repeated)."""
    import numpy as np
    if n == 0:
        return img
    out = np.empty_like(img)
    if n > 0:
        out[:, n:] = img[:, :-n]; out[:, :n] = img[:, :1]
    else:
        out[:, :n] = img[:, -n:]; out[:, n:] = img[:, -1:]
    return out


class Viewer:
    """A borderless topmost window covering one monitor, showing one frame at a time.
    on_key(name) is called on the window's thread for Left/Right/Space/Esc/Q."""

    def __init__(self, on_key=None, close_on_click=False):
        self.on_key = on_key
        self.close_on_click = close_on_click
        self.hwnd = None
        self.frame = None            # (BGRX array, width, height, dx), see _prep
        self.lock = threading.Lock()
        self.thread = None
        self.base = None             # the still frame (BGR) the sway moves
        self.motion = None           # live effect: offset(t) -> px, or None (still)
        self.loop = None             # loop effect being played (set_loop), or None
        self.mover = None

    @property
    def is_open(self):
        return self.hwnd is not None

    def open(self, rect, activate=False):
        if self.is_open:
            return
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(rect, activate, ready), daemon=True)
        self.thread.start()
        ready.wait(5)

    def close(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    def set_frame(self, rgb):
        """rgb: (H, W, 3) uint8. Ends a playing loop."""
        import numpy as np
        self.loop = None
        self.base = np.ascontiguousarray(rgb[..., ::-1])
        self._show(self.base)

    def set_loop(self, frames, order, fps):
        """A loop effect: frames = RGB arrays, played in `order` (indices, repeating) at `fps`.
        Replaces the still frame and any live effect until the next set_frame / set_loop(None)."""
        import numpy as np
        if not frames:
            self.loop = None
            return
        loop = {'frames': [self._prep(np.ascontiguousarray(f[..., ::-1])) for f in frames],
                'order': list(order) or list(range(len(frames))), 'fps': max(1.0, float(fps))}
        self.loop = loop
        threading.Thread(target=self._play, args=(loop,), daemon=True).start()

    def _play(self, loop):
        import time
        t0, last = time.time(), None
        while self.loop is loop and self.hwnd:
            k = int((time.time() - t0) * loop['fps']) % len(loop['order'])
            if k != last:
                last = k
                self._put(loop['frames'][loop['order'][k]])
            time.sleep(0.01)
        if self.loop is None and self.base is not None and self.hwnd:
            self._show(self.base)

    def set_motion(self, amp_px=0.0, period=6.0):
        """Sway as a sine of amp_px pixels every `period` s (amp_px 0 = still); see effects/sway.py."""
        import math
        amp, period = float(amp_px), max(1.0, float(period))
        self.set_live((lambda t: amp * math.sin(2 * math.pi * t / period)) if amp else None)

    def set_live(self, offset):
        """A live effect: offset(t) = sideways shift in pixels (float, sub-pixel blended) t seconds after
        the photo's blends are ready; None = still. Nothing is re-rendered."""
        self.motion = offset
        if offset and not (self.mover and self.mover.is_alive()):
            self.mover = threading.Thread(target=self._move, daemon=True)
            self.mover.start()

    def _move(self):
        import math, time
        import numpy as np
        last, blends, t0 = None, {}, time.time()
        while True:
            if self.loop is not None and self.motion:    # a loop plays instead (no sway on top)
                last = None
                time.sleep(0.05)
                continue
            offset = self.motion
            base = self.base
            if not offset or not self.hwnd or base is None:
                if base is not None and last is not None:
                    self._show(base)                         # back to the still frame
                return
            if blends.get('id') is not base:                 # new photo: all blends first (~2 s), so the
                blends = {'id': base, 0: self._prep(base)}  # swing never stalls halfway
                b = _hshift(base, 1).astype(np.uint16)
                a = base.astype(np.uint16)
                for q in range(1, STEPS):                    # base moved q/STEPS px right
                    blends[q] = self._prep(((a * (STEPS - q) + b * q + STEPS // 2) >> STEP_BITS).astype(np.uint8))
                del a, b
                t0 = time.time()                             # start from the middle, smoothly
                continue
            s = float(offset(time.time() - t0))
            n = math.floor(s)
            q = round((s - n) * STEPS)                       # blend steps between whole-pixel shifts
            if q == STEPS:
                n, q = n + 1, 0
            if (n, q, id(base)) != last:
                last = (n, q, id(base))
                self._put(blends[q], n)                      # the whole pixels: drawn n px to the right
            time.sleep(0.03)

    @staticmethod
    def _prep(bgr):
        """32-bit BGRX: drawn ~9x faster than 24-bit (no per-paint format conversion), which sway needs."""
        import numpy as np
        h, w = bgr.shape[:2]
        out = np.zeros((h, w, 4), np.uint8)
        out[..., :3] = bgr
        return (out, w, h)

    def _put(self, prepared, dx=0):
        with self.lock:
            self.frame = prepared + (dx,)
        if self.hwnd:
            user32.InvalidateRect(self.hwnd, None, False)

    def _show(self, bgr):
        self._put(self._prep(bgr))

    def _paint(self, hwnd):
        ps = PAINTSTRUCT()
        hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
        with self.lock:
            f = self.frame
        if f is None:
            gdi32.PatBlt(hdc, 0, 0, 10000, 10000, 0x00000042)   # BLACKNESS
        else:
            buf, fw, fh, dx = f
            bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), fw, -fh, 1, 32, 0)
            gdi32.SetDIBitsToDevice(hdc, dx, 0, fw, fh, 0, 0, 0, fh,
                                    buf.ctypes.data_as(ctypes.c_void_p), ctypes.byref(bih), 0)
            if dx > 0:                                          # the strip the shift uncovered
                gdi32.PatBlt(hdc, 0, 0, dx, fh, 0x00000042)
            elif dx < 0:
                gdi32.PatBlt(hdc, fw + dx, 0, -dx, fh, 0x00000042)
        user32.EndPaint(hwnd, ctypes.byref(ps))

    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == WM_PAINT:
            self._paint(hwnd); return 0
        if msg == WM_ERASEBKGND:
            return 1
        if msg == WM_SETCURSOR:                           # no mouse pointer over the hologram
            user32.SetCursor(None); return 1
        if msg == WM_KEYDOWN:
            name = KEYS.get(wp)
            if name in ('esc', 'q') and not self.on_key:
                user32.DestroyWindow(hwnd)
            elif name and self.on_key:
                try:
                    self.on_key(name)
                except Exception:                         # noqa: BLE001 - never kill the window
                    pass
            return 0
        if msg == WM_INPUT:
            try:
                name = go_button(lp)
                if name and self.on_key:
                    self.on_key(name)
            except Exception:                         # noqa: BLE001 - never kill the window
                pass
            return user32.DefWindowProcW(hwnd, msg, wp, lp)
        if msg == WM_LBUTTONDOWN and self.close_on_click:
            user32.DestroyWindow(hwnd); return 0
        if msg == WM_DESTROY:
            self.hwnd = None
            user32.PostQuitMessage(0); return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _run(self, rect, activate, ready):
        global _class_done
        hinst = kernel32.GetModuleHandleW(None)
        with _class_lock:
            if not _class_done:
                wc = WNDCLASSW(0, WNDPROC(_dispatch), 0, 0, hinst, None, None, None, None, 'PdmGoView')
                _class_keep.append(wc)
                user32.RegisterClassW(ctypes.byref(wc))
                _class_done = True
        WS_POPUP, WS_EX_TOPMOST, WS_EX_TOOLWINDOW = 0x80000000, 0x00000008, 0x00000080
        left, top, width, height = rect
        hwnd = user32.CreateWindowExW(WS_EX_TOPMOST | WS_EX_TOOLWINDOW, 'PdmGoView', 'Holodeck - Go',
                                      WS_POPUP, left, top, width, height, None, None, hinst, None)
        _windows[hwnd] = self
        self.hwnd = hwnd
        listen_go_buttons(hwnd)
        user32.ShowWindow(hwnd, 5 if activate else 4)    # SW_SHOW / SW_SHOWNOACTIVATE
        if activate:
            user32.SetForegroundWindow(hwnd)
        ready.set()
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        _windows.pop(hwnd, None)
        self.hwnd = None


# one window class for all viewers; messages are routed to the Viewer that owns the window
_windows, _class_keep = {}, []


def _dispatch(hwnd, msg, wp, lp):
    v = _windows.get(hwnd)
    if v is None:
        return user32.DefWindowProcW(hwnd, msg, wp, lp)
    return v._wndproc(hwnd, msg, wp, lp)


def show(frames, rect):
    """Blocking: frames is a list of (H, W, 3) uint8 RGB arrays; Left/Right pages, Esc/q/click closes."""
    idx = [0]
    v = Viewer(close_on_click=True)

    def key(name):
        if name in ('esc', 'q'):
            v.close()
        elif name in ('left', 'right') and len(frames) > 1:
            idx[0] = (idx[0] + (1 if name == 'right' else -1)) % len(frames)
            v.set_frame(frames[idx[0]])
    v.on_key = key
    v.set_frame(frames[0])
    v.open(rect, activate=True)
    v.thread.join()

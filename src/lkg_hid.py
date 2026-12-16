"""1st-generation Looking Glass (8.9", 15.6" "Large"): the lens calibration lives in the unit's own
memory, read over its USB button controller (HID "HoloPlay", VID 04D8 PID EF7E), not from a drive.

Protocol (as lonetech/LookingGlass reads it, checked on a 15.6"): a feature report
[report id 0, command 0 = read, page (2 bytes, big-endian), 64 zeros] asks for one 64-byte page; the
answer comes as an input report [report id, buttons, command, page hi, page lo, 64 data bytes]. Page 0
starts with the JSON's length (4 bytes, big-endian); the JSON (visual.json's format) follows.

Every read has a timeout (overlapped I/O), so a silent or unplugged unit never blocks the caller.
"""
import ctypes, ctypes.wintypes as W, json, struct, time

HID_ID = 'vid_04d8&pid_ef7e'
PAGE = 64

_hid = ctypes.WinDLL('hid')
_setup = ctypes.WinDLL('setupapi')
_k32 = ctypes.WinDLL('kernel32', use_last_error=True)
_k32.CreateFileW.restype = ctypes.c_void_p
_k32.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, ctypes.c_void_p]
_k32.CreateEventW.restype = ctypes.c_void_p
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
_k32.ReadFile.argtypes = [ctypes.c_void_p, ctypes.c_void_p, W.DWORD, ctypes.c_void_p, ctypes.c_void_p]
_k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, W.DWORD]
_k32.GetOverlappedResult.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(W.DWORD), W.BOOL]
_k32.CancelIo.argtypes = [ctypes.c_void_p]
_k32.ResetEvent.argtypes = [ctypes.c_void_p]
_setup.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_hid.HidD_SetFeature.argtypes = [ctypes.c_void_p, ctypes.c_void_p, W.ULONG]
_hid.HidD_GetPreparsedData.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
INVALID = ctypes.c_void_p(-1).value


class _GUID(ctypes.Structure):
    _fields_ = [('d1', W.DWORD), ('d2', W.WORD), ('d3', W.WORD), ('d4', ctypes.c_ubyte * 8)]


class _IFDATA(ctypes.Structure):
    _fields_ = [('cbSize', W.DWORD), ('guid', _GUID), ('flags', W.DWORD), ('res', ctypes.c_void_p)]


class _CAPS(ctypes.Structure):
    _fields_ = [('Usage', W.USHORT), ('UsagePage', W.USHORT), ('InLen', W.USHORT), ('OutLen', W.USHORT),
                ('FeatLen', W.USHORT), ('res', W.USHORT * 17), ('rest', W.USHORT * 10)]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [('Internal', ctypes.c_void_p), ('InternalHigh', ctypes.c_void_p), ('Offset', W.DWORD),
                ('OffsetHigh', W.DWORD), ('hEvent', ctypes.c_void_p)]


def device_paths():
    """HID paths of plugged-in 1st-gen units (cheap: no I/O to the device)."""
    g = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(g))
    h = _setup.SetupDiGetClassDevsW(ctypes.byref(g), None, None, 0x12)   # DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    if not h or h == INVALID:
        return []
    out, i = [], 0
    try:
        while True:
            d = _IFDATA(cbSize=ctypes.sizeof(_IFDATA))
            if not _setup.SetupDiEnumDeviceInterfaces(ctypes.c_void_p(h), None, ctypes.byref(g), i, ctypes.byref(d)):
                break
            i += 1
            need = W.DWORD()
            _setup.SetupDiGetDeviceInterfaceDetailW(ctypes.c_void_p(h), ctypes.byref(d), None, 0, ctypes.byref(need), None)
            if need.value < 8:
                continue
            buf = ctypes.create_string_buffer(need.value)
            ctypes.cast(buf, ctypes.POINTER(W.DWORD))[0] = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if _setup.SetupDiGetDeviceInterfaceDetailW(ctypes.c_void_p(h), ctypes.byref(d), buf, need, None, None):
                p = ctypes.wstring_at(ctypes.addressof(buf) + 4)
                if HID_ID in p.lower():
                    out.append(p)
    finally:
        _setup.SetupDiDestroyDeviceInfoList(ctypes.c_void_p(h))
    return out


def read_calib(path, timeout=5.0):
    """The unit's calibration as a flat dict (visual.json's {"value": x} wrappers removed).
    Raises OSError on any failure or after `timeout` seconds in all."""
    h = _k32.CreateFileW(path, 0xC0000000, 3, None, 3, 0x40000000, None)   # rw, share rw, OPEN_EXISTING, OVERLAPPED
    if not h or h == INVALID:
        raise OSError('cannot open the Looking Glass controller (error %d)' % ctypes.get_last_error())
    ev = _k32.CreateEventW(None, True, False, None)
    try:
        pp = ctypes.c_void_p()
        if not _hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
            raise OSError('no HID description')
        caps = _CAPS()
        _hid.HidP_GetCaps(pp, ctypes.byref(caps))
        _hid.HidD_FreePreparsedData(pp)
        flen, ilen = caps.FeatLen, caps.InLen
        if flen < 4 + PAGE or ilen < 5 + PAGE:
            raise OSError('unexpected report sizes %d/%d' % (flen, ilen))
        end = time.time() + timeout

        def read_report():
            buf = (ctypes.c_ubyte * ilen)()
            ov = _OVERLAPPED(hEvent=ev)
            _k32.ResetEvent(ev)
            n = W.DWORD()
            if not _k32.ReadFile(h, buf, ilen, None, ctypes.byref(ov)):
                if ctypes.get_last_error() != 997:                      # ERROR_IO_PENDING
                    raise OSError('read failed (error %d)' % ctypes.get_last_error())
                left = max(0, end - time.time())
                if _k32.WaitForSingleObject(ev, int(left * 1000)) != 0:
                    _k32.CancelIo(h)
                    _k32.GetOverlappedResult(h, ctypes.byref(ov), ctypes.byref(n), True)
                    raise OSError('the Looking Glass controller did not answer')
            if not _k32.GetOverlappedResult(h, ctypes.byref(ov), ctypes.byref(n), False):
                raise OSError('read failed (error %d)' % ctypes.get_last_error())
            return bytes(buf[:n.value])

        def page(p, size):
            req = (ctypes.c_ubyte * flen)(*([0, 0, p >> 8, p & 0xff] + [0] * (flen - 4)))
            if not _hid.HidD_SetFeature(h, req, flen):
                raise OSError('request failed (error %d)' % ctypes.get_last_error())
            want = bytes([0, p >> 8, p & 0xff])
            while time.time() < end:
                r = read_report()[1:]                                   # drop the report id
                if r[1:4] == want:                                      # skip button-only reports
                    return r[4:4 + size]
            raise OSError('the Looking Glass controller did not answer')

        n = struct.unpack('>I', page(0, 4))[0]
        if not 0 < n < 64 * 1024:
            raise OSError('no calibration stored (length %d)' % n)
        total = n + 4
        data = bytearray()
        while len(data) < total:
            p = len(data) // PAGE
            data[PAGE * p:] = page(p, min(PAGE, total - PAGE * p))
        raw = json.loads(data[4:total].decode('ascii'))
    except ValueError as e:
        raise OSError('calibration unreadable: %s' % e)
    finally:
        _k32.CloseHandle(ev)
        _k32.CloseHandle(h)
    return {k: (v['value'] if isinstance(v, dict) and 'value' in v else v) for k, v in raw.items()}


_cache = {}


def calibs():
    """[calibration] of the plugged-in 1st-gen units; each unit is read once per plug-in (by its HID
    path). Failures are returned as {'error': text} so the caller can say so, and are retried."""
    out, live = [], set(device_paths())
    for p in list(_cache):
        if p not in live:
            del _cache[p]
    for p in live:
        if p not in _cache:
            try:
                c = read_calib(p)
                c.setdefault('serial', 'LKG-' + p.split('#')[2].replace('&', '')[:12])
                _cache[p] = c
            except OSError as e:
                out.append({'error': str(e)})
                continue
        out.append(_cache[p])
    return out


if __name__ == '__main__':
    for c in calibs():
        print({k: v for k, v in c.items() if k != 'serial'} if 'error' not in c else c)

"""Windows process loopback, PCM16 stereo. Never open an input or system mix.

The virtual device includes the selected process tree regardless of render
endpoint. The session enumerators below are only used to populate the picker.
See https://learn.microsoft.com/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/
"""
from contextlib import contextmanager, ExitStack, suppress
import ctypes as ct
from ctypes import byref, c_int32 as HRESULT, c_uint32 as DWORD, c_void_p as PTR
import os
import re
import struct
import sys
import threading
import time
from uuid import UUID

from ..core import Problem, require

RATE = 48000
CHANNELS = 2
_FRAME = 2 * CHANNELS
_WINFUNCTYPE = getattr(ct, "WINFUNCTYPE", ct.CFUNCTYPE)
_UNAVAILABLE = "应用内录需要 Windows 版本号 20348 或更高的 64 位系统"
_GONE = "应用已退出或重启，请刷新后重新选择"


def _supported():
    require(sys.platform == "win32" and ct.sizeof(PTR) == 8 and
            sys.getwindowsversion().build >= 20348, _UNAVAILABLE)


def _ok(hr):
    if hr < 0:
        raise Problem(f"Windows 音频服务无法完成应用内录（0x{hr & 0xffffffff:08X}），请检查播放设备和应用")


@contextmanager
def _com():
    _supported()
    ole = ct.windll.ole32
    _ok(ole.CoInitializeEx(None, 0))  # COINIT_MULTITHREADED
    try:
        yield ole
    finally:
        ole.CoUninitialize()


def _guid(text):
    return (ct.c_ubyte * 16).from_buffer_copy(UUID(text).bytes_le)


def _method(obj, slot, *argtypes):
    # vtable slots follow mmdeviceapi.h, audiopolicy.h and audioclient.h.
    address = ct.cast(obj, ct.POINTER(ct.POINTER(PTR)))[0][slot]
    return _WINFUNCTYPE(HRESULT, PTR, *argtypes)(address)


def _call(obj, slot, *args):
    types = [DWORD if isinstance(arg, int) else PTR for arg in args]
    _ok(_method(obj, slot, *types)(obj, *args))


def _release(obj):
    if obj:
        _method(obj, 2)(obj)


def _take(stack, obj, slot, *args):
    """Acquire an interface returned through the last COM out parameter."""
    output = PTR()
    _call(obj, slot, *args, byref(output))
    require(output, "无法取得 Windows 音频接口")
    stack.callback(_release, output)
    return output


def _items(collection):
    size = DWORD()
    _call(collection, 3, byref(size))  # GetCount
    return range(size.value)


def _sessions(ole, playing):
    with ExitStack() as stack:
        enum = PTR()
        _ok(ole.CoCreateInstance(_guid("bcde0395-e52f-467c-8e3d-c4579291692e"), None, 1,
                                 _guid("a95664d2-9614-4f35-a746-de8db63617e6"), byref(enum)))
        stack.callback(_release, enum)
        devices = _take(stack, enum, 3, 0, 1)  # EnumAudioEndpoints(eRender, ACTIVE)
        for i in _items(devices):
            # Endpoints and sessions may disappear during enumeration.
            with suppress(Problem), ExitStack() as device:
                endpoint = _take(device, devices, 4, i)
                manager = _take(device, endpoint, 3,
                                _guid("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f"), 23, None)
                sessions = _take(device, manager, 5)  # GetSessionEnumerator
                for j in _items(sessions):
                    with suppress(Problem), ExitStack() as session:
                        control = _take(session, sessions, 4, j)
                        state, pid = DWORD(), DWORD()
                        _call(control, 3, byref(state))
                        if state.value == 2:  # Expired
                            continue
                        control2 = _take(session, control, 0,
                                         _guid("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d"))
                        _call(control2, 14, byref(pid))  # GetProcessId
                        if pid.value:
                            playing[pid.value] = bool(state.value) or playing.get(pid.value, False)


def _windows():
    user = ct.windll.user32
    pids = set()

    @_WINFUNCTYPE(HRESULT, PTR, PTR)
    def visit(hwnd, _):
        if user.IsWindowVisible(PTR(hwnd)):
            pid = DWORD()
            user.GetWindowThreadProcessId(PTR(hwnd), byref(pid))
            if pid.value:
                pids.add(pid.value)
        return 1

    user.EnumWindows(visit, 0)
    return pids


def _alive(handle):
    require(ct.windll.kernel32.WaitForSingleObject(handle, 0) == 258, _GONE)  # WAIT_TIMEOUT


@contextmanager
def _process(pid):
    kernel = ct.windll.kernel32
    kernel.OpenProcess.restype = PTR
    handle = PTR(kernel.OpenProcess(0x101000, False, DWORD(pid)))  # SYNCHRONIZE, QUERY_LIMITED
    require(handle, "无法访问所选应用，请刷新并重新选择普通权限的播放应用")
    try:
        created, exited, system, user = (ct.c_uint64() for _ in range(4))
        require(kernel.GetProcessTimes(handle, byref(created), byref(exited),
                                       byref(system), byref(user)), _GONE)
        _alive(handle)
        yield handle, f"{pid}:{created.value}"
    finally:
        kernel.CloseHandle(handle)


def targets():
    """Show executable names, not private paths, document titles or URLs."""
    with _com() as ole:
        sessions = {}
        with suppress(Problem):
            _sessions(ole, sessions)
        result = []
        for pid in (_windows() | set(sessions)) - {os.getpid()}:
            with suppress(Problem), _process(pid) as (handle, identity):
                path = ct.create_unicode_buffer(32768)
                size = DWORD(len(path))
                if ct.windll.kernel32.QueryFullProcessImageNameW(handle, 0, path, byref(size)):
                    name = os.path.basename(path.value)
                    active = sessions.get(pid, False)
                    prefix = "正在播放 · " if active else ""
                    result.append((not active, name.lower(), pid, {
                        "id": identity, "label": f"{prefix}{name}（PID {pid}）"}))
        return [item[-1] for item in sorted(result)]


# IActivateAudioInterfaceCompletionHandler. Its callbacks can run on a Windows
# worker even after cancellation. Keep each instance until COM's final Release.
_handlers = {}
_lock = threading.Lock()
_iids = {bytes(_guid(i)) for i in (
    "00000000-0000-0000-c000-000000000046",  # IUnknown
    "94ea2b94-e9cc-49e0-c0ff-ee64ca8f5b90",  # IAgileObject
    "41d949ab-9862-444a-80f6-c261334da5eb",  # completion handler
)}


@_WINFUNCTYPE(DWORD, PTR)
def _add_ref(this):
    with _lock:
        handler = _handlers[this]
        handler.refs += 1
        return handler.refs


@_WINFUNCTYPE(DWORD, PTR)
def _drop_ref(this):
    with _lock:
        handler = _handlers[this]
        handler.refs -= 1
        if not handler.refs:
            del _handlers[this]
        return handler.refs


@_WINFUNCTYPE(HRESULT, PTR, PTR, ct.POINTER(PTR))
def _query(this, iid, out):
    if ct.string_at(iid, 16) not in _iids:
        out[0] = None
        return -2147467262  # E_NOINTERFACE
    _add_ref(this)
    out[0] = this
    return 0


@_WINFUNCTYPE(HRESULT, PTR, PTR)
def _complete(this, operation):
    _handlers[this].done.set()
    return 0


_vtable = (PTR * 4)(*(ct.cast(fn, PTR) for fn in (_query, _add_ref, _drop_ref, _complete)))


class _Handler(ct.Structure):
    _fields_ = [("vtable", PTR)]


class _Variant(ct.Structure):
    # PROPVARIANT with VT_BLOB, including the pointer alignment on Windows x64.
    _fields_ = [("vt", ct.c_uint16), ("reserved", ct.c_uint16 * 3),
                ("size", DWORD), ("data", PTR)]


def _activate(stack, pid, stop):
    # AUDIOCLIENT_ACTIVATION_PARAMS: PROCESS_LOOPBACK, pid, INCLUDE_TARGET_PROCESS_TREE.
    params = (DWORD * 3)(1, pid, 0)
    variant = _Variant(vt=65, size=ct.sizeof(params), data=ct.addressof(params))
    handler = _Handler(ct.addressof(_vtable))
    handler.done = threading.Event()
    handler.refs = 1
    address = ct.addressof(handler)
    with _lock:
        _handlers[address] = handler
    operation = PTR()
    try:
        _ok(ct.windll.mmdevapi.ActivateAudioInterfaceAsync(
            r"VAD\Process_Loopback", _guid("1cb9ad4c-dbfa-4c32-b178-c2f568a703b2"),
            byref(variant), byref(handler), byref(operation)))
        deadline = time.monotonic() + 10
        while not handler.done.wait(.05):
            if stop.is_set():
                return None
            require(time.monotonic() < deadline, "等待 Windows 应用内录超时，请重试")
        status = HRESULT()
        client = _take(stack, operation, 3, byref(status))  # GetActivateResult
        _ok(status.value)
        return client
    finally:
        _release(operation)
        _drop_ref(address)


def _read(reader, handle, stop, on_data, on_gap=None):
    get = _method(reader, 3, PTR, PTR, PTR, PTR, PTR)
    release = _method(reader, 4, DWORD)
    data, frames, flags = PTR(), DWORD(), DWORD()
    first = True
    while not stop.is_set():
        _alive(handle)
        status = get(reader, byref(data), byref(frames), byref(flags), None, None)
        _ok(status)
        # Some virtual devices leave frames unchanged on AUDCLNT_S_BUFFER_EMPTY.
        # Only S_OK hands us a packet; never re-read an already released buffer.
        if status != 0 or not frames.value:
            stop.wait(.01)
            continue
        try:
            length = frames.value * _FRAME
            if flags.value & 2:  # AUDCLNT_BUFFERFLAGS_SILENT
                block = bytes(length)
            else:
                require(data, "Windows 返回空音频帧")
                block = ct.string_at(data, length)
        finally:
            _ok(release(reader, frames))
        # DATA_DISCONTINUITY may be set on the first packet at activation.
        if not first and flags.value & 1:
            require(on_gap, "Windows 报告录音中断，请检查已录制的声音")
            on_gap()
        first = False
        on_data(block)


def capture(target_id, stop, on_data, *, on_start=None, on_gap=None):
    """Block on an MTA worker; keep the original process handle until Stop."""
    _supported()
    require(isinstance(target_id, str) and re.fullmatch(r"[1-9][0-9]{0,9}:[0-9]{1,20}", target_id),
            "请选择播放应用")
    pid = int(target_id.split(":")[0])
    require(pid < 2**32 and pid != os.getpid(), "请选择外部播放应用")
    if stop.is_set():
        return
    with _com(), _process(pid) as (handle, identity), ExitStack() as stack:
        require(target_id == identity, _GONE)
        client = _activate(stack, pid, stop)
        if stop.is_set() or client is None:
            return
        # WAVEFORMATEX PCM16. Shared, LOOPBACK | AUTOCONVERTPCM, 200 ms buffer.
        fmt = struct.pack("<HHIIHHH", 1, CHANNELS, RATE, RATE * _FRAME, _FRAME, 16, 0)
        initialize = _method(client, 3, DWORD, DWORD, ct.c_int64, ct.c_int64, PTR, PTR)
        _ok(initialize(client, 0, 0x80020000, 2_000_000, 0, fmt, None))
        reader = _take(stack, client, 14, _guid("c8adbd64-e71e-48a0-a4de-185c395cd317"))
        _alive(handle)
        _call(client, 10)  # Start
        stack.callback(_call, client, 11)  # Stop before releasing interfaces
        if on_start:
            on_start()
        _read(reader, handle, stop, on_data, on_gap)

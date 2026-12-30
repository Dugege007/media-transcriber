"""Local-first audio and video workspace. Import has no external side effects."""

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile

from ..core import child, digest, lock, require

APP_ID = "media-transcriber"
LEGACY_ID = "tingyu"


def storage_dir(root):
    """Use the established directory on upgrade, without copying private files."""
    current = child(root, "." + APP_ID)
    legacy = "." + LEGACY_ID
    if current.exists() or not (root / legacy).is_dir():
        return current
    return child(root, legacy)


@contextmanager
def library_gate(home):
    """Exclude maintenance during CLI writes and worker startup, even across settings roots.

    Use a handle outside the library so Windows can recycle the folder while
    the guard remains held. The running server also holds its worker file lock.
    """
    key = digest(os.fsencode(os.path.normcase(home.resolve())))
    if os.name != "nt":
        with lock(child(Path(tempfile.gettempdir()), f"media-transcriber-{os.getuid()}-{key}")):
            yield
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateEventW
    create.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    create.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    ctypes.set_last_error(0)
    guard = create(None, True, False, "Global\\MediaTranscriber-" + key)
    error = ctypes.get_last_error()
    try:
        require(guard and error != 183, "资料库正在写入或维护，无法独占，请稍后再试")
        yield
    finally:
        if guard:
            kernel.CloseHandle(guard)

import os
from contextlib import contextmanager


@contextmanager
def ollama_slot():
    """Serialize requests across the local Django threads and processes."""
    if os.name != "nt":
        import fcntl
        from pathlib import Path
        from tempfile import gettempdir

        with (Path(gettempdir()) / f"ai-recruiter-ollama-{os.getuid()}.lock").open("a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
        return

    from ctypes import WinDLL, WinError, wintypes

    kernel = WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateMutexW(None, False, r"Local\AIRecruiterOllama")
    if not handle:
        raise WinError()
    try:
        # An abandoned mutex is also acquired by this process.
        if kernel.WaitForSingleObject(handle, 0xFFFFFFFF) not in (0, 0x80):
            raise WinError()
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)

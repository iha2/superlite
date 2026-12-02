"""Raw terminal input for the watch panel, on POSIX (termios) and Windows (kernel32).

Both backends hand the caller the same byte stream (VT escape sequences for
keys, UTF-8 for text), so line_editor needs no per-OS branch. termios and
ctypes are imported lazily inside each backend so this module imports on
every OS. The kernel32 object is injectable for tests.
"""
import os
import signal
import sys

STD_INPUT_HANDLE = -10
STD_OUTPUT_HANDLE = -11
ENABLE_PROCESSED_INPUT = 0x0001
ENABLE_LINE_INPUT = 0x0002
ENABLE_ECHO_INPUT = 0x0004
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
ENABLE_VIRTUAL_TERMINAL_INPUT = 0x0200
_READ_CHARS = 1024


def _is_windows():
    return sys.platform == "win32"


def watches_resize():
    """True when SIGWINCH exists; otherwise the caller polls the size."""
    return hasattr(signal, "SIGWINCH")


def _real_kernel32():
    import ctypes
    k = ctypes.windll.kernel32
    k.GetStdHandle.restype = ctypes.c_void_p
    k.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k.ReadConsoleW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
                               ctypes.c_void_p, ctypes.c_void_p]
    return k


def _console_mode(k, handle):
    """The console mode of handle, or None when it is not a console."""
    import ctypes
    mode = ctypes.c_uint32()
    if not k.GetConsoleMode(handle, ctypes.byref(mode)):
        return None
    return mode.value


def _isatty(f):
    try:
        return bool(f.isatty())
    except (AttributeError, ValueError, OSError):
        return False


def enable_vt(stdout, kernel32=None):
    """Turn on VT output processing on a Windows console; False if it fails.

    A no-op returning True on POSIX, where terminals already speak VT.
    """
    if kernel32 is None and not _is_windows():
        return True
    k = kernel32 or _real_kernel32()
    handle = k.GetStdHandle(STD_OUTPUT_HANDLE)
    mode = _console_mode(k, handle)
    if mode is None:
        return False
    if mode & ENABLE_VIRTUAL_TERMINAL_PROCESSING:
        return True
    return bool(k.SetConsoleMode(handle, mode | ENABLE_VIRTUAL_TERMINAL_PROCESSING))


def supported(stdin, stdout, kernel32=None):
    """True when both streams are real terminals that can host the panel."""
    if os.environ.get("TERM", "") == "dumb":
        return False
    if not (_isatty(stdin) and _isatty(stdout)):
        return False
    if kernel32 is not None or _is_windows():
        k = kernel32 or _real_kernel32()
        for std in (STD_INPUT_HANDLE, STD_OUTPUT_HANDLE):
            if _console_mode(k, k.GetStdHandle(std)) is None:
                return False
        handle = k.GetStdHandle(STD_OUTPUT_HANDLE)
        mode = _console_mode(k, handle)
        try:
            return enable_vt(stdout, k)
        finally:
            if mode is not None:
                k.SetConsoleMode(handle, mode)
    if not os.environ.get("TERM"):
        return False
    try:
        import termios
        termios.tcgetattr(stdin.fileno())
    except (ImportError, OSError, ValueError, AttributeError):
        return False
    return True


class VTOutput:
    """Enable VT output for a panel and restore the original console mode."""

    def __init__(self, stdout, kernel32=None):
        self.stdout = stdout
        self.k = kernel32 or (_real_kernel32() if _is_windows() else None)
        self.handle = self.k.GetStdHandle(STD_OUTPUT_HANDLE) if self.k else None
        self.saved = None

    def __enter__(self):
        if self.k:
            self.saved = _console_mode(self.k, self.handle)
        entered = False
        try:
            enabled = enable_vt(self.stdout, self.k) if self.k else enable_vt(self.stdout)
            if enabled is False:
                raise OSError("cannot enable VT output")
            entered = True
        finally:
            if not entered:
                self.__exit__()
        return self

    def __exit__(self, *exc):
        if self.k and self.saved is not None:
            self.k.SetConsoleMode(self.handle, self.saved)
            self.saved = None
        return False


class _PosixBackend:
    def __init__(self, stdin):
        self.fd = stdin.fileno()
        self.saved = None

    def enter(self):
        import termios
        self.saved = termios.tcgetattr(self.fd)
        mode = termios.tcgetattr(self.fd)
        mode[0] &= ~(termios.BRKINT | termios.ICRNL | termios.INPCK
                     | termios.ISTRIP | termios.IXON)
        mode[2] = (mode[2] & ~(termios.CSIZE | termios.PARENB)) | termios.CS8
        mode[3] &= ~(termios.ECHO | termios.ICANON | termios.IEXTEN | termios.ISIG)
        mode[6][termios.VMIN] = 1
        mode[6][termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSAFLUSH, mode)

    def exit(self):
        if self.saved is not None:
            import termios
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.saved)
            self.saved = None

    def read(self):
        try:
            return os.read(self.fd, _READ_CHARS)
        except OSError:
            return b""


class _WindowsBackend:
    def __init__(self, kernel32):
        self.k = kernel32 or _real_kernel32()
        self.handle = self.k.GetStdHandle(STD_INPUT_HANDLE)
        self.saved = None
        self.high = ""  # a high surrogate waiting for its pair

    def enter(self):
        mode = _console_mode(self.k, self.handle)
        if mode is None:
            raise OSError("stdin is not a console")
        self.saved = mode
        raw = mode & ~(ENABLE_LINE_INPUT | ENABLE_ECHO_INPUT | ENABLE_PROCESSED_INPUT)
        raw |= ENABLE_VIRTUAL_TERMINAL_INPUT
        if not self.k.SetConsoleMode(self.handle, raw):
            self.saved = None
            raise OSError("SetConsoleMode failed")

    def exit(self):
        if self.saved is not None:
            self.k.SetConsoleMode(self.handle, self.saved)
            self.saved = None

    def read(self):
        import ctypes
        while True:
            buf = ctypes.create_unicode_buffer(_READ_CHARS)
            got = ctypes.c_uint32()
            if not self.k.ReadConsoleW(self.handle, buf, _READ_CHARS,
                                       ctypes.byref(got), None) or not got.value:
                return b""
            text = self.high + buf[:got.value]
            self.high = ""
            if text and "\ud800" <= text[-1] <= "\udbff":
                self.high, text = text[-1], text[:-1]
            if not text:  # only a held surrogate: b"" would read as EOF
                continue
            text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
            return text.encode("utf-8")


class RawInput:
    """Context manager: raw key input on enter, the saved mode back on exit."""

    def __init__(self, stdin, kernel32=None):
        if kernel32 is not None or _is_windows():
            self._b = _WindowsBackend(kernel32)
        else:
            self._b = _PosixBackend(stdin)
        self._closed = False

    def __enter__(self):
        entered = False
        try:
            self._b.enter()
            entered = True
            return self
        finally:
            if not entered:
                self.__exit__()

    def __exit__(self, *exc):
        self._closed = True
        self._b.exit()
        return False

    def close(self):
        self._closed = True

    def read(self):
        """Block for input; b"" on EOF or once closed."""
        if self._closed:
            return b""
        return self._b.read()

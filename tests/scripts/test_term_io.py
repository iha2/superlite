import io
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "skills", "swarm", "scripts"))

import term_io  # noqa: E402

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="needs a pty")


class FakeKernel32:
    """Records SetConsoleMode flags; modes hold per handle."""

    IN, OUT = 101, 102

    def __init__(self, in_mode=0x01F7, out_mode=0x0003, console=True, reads=()):
        self.modes = {self.IN: in_mode, self.OUT: out_mode}
        self.console = console
        self.sets = []
        self.reads = list(reads)

    def GetStdHandle(self, which):
        return self.IN if which == -10 else self.OUT

    def GetConsoleMode(self, handle, ref):
        if not self.console:
            return 0
        ref._obj.value = self.modes[handle]
        return 1

    def SetConsoleMode(self, handle, mode):
        self.sets.append((handle, mode))
        self.modes[handle] = mode
        return 1

    def ReadConsoleW(self, handle, buf, n, ref, _reserved):
        text = self.reads.pop(0) if self.reads else ""
        buf.value = text
        ref._obj.value = len(text)
        return 1


class Tty:
    def __init__(self, fd):
        self.fd = fd

    def fileno(self):
        return self.fd

    def isatty(self):
        return True


@pytest.fixture
def pty_pair():
    import pty
    master, slave = pty.openpty()
    yield master, slave
    os.close(master)
    os.close(slave)


def _modes(fd):
    """tcgetattr minus PENDIN, a kernel-owned lflag bit that flips on a mode change."""
    import termios
    m = termios.tcgetattr(fd)
    m[3] &= ~getattr(termios, "PENDIN", 0)
    return m


@posix_only
def test_posix_raw_roundtrip(pty_pair):
    import termios
    _, slave = pty_pair
    _modes_before = _modes(slave)
    with term_io.RawInput(Tty(slave)):
        inside = termios.tcgetattr(slave)
        assert inside != _modes_before
        assert not inside[3] & (termios.ICANON | termios.ECHO | termios.ISIG)
        assert not inside[0] & termios.ICRNL
    assert _modes(slave) == _modes_before
    with pytest.raises(RuntimeError):
        with term_io.RawInput(Tty(slave)):
            assert _modes(slave) != _modes_before
            raise RuntimeError("boom")
    assert _modes(slave) == _modes_before


@posix_only
def test_posix_read_bytes(pty_pair):
    master, slave = pty_pair
    with term_io.RawInput(Tty(slave)) as raw:
        os.write(master, b"\x03\x1b[D\r")
        got = b""
        while len(got) < 5:
            got += raw.read()
        assert got == b"\x03\x1b[D\r"


@posix_only
def test_posix_read_eof_and_close(pty_pair):
    _, slave = pty_pair
    with term_io.RawInput(Tty(slave)) as raw:
        raw.close()
        assert raw.read() == b""
    r, w = os.pipe()
    os.close(w)
    try:
        assert term_io._PosixBackend(Tty(r)).read() == b""
    finally:
        os.close(r)


@posix_only
def test_supported_matrix(pty_pair, monkeypatch):
    _, slave = pty_pair
    tty = Tty(slave)
    monkeypatch.setenv("TERM", "xterm-256color")
    assert term_io.supported(tty, tty) is True
    assert term_io.supported(io.StringIO(), tty) is False
    assert term_io.supported(tty, io.StringIO()) is False
    monkeypatch.setenv("TERM", "dumb")
    assert term_io.supported(tty, tty) is False
    monkeypatch.delenv("TERM")
    assert term_io.supported(tty, tty) is False


def test_supported_windows_matrix(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    tty = Tty(0)
    assert term_io.supported(tty, tty, kernel32=FakeKernel32()) is True
    assert term_io.supported(tty, tty, kernel32=FakeKernel32(console=False)) is False
    monkeypatch.setenv("TERM", "dumb")
    assert term_io.supported(tty, tty, kernel32=FakeKernel32()) is False
    monkeypatch.delenv("TERM")  # TERM is not required on Windows
    assert term_io.supported(tty, tty, kernel32=FakeKernel32()) is True
    assert term_io.supported(io.StringIO(), tty, kernel32=FakeKernel32()) is False


def test_windows_backend_with_fake_kernel32():
    k = FakeKernel32()
    assert term_io.enable_vt(None, kernel32=k) is True
    assert k.modes[k.OUT] == 0x0003 | 0x0004
    with term_io.RawInput(None, kernel32=k):
        mode = k.modes[k.IN]
        assert mode & 0x0200
        assert not mode & (0x0001 | 0x0002 | 0x0004)
    assert k.modes[k.IN] == 0x01F7


def test_windows_restores_after_exception():
    k = FakeKernel32()
    with pytest.raises(RuntimeError):
        with term_io.RawInput(None, kernel32=k):
            raise RuntimeError("boom")
    assert k.modes[k.IN] == 0x01F7


def test_windows_read_utf8():
    k = FakeKernel32(reads=["é\x1b[D"])
    with term_io.RawInput(None, kernel32=k) as raw:
        assert raw.read() == b"\xc3\xa9\x1b[D"


def test_windows_read_keeps_characters_after_nul():
    k = FakeKernel32(reads=["a\x00b"])
    with term_io.RawInput(None, kernel32=k) as raw:
        assert raw.read() == b"a\x00b"


def test_windows_read_eof_and_surrogate_pairs():
    k = FakeKernel32(reads=["\ud83d", "\ude00x", ""])
    with term_io.RawInput(None, kernel32=k) as raw:
        # a lone high surrogate is held back, not reported as EOF
        assert raw.read() == "\U0001F600x".encode()
        assert raw.read() == b""


def test_watches_resize_matches_signal():
    import signal
    assert term_io.watches_resize() is hasattr(signal, "SIGWINCH")


def test_module_imports_without_termios(monkeypatch):
    monkeypatch.setitem(sys.modules, "termios", None)
    import importlib
    importlib.reload(term_io)


@pytest.mark.skipif(sys.platform != "win32" or not sys.stdin.isatty(),
                    reason="needs a real Windows console")
def test_real_console_roundtrip():
    k = term_io._real_kernel32()
    handle = k.GetStdHandle(term_io.STD_INPUT_HANDLE)
    before = term_io._console_mode(k, handle)
    with term_io.RawInput(sys.stdin):
        assert term_io._console_mode(k, handle) & term_io.ENABLE_VIRTUAL_TERMINAL_INPUT
    assert term_io._console_mode(k, handle) == before

"""ANSI scroll-region screen: feed above, pinned panel, input line below."""
import threading

import terminal_text

ESC = "\x1b"


class Screen:
    def __init__(self, out, size, rows):
        self.out = out
        self.size = size
        self.rows = rows
        self.lock = threading.RLock()
        self._layout = None  # (cols, total, P) last painted
        self._bottom = 1
        self._buf = ""
        self._cur = 0
        self._editing = False
        self._closed = False

    def _write(self, s):
        with self.lock:
            if self._closed:
                return
            self.out.write(s)
            self.out.flush()

    def _compute(self, now):
        cols, total = self.size()
        total = max(total, 8)
        lines = self.rows(now, cols, max(2, total - 6))
        p = max(2, min(len(lines), total - 6))
        return cols, total, p, lines

    def _panel(self, bottom, p, lines):
        buf = []
        for i in range(p):
            text = lines[i] if i < len(lines) else ""
            buf.append(f"{ESC}[{bottom + 2 + i};1H{ESC}[K{text}")
        return "".join(buf)

    def _fixed(self, cols, total, bottom, p, lines):
        sep = "─" * max(cols, 1)
        return (f"{ESC}[{bottom + 1};1H{ESC}[K{sep}"
                + self._panel(bottom, p, lines)
                + f"{ESC}[{bottom + p + 2};1H{ESC}[K{sep}")

    def _input(self, cols, total):
        """Repaint the input row (truncated to the width) and park the cursor in it."""
        width = max(cols - 3, 1)
        cur = max(0, min(self._cur, len(self._buf)))
        start = cur
        while start > 0 and terminal_text.width(self._buf[start - 1:cur]) <= width:
            start -= 1
        text = terminal_text.cut(self._buf[start:], width)
        return (f"{ESC}[{total};1H{ESC}[K> {text}"
                f"{ESC}[{total};{3 + terminal_text.width(self._buf[start:cur])}H")

    def _full(self, now, clear):
        cols, total, p, lines = self._compute(now)
        bottom = total - p - 3
        old = self._layout
        s = ""
        old_bottom = min(self._bottom, total)
        if not clear and old is not None and bottom < old_bottom:
            s += f"{ESC}[1;{old_bottom}r{ESC}[{old_bottom};1H" + "\n" * (old_bottom - bottom)
        s += f"{ESC}[1;{bottom}r"
        if clear:
            s += f"{ESC}[2J"
        elif old is not None:
            # stale rows of the old panel may sit inside the new feed or panel
            first = min(self._bottom, bottom) + 1
            s += "".join(f"{ESC}[{r};1H{ESC}[2K" for r in range(first, total + 1))
        self._layout = (cols, total, p)
        self._bottom = bottom
        return s + self._fixed(cols, total, bottom, p, lines) + self._input(cols, total)

    def start(self):
        with self.lock:
            if not self._closed:
                self._start()

    def _start(self):
        self._write(self._full(0.0, True))

    def feed(self, line):
        with self.lock:
            if not self._closed:
                return self._feed(line)

    def _feed(self, line):
        body = "".join(f"\n{part}" for part in str(line).split("\n"))
        self._write(f"{ESC}7{ESC}[{self._bottom};1H{body}{ESC}8")

    def set_input(self, buf, cur):
        with self.lock:
            if not self._closed:
                return self._set_input(buf, cur)

    def _set_input(self, buf, cur):
        self._buf = buf
        self._editing = True
        self._cur = cur
        cols, total = self.size()
        self._write(self._input(cols, max(total, 8)))

    def _tail(self, force=False):
        if not self._buf and not force:
            return ""
        cols, total = self.size()
        return self._input(cols, max(total, 8))

    def redraw(self, now):
        with self.lock:
            if not self._closed:
                return self._redraw(now)

    def _redraw(self, now):
        cols, total, p, lines = self._compute(now)
        if self._layout != (cols, total, p):
            self._write(f"{ESC}7" + self._full(now, False) + f"{ESC}8" + self._tail(force=True))
            return
        self._write(f"{ESC}7" + self._panel(self._bottom, p, lines) + f"{ESC}8" + self._tail())

    def refresh(self, now):
        """Ctrl-L: full clear and repaint."""
        with self.lock:
            if not self._closed:
                self._write(self._full(now, True))

    def close(self):
        with self.lock:
            if not self._closed:
                self._closed = True
                _, total = self.size()
                tail = f"{ESC}[K" if self._editing else ""
                self.out.write(f"{ESC}[r{ESC}[?25h{ESC}[{max(total, 8)};1H{tail}\n")
                self.out.flush()

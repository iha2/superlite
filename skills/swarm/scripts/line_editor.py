"""Raw-mode line editor: feed it terminal bytes, get back actions.

Actions are (name, value) tuples: ("submit", text), ("exit", None) and
("redraw", None). One "redraw" is appended per feed when the buffer or the
cursor changed (or on Ctrl-L), so the caller repaints once per read.
"""
import codecs
import unicodedata


class LineEditor:
    def __init__(self):
        self.buf = ""
        self.cur = 0
        self.history = []
        self._hpos = None  # index into history while browsing, else None
        self._draft = ""
        self._dec = codecs.getincrementaldecoder("utf-8")("replace")
        self._esc = ""  # an escape sequence still waiting for its final byte

    # -- public -----------------------------------------------------------
    def feed(self, data):
        start = (self.buf, self.cur)
        out = []
        forced = False
        chars = self._esc + self._dec.decode(bytes(data))
        self._esc = ""
        i, n = 0, len(chars)
        while i < n:
            ch = chars[i]
            if ch == "\x1b":
                used = self._escape(chars, i)
                if used == 0:  # incomplete: keep for the next feed
                    self._esc = chars[i:]
                    break
                i += used
                continue
            i += 1
            forced = self._key(ch, out) or forced
        if out and out[-1][0] == "exit":
            return out
        if forced or (self.buf, self.cur) != start:
            out.append(("redraw", None))
        return out

    # -- escape sequences -------------------------------------------------
    def _escape(self, s, i):
        """Handle the sequence at s[i]; return chars consumed, 0 if incomplete."""
        n = len(s)
        if i + 1 >= n:
            return 0
        c = s[i + 1]
        if c == "[":
            j = i + 2
            while j < n and "0" <= s[j] <= "?":
                j += 1
            while j < n and " " <= s[j] <= "/":
                j += 1
            if j >= n:
                return 0
            if not "@" <= s[j] <= "~":  # malformed: drop what was read
                return j - i
            self._csi(s[i + 2:j], s[j])
            return j + 1 - i
        if c == "O":
            if i + 2 >= n:
                return 0
            self._csi("", s[i + 2])  # SS3 keys map to the same moves
            return 3
        if c == "b":
            self.cur = self._word_left(self.cur)
        elif c == "f":
            self.cur = self._word_right(self.cur)
        elif c in ("\x7f", "\x08"):
            self._kill(self._word_left(self.cur), self.cur)
        elif c == "d":
            self._kill(self.cur, self._word_right(self.cur))
        elif c == "\x1b":
            return 1  # doubled ESC: drop the first
        return 2

    def _csi(self, params, final):
        ctrl = ";5" in params or ";3" in params
        if final == "D":
            self.cur = self._word_left(self.cur) if ctrl else max(0, self.cur - 1)
        elif final == "C":
            self.cur = (self._word_right(self.cur) if ctrl
                        else min(len(self.buf), self.cur + 1))
        elif final == "A":
            self._history(-1)
        elif final == "B":
            self._history(1)
        elif final == "H" or (final == "~" and params in ("1", "7")):
            self.cur = 0
        elif final == "F" or (final == "~" and params in ("4", "8")):
            self.cur = len(self.buf)
        elif final == "~" and params.split(";")[0] == "3":
            self._kill(self.cur, min(len(self.buf), self.cur + 1))
        # anything else is swallowed

    # -- single keys ------------------------------------------------------
    def _key(self, ch, out):
        """Handle one character. Returns True when a redraw must be forced."""
        o = ord(ch)
        if ch in "\r\n":
            text = self.buf
            self.buf, self.cur = "", 0
            self._hpos = None
            if text.strip():
                if not self.history or self.history[-1] != text:
                    self.history.append(text)
                out.append(("submit", text))
        elif o == 0x03:  # Ctrl-C
            if not self.buf:
                out.append(("exit", None))
            else:
                self.buf, self.cur, self._hpos = "", 0, None
        elif o == 0x04:  # Ctrl-D
            if not self.buf:
                out.append(("exit", None))
            else:
                self._kill(self.cur, min(len(self.buf), self.cur + 1))
        elif o == 0x01:
            self.cur = 0
        elif o == 0x05:
            self.cur = len(self.buf)
        elif o == 0x02:
            self.cur = max(0, self.cur - 1)
        elif o == 0x06:
            self.cur = min(len(self.buf), self.cur + 1)
        elif o == 0x0B:
            self._kill(self.cur, len(self.buf))
        elif o == 0x15:
            self._kill(0, self.cur)
        elif o == 0x17:
            self._kill(self._word_left(self.cur), self.cur)
        elif o in (0x7F, 0x08):
            self._kill(max(0, self.cur - 1), self.cur)
        elif o == 0x10:
            self._history(-1)
        elif o == 0x0E:
            self._history(1)
        elif o == 0x0C:
            return True
        elif o < 0x20 or unicodedata.category(ch) in ("Cc", "Cs"):
            pass  # control bytes are never inserted
        else:
            self.buf = self.buf[:self.cur] + ch + self.buf[self.cur:]
            self.cur += 1
        return False

    # -- helpers ----------------------------------------------------------
    def _kill(self, a, b):
        self.buf = self.buf[:a] + self.buf[b:]
        self.cur = a

    def _word_left(self, p):
        while p > 0 and self.buf[p - 1].isspace():
            p -= 1
        while p > 0 and not self.buf[p - 1].isspace():
            p -= 1
        return p

    def _word_right(self, p):
        n = len(self.buf)
        while p < n and self.buf[p].isspace():
            p += 1
        while p < n and not self.buf[p].isspace():
            p += 1
        return p

    def _history(self, step):
        if not self.history:
            return
        if self._hpos is None:
            if step > 0:
                return
            self._draft = self.buf
            self._hpos = len(self.history)
        pos = self._hpos + step
        if pos < 0:
            return
        if pos >= len(self.history):
            self._hpos = None
            self.buf = self._draft
        else:
            self._hpos = pos
            self.buf = self.history[pos]
        self.cur = len(self.buf)

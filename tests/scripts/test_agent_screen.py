import io
import re
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
from agent_screen import Screen  # noqa: E402


def make(size=(80, 24), n=3):
    out = io.StringIO()
    box = {"size": size}
    s = Screen(out, lambda: box["size"], lambda now, w, m: [f"row{i}" for i in range(n)])
    return s, out, box


def take(out):
    v = out.getvalue()
    out.seek(0)
    out.truncate()
    return v


class FakeTerminal:
    def __init__(self, height):
        self.lines = [""] * height
        self.row = self.col = 0
        self.top, self.bottom = 0, height - 1
        self.saved = (0, 0)

    def write(self, text):
        tokens = re.findall(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b[78]|\n|[^\x1b\n]+", text)
        for token in tokens:
            if token == "\x1b7":
                self.saved = self.row, self.col
            elif token == "\x1b8":
                self.row, self.col = self.saved
            elif token.startswith("\x1b["):
                self._csi(token[2:-1], token[-1])
            elif token == "\n":
                if self.row == self.bottom:
                    del self.lines[self.top]
                    self.lines.insert(self.bottom, "")
                else:
                    self.row += 1
            else:
                line = self.lines[self.row].ljust(self.col)
                self.lines[self.row] = line[:self.col] + token + line[self.col + len(token):]
                self.col += len(token)

    def _csi(self, params, command):
        nums = [int(n) if n else 0 for n in params.split(";")]
        if command == "r":
            self.top, self.bottom = nums[0] - 1, nums[1] - 1
        elif command == "H":
            self.row, self.col = nums[0] - 1, nums[1] - 1
        elif command == "J":
            self.lines = [""] * len(self.lines)
        elif command == "K":
            self.lines[self.row] = "" if nums[0] == 2 else self.lines[self.row][:self.col]

    def flush(self):
        pass


def test_start_sets_region():
    s, out, _ = make()
    s.start()
    assert re.search(r"\x1b\[1;18r", out.getvalue())


def test_feed_keeps_cursor():
    s, out, _ = make()
    s.start()
    take(out)
    s.feed("hello")
    v = out.getvalue()
    assert "hello" in v and v.startswith("\x1b7") and v.endswith("\x1b8")


def test_feed_multiline():
    s, out, _ = make()
    s.start()
    take(out)
    s.feed("a\nb")
    v = take(out)
    assert v.count("\n") == 2 and "\na\nb" in v and v.endswith("\x1b8")


def test_resize_resends_region():
    s, out, box = make()
    s.start()
    s.redraw(0.0)
    take(out)
    s.redraw(1.0)
    assert not re.findall(r"\x1b\[1;\d+r", take(out))
    box["size"] = (100, 30)
    s.redraw(2.0)
    m = re.findall(r"\x1b\[1;(\d+)r", take(out))
    assert m and int(m[0]) > 18


def test_redraw_preserves_cursor():
    s, out, _ = make()
    s.start()
    take(out)
    s.redraw(0.0)
    v = out.getvalue()
    assert v.startswith("\x1b7") and v.endswith("\x1b8")


def test_refresh_repaints_panel():
    s, out, _ = make()
    s.start()
    take(out)
    s.refresh(1.0)
    assert "row0" in take(out)


def test_close_resets_and_shows_cursor():
    s, out, _ = make()
    s.start()
    take(out)
    s.close()
    v = out.getvalue()
    assert "\x1b[r" in v and "\x1b[?25h" in v


def test_threads_safe():
    s, out, _ = make()
    s.start()
    errs = []

    def work():
        try:
            for _ in range(50):
                s.feed("hello")
        except Exception as e:  # pragma: no cover
            errs.append(e)

    ts = [threading.Thread(target=work) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errs
    assert out.getvalue().count("hello") == 200


def test_resize_clears_stale_panel_rows():
    s, out, box = make(n=3)
    s.start()
    take(out)
    old_bottom = s._bottom
    s.rows = lambda now, w, m: [f"row{i}" for i in range(6)]
    box["size"] = (60, 30)
    s.redraw(1.0)
    v = take(out)
    new_bottom = 30 - 6 - 3
    assert f"\x1b[1;{new_bottom}r" in v
    first_draw = v.index("─")
    for r in range(min(old_bottom, new_bottom) + 1, 31):
        pos = v.find(f"\x1b[{r};1H\x1b[2K")
        assert 0 <= pos < first_draw, r
    s.rows = lambda now, w, m: ["only"]
    box["size"] = (60, 30)
    s.redraw(2.0)
    v = take(out)
    nb2 = 30 - 2 - 3
    assert f"\x1b[1;{nb2}r" in v
    for r in range(new_bottom + 1, nb2):
        assert f"\x1b[{r};1H\x1b[2K" in v, r


def test_same_layout_does_not_clear():
    s, out, _ = make()
    s.start()
    take(out)
    s.redraw(1.0)
    assert "\x1b[2K" not in take(out)


def test_input_row_repainted_by_redraw():
    s, out, _ = make()
    s.start()
    s.set_input("hello", 2)
    take(out)
    s.redraw(1.0)
    assert take(out).endswith("\x1b[24;1H\x1b[K> hello\x1b[24;5H")


def test_panel_growth_preserves_newest_feed_line():
    terminal = FakeTerminal(24)
    rows = ["main", "agent"]
    screen = Screen(terminal, lambda: (80, 24), lambda now, w, m: rows)
    screen.start()
    screen.feed("final result")
    rows.append("another agent")
    screen.redraw(1)
    assert "final result" in terminal.lines[screen._bottom - 1]


def test_vertical_growth_parks_cursor_at_empty_prompt():
    terminal = FakeTerminal(24)
    box = {"size": (80, 24)}
    screen = Screen(terminal, lambda: box["size"], lambda now, w, m: ["main", "agent"])
    screen.start()
    terminal.lines.extend([""] * 6)
    box["size"] = (80, 30)
    screen.redraw(1)
    assert terminal.lines[29] == "> "
    assert (terminal.row, terminal.col) == (29, 2)


def test_input_row_truncates_not_wraps():
    s, out, _ = make(size=(20, 24))
    s.start()
    take(out)
    s.set_input("x" * 60, 60)
    v = take(out)
    assert v.count("x") <= 17 and v.endswith("H")


def test_refresh_full_clear_and_close_clears_input():
    s, out, _ = make()
    s.start()
    s.set_input("abc", 3)
    take(out)
    s.refresh(1.0)
    v = take(out)
    assert "\x1b[2J" in v and "> abc" in v
    s.close()
    v = take(out)
    assert v.startswith("\x1b[r") and "\x1b[K" in v


def test_closed_screen_ignores_all_late_writes():
    s, out, box = make()
    s.start()
    s.close()
    reset = out.getvalue()
    box["size"] = (100, 30)
    s.redraw(1)
    s.refresh(1)
    s.feed("late")
    s.set_input("late", 4)
    s.start()
    s._write("late")
    s.close()
    assert out.getvalue() == reset


def test_input_uses_display_cells_for_clipping_and_cursor():
    s, out, _ = make(size=(10, 24))
    s.set_input("ab界e\u0301界xyz", 6)
    v = take(out)
    assert "> ab界e\u0301界" in v
    assert v.endswith("\x1b[24;10H")
    s.set_input("界界界界", 4)
    v = take(out)
    assert "> 界界界" in v and v.endswith("\x1b[24;9H")

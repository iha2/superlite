import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "skills", "swarm", "scripts"))

from line_editor import LineEditor  # noqa: E402


def test_submit_returns_text_and_clears():
    ed = LineEditor()
    assert ed.feed(b"hi\r") == [("submit", "hi")]
    assert ed.buf == "" and ed.cur == 0 and ed.history == ["hi"]


def test_typing_requests_one_redraw():
    ed = LineEditor()
    assert ed.feed(b"abc") == [("redraw", None)]
    assert ed.buf == "abc" and ed.cur == 3


def test_ctrl_c_exit_on_empty_clears_otherwise():
    ed = LineEditor()
    assert ed.feed(b"\x03") == [("exit", None)]
    ed.feed(b"abc")
    assert ed.feed(b"\x03") == [("redraw", None)]
    assert ed.buf == ""


def test_ctrl_d():
    ed = LineEditor()
    assert ed.feed(b"\x04") == [("exit", None)]
    ed.feed(b"abc\x01")
    ed.feed(b"\x04")
    assert ed.buf == "bc"


def test_ctrl_l_redraws():
    assert LineEditor().feed(b"\x0c") == [("redraw", None)]


def test_ctrl_keys_edit():
    ed = LineEditor()
    ed.feed(b"hello world")
    ed.feed(b"\x01")
    assert ed.cur == 0
    ed.feed(b"\x05")
    assert ed.cur == 11
    ed.feed(b"\x02\x02")
    assert ed.cur == 9
    ed.feed(b"\x06")
    assert ed.cur == 10
    ed.feed(b"\x17")
    assert ed.buf == "hello d"
    ed.feed(b"\x01\x0b")
    assert ed.buf == ""
    ed.feed(b"abc\x15")
    assert ed.buf == ""
    ed.feed(b"abc\x7f")
    assert ed.buf == "ab"
    ed.feed(b"\x08")
    assert ed.buf == "a"


def test_u_kills_before_cursor_only():
    ed = LineEditor()
    ed.feed(b"abcd\x1b[D\x1b[D\x15")
    assert ed.buf == "cd" and ed.cur == 0


def test_arrows_home_end_delete():
    ed = LineEditor()
    ed.feed(b"abc\x1b[D\x1b[D")
    assert ed.cur == 1
    ed.feed(b"\x1b[C")
    assert ed.cur == 2
    ed.feed(b"\x1b[H")
    assert ed.cur == 0
    ed.feed(b"\x1b[F")
    assert ed.cur == 3
    ed.feed(b"\x1b[1~")
    assert ed.cur == 0
    ed.feed(b"\x1b[3~")
    assert ed.buf == "bc"
    ed.feed(b"\x1bOF")
    assert ed.cur == 2


def test_word_motion():
    ed = LineEditor()
    ed.feed(b"one two  three")
    ed.feed(b"\x1b[1;5D")
    assert ed.cur == 9
    ed.feed(b"\x1b[1;5D")
    assert ed.cur == 4
    ed.feed(b"\x1b[1;5C")
    assert ed.cur == 7
    ed.feed(b"\x1bb")
    assert ed.cur == 4
    ed.feed(b"\x1bf")
    assert ed.cur == 7


def test_history_up_down_and_draft():
    ed = LineEditor()
    ed.feed(b"one\r")
    ed.feed(b"two\r")
    ed.feed(b"dr")
    ed.feed(b"\x1b[A")
    assert ed.buf == "two"
    ed.feed(b"\x1b[A")
    assert ed.buf == "one"
    ed.feed(b"\x1b[A")
    assert ed.buf == "one"
    ed.feed(b"\x1b[B")
    assert ed.buf == "two"
    ed.feed(b"\x1b[B")
    assert ed.buf == "dr"
    assert ed.cur == 2


def test_history_skips_repeats_and_blanks():
    ed = LineEditor()
    assert ed.feed(b"\r") == []
    ed.feed(b"a\r")
    ed.feed(b"a\r")
    assert ed.history == ["a"]


def test_utf8_whole_and_split_across_feeds():
    ed = LineEditor()
    ed.feed("é".encode())
    assert ed.buf == "é"
    e = "€".encode()
    ed.feed(e[:1])
    assert ed.buf == "é"
    ed.feed(e[1:2])
    assert ed.buf == "é"
    ed.feed(e[2:])
    assert ed.buf == "é€" and ed.cur == 2


def test_escape_sequence_split_across_feeds():
    ed = LineEditor()
    ed.feed(b"abc")
    ed.feed(b"\x1b")
    assert ed.cur == 3
    ed.feed(b"[")
    ed.feed(b"D")
    assert ed.cur == 2 and ed.buf == "abc"


def test_unknown_csi_and_ss3_are_swallowed():
    ed = LineEditor()
    ed.feed(b"ab")
    assert ed.feed(b"\x1b[200~") == []
    assert ed.feed(b"\x1b[?25h") == []
    assert ed.feed(b"\x1bOP") == []
    assert ed.feed(b"\x1b[1;2Z") == []
    assert ed.buf == "ab" and ed.cur == 2


def test_control_bytes_never_inserted():
    ed = LineEditor()
    ed.feed(b"a\x00\x07\x1a\x1cb\x7f\x7fc")
    assert ed.buf == "c"
    ed.feed(b"\x00\x1f")
    assert ed.buf == "c"


def test_insert_in_the_middle():
    ed = LineEditor()
    ed.feed(b"ac\x1b[Db")
    assert ed.buf == "abc" and ed.cur == 2


def test_submit_mid_chunk_then_more_typing():
    ed = LineEditor()
    out = ed.feed(b"hi\rnext")
    assert out == [("submit", "hi"), ("redraw", None)]
    assert ed.buf == "next"

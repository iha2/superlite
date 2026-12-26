"""Terminal input for the runs TUI: raw key sequences, their names, and splitting a read into keys."""

KEY_NAMES = {
    "\x1b[A": "up", "\x1bOA": "up", "\x1b[B": "down", "\x1bOB": "down",
    "\x1b[C": "right", "\x1bOC": "right", "\x1b[D": "left", "\x1bOD": "left",
    "\r": "enter", "\n": "newline", "\x1b": "esc", "\x7f": "backspace", "\x08": "backspace",
    "\x1bOP": "f1", "\x1b[11~": "f1", "\x1b[[A": "f1",
    "\x1b[5~": "pgup", "\x1b[6~": "pgdn", "\x03": "ctrl-c",
    "\t": "tab", "\x1b[Z": "shift-tab",
    "\x1b[H": "home", "\x1bOH": "home", "\x1b[1~": "home", "\x1b[7~": "home",
    "\x1b[F": "end", "\x1bOF": "end", "\x1b[4~": "end", "\x1b[8~": "end",
}


def split_keys(text: str) -> list:
    """Split decoded terminal input into raw key units: one char, or one whole escape sequence."""
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b" and i + 1 < n and text[i + 1] == "[":
            j = i + 2
            while j < n and not "@" <= text[j] <= "~":
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
        elif ch == "\x1b" and i + 2 < n and text[i + 1] == "O":
            out.append(text[i:i + 3])
            i += 3
        else:
            out.append(ch)
            i += 1
    return out


def incomplete(text: str) -> int:
    """Index where a trailing, unfinished escape sequence starts (ESC, ESC [ ..., ESC O), else len(text)."""
    i = text.rfind("\x1b")
    if i < 0:
        return len(text)
    tail = text[i:]
    if tail == "\x1b" or tail == "\x1bO":
        return i
    if tail.startswith("\x1b[") and not any("@" <= c <= "~" for c in tail[2:]):
        return i
    return len(text)

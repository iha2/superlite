"""Safe terminal text and display-cell measurements."""
import re
import unicodedata

_WS = re.compile(r"[\r\n\t]+")
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def clean(v, keep_newlines: bool = False) -> str:
    s = str(v if v is not None else "")
    if keep_newlines:
        s = re.sub(r"\r\n|\r", "\n", s).replace("\t", " ")
        return "\n".join(_CTRL.sub("", ln) for ln in s.split("\n"))
    return _CTRL.sub("", _WS.sub(" ", s))


def cell_width(char: str) -> int:
    if unicodedata.combining(char) or unicodedata.category(char) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def width(text: str) -> int:
    return sum(cell_width(char) for char in text)


def cut(text: str, limit: int) -> str:
    used = 0
    for i, char in enumerate(text):
        used += cell_width(char)
        if used > max(0, limit):
            return text[:i]
    return text

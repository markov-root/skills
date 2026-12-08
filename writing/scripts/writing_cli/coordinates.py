"""Half-open coordinates over exact Unicode text."""

from bisect import bisect_left, bisect_right
from hashlib import sha256


class Coordinates:
    def __init__(self, text: str, line_origin: int = 1):
        self.text = text
        self.line_origin = line_origin
        self.utf8 = [0]
        self.utf16 = [0]
        self.lines = [0]
        for index, char in enumerate(text, 1):
            self.utf8.append(self.utf8[-1] + len(char.encode("utf-8")))
            self.utf16.append(self.utf16[-1] + (2 if ord(char) > 0xFFFF else 1))
            if char == "\n":
                self.lines.append(index)

    def char(self, offset: int, encoding: str) -> int:
        index = {"utf8": self.utf8, "utf16": self.utf16}[encoding]
        char = bisect_left(index, offset)
        if char >= len(index) or index[char] != offset:
            raise ValueError(
                f"{encoding} offset {offset} splits a character or is out of bounds"
            )
        return char

    def line_col(self, offset: int) -> tuple[int, int]:
        line = bisect_right(self.lines, offset) - 1
        return line + self.line_origin, offset - self.lines[line] + 1

    def span(self, start: int, end: int, *, lines: bool = False) -> dict:
        if not 0 <= start <= end <= len(self.text):
            raise ValueError(f"character span {start}:{end} out of bounds")
        span = {"chars": [start, end], "bytes": [self.utf8[start], self.utf8[end]]}
        if lines:
            span["start_line"], span["start_column"] = self.line_col(start)
            span["end_line"], span["end_column"] = self.line_col(end)
        return span

    def receipt(self) -> dict:
        return {
            "sha256": sha256(self.text.encode("utf-8")).hexdigest(),
            "chars": len(self.text),
            "bytes": self.utf8[-1],
        }

"""Markdown structure helpers shared by the page splitter and the strategies.

The file processor splits a page at its fenced code blocks before the
strategies run. These helpers tell which fences belong to a list item, so the
splitter keeps them inside the list, and track the headings seen so far on a
page, so every part of the page keeps its heading ancestry.
"""

import re
from typing import List, Optional, Tuple

_LIST_MARKER_RE = re.compile(r"^\s*(?:\d+\.|[-*+])\s")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
# An opening fence, on its own line or right after list markers ("- ```bash").
# The info string of a backtick fence holds no backtick, so a line such as
# "```code``` text" is inline code and opens nothing.
_FENCE_OPEN_RE = re.compile(r"^(\s*(?:(?:\d+\.|[-*+])\s+)*)(`{3,}(?=[^`]*$)|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*$")
_FENCE_LINE_RE = re.compile(r"^\s*(?:`{3,}|~{3,})")
_LEADING_BACKTICKS_RE = re.compile(r"^[ \t]*(`{3,})", re.MULTILINE)
_BLANK_START_RE = re.compile(r"\A(?:[ \t]*\n)+")


def _indent_width(prefix: str) -> int:
    return len(prefix.expandtabs(4))


def _leading_width(line: str) -> int:
    return _indent_width(line[:len(line) - len(line.lstrip())])


class FenceTracker:
    """Follow fenced code blocks line by line.

    A closing fence is a bare run of the same character. It is at least as long
    as the opening run, and its indent is at most 3 spaces larger. CommonMark
    counts the 3 spaces from the container, such as a list item. The tracker
    does not know the container, so it counts from the opening fence. A deeper
    ``` line, such as an example inside a YAML description, is code.

    A fence that opens on a list marker line also ends with its list item, at
    the first text that is not indented past the marker.
    """

    def __init__(self):
        self._run: Optional[str] = None
        self._indent = 0
        # The indent of the list marker on the opening line, if there is one.
        self._marker_indent: Optional[int] = None
        # The text after the opening run of the last opened fence.
        self.info = ""

    def feed(self, line: str) -> Optional[str]:
        """Return what ``line`` is: "open", "code", "close", or None for text."""
        if self._run is not None:
            m = _FENCE_CLOSE_RE.match(line)
            if m and m.group(2).startswith(self._run) and _indent_width(m.group(1)) <= self._indent + 3:
                self._run = None
                return "close"
            if self._marker_indent is None or not line.strip() or _leading_width(line) > self._marker_indent:
                return "code"
            self._run = None
        m = _FENCE_OPEN_RE.match(line)
        if m is None:
            return None
        self._indent, self._run, self.info = _indent_width(m.group(1)), m.group(2), m.group(3)
        self._marker_indent = _leading_width(line) if m.group(1).strip() else None
        return "open"


def fence_roles(lines: List[str]) -> List[Optional[str]]:
    """Return what :meth:`FenceTracker.feed` says about each line."""
    fences = FenceTracker()
    return [fences.feed(line) for line in lines]


def fence_mask(lines: List[str]) -> List[bool]:
    """Return a per-line mask that is True inside fenced blocks, fences included.

    A list marker line that opens a fence ("- ```bash") stays False, because it
    also starts the list item.
    """
    return [
        role is not None and not (role == "open" and _LIST_MARKER_RE.match(line))
        for role, line in zip(fence_roles(lines), lines)
    ]


def strip_text(text: str) -> str:
    """Strip ``text``, but keep the indent of a fence on its first line.

    The tracker judges a closing fence by the indent of the opening fence. With
    a plain ``strip()``, a block indented 4 or more spaces never closes.
    """
    text = _BLANK_START_RE.sub("", text).rstrip()
    return text if _FENCE_LINE_RE.match(text) else text.lstrip()


def wrap_in_fence(code: str, language: str = "") -> str:
    """Return ``code`` as a fenced block, with a fence that ``code`` cannot close."""
    longest = max((len(run) for run in _LEADING_BACKTICKS_RE.findall(code)), default=2)
    fence = "`" * (longest + 1)
    return f"{fence}{language}\n{code}\n{fence}"


def list_item_fence_mask(lines: List[str]) -> List[bool]:
    """Return a per-line mask that is True for fenced blocks inside list items.

    A fence belongs to a list item when it opens on a list marker line, or when
    it is indented and a list is open: the last non-blank line before it,
    outside fences, is a list marker line or an indented continuation of one.
    The mask covers the opening fence, the code, and the closing fence.
    Top-level fences, and indented fences outside a list, are left False.
    """
    mask = [False] * len(lines)
    list_open = False
    for i, (line, role) in enumerate(zip(lines, fence_roles(lines))):
        if role in ("code", "close"):
            mask[i] = mask[i - 1]
            continue
        if _LIST_MARKER_RE.match(line):
            list_open = True
        elif line.strip() and line[:1] not in (" ", "\t"):
            list_open = False
        mask[i] = role == "open" and list_open
    return mask


def has_fence_outside_list_items(text: str) -> bool:
    """True when ``text`` has a fenced block that is not inside a list item."""
    lines = text.split("\n")
    return any(
        role == "open" and not in_item
        for role, in_item in zip(fence_roles(lines), list_item_fence_mask(lines))
    )


class HeadingTracker:
    """Track the headings in effect while reading a page, part by part.

    ``stack`` holds the ancestry as (level, title) pairs. The fence state
    carries over from one part to the next, so the lines of a fence that
    reaches the tracker in several parts are not headings.
    """

    def __init__(self, stack: Optional[List[Tuple[int, str]]] = None):
        self.stack: List[Tuple[int, str]] = stack if stack is not None else []
        self._fences = FenceTracker()

    def feed(self, text: str) -> None:
        """Push the headings of ``text`` onto the stack, outside fences.

        A heading pops every heading of the same or a deeper level first, so
        the stack holds the ancestry in effect after ``text``.
        """
        for line in text.split("\n"):
            if self._fences.feed(line) is not None:
                continue
            m = _HEADING_RE.match(line.strip())
            if not m:
                continue
            level = len(m.group(1))
            while self.stack and self.stack[-1][0] >= level:
                self.stack.pop()
            self.stack.append((level, m.group(2).strip()))


# A full-stop sentence that introduces a list, table or code block right after it.
_FOLLOWING_LEAD_IN_RE = re.compile(
    r"(?:\bthe\s+following\b"
    r"|\bfollowing\s+(?:steps?|items?|options?|parameters?|fields?|examples?|commands?|"
    r"table|list|configuration|yaml|manifest|settings?|values?|prerequisites?|"
    r"requirements?|rules?|codes?|metrics?|alerts?)\b"
    r"|\b(?:shown|listed|described|defined|configured|given|detailed|outlined)\s+below\b"
    r"|\bbelow\.$)",
    re.IGNORECASE,
)


def lead_in_line(text: str) -> Optional[str]:
    """Return the sentence that introduces what follows ``text``, or None.

    It is the last non-blank line of ``text`` when that line is not a
    heading, a fence or a table row and either:

    - ends with a colon, such as ``Prerequisites:`` or ``Run this command:``; or
    - ends with a full stop and names what follows, such as
      ``The following prerequisites are required.`` or ``See the example below.``.
    """
    for line in reversed(text.split("\n")):
        stripped = line.strip()
        if not stripped:
            continue
        if _HEADING_RE.match(stripped) or _FENCE_LINE_RE.match(line) or stripped.startswith("|"):
            return None
        if stripped.endswith(":"):
            return stripped
        if stripped.endswith(".") and _FOLLOWING_LEAD_IN_RE.search(stripped):
            return stripped
        return None
    return None


def is_lead_in_only(text: str) -> bool:
    """True when ``text`` contains only a single lead-in line and no headings or other text."""
    non_blank = [line.strip() for line in text.split("\n") if line.strip()]
    return len(non_blank) == 1 and lead_in_line(non_blank[0]) is not None


def is_heading_and_lead_in_only(text: str) -> bool:
    """True when ``text`` has only heading lines followed by a single lead-in line."""
    non_blank = [line.strip() for line in text.split("\n") if line.strip()]
    if len(non_blank) < 2:
        return False
    return (
        all(_HEADING_RE.match(line) for line in non_blank[:-1])
        and lead_in_line(non_blank[-1]) is not None
    )


def update_heading_stack(heading_stack: List[Tuple[int, str]], text: str) -> None:
    """Push the headings of ``text`` onto ``heading_stack``, outside fences."""
    HeadingTracker(heading_stack).feed(text)

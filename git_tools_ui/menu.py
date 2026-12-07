"""Small curses-backed menu helpers with plain input fallbacks."""

from __future__ import annotations

import shutil
import sys
import textwrap
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeVar

try:
    import curses
except ImportError:
    curses = None


T = TypeVar("T")

COLOR_NORMAL = 1

BACK_KEYS = {127, 8, 27, ord("q"), ord("Q")}
if curses is not None:
    BACK_KEYS.add(curses.KEY_BACKSPACE)
ACCESS_TAGS = ("[read]", "[write]", "[read-write]", "[local]")


@dataclass(frozen=True)
class MenuSeparator:
    """A blank, non-selectable row between groups of menu actions."""


@dataclass(frozen=True)
class MenuInfo:
    """A non-selectable informational row displayed inside a menu."""

    text: str


def _is_selectable(item: object) -> bool:
    return isinstance(item, tuple) and len(item) == 2


def _selectable_indexes(items: Sequence[object]) -> list[int]:
    return [index for index, item in enumerate(items) if _is_selectable(item)]


def _nearest_selectable(
    selectable: Sequence[int],
    current: int,
    direction: int,
) -> int:
    if direction < 0:
        candidates = [index for index in selectable if index < current]
        return candidates[-1] if candidates else selectable[0]
    candidates = [index for index in selectable if index > current]
    return candidates[0] if candidates else selectable[-1]


def align_access_tags(
    items: Sequence[tuple[str, T] | MenuSeparator | MenuInfo],
) -> list[tuple[str, T] | MenuSeparator | MenuInfo]:
    """Align recognized access tags to one column within the current menu."""
    parsed: dict[int, tuple[str, str, T]] = {}
    widest_label = 0
    for index, item in enumerate(items):
        if not _is_selectable(item):
            continue
        label, value = item
        action_label = label
        for tag in ACCESS_TAGS:
            suffix = f" {tag}"
            if label.endswith(suffix):
                action_label = label[: -len(suffix)].rstrip()
                parsed[index] = (action_label, tag, value)
                break
        widest_label = max(widest_label, len(action_label))

    aligned: list[tuple[str, T] | MenuSeparator | MenuInfo] = []
    for index, item in enumerate(items):
        tagged = parsed.get(index)
        if tagged is None:
            aligned.append(item)
            continue
        action_label, tag, value = tagged
        aligned.append((f"{action_label:<{widest_label}}  {tag}", value))
    return aligned


def select_one(
    title: str,
    items: Sequence[tuple[str, T] | MenuSeparator | MenuInfo],
    *,
    description: str | None = None,
    back_label: str = "Back",
) -> T | None:
    """Return one selected value, or None when the user cancels."""
    aligned_items = align_access_tags(items)
    if not _selectable_indexes(aligned_items):
        return None
    if not _can_use_curses():
        return _fallback_select_one(title, aligned_items, description, back_label)
    try:
        return curses.wrapper(
            _curses_select_one,
            title,
            aligned_items,
            description,
            back_label,
        )
    except (curses.error, KeyboardInterrupt):
        return None


def _can_use_curses() -> bool:
    return curses is not None and sys.stdin.isatty() and sys.stdout.isatty()


def _fallback_select_one(
    title: str,
    items: Sequence[tuple[str, T] | MenuSeparator | MenuInfo],
    description: str | None,
    back_label: str,
) -> T | None:
    print(title)
    if description:
        print(description)
        print("")
    selectable_items: list[tuple[str, T]] = []
    for item in items:
        if isinstance(item, MenuSeparator):
            print("")
        elif isinstance(item, MenuInfo):
            print(item.text)
        else:
            selectable_items.append(item)
            print(f"{len(selectable_items)}. {item[0]}")
    print("")
    print(f"0. {back_label}")
    choice = input(f"Select action [1-{len(selectable_items)}/0]: ").strip().lower()
    if choice in {"0", "q", "quit", "exit", "esc"}:
        return None
    if not choice.isdigit():
        raise RuntimeError("Invalid selection")
    selected_index = int(choice)
    if selected_index < 1 or selected_index > len(selectable_items):
        raise RuntimeError("Invalid selection")
    return selectable_items[selected_index - 1][1]


def _curses_select_one(
    stdscr: curses.window,
    title: str,
    items: list[tuple[str, T] | MenuSeparator | MenuInfo],
    description: str | None,
    back_label: str,
) -> T | None:
    selectable = _selectable_indexes(items)
    cursor = selectable[0]
    while True:
        _draw_menu(
            stdscr,
            title,
            items,
            description,
            cursor,
            selected=None,
            footer=f"Up/Down move  Enter select  Backspace/q/Esc {back_label}",
        )
        key = stdscr.getch()
        if key in BACK_KEYS:
            return None
        if key in {curses.KEY_UP, ord("k"), ord("K")}:
            cursor = _nearest_selectable(selectable, cursor, -1)
        elif key in {curses.KEY_DOWN, ord("j"), ord("J")}:
            cursor = _nearest_selectable(selectable, cursor, 1)
        elif key == curses.KEY_HOME:
            cursor = selectable[0]
        elif key == curses.KEY_END:
            cursor = selectable[-1]
        elif key in {curses.KEY_NPAGE}:
            target = min(cursor + _page_size(stdscr), len(items) - 1)
            cursor = min(selectable, key=lambda index: (abs(index - target), -index))
        elif key in {curses.KEY_PPAGE}:
            target = max(cursor - _page_size(stdscr), 0)
            cursor = min(selectable, key=lambda index: (abs(index - target), index))
        elif key in {10, 13, curses.KEY_ENTER}:
            item = items[cursor]
            assert isinstance(item, tuple)
            return item[1]


def _draw_menu(
    stdscr: curses.window,
    title: str,
    items: list[tuple[str, T] | MenuSeparator | MenuInfo],
    description: str | None,
    cursor: int,
    *,
    selected: set[int] | None,
    footer: str,
) -> None:
    _init_colors()
    stdscr.erase()
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    height, width = stdscr.getmaxyx()
    line = "=" * len(title)
    row = 1
    _add_line(stdscr, row, line, width)
    row += 1
    _add_line(stdscr, row, title, width)
    row += 1
    _add_line(stdscr, row, line, width)
    row += 2
    if description:
        _add_line(stdscr, row, description, width)
        row += 2

    jira_footer_prefixes = (
        "Jira authentication:",
        "Jira user:",
        "Jira automation:",
    )
    footer_info = [
        item.text
        for item in items
        if isinstance(item, MenuInfo)
        and item.text.startswith(jira_footer_prefixes)
    ]
    footer_start = max(
        height - len(footer_info) - 2 if footer_info else height - 2,
        row,
    )
    available_rows = max(footer_start - row, 1)
    start = 0
    if cursor >= available_rows:
        start = cursor - available_rows + 1
    end = min(start + available_rows, len(items))

    for index in range(start, end):
        item = items[index]
        if isinstance(item, MenuSeparator):
            row += 1
            continue
        if isinstance(item, MenuInfo):
            if item.text.startswith(jira_footer_prefixes):
                continue
            _add_line(stdscr, row, f"  {item.text}", width)
            row += 1
            continue
        label, _ = item
        marker = ""
        if selected is not None:
            marker = "[*] " if index in selected else "[ ] "
        prefix = "> " if index == cursor else "  "
        attr = _selected_attr() if index == cursor else _normal_attr()
        _add_line(stdscr, row, f"{prefix}{marker}{label}", width, attr)
        row += 1

    if end < len(items):
        _add_line(stdscr, row, f"  ... {len(items) - end} more", width)

    if footer_info:
        for offset, info in enumerate(footer_info):
            _add_line(stdscr, footer_start + offset, info, width)
    separator_row = footer_start + len(footer_info)
    _add_line(
        stdscr,
        separator_row,
        "-" * min(width - 1, max(len(footer), 1)),
        width,
    )
    _add_line(stdscr, separator_row + 1, footer, width)
    stdscr.refresh()


def _init_colors() -> None:
    if not curses.has_colors():
        return
    try:
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(COLOR_NORMAL, -1, -1)
    except curses.error:
        pass


def _normal_attr() -> int:
    if curses.has_colors():
        try:
            return curses.color_pair(COLOR_NORMAL)
        except curses.error:
            return curses.A_NORMAL
    return curses.A_NORMAL


def _selected_attr() -> int:
    return curses.A_REVERSE


def _add_line(
    stdscr: curses.window,
    row: int,
    text: str,
    width: int,
    attr: int | None = None,
) -> None:
    if row < 0:
        return
    try:
        stdscr.addnstr(row, 0, text, max(width - 1, 0), _normal_attr() if attr is None else attr)
    except curses.error:
        pass


def _page_size(stdscr: curses.window) -> int:
    height, _ = stdscr.getmaxyx()
    return max(height - 8, 1)

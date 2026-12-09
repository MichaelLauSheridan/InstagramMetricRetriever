"""Parse metric values exactly as Instagram displays them.

Statuses:
  recorded     a number was shown (including a genuine 0)
  unavailable  Instagram showed "--" (or similar) instead of a number
  missing      nothing was captured for this metric (stored as NULL, never 0)
  unreadable   something was shown but could not be read (obscured, cropped,
               ambiguous); stored as NULL and flagged for review
"""
from __future__ import annotations

import re
from dataclasses import dataclass

RECORDED = "recorded"
UNAVAILABLE = "unavailable"
MISSING = "missing"
UNREADABLE = "unreadable"
STATUSES = (RECORDED, UNAVAILABLE, MISSING, UNREADABLE)

_UNAVAILABLE_TOKENS = {"--", "-", "—", "–", "——", "n/a", "na", "−−"}
_UNREADABLE_TOKENS = {"?", "??", "unreadable", "obscured", "cropped"}
_SUFFIX = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}

_COUNT_RE = re.compile(r"^(?P<num>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?$")
_SUFFIX_RE = re.compile(r"^(?P<num>\d+(?:[.,]\d{1,2})?)\s*(?P<suf>[kmb])$", re.I)
_PERCENT_RE = re.compile(r"^(?P<cmp>[<>]\s*)?(?P<num>\d{1,3}(?:[.,]\d+)?)\s*%?$")


@dataclass
class ParsedValue:
    display: str | None
    value: float | None
    status: str
    is_rounded: bool = False
    note: str = ""

    @property
    def is_recorded(self) -> bool:
        return self.status == RECORDED and self.value is not None


def _normalize(text: str) -> str:
    text = text.strip().replace(" ", " ").replace(" ", " ")
    return re.sub(r"\s+", " ", text)


def parse_display(text, kind: str = "count") -> ParsedValue:
    """Parse a displayed value such as "5,029", "1.6K", "1.2%" or "--"."""
    if text is None:
        return ParsedValue(None, None, MISSING)
    if isinstance(text, float) and text != text:  # NaN from pandas
        return ParsedValue(None, None, MISSING)
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        raw = repr(text) if isinstance(text, float) else str(text)
        text = raw[:-2] if raw.endswith(".0") else raw
    display = _normalize(str(text))
    if display == "":
        return ParsedValue(None, None, MISSING)
    low = display.lower()
    if low in _UNAVAILABLE_TOKENS:
        return ParsedValue(display, None, UNAVAILABLE)
    if low in _UNREADABLE_TOKENS:
        return ParsedValue(display, None, UNREADABLE, note="marked unreadable")

    if kind == "percent":
        compact = low.replace(" ", "")
        m = _PERCENT_RE.match(compact)
        if not m:
            return ParsedValue(display, None, UNREADABLE, note="not a percentage")
        value = float(m.group("num").replace(",", "."))
        if value > 100:
            return ParsedValue(display, None, UNREADABLE, note="percentage over 100")
        rounded = bool(m.group("cmp"))
        return ParsedValue(display, value, RECORDED, is_rounded=rounded,
                           note="bounded value (e.g. <1%)" if rounded else "")

    compact = display.replace(" ", "")
    if compact.endswith("%"):
        return ParsedValue(display, None, UNREADABLE, note="percentage shown where a count was expected")
    m = _SUFFIX_RE.match(compact)
    if m:
        base = float(m.group("num").replace(",", "."))
        value = round(base * _SUFFIX[m.group("suf").lower()])
        return ParsedValue(display, float(value), RECORDED, is_rounded=True,
                           note="abbreviated by Instagram; approximate")
    m = _COUNT_RE.match(compact)
    if m:
        dec = m.group("dec")
        if dec and set(dec) != {"0"}:
            # "5.029" could be a European thousands separator; never guess.
            return ParsedValue(display, None, UNREADABLE, note="ambiguous decimal in a count")
        return ParsedValue(display, float(int(m.group("num").replace(",", ""))), RECORDED)
    return ParsedValue(display, None, UNREADABLE, note="could not parse")


def format_value(value, kind: str = "count", is_rounded: bool = False, status: str = RECORDED) -> str:
    """Human display used in the UI: 5,029 / ≈1,600 / 1.2% / -- / blank."""
    if status == UNAVAILABLE:
        return "-- (unavailable)"
    if status == UNREADABLE:
        return "? (unreadable)"
    if value is None:
        return ""
    prefix = "≈" if is_rounded else ""
    if kind == "percent":
        return f"{prefix}{value:g}%"
    return f"{prefix}{int(round(value)):,}"

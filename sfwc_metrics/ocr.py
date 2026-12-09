"""Local OCR (Tesseract) and label-based metric extraction.

OCR runs entirely on this computer through the locally installed tesseract.exe.
The original screenshot file is never changed: preprocessing works on an
in-memory copy. Every suggestion keeps the raw OCR line it came from and must be
reviewed before it is saved.
"""
from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from .metrics import MetricDef, metrics_for
from .parsing import RECORDED, UNREADABLE, ParsedValue, parse_display

LOW_CONFIDENCE = 70.0

_WINDOWS_CANDIDATES = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
]


def find_tesseract() -> str | None:
    env = os.environ.get("TESSERACT_CMD")
    if env and Path(env).is_file():
        return env
    found = shutil.which("tesseract")
    if found:
        return found
    for c in _WINDOWS_CANDIDATES:
        if Path(c).is_file():
            return c
    return None


def ocr_status() -> tuple[bool, str]:
    """(available, message) for display in the UI."""
    try:
        import pytesseract
    except ImportError:
        return False, "Python package 'pytesseract' is not installed."
    exe = find_tesseract()
    if not exe:
        return False, ("Tesseract OCR is not installed (or not on PATH). Screenshots can still be imported "
                       "and entered manually. See README: 'Installing Tesseract on Windows'.")
    pytesseract.pytesseract.tesseract_cmd = exe
    try:
        version = pytesseract.get_tesseract_version()
    except Exception as e:  # noqa: BLE001
        return False, f"Tesseract found at {exe} but could not run: {e}"
    return True, f"Tesseract {version} (local: {exe})"


@dataclass
class OcrLine:
    text: str
    confidence: float | None = None


def run_ocr(image_path: Path) -> list[OcrLine]:
    """OCR an image file locally. Returns text lines with their lowest word confidence."""
    import pytesseract
    from PIL import Image, ImageOps, ImageStat

    exe = find_tesseract()
    if not exe:
        raise RuntimeError("Tesseract is not installed")
    pytesseract.pytesseract.tesseract_cmd = exe
    with Image.open(image_path) as src:
        img = ImageOps.exif_transpose(src).convert("L")  # copy; source file untouched
    if ImageStat.Stat(img).mean[0] < 110:  # dark-mode screenshot
        img = ImageOps.invert(img)
    if img.width < 1600:
        scale = 1600 / img.width
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    data = pytesseract.image_to_data(img, config="--psm 6", output_type=pytesseract.Output.DICT)
    lines: dict[tuple, list] = {}
    for i, word in enumerate(data["text"]):
        if not word or not word.strip():
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append((word, float(data["conf"][i])))
    out = []
    for key in sorted(lines):
        words = lines[key]
        confs = [c for _, c in words if c >= 0]
        out.append(OcrLine(" ".join(w for w, _ in words), min(confs) if confs else None))
    return out


# --- extraction -------------------------------------------------------------

_VALUE_TOKEN = r"(?:--|\u2014|\u2013|[<>]?\s?\d[\d,]*(?:\.\d+)?\s?[KkMm]?\s?%?)"
_VALUE_RE = re.compile(rf"(?<![\w.]){_VALUE_TOKEN}(?![\w])")
_PURE_VALUE_RE = re.compile(rf"^\s*{_VALUE_TOKEN}\s*$")


def _norm_label(text: str) -> str:
    text = text.lower().replace("\u2019", "'").replace("\u2010", "-").replace("\u2011", "-")
    text = re.sub(r"[^a-z0-9 \-']", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" -'")
    return text


@dataclass
class Suggestion:
    metric_key: str
    parsed: ParsedValue
    source_file_id: int | None
    source_line: str
    confidence: float | None
    flags: list[str] = field(default_factory=list)


def _pairs_in_line(line: str) -> list[tuple[str, str]]:
    """Split a line into (label, value_text) pairs. Handles 'Likes 95',
    '5,029 Views' and 'Likes 95 Comments 3'."""
    matches = list(_VALUE_RE.finditer(line))
    if not matches:
        return []
    pairs = []
    texts = []
    pos = 0
    for m in matches:
        texts.append(line[pos:m.start()])
        pos = m.end()
    tail = line[pos:]
    if _norm_label(texts[0]) == "" and len(matches) == 1 and _norm_label(tail):
        return [(tail, matches[0].group().strip())]  # value-first: "5,029 Views"
    for t, m in zip(texts, matches):
        if _norm_label(t):
            pairs.append((t, m.group().strip()))
    return pairs


def _match_metric(label: str, defs: list[MetricDef], value_text: str) -> tuple[MetricDef | None, bool]:
    """Find the metric whose OCR label equals this label. Returns (metric, fuzzy)."""
    norm = _norm_label(label)
    is_pct = value_text.strip().endswith("%")
    candidates = [d for d in defs if (d.kind == "percent") == is_pct or value_text in ("--", "\u2014", "\u2013")]
    for d in candidates:
        if norm in d.ocr_labels:
            return d, False
    best, best_ratio = None, 0.0
    for d in candidates:
        for lab in d.ocr_labels:
            if len(lab) < 6:
                continue
            r = SequenceMatcher(None, norm, lab).ratio()
            if r > best_ratio:
                best, best_ratio = d, r
    if best and best_ratio >= 0.9:
        return best, True
    return None, False


def extract_metrics(lines: list[OcrLine], record_type: str = "post",
                    source_file_id: int | None = None) -> dict[str, Suggestion]:
    """Suggest metric values from OCR lines. Unmatched text is ignored (it stays in the raw text)."""
    defs = metrics_for(record_type)
    found: dict[str, Suggestion] = {}

    def add(d: MetricDef, value_text: str, line: OcrLine, fuzzy: bool):
        parsed = parse_display(value_text, d.kind)
        flags = []
        if fuzzy:
            flags.append("label matched approximately")
        if line.confidence is not None and line.confidence < LOW_CONFIDENCE:
            flags.append(f"low OCR confidence ({line.confidence:.0f})")
        if parsed.status == UNREADABLE:
            flags.append(parsed.note or "unreadable")
        s = Suggestion(d.key, parsed, source_file_id, line.text, line.confidence, flags)
        prev = found.get(d.key)
        if prev is None:
            found[d.key] = s
        elif prev.parsed.value != parsed.value or prev.parsed.status != parsed.status:
            prev.flags.append(f"conflicting value '{value_text}' also found in: {line.text!r}")

    for i, line in enumerate(lines):
        pairs = _pairs_in_line(line.text)
        if pairs:
            for label, value_text in pairs:
                d, fuzzy = _match_metric(label, defs, value_text)
                if d:
                    add(d, value_text, line, fuzzy)
            continue
        # Label alone on its line: take the value from the next line if it is only a value.
        if i + 1 < len(lines) and _PURE_VALUE_RE.match(lines[i + 1].text):
            value_text = lines[i + 1].text.strip()
            d, fuzzy = _match_metric(line.text, defs, value_text)
            if d:
                merged = OcrLine(f"{line.text} | {lines[i + 1].text}",
                                 min([c for c in (line.confidence, lines[i + 1].confidence) if c is not None],
                                     default=None))
                add(d, value_text, merged, fuzzy)
    return found


def merge_suggestions(per_file: list[dict[str, Suggestion]]) -> dict[str, Suggestion]:
    """Combine suggestions from several screenshots of the same post; flag conflicts."""
    merged: dict[str, Suggestion] = {}
    for sugg in per_file:
        for key, s in sugg.items():
            prev = merged.get(key)
            if prev is None:
                merged[key] = s
            elif (prev.parsed.value, prev.parsed.status) != (s.parsed.value, s.parsed.status):
                if prev.parsed.status != RECORDED and s.parsed.status == RECORDED:
                    s.flags.append(f"another screenshot showed {prev.parsed.display!r}")
                    merged[key] = s
                else:
                    prev.flags.append(f"another screenshot showed {s.parsed.display!r} ({s.source_line!r})")
    return merged

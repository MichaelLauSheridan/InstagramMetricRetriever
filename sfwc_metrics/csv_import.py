"""CSV import: Meta Business Suite content exports, this app's own exports, or any
spreadsheet with recognisable column headers. Columns are mapped explicitly and
the mapping is shown to the user before import."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import datetime

import pandas as pd

from . import db
from .metrics import CONTENT_TYPES, METRIC_BASES, metrics_for
from .parsing import parse_display

FIELD_SYNONYMS: dict[str, tuple[str, ...]] = {
    "post_key": ("post id", "post/content id", "media id", "content id", "post key", "post_key", "ig media id"),
    "post_url": ("permalink", "post url", "url", "link", "post link"),
    "title": ("title", "short title", "description", "caption"),
    "published_date": ("publish time", "publication date", "published", "published date", "date posted",
                       "published_date"),
    "content_type": ("post type", "content type", "media type", "media product type", "type"),
    "capture_datetime": ("capture date/time", "capture datetime", "captured at", "capture_datetime"),
    "metric_basis": ("metric basis", "metric_basis", "basis"),
    "period_start": ("reporting period start", "period start", "period_start"),
    "period_end": ("reporting period end", "period end", "period_end"),
    "paid_status": ("paid/organic", "paid status", "paid_status"),
    "notes": ("notes", "data comment"),
    "snapshot_code": ("snapshot id", "snapshot", "snapshot_code"),
    "account_username": ("account username", "username", "account handle"),
    "meta_date": ("date",),  # Meta exports put "Lifetime" here for lifetime totals
}
FIELD_LABELS = {
    "post_key": "Post/content ID", "post_url": "Post URL", "title": "Short title",
    "published_date": "Publication date", "content_type": "Content type",
    "capture_datetime": "Capture date/time", "metric_basis": "Metric basis",
    "period_start": "Reporting period start", "period_end": "Reporting period end",
    "paid_status": "Paid/organic", "notes": "Notes", "snapshot_code": "Snapshot ID",
    "account_username": "Account username (posting account)",
    "meta_date": "Meta 'Date' column (Lifetime marker)",
}
DATE_ORDERS = {"auto": "Auto (from unambiguous dates in the file)", "mdy": "MM/DD/YYYY", "dmy": "DD/MM/YYYY"}


def _norm(h: str) -> str:
    return re.sub(r"\s+", " ", str(h).strip().lower().replace("_", " "))


def read_csv_bytes(content: bytes) -> pd.DataFrame:
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = content.decode(enc)
        except UnicodeDecodeError:
            continue
        if "\x00" in text:
            continue
        df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, sep=None, engine="python")
        return df
    raise ValueError("Could not read the CSV file encoding")


def auto_map(columns: list[str], record_type: str) -> dict[str, str | None]:
    """Map our field/metric keys to CSV column names by header wording."""
    by_norm = {_norm(c): c for c in columns}
    mapping: dict[str, str | None] = {}
    used: set[str] = set()
    targets: list[tuple[str, tuple[str, ...]]] = []
    if record_type == "post":
        targets += list(FIELD_SYNONYMS.items())
    else:
        targets += [(k, v) for k, v in FIELD_SYNONYMS.items()
                    if k in ("capture_datetime", "metric_basis", "period_start", "period_end", "notes",
                             "snapshot_code", "meta_date")]
    for m in metrics_for(record_type):
        targets.append((m.key, (_norm(m.label), m.key.replace("_", " "), *m.csv_headers)))
    for key, names in targets:
        mapping[key] = None
        for n in names:
            col = by_norm.get(_norm(n))
            if col and col not in used:
                mapping[key] = col
                used.add(col)
                break
    return mapping


def parse_date(text: str, order: str = "auto") -> tuple[str | None, str | None]:
    """Return (ISO date, problem). Never guesses between day/month orders."""
    text = (text or "").strip()
    if not text:
        return None, None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).date().isoformat(), None
        except ValueError:
            pass
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})", text)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if order == "auto":
            if a > 12 >= b:
                order = "dmy"
            elif b > 12 >= a:
                order = "mdy"
            else:
                return None, f"ambiguous date '{text}' (choose a date format)"
        mo, d = (a, b) if order == "mdy" else (b, a)
        try:
            return datetime(y, mo, d).date().isoformat(), None
        except ValueError:
            return None, f"invalid date '{text}'"
    return None, f"unrecognised date '{text}'"


def detect_date_order(values) -> str | None:
    """Infer the file's day/month order from its unambiguous dates (e.g. 10/30/2026).

    One file uses one format, so a single unambiguous date settles it. Returns None when
    no date decides it or the file contradicts itself; ambiguous dates then stay unparsed."""
    seen = set()
    for v in values:
        m = re.match(r"^\s*(\d{1,2})/(\d{1,2})/\d{4}", str(v or ""))
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a > 12 >= b:
                seen.add("dmy")
            elif b > 12 >= a:
                seen.add("mdy")
    return seen.pop() if len(seen) == 1 else None


def _handle(text: str) -> str:
    return (text or "").strip().lstrip("@").lower()


def other_account_rows(df: pd.DataFrame, mapping: dict, account_handle: str) -> list[int]:
    """Row indexes posted from an account other than the selected one (e.g. collaboration posts)."""
    col = mapping.get("account_username")
    if not col:
        return []
    mine = _handle(account_handle)
    return [i for i, v in df[col].items() if _handle(str(v)) not in ("", "nan", mine)]


def parse_datetime(text: str, order: str = "auto") -> tuple[str | None, str | None]:
    text = (text or "").strip()
    if not text:
        return None, None
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).isoformat(timespec="minutes"), None
        except ValueError:
            pass
    d, problem = parse_date(text, order)
    return d, problem


def normalize_content_type(text: str) -> tuple[str | None, str | None]:
    t = (text or "").strip().lower()
    if not t:
        return None, None
    for key, words in (("reel", ("reel", "video")), ("carousel", ("carousel", "album")),
                       ("story", ("story",)), ("post", ("image", "photo", "post"))):
        if any(w in t for w in words):
            return key, None
    if t in CONTENT_TYPES:
        return t, None
    return "other", f"content type '{text}' recorded as other"


def normalize_paid(text: str) -> str:
    t = (text or "").strip().lower()
    if "paid" in t or "boost" in t or t in ("ad", "promoted"):
        return "paid/boosted"
    if "organic" in t:
        return "organic"
    return "unknown"


def normalize_basis(text: str) -> str | None:
    t = (text or "").strip().lower()
    if not t:
        return None
    if "lifetime" in t:
        return "lifetime"
    if "period" in t or "selected" in t:
        return "selected_period"
    for k, label in METRIC_BASES.items():
        if t == label.lower():
            return k
    return "unknown"


@dataclass
class ImportResult:
    created: list[int] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def import_rows(conn, df: pd.DataFrame, mapping: dict[str, str | None], record_type: str,
                account_id: int, snapshot_id: int, source_file_id: int, source_filename: str,
                default_basis: str = "unknown", period_start: str | None = None,
                period_end: str | None = None, date_order: str = "auto",
                account_handle: str = "", skip_other_accounts: bool = False) -> ImportResult:
    """Create one record per CSV row. Rows that duplicate an existing account+post+snapshot
    are skipped and reported, never merged or overwritten. Records start as 'unreviewed'."""
    res = ImportResult()
    snapshots = {s["code"]: s["id"] for s in db.list_snapshots(conn, account_id)}

    def cell(row, key):
        col = mapping.get(key)
        return str(row[col]).strip() if col else ""

    if date_order == "auto":
        cols = [mapping.get(k) for k in ("published_date", "capture_datetime", "period_start", "period_end")]
        date_order = detect_date_order(v for c in cols if c for v in df[c]) or "auto"
    others = set(other_account_rows(df, mapping, account_handle)) if account_handle else set()

    for idx, row in df.iterrows():
        rownum = int(idx) + 2  # header is line 1
        notes = []
        if idx in others:
            poster = cell(row, "account_username")
            if skip_other_accounts:
                res.skipped.append(f"Row {rownum}: posted from @{poster}, not @{_handle(account_handle)}")
                continue
            notes.append(f"posted from @{poster}, not @{_handle(account_handle)} (likely a collaboration post)")
        snap_id = snapshot_id
        code = cell(row, "snapshot_code")
        if code:
            if code not in snapshots:
                snapshots[code] = db.create_snapshot(conn, account_id, code, notes=f"created by CSV import of {source_filename}")
            snap_id = snapshots[code]
        fields: dict = {}
        if record_type == "post":
            url = cell(row, "post_url")
            key = cell(row, "post_key") or db.post_key_from_url(url)
            if not key:
                res.errors.append(f"Row {rownum}: no post ID or recognisable post URL; skipped")
                continue
            title = cell(row, "title")
            if len(title) > 80 or "\n" in title:
                title = title.splitlines()[0][:77].rstrip() + "..." if title else title
            ctype, problem = normalize_content_type(cell(row, "content_type"))
            if problem:
                notes.append(problem)
            pub, problem = parse_date(cell(row, "published_date"), date_order)
            if problem:
                notes.append(f"publication date not stored: {problem}")
            fields.update(post_url=url or None, title=title or None, content_type=ctype, published_date=pub,
                          paid_status=normalize_paid(cell(row, "paid_status")))
        else:
            key = db.ACCOUNT_POST_KEY
        cap, problem = parse_datetime(cell(row, "capture_datetime"), date_order)
        if problem:
            notes.append(f"capture date not stored: {problem}")
        basis = normalize_basis(cell(row, "metric_basis"))
        if basis is None and cell(row, "meta_date").lower() == "lifetime":
            basis = "lifetime"
        ps, _ = parse_date(cell(row, "period_start"), date_order)
        pe, _ = parse_date(cell(row, "period_end"), date_order)
        fields.update(capture_datetime=cap, metric_basis=basis or default_basis,
                      period_start=ps or period_start, period_end=pe or period_end)
        user_notes = cell(row, "notes")
        fields["notes"] = "; ".join([n for n in [user_notes, *notes] if n]) or None
        if notes:
            res.warnings.extend(f"Row {rownum}: {n}" for n in notes)

        metric_inputs = {}
        for m in metrics_for(record_type):
            col = mapping.get(m.key)
            if not col:
                continue
            raw = str(row[col])
            parsed = parse_display(raw, m.kind)
            flags = [parsed.note] if parsed.status == "unreadable" else []
            metric_inputs[m.key] = db.MetricInput(parsed, source_file_id,
                                                  f"{source_filename} row {rownum}, column '{col}': {raw!r}",
                                                  flags=flags)
        try:
            rid = db.save_record(conn, record_type, account_id, snap_id, key, fields, metric_inputs,
                                 source_kind="csv", review_status=db.REVIEW_UNREVIEWED,
                                 source_file_ids={source_file_id: f"row {rownum}"})
            res.created.append(rid)
        except db.DuplicateRecordError as e:
            res.duplicates.append(f"Row {rownum} ({key}): {e}")
    return res

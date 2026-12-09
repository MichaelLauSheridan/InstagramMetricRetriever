"""Tables for the Records/Summary pages and for CSV/XLSX export.

Percentages are held as percent points (1.2 means 1.2%). In .xlsx they are
written as typed percentages (0.012 formatted 0.0%); in CSV as "1.2%", which
Google Sheets reads as a percentage.
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from . import calc, db
from .metrics import ACCOUNT_METRICS, METRIC_BASES, POST_METRICS, metrics_for
from .parsing import MISSING, RECORDED, UNAVAILABLE, UNREADABLE

ROUNDED_FILL = PatternFill("solid", fgColor="FFF2CC")
UNREADABLE_FILL = PatternFill("solid", fgColor="F8CBAD")
UNAVAILABLE_FILL = PatternFill("solid", fgColor="E7E6E6")
HEADER_FONT = Font(bold=True)

DATE_COLS = {"Publication date", "Reporting period start", "Reporting period end"}
DATETIME_COLS = {"Capture date/time", "Import date/time", "Reviewed at", "Edited at", "Imported at",
                 "Snapshot capture date/time"}


def _id_cols(r: dict) -> dict:
    return {
        "Record ID": r["id"],
        "Account": r["handle"],
        "Snapshot ID": r["snapshot_code"],
        "Capture date/time": r["capture_datetime"],
        "Import date/time": r["imported_at"],
        "Metric basis": METRIC_BASES.get(r["metric_basis"], r["metric_basis"]),
        "Reporting period start": r["period_start"],
        "Reporting period end": r["period_end"],
    }


def _metric_cols(rec: dict, record_type: str) -> tuple[dict, dict]:
    """Metric values (None when not recorded) plus per-cell quality info for styling."""
    vals, quality = {}, {}
    for m in metrics_for(record_type):
        mv = rec["metrics"].get(m.key) or {"status": MISSING, "value": None, "is_rounded": 0}
        vals[m.label] = mv["value"] if mv["status"] == RECORDED else None
        quality[m.label] = (mv["status"], bool(mv["is_rounded"]), mv.get("display_text"), m.kind)
    return vals, quality


def _quality_lists(rec: dict, record_type: str) -> dict:
    rounded, unavailable, missing, unreadable, flagged = [], [], [], [], []
    for m in metrics_for(record_type):
        mv = rec["metrics"].get(m.key)
        if not mv or mv["status"] == MISSING:
            missing.append(m.label)
            continue
        if mv["status"] == RECORDED and mv["is_rounded"]:
            rounded.append(f"{m.label} ({mv['display_text']})")
        if mv["status"] == UNAVAILABLE:
            unavailable.append(m.label)
        if mv["status"] == UNREADABLE:
            unreadable.append(m.label)
        if mv["needs_review"] and mv["status"] != UNREADABLE:
            flagged.append(f"{m.label}: {mv['flags']}")
    return {
        "Rounded values": "; ".join(rounded) or None,
        "Unavailable (--)": "; ".join(unavailable) or None,
        "Unreadable (flagged)": "; ".join(unreadable) or None,
        "Not captured": "; ".join(missing) or None,
        "Other review flags": " | ".join(flagged) or None,
    }


def _sources(rec: dict) -> str | None:
    return "; ".join(f"{s['original_filename']} (sha256 {s['sha256'][:12]}" + (f", {s['ref']}" if s.get("ref") else "")
                     + ")" for s in rec["sources"]) or None


def load_records(conn, record_type: str) -> list[dict]:
    return [db.get_record(conn, r["id"]) for r in db.list_records(conn, record_type)]


def post_details(conn, records: list[dict] | None = None) -> tuple[pd.DataFrame, list[dict]]:
    records = load_records(conn, "post") if records is None else records
    rows, quality = [], []
    for r in records:
        vals, q = _metric_cols(r, "post")
        checks = calc.post_checks(r["metrics"])
        inter, views_src = checks[0], checks[1]
        row = {
            **_id_cols(r),
            "Post/content ID": r["post_key"], "Post URL": r["post_url"], "Short title": r["title"],
            "Publication date": r["published_date"], "Content type": r["content_type"],
            "Paid/organic": r["paid_status"],
            **vals,
            "Calc: likes+comments+saves+shares": inter.calculated,
            "Calc: reported interactions minus itemized": inter.difference,
            "Calc: Home+Profile+Other views": views_src.calculated,
            "Calc: views minus Home+Profile+Other": views_src.difference,
            "Discrepancies": " | ".join(c.detail for c in checks if c.status == "discrepancy") or None,
            **_quality_lists(r, "post"),
            "Review status": r["review_status"], "Reviewed at": r["reviewed_at"],
            "Source type": r["source_kind"], "Source files": _sources(r), "Notes": r["notes"],
        }
        rows.append(row)
        quality.append(q)
    cols = ["Record ID", "Account", "Post/content ID", "Post URL", "Short title", "Publication date",
            "Content type", "Paid/organic", "Snapshot ID", "Capture date/time", "Import date/time",
            "Metric basis", "Reporting period start", "Reporting period end"]
    df = pd.DataFrame(rows)
    if df.empty:
        df = pd.DataFrame(columns=cols + [m.label for m in POST_METRICS])
    else:
        df = df[cols + [c for c in df.columns if c not in cols]]
    return df, quality


def account_snapshots(conn, records: list[dict] | None = None) -> tuple[pd.DataFrame, list[dict]]:
    records = load_records(conn, "account") if records is None else records
    rows, quality = [], []
    for r in records:
        vals, q = _metric_cols(r, "account")
        rows.append({**_id_cols(r), **vals, **_quality_lists(r, "account"),
                     "Review status": r["review_status"], "Reviewed at": r["reviewed_at"],
                     "Source type": r["source_kind"], "Source files": _sources(r), "Notes": r["notes"]})
        quality.append(q)
    df = pd.DataFrame(rows)
    if df.empty:
        df = pd.DataFrame(columns=list(_id_cols({k: None for k in (
            "id", "handle", "snapshot_code", "capture_datetime", "imported_at", "metric_basis",
            "period_start", "period_end")}).keys()) + [m.label for m in ACCOUNT_METRICS])
    return df, quality


def _latest_per_post(records: list[dict]) -> list[dict]:
    latest: dict[tuple, dict] = {}
    for r in records:
        k = (r["account_id"], r["post_key"])
        if k not in latest or r["snapshot_id"] > latest[k]["snapshot_id"]:
            latest[k] = r
    return list(latest.values())


def content_log(conn, records: list[dict] | None = None) -> pd.DataFrame:
    """One row per post: identification plus the latest snapshot's headline figures."""
    records = load_records(conn, "post") if records is None else records
    by_post: dict[tuple, list] = {}
    for r in records:
        by_post.setdefault((r["account_id"], r["post_key"]), []).append(r)
    rows = []
    for recs in by_post.values():
        recs.sort(key=lambda r: r["snapshot_id"])
        last = recs[-1]

        def latest(key):
            mv = last["metrics"].get(key)
            return mv["value"] if mv and mv["status"] == RECORDED else None
        rows.append({
            "Account": last["handle"], "Post/content ID": last["post_key"], "Post URL": last["post_url"],
            "Short title": last["title"], "Publication date": last["published_date"],
            "Content type": last["content_type"], "Paid/organic": last["paid_status"],
            "Snapshots recorded": len(recs), "Snapshot IDs": ", ".join(r["snapshot_code"] for r in recs),
            "Latest snapshot": last["snapshot_code"], "Latest capture date/time": last["capture_datetime"],
            "Latest metric basis": METRIC_BASES.get(last["metric_basis"]),
            "Latest views": latest("views"), "Latest viewers": latest("viewers"),
            "Latest interactions": latest("interactions"),
            "Latest has rounded values": "yes" if any(
                m["is_rounded"] and m["status"] == RECORDED for m in last["metrics"].values()) else "no",
            "Latest review status": last["review_status"],
            "Latest record ID": last["id"],
        })
    return pd.DataFrame(rows, columns=None if rows else [
        "Account", "Post/content ID", "Post URL", "Short title", "Publication date", "Content type",
        "Paid/organic", "Snapshots recorded", "Snapshot IDs", "Latest snapshot"])


def summary(conn, post_records: list[dict] | None = None, account_records: list[dict] | None = None) -> pd.DataFrame:
    post_records = load_records(conn, "post") if post_records is None else post_records
    account_records = load_records(conn, "account") if account_records is None else account_records
    rows = [("Generated at", datetime.now().replace(microsecond=0), "Local time; data processed on this computer only")]
    rows.append(("Accounts", len({r["account_id"] for r in post_records + account_records}), ""))
    rows.append(("Posts tracked", len({(r["account_id"], r["post_key"]) for r in post_records}), ""))
    rows.append(("Post records (post x snapshot)", len(post_records),
                 "Repeated snapshots of the same post are separate historical records"))
    rows.append(("Account snapshots", len(account_records), ""))
    allr = post_records + account_records
    rows.append(("Records reviewed", sum(r["review_status"] == "reviewed" for r in allr), ""))
    rows.append(("Records not yet reviewed", sum(r["review_status"] != "reviewed" for r in allr),
                 "Unreviewed records are not confirmed data"))
    disc = sum(any(c.status == "discrepancy" for c in calc.post_checks(r["metrics"])) for r in post_records)
    rows.append(("Post records with discrepancies", disc, "See Post details > Discrepancies"))
    rows.append(("Records with unreadable values",
                 sum(any(m["status"] == UNREADABLE for m in r["metrics"].values()) for r in allr), ""))
    rows.append(("Records with rounded values",
                 sum(any(m["is_rounded"] and m["status"] == RECORDED for m in r["metrics"].values()) for r in allr),
                 "e.g. 1.6K; approximate"))

    latest = [r for r in _latest_per_post(post_records) if r["metric_basis"] == "lifetime"]
    rows.append(("Posts included in totals below", len(latest),
                 "Latest snapshot of each post, lifetime basis only (no double counting of snapshots)"))
    for key, label, note in (
        ("views", "Sum of views", "Views count times content was shown, not unique people"),
        ("interactions", "Sum of reported interactions", ""),
        ("likes", "Sum of likes", ""), ("comments", "Sum of comments", ""),
        ("saves", "Sum of saves", ""), ("shares", "Sum of shares", ""),
    ):
        vals = [r["metrics"][key] for r in latest if r["metrics"].get(key, {}).get("status") == RECORDED]
        approx = any(v["is_rounded"] for v in vals)
        n_missing = len(latest) - len(vals)
        notes = [note] if note else []
        if n_missing:
            notes.append(f"{n_missing} post(s) without a recorded value are excluded")
        if approx:
            notes.append("includes rounded values (approximate)")
        rows.append((label, sum(v["value"] for v in vals) if vals else None, "; ".join(notes)))
    rows.append(("Viewers / accounts reached", None,
                 "Not summed: the same person can view several posts, so per-post viewers cannot be added "
                 "into a count of unique people. See per-post values."))
    if account_records:
        last = max(account_records, key=lambda r: r["snapshot_id"])
        f = last["metrics"].get("followers")
        rows.append(("Followers (latest account snapshot)",
                     f["value"] if f and f["status"] == RECORDED else None,
                     f"Snapshot {last['snapshot_code']}" + (" (rounded)" if f and f["is_rounded"] else "")))
    return pd.DataFrame(rows, columns=["Item", "Value", "Notes"])


def metric_values_long(conn) -> pd.DataFrame:
    recs = {r["id"]: r for r in db.list_records(conn)}
    rows = []
    for mv in db.all_metric_values(conn):
        r = recs.get(mv["record_id"])
        if not r:
            continue
        m = next((d for d in metrics_for(r["record_type"]) if d.key == mv["metric_key"]), None)
        rows.append({
            "Record ID": r["id"], "Record type": r["record_type"], "Account": r["handle"],
            "Post/content ID": "" if r["record_type"] == "account" else r["post_key"],
            "Snapshot ID": r["snapshot_code"], "Metric": m.label if m else mv["metric_key"],
            "Metric key": mv["metric_key"], "Displayed value": mv["display_text"], "Parsed value": mv["value"],
            "Is percentage": bool(m and m.kind == "percent"), "Rounded": bool(mv["is_rounded"]),
            "Status": mv["status"], "Needs review": bool(mv["needs_review"]), "Flags": mv["flags"],
            "Source file": mv["source_filename"], "Source reference (raw text)": mv["source_ref"],
            "OCR confidence": mv["ocr_confidence"], "Original displayed value": mv["orig_display_text"],
            "Original status": mv["orig_status"],
        })
    return pd.DataFrame(rows)


def sources_table(conn) -> pd.DataFrame:
    rows = conn.execute(
        """SELECT f.id AS "Source ID", f.original_filename AS "Original filename", f.kind AS "Kind",
                  f.sha256 AS "SHA-256", f.size_bytes AS "Size (bytes)", f.stored_path AS "Stored copy",
                  f.imported_at AS "Imported at", a.handle AS "Account", s.code AS "Snapshot ID",
                  f.ocr_status AS "OCR status", f.ocr_engine AS "OCR engine", f.ocr_text AS "Raw OCR text"
           FROM source_files f LEFT JOIN accounts a ON a.id=f.account_id
           LEFT JOIN snapshots s ON s.id=f.snapshot_id ORDER BY f.id""").fetchall()
    return pd.DataFrame([dict(r) for r in rows])


def history_table(conn) -> pd.DataFrame:
    df = pd.DataFrame(db.edit_history(conn))
    if df.empty:
        return pd.DataFrame(columns=["Record ID", "Field", "Old value", "New value", "Note", "Edited at"])
    return df.rename(columns={"record_id": "Record ID", "field": "Field", "old_value": "Old value",
                              "new_value": "New value", "note": "Note", "edited_at": "Edited at"}).drop(columns=["id"])


# --- export -------------------------------------------------------------------

def build_tables(conn) -> dict[str, tuple[pd.DataFrame, list[dict] | None]]:
    posts = load_records(conn, "post")
    accts = load_records(conn, "account")
    pd_df, pq = post_details(conn, posts)
    ac_df, aq = account_snapshots(conn, accts)
    return {
        "Summary": (summary(conn, posts, accts), None),
        "Content log": (content_log(conn, posts), None),
        "Post details": (pd_df, pq),
        "Account snapshots": (ac_df, aq),
        "Metric values": (metric_values_long(conn), None),
        "Sources": (sources_table(conn), None),
        "Edit history": (history_table(conn), None),
    }


def _percent_cols(df: pd.DataFrame) -> set[str]:
    labels = {m.label for m in POST_METRICS + ACCOUNT_METRICS if m.kind == "percent"}
    return {c for c in df.columns if c in labels}


def _to_date(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or v == "":
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return v


def _to_datetime(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or v == "":
        return None
    if isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        return v


def _clean(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if hasattr(v, "item"):
        v = v.item()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


LEGEND = [
    ("About", "Instagram metrics recorded locally for SFWC impact reporting. Confidential."),
    ("Blank metric cell", "Value not recorded. Blank is NOT zero; see the quality columns for why."),
    ("0", "A genuine zero shown by Instagram."),
    ("Yellow cell", "Rounded/abbreviated by Instagram (e.g. 1.6K). Approximate. Displayed value in cell note."),
    ("Grey cell", "Instagram showed '--' (unavailable)."),
    ("Orange cell", "Shown but unreadable/obscured; left blank and flagged for review."),
    ("Percentages", "Stored as typed percentages (e.g. 1.2%)."),
    ("Calc columns", "Derived only when every component is recorded; source values are never changed."),
    ("Snapshots", "Each snapshot of a post is a separate row. Do not sum rows of the same post."),
    ("Viewers / reach", "Per post only; not additive across posts."),
    ("Review status", "'unreviewed' = imported (OCR/CSV) but not yet confirmed by a person."),
]


def to_xlsx(tables: dict) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    for name, (df, quality) in tables.items():
        ws = wb.create_sheet(name[:31])
        pct = _percent_cols(df)
        cols = list(df.columns)
        ws.append(cols)
        for c in ws[1]:
            c.font = HEADER_FONT
        for i, rec in enumerate(df.to_dict("records")):
            out = []
            for col in cols:
                v = _clean(rec[col])
                if col in DATE_COLS:
                    v = _to_date(v)
                elif col in DATETIME_COLS:
                    v = _to_datetime(v)
                elif col in pct and v is not None:
                    v = v / 100
                out.append(v)
            ws.append(out)
            row_idx = ws.max_row
            for j, col in enumerate(cols, start=1):
                cell = ws.cell(row=row_idx, column=j)
                if isinstance(cell.value, datetime):
                    cell.number_format = "yyyy-mm-dd hh:mm"
                elif isinstance(cell.value, date):
                    cell.number_format = "yyyy-mm-dd"
                elif col in pct:
                    cell.number_format = "0.0%"
                elif isinstance(cell.value, (int, float)) and not isinstance(cell.value, bool):
                    cell.number_format = "#,##0" if float(cell.value).is_integer() else "#,##0.##"
                if quality and col in quality[i]:
                    status, rounded, display, _ = quality[i][col]
                    if status == RECORDED and rounded:
                        cell.fill = ROUNDED_FILL
                        cell.comment = Comment(f"Rounded by Instagram; displayed as {display}", "SFWC metrics")
                    elif status == UNAVAILABLE:
                        cell.fill = UNAVAILABLE_FILL
                    elif status == UNREADABLE:
                        cell.fill = UNREADABLE_FILL
                        cell.comment = Comment(f"Unreadable: {display}", "SFWC metrics")
        ws.freeze_panes = "B2" if name not in ("Summary",) else "A2"
        if ws.max_row > 1 and cols:
            ws.auto_filter.ref = ws.dimensions
        for j, col in enumerate(cols, start=1):
            width = max([len(str(col))] + [len(str(v)) for v in df[col].head(200).tolist() if v is not None])
            ws.column_dimensions[get_column_letter(j)].width = min(max(10, width + 2), 60)
    ws = wb.create_sheet("Legend")
    ws.append(["Item", "Meaning"])
    for c in ws[1]:
        c.font = HEADER_FONT
    for row in LEGEND:
        ws.append(list(row))
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 100
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def to_csv(df: pd.DataFrame) -> bytes:
    out = df.copy()
    for col in _percent_cols(out):
        out[col] = out[col].map(lambda v: "" if v is None or pd.isna(v) else f"{v:g}%")
    for col in out.columns:
        if out[col].dtype == float:
            out[col] = out[col].map(lambda v: "" if pd.isna(v) else (str(int(v)) if float(v).is_integer() else str(v)))
    return out.to_csv(index=False).encode("utf-8-sig")


def to_csv_zip(tables: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, (df, _) in tables.items():
            z.writestr(re.sub(r"\W+", "_", name.lower()).strip("_") + ".csv", to_csv(df))
    return buf.getvalue()


# --- optional: fill an existing tracker workbook --------------------------------

def _hnorm(h) -> str:
    return re.sub(r"[^a-z0-9%]+", " ", str(h or "").lower()).strip()


HEADER_ALIASES = {
    "post id": "Post/content ID", "content id": "Post/content ID", "post": "Short title", "title": "Short title",
    "url": "Post URL", "link": "Post URL", "permalink": "Post URL", "date posted": "Publication date",
    "publish date": "Publication date", "type": "Content type", "format": "Content type",
    "snapshot": "Snapshot ID", "capture date": "Capture date/time", "date captured": "Capture date/time",
    "reach": "Accounts reached", "follower views": "Followers (% of views)", "followers %": "Followers (% of views)",
    "non follower views": "Non-followers (% of views)", "non followers %": "Non-followers (% of views)",
    "home": "Views from Home", "profile": "Views from Profile", "other": "Views from Other",
    "status": "Review status", "source": "Source files",
}


def fill_tracker(template: bytes, tables: dict) -> tuple[bytes, list[str]]:
    """Append rows to a copy of an existing tracker workbook where its headers match our columns.

    The provided file is not modified; a new workbook is returned with a report of what was mapped.
    """
    wb = load_workbook(io.BytesIO(template))
    report = []
    candidates = {k: tables[k][0] for k in ("Content log", "Post details", "Account snapshots")}
    for ws in wb.worksheets:
        header_row, headers = None, []
        for r in range(1, min(ws.max_row, 10) + 1):
            vals = [c.value for c in ws[r]]
            if sum(isinstance(v, str) and v.strip() != "" for v in vals) >= 3:
                header_row, headers = r, vals
                break
        if not header_row:
            report.append(f"Sheet '{ws.title}': no header row found; left unchanged")
            continue
        best, best_map = None, {}
        for name, df in candidates.items():
            lookup = {_hnorm(c): c for c in df.columns}
            mapping = {}
            for j, h in enumerate(headers, start=1):
                n = _hnorm(h)
                col = lookup.get(n) or (HEADER_ALIASES.get(n) if HEADER_ALIASES.get(n) in df.columns else None)
                if col:
                    mapping[j] = col
            if len(mapping) > len(best_map):
                best, best_map = name, mapping
        if not best or len(best_map) < 2:
            report.append(f"Sheet '{ws.title}': headers did not match exported data; left unchanged")
            continue
        df = candidates[best]
        pct = _percent_cols(df)
        last = ws.max_row
        while last > header_row and all(c.value in (None, "") for c in ws[last]):
            last -= 1
        for rec in df.to_dict("records"):
            last += 1
            for j, col in best_map.items():
                v = _clean(rec[col])
                if col in DATE_COLS:
                    v = _to_date(v)
                elif col in DATETIME_COLS:
                    v = _to_datetime(v)
                elif col in pct and v is not None:
                    v = v / 100
                cell = ws.cell(row=last, column=j, value=v)
                if col in pct:
                    cell.number_format = "0.0%"
        unmatched = [str(h) for j, h in enumerate(headers, start=1) if h and j not in best_map]
        report.append(f"Sheet '{ws.title}': appended {len(df)} row(s) from {best}; matched columns: "
                      + ", ".join(f"{headers[j-1]} <- {c}" for j, c in best_map.items())
                      + (f". Not filled: {', '.join(unmatched)}" if unmatched else ""))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), report

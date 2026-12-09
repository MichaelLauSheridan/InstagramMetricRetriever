"""Local SQLite storage. Everything stays on this computer."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .metrics import metrics_for
from .parsing import MISSING, RECORDED, UNREADABLE, ParsedValue

ACCOUNT_POST_KEY = "__account__"  # post_key used for account-level snapshot records
REVIEW_UNREVIEWED = "unreviewed"
REVIEW_REVIEWED = "reviewed"

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    handle TEXT NOT NULL UNIQUE,
    display_name TEXT,
    notes TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    code TEXT NOT NULL,
    capture_datetime TEXT,          -- when the figures were captured, only if known
    notes TEXT,
    created_at TEXT NOT NULL,       -- when the snapshot was created in this app
    UNIQUE(account_id, code)
);
CREATE TABLE IF NOT EXISTS import_groups (
    id INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    record_type TEXT NOT NULL CHECK(record_type IN ('post','account')),
    label TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','saved','discarded')),
    record_id INTEGER REFERENCES records(id),
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS source_files (
    id INTEGER PRIMARY KEY,
    sha256 TEXT NOT NULL UNIQUE,
    original_filename TEXT NOT NULL,
    stored_path TEXT NOT NULL,      -- relative to the data folder; byte-for-byte copy
    size_bytes INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('screenshot','csv','other')),
    account_id INTEGER REFERENCES accounts(id),
    snapshot_id INTEGER REFERENCES snapshots(id),
    group_id INTEGER REFERENCES import_groups(id),
    imported_at TEXT NOT NULL,
    ocr_status TEXT NOT NULL DEFAULT 'not_run',
    ocr_engine TEXT,
    ocr_text TEXT,
    ocr_lines_json TEXT,
    ocr_at TEXT
);
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY,
    record_type TEXT NOT NULL CHECK(record_type IN ('post','account')),
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
    post_key TEXT NOT NULL,
    post_url TEXT,
    title TEXT,
    published_date TEXT,
    content_type TEXT,
    paid_status TEXT DEFAULT 'unknown',
    capture_datetime TEXT,
    imported_at TEXT NOT NULL,
    metric_basis TEXT NOT NULL DEFAULT 'unknown'
        CHECK(metric_basis IN ('lifetime','selected_period','unknown')),
    period_start TEXT,
    period_end TEXT,
    source_kind TEXT NOT NULL CHECK(source_kind IN ('ocr','csv','manual','api')),
    review_status TEXT NOT NULL DEFAULT 'unreviewed' CHECK(review_status IN ('unreviewed','reviewed')),
    reviewed_at TEXT,
    group_id INTEGER REFERENCES import_groups(id),
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(record_type, account_id, post_key, snapshot_id)
);
CREATE TABLE IF NOT EXISTS metric_values (
    id INTEGER PRIMARY KEY,
    record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    metric_key TEXT NOT NULL,
    display_text TEXT,
    value REAL,                      -- NULL unless status = 'recorded'
    is_rounded INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL CHECK(status IN ('recorded','unavailable','missing','unreadable')),
    needs_review INTEGER NOT NULL DEFAULT 0,
    flags TEXT,
    source_file_id INTEGER REFERENCES source_files(id),
    source_ref TEXT,                 -- raw OCR line or CSV row/column the value came from
    ocr_confidence REAL,
    orig_display_text TEXT,          -- value as first imported, never overwritten
    orig_value REAL,
    orig_status TEXT,
    orig_is_rounded INTEGER,
    UNIQUE(record_id, metric_key)
);
CREATE TABLE IF NOT EXISTS record_sources (
    record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    source_file_id INTEGER NOT NULL REFERENCES source_files(id),
    ref TEXT,
    PRIMARY KEY(record_id, source_file_id)
);
CREATE TABLE IF NOT EXISTS edit_history (
    id INTEGER PRIMARY KEY,
    record_id INTEGER NOT NULL REFERENCES records(id) ON DELETE CASCADE,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    note TEXT,
    edited_at TEXT NOT NULL
);
"""

RECORD_FIELDS = (
    "post_url", "title", "published_date", "content_type", "paid_status", "capture_datetime",
    "metric_basis", "period_start", "period_end", "notes",
)


class DuplicateRecordError(Exception):
    def __init__(self, existing_id: int, message: str):
        super().__init__(message)
        self.existing_id = existing_id


@dataclass
class MetricInput:
    parsed: ParsedValue
    source_file_id: int | None = None
    source_ref: str | None = None
    ocr_confidence: float | None = None
    flags: list[str] = field(default_factory=list)


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def connect(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def _rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


_SHORTCODE_RE = re.compile(r"instagram\.com/(?:[^/]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", re.I)


def post_key_from_url(url: str | None) -> str | None:
    """Stable ID from an Instagram permalink (the shortcode), or None."""
    if not url:
        return None
    m = _SHORTCODE_RE.search(url)
    return m.group(1) if m else None


# --- accounts & snapshots -------------------------------------------------

def create_account(conn, handle: str, display_name: str = "", notes: str = "") -> int:
    handle = handle.strip().lstrip("@")
    if not handle:
        raise ValueError("Account handle is required")
    cur = conn.execute(
        "INSERT INTO accounts(handle, display_name, notes, created_at) VALUES (?,?,?,?)",
        (handle, display_name, notes, now_iso()))
    conn.commit()
    return cur.lastrowid


def list_accounts(conn) -> list[dict]:
    return _rows(conn.execute("SELECT * FROM accounts ORDER BY handle"))


def create_snapshot(conn, account_id: int, code: str, capture_datetime: str | None = None,
                    notes: str = "") -> int:
    code = code.strip()
    if not code:
        raise ValueError("Snapshot ID is required")
    cur = conn.execute(
        "INSERT INTO snapshots(account_id, code, capture_datetime, notes, created_at) VALUES (?,?,?,?,?)",
        (account_id, code, capture_datetime or None, notes, now_iso()))
    conn.commit()
    return cur.lastrowid


def list_snapshots(conn, account_id: int | None = None) -> list[dict]:
    if account_id is None:
        return _rows(conn.execute("SELECT * FROM snapshots ORDER BY id"))
    return _rows(conn.execute("SELECT * FROM snapshots WHERE account_id=? ORDER BY id", (account_id,)))


def next_snapshot_code(conn, account_id: int) -> str:
    n = conn.execute("SELECT COUNT(*) FROM snapshots WHERE account_id=?", (account_id,)).fetchone()[0]
    existing = {s["code"] for s in list_snapshots(conn, account_id)}
    while True:
        n += 1
        code = f"SNAP-{n:03d}"
        if code not in existing:
            return code


# --- source files & import groups ----------------------------------------

def create_group(conn, account_id: int, snapshot_id: int, record_type: str, label: str = "") -> int:
    cur = conn.execute(
        "INSERT INTO import_groups(account_id, snapshot_id, record_type, label, created_at) VALUES (?,?,?,?,?)",
        (account_id, snapshot_id, record_type, label, now_iso()))
    conn.commit()
    return cur.lastrowid


def get_group(conn, group_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM import_groups WHERE id=?", (group_id,)).fetchone()
    return dict(r) if r else None


def list_groups(conn, status: str = "pending") -> list[dict]:
    return _rows(conn.execute(
        """SELECT g.*, a.handle, s.code AS snapshot_code,
                  (SELECT COUNT(*) FROM source_files f WHERE f.group_id = g.id) AS file_count
           FROM import_groups g JOIN accounts a ON a.id=g.account_id JOIN snapshots s ON s.id=g.snapshot_id
           WHERE g.status=? ORDER BY g.id""", (status,)))


def set_group_status(conn, group_id: int, status: str, record_id: int | None = None) -> None:
    conn.execute("UPDATE import_groups SET status=?, record_id=COALESCE(?, record_id) WHERE id=?",
                 (status, record_id, group_id))
    conn.commit()


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def find_source_by_hash(conn, sha: str) -> dict | None:
    r = conn.execute(
        """SELECT f.*, a.handle, s.code AS snapshot_code FROM source_files f
           LEFT JOIN accounts a ON a.id=f.account_id LEFT JOIN snapshots s ON s.id=f.snapshot_id
           WHERE f.sha256=?""", (sha,)).fetchone()
    return dict(r) if r else None


def add_source_file(conn, data_dir: Path, filename: str, content: bytes, kind: str,
                    account_id: int | None, snapshot_id: int | None,
                    group_id: int | None = None) -> tuple[dict, bool]:
    """Store an unmodified copy of an imported file.

    Returns (source_file_row, is_new). If identical bytes were imported before,
    nothing is stored and the earlier row is returned with is_new=False.
    """
    sha = sha256_bytes(content)
    existing = find_source_by_hash(conn, sha)
    if existing:
        return existing, False
    suffix = Path(filename).suffix.lower()[:10]
    rel = Path("sources") / f"{sha}{suffix}"
    target = Path(data_dir) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_bytes(content)
    if sha256_bytes(target.read_bytes()) != sha:
        raise IOError(f"Stored copy of {filename} does not match the original")
    cur = conn.execute(
        """INSERT INTO source_files(sha256, original_filename, stored_path, size_bytes, kind,
               account_id, snapshot_id, group_id, imported_at) VALUES (?,?,?,?,?,?,?,?,?)""",
        (sha, filename, rel.as_posix(), len(content), kind, account_id, snapshot_id, group_id, now_iso()))
    conn.commit()
    return dict(conn.execute("SELECT * FROM source_files WHERE id=?", (cur.lastrowid,)).fetchone()), True


def group_files(conn, group_id: int) -> list[dict]:
    return _rows(conn.execute("SELECT * FROM source_files WHERE group_id=? ORDER BY id", (group_id,)))


def move_file_to_group(conn, file_id: int, group_id: int) -> None:
    conn.execute("UPDATE source_files SET group_id=? WHERE id=?", (group_id, file_id))
    conn.commit()


def set_ocr_result(conn, file_id: int, status: str, engine: str | None = None,
                   text: str | None = None, lines: list | None = None) -> None:
    conn.execute(
        "UPDATE source_files SET ocr_status=?, ocr_engine=?, ocr_text=?, ocr_lines_json=?, ocr_at=? WHERE id=?",
        (status, engine, text, json.dumps(lines) if lines is not None else None, now_iso(), file_id))
    conn.commit()


def get_source_file(conn, file_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM source_files WHERE id=?", (file_id,)).fetchone()
    return dict(r) if r else None


# --- records ---------------------------------------------------------------

def find_record(conn, record_type: str, account_id: int, post_key: str, snapshot_id: int) -> dict | None:
    r = conn.execute(
        "SELECT * FROM records WHERE record_type=? AND account_id=? AND post_key=? AND snapshot_id=?",
        (record_type, account_id, post_key, snapshot_id)).fetchone()
    return dict(r) if r else None


def find_matching_record(conn, record_type: str, account_id: int, snapshot_id: int,
                         post_key: str | None, post_url: str | None = None) -> dict | None:
    """Existing record for the same post in this snapshot, matched by ID or by URL.

    CSV exports identify posts by Meta's numeric Post ID while screenshots are keyed by the
    URL shortcode, so a post counts as the same if any of its IDs or shortcodes agree."""
    if record_type == "account":
        return find_record(conn, record_type, account_id, ACCOUNT_POST_KEY, snapshot_id)
    ids = {x for x in ((post_key or "").strip(), post_key_from_url(post_url)) if x}
    if not ids:
        return None
    for r in _rows(conn.execute(
            "SELECT * FROM records WHERE record_type=? AND account_id=? AND snapshot_id=?",
            (record_type, account_id, snapshot_id))):
        if ids & {x for x in (r["post_key"], post_key_from_url(r["post_url"])) if x}:
            return r
    return None


GAP_FIELDS = ("post_url", "title", "published_date", "content_type")


def fill_record_gaps(conn, record_id: int, fields: dict, metrics: dict[str, MetricInput],
                     source_file_ids: dict[int, str] | None = None, note: str = "",
                     dry_run: bool = False) -> list[dict]:
    """Add values from another source (e.g. screenshots) to an existing record.

    Only metrics that are still 'missing' are filled. Recorded, unavailable or unreadable
    values are never overwritten: a differing value is flagged for review on that metric,
    and a matching one is noted as confirmed. Blank record details (URL, title, date, type)
    are filled too. Every fill is logged in the edit history.
    Returns one row per metric/field supplied: {"item", "label", "action", "stored", "new"}
    with action in fill, conflict, same. With dry_run, nothing is written."""
    rec = get_record(conn, record_id)
    if rec is None:
        raise KeyError(record_id)
    ts = now_iso()
    plan: list[dict] = []
    for k in GAP_FIELDS:
        new = fields.get(k) or None
        if new and not rec.get(k):
            plan.append({"item": k, "label": k.replace("_", " ").capitalize(), "action": "fill",
                         "stored": None, "new": new})
    labels = {m.key: m.label for m in metrics_for(rec["record_type"])}
    for key, mi in metrics.items():
        p = mi.parsed
        cur = rec["metrics"].get(key)
        if cur is None or p.status == MISSING:
            continue
        if cur["status"] == MISSING:
            action = "fill"
        elif (cur["display_text"], cur["status"]) == (p.display, p.status) or \
                (p.status == RECORDED and cur["status"] == RECORDED and cur["value"] == p.value):
            action = "same"
        else:
            action = "conflict"
        plan.append({"item": key, "label": labels.get(key, key), "action": action,
                     "stored": cur["display_text"] if cur["status"] != MISSING else None, "new": p.display,
                     "_mi": mi, "_cur": cur})
    if not dry_run:
        with conn:
            for row in plan:
                if row["item"] in GAP_FIELDS:
                    conn.execute(f"UPDATE records SET {row['item']}=? WHERE id=?", (row["new"], record_id))
                    _log(conn, record_id, row["item"], None, row["new"], note, ts)
                    continue
                mi, cur = row["_mi"], row["_cur"]
                p = mi.parsed
                src = mi.source_ref or "screenshot"
                if row["action"] == "fill":
                    value = p.value if p.status == RECORDED else None
                    # A filled gap is a first import of that metric, so it is also its original value.
                    conn.execute(
                        """UPDATE metric_values SET display_text=?, value=?, is_rounded=?, status=?, needs_review=?,
                               flags=?, source_file_id=?, source_ref=?, ocr_confidence=?, orig_display_text=?,
                               orig_value=?, orig_status=?, orig_is_rounded=? WHERE id=?""",
                        (p.display, value, int(p.is_rounded), p.status,
                         int(p.status == UNREADABLE or bool(mi.flags)),
                         "; ".join(["added to existing record", *mi.flags]), mi.source_file_id, src,
                         mi.ocr_confidence, p.display, value, p.status, int(p.is_rounded), cur["id"]))
                    _log(conn, record_id, f"metric:{row['item']}", None, p.display, note, ts)
                else:
                    flag = (f"screenshot shows '{p.display}', stored value kept ({src})" if row["action"] == "conflict"
                            else f"confirmed by screenshot ({src})")
                    conn.execute("UPDATE metric_values SET flags=?, needs_review=? WHERE id=?",
                                 ((cur["flags"] + "; " if cur["flags"] else "") + flag,
                                  int(bool(cur["needs_review"]) or row["action"] == "conflict"), cur["id"]))
                    if row["action"] == "conflict":
                        _log(conn, record_id, f"conflict:{row['item']}", cur["display_text"], p.display,
                             "not applied; " + note, ts)
            for fid, ref in (source_file_ids or {}).items():
                conn.execute("INSERT OR IGNORE INTO record_sources(record_id, source_file_id, ref) VALUES (?,?,?)",
                             (record_id, fid, ref))
            if plan:
                conn.execute("UPDATE records SET updated_at=? WHERE id=?", (ts, record_id))
    return [{k: v for k, v in row.items() if not k.startswith("_")} for row in plan]


def save_record(conn, record_type: str, account_id: int, snapshot_id: int, post_key: str | None,
                fields: dict, metrics: dict[str, MetricInput], source_kind: str,
                review_status: str = REVIEW_UNREVIEWED, group_id: int | None = None,
                source_file_ids: dict[int, str] | None = None) -> int:
    """Insert one record (post or account snapshot) and all of its metric values.

    Raises DuplicateRecordError if the same account + post + snapshot already exists.
    Metrics not supplied are stored as 'missing' (NULL), never as 0.
    """
    if record_type == "account":
        post_key = ACCOUNT_POST_KEY
    post_key = (post_key or "").strip()
    if not post_key:
        raise ValueError("A stable post/content ID is required")
    existing = find_matching_record(conn, record_type, account_id, snapshot_id, post_key, fields.get("post_url"))
    if existing:
        what = "account snapshot" if record_type == "account" else f"post '{post_key}'"
        raise DuplicateRecordError(existing["id"],
                                   f"A record for this {what} already exists in this snapshot "
                                   f"(record #{existing['id']}). Edit it in Records instead.")
    ts = now_iso()
    vals = {k: (fields.get(k) or None) for k in RECORD_FIELDS}
    vals["metric_basis"] = vals["metric_basis"] or "unknown"
    vals["paid_status"] = vals["paid_status"] or "unknown"
    with conn:
        cur = conn.execute(
            f"""INSERT INTO records(record_type, account_id, snapshot_id, post_key, {', '.join(RECORD_FIELDS)},
                    imported_at, source_kind, review_status, reviewed_at, group_id, created_at, updated_at)
                VALUES (?,?,?,?,{', '.join('?' * len(RECORD_FIELDS))},?,?,?,?,?,?,?)""",
            (record_type, account_id, snapshot_id, post_key, *[vals[k] for k in RECORD_FIELDS],
             fields.get("imported_at") or ts, source_kind, review_status,
             ts if review_status == REVIEW_REVIEWED else None, group_id, ts, ts))
        rid = cur.lastrowid
        for m in metrics_for(record_type):
            mi = metrics.get(m.key) or MetricInput(ParsedValue(None, None, MISSING))
            p = mi.parsed
            needs = int(p.status == UNREADABLE or bool(mi.flags))
            conn.execute(
                """INSERT INTO metric_values(record_id, metric_key, display_text, value, is_rounded, status,
                       needs_review, flags, source_file_id, source_ref, ocr_confidence,
                       orig_display_text, orig_value, orig_status, orig_is_rounded)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (rid, m.key, p.display, p.value if p.status == RECORDED else None, int(p.is_rounded),
                 p.status, needs, "; ".join(mi.flags) or None, mi.source_file_id, mi.source_ref,
                 mi.ocr_confidence, p.display, p.value if p.status == RECORDED else None,
                 p.status, int(p.is_rounded)))
        for fid, ref in (source_file_ids or {}).items():
            conn.execute("INSERT OR IGNORE INTO record_sources(record_id, source_file_id, ref) VALUES (?,?,?)",
                         (rid, fid, ref))
    return rid


def get_record(conn, record_id: int) -> dict | None:
    r = conn.execute(
        """SELECT r.*, a.handle, s.code AS snapshot_code, s.capture_datetime AS snapshot_capture_datetime
           FROM records r JOIN accounts a ON a.id=r.account_id JOIN snapshots s ON s.id=r.snapshot_id
           WHERE r.id=?""", (record_id,)).fetchone()
    if not r:
        return None
    rec = dict(r)
    rec["metrics"] = {m["metric_key"]: m for m in _rows(conn.execute(
        """SELECT mv.*, f.original_filename AS source_filename FROM metric_values mv
           LEFT JOIN source_files f ON f.id=mv.source_file_id WHERE record_id=?""", (record_id,)))}
    rec["sources"] = _rows(conn.execute(
        """SELECT f.*, rs.ref FROM record_sources rs JOIN source_files f ON f.id=rs.source_file_id
           WHERE rs.record_id=? ORDER BY f.id""", (record_id,)))
    return rec


def list_records(conn, record_type: str | None = None) -> list[dict]:
    q = """SELECT r.*, a.handle, s.code AS snapshot_code FROM records r
           JOIN accounts a ON a.id=r.account_id JOIN snapshots s ON s.id=r.snapshot_id"""
    params: tuple = ()
    if record_type:
        q += " WHERE r.record_type=?"
        params = (record_type,)
    return _rows(conn.execute(q + " ORDER BY r.account_id, r.post_key, r.snapshot_id", params))


def all_metric_values(conn) -> list[dict]:
    return _rows(conn.execute(
        """SELECT mv.*, f.original_filename AS source_filename FROM metric_values mv
           LEFT JOIN source_files f ON f.id=mv.source_file_id ORDER BY mv.record_id, mv.id"""))


def _log(conn, record_id: int, field_name: str, old, new, note: str, ts: str) -> None:
    conn.execute("INSERT INTO edit_history(record_id, field, old_value, new_value, note, edited_at) "
                 "VALUES (?,?,?,?,?,?)", (record_id, field_name, None if old is None else str(old),
                                          None if new is None else str(new), note, ts))


def update_record(conn, record_id: int, field_changes: dict | None = None,
                  metric_changes: dict[str, ParsedValue] | None = None, note: str = "") -> int:
    """Apply corrections. Original imported values are kept; every change is logged.

    Returns the number of changed fields.
    """
    rec = get_record(conn, record_id)
    if rec is None:
        raise KeyError(record_id)
    ts = now_iso()
    changed = 0
    with conn:
        for k, new in (field_changes or {}).items():
            if k not in RECORD_FIELDS:
                raise KeyError(k)
            new = new or None
            if (rec.get(k) or None) != new:
                conn.execute(f"UPDATE records SET {k}=? WHERE id=?", (new, record_id))
                _log(conn, record_id, k, rec.get(k), new, note, ts)
                changed += 1
        for key, p in (metric_changes or {}).items():
            cur = rec["metrics"].get(key)
            if cur is None:
                raise KeyError(key)
            new_value = p.value if p.status == RECORDED else None
            if (cur["display_text"], cur["status"], cur["value"]) == (p.display, p.status, new_value):
                continue
            conn.execute(
                """UPDATE metric_values SET display_text=?, value=?, is_rounded=?, status=?, needs_review=?,
                       flags=? WHERE id=?""",
                (p.display, new_value, int(p.is_rounded), p.status, int(p.status == UNREADABLE),
                 (cur["flags"] + "; " if cur["flags"] else "") + f"edited {ts}", cur["id"]))
            _log(conn, record_id, f"metric:{key}", cur["display_text"] if cur["status"] != MISSING else None,
                 p.display, note, ts)
            changed += 1
        if changed:
            conn.execute("UPDATE records SET updated_at=? WHERE id=?", (ts, record_id))
    return changed


def set_review_status(conn, record_id: int, status: str, note: str = "") -> None:
    rec = get_record(conn, record_id)
    if rec["review_status"] == status:
        return
    ts = now_iso()
    with conn:
        conn.execute("UPDATE records SET review_status=?, reviewed_at=?, updated_at=? WHERE id=?",
                     (status, ts if status == REVIEW_REVIEWED else None, ts, record_id))
        if status == REVIEW_REVIEWED:
            conn.execute("UPDATE metric_values SET needs_review=0 WHERE record_id=? AND status!='unreadable'",
                         (record_id,))
        _log(conn, record_id, "review_status", rec["review_status"], status, note, ts)


def edit_history(conn, record_id: int | None = None) -> list[dict]:
    if record_id is None:
        return _rows(conn.execute("SELECT * FROM edit_history ORDER BY id"))
    return _rows(conn.execute("SELECT * FROM edit_history WHERE record_id=? ORDER BY id", (record_id,)))


def delete_record(conn, record_id: int) -> None:
    """Remove a saved record (source files are kept). Its group returns to the review queue."""
    with conn:
        conn.execute("UPDATE import_groups SET status='pending', record_id=NULL WHERE record_id=?", (record_id,))
        conn.execute("DELETE FROM records WHERE id=?", (record_id,))

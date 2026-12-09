"""SFWC Instagram metrics: local import, review and export.

Run with:  streamlit run app.py
All data stays in the local ./data folder (or SFWC_DATA_DIR).
"""
from __future__ import annotations

import json
from datetime import date, datetime, time
from pathlib import Path

import pandas as pd
import streamlit as st

from sfwc_metrics import calc, config, csv_import, db, ocr, reports
from sfwc_metrics.metrics import CONTENT_TYPES, METRIC_BASES, PAID_STATUSES, metrics_for
from sfwc_metrics.parsing import RECORDED, UNREADABLE, format_value, parse_display

st.set_page_config(page_title="SFWC Instagram Metrics", layout="wide", initial_sidebar_state="expanded")

DATA_DIR = config.data_dir()


@st.cache_resource
def get_conn():
    return db.connect(config.db_path())


conn = get_conn()


@st.cache_data(ttl=60)
def cached_ocr_status():
    return ocr.ocr_status()


OCR_OK, OCR_MSG = cached_ocr_status()
RECORD_TYPE_LABELS = {"post": "Post insights", "account": "Account snapshot"}


# --- sidebar: account and snapshot ---------------------------------------------

def sidebar() -> tuple[dict | None, dict | None]:
    st.sidebar.title("SFWC Instagram metrics")
    # Selections requested on the previous run are applied before their widgets exist.
    for key in ("account_id", "snapshot_id", "page", "review_group"):
        if "next_" + key in st.session_state:
            st.session_state[key] = st.session_state.pop("next_" + key)
    page = st.sidebar.radio("Page", ["Import", "Review", "Records", "Summary", "Export"], key="page")
    st.sidebar.divider()
    accounts = db.list_accounts(conn)
    account = None
    if accounts:
        ids = [a["id"] for a in accounts]
        aid = st.sidebar.selectbox("Instagram account", ids, key="account_id",
                                   format_func=lambda i: "@" + next(a["handle"] for a in accounts if a["id"] == i))
        account = next(a for a in accounts if a["id"] == aid)
    with st.sidebar.expander("Add account", expanded=not accounts):
        with st.form("new_account", clear_on_submit=True):
            handle = st.text_input("Handle or local account ID", placeholder="e.g. sfwc.ca")
            name = st.text_input("Display name (optional)")
            if st.form_submit_button("Add account"):
                try:
                    st.session_state["next_account_id"] = db.create_account(conn, handle, name)
                    st.rerun()
                except Exception as e:  # noqa: BLE001
                    st.error(f"Could not add account: {e}")
    snapshot = None
    if account:
        snaps = db.list_snapshots(conn, account["id"])
        if snaps:
            sids = [s["id"] for s in snaps]
            if st.session_state.get("snapshot_id") not in sids:
                st.session_state["snapshot_id"] = sids[-1]
            sid = st.sidebar.selectbox(
                "Snapshot", sids, key="snapshot_id",
                format_func=lambda i: next(s["code"] + (f" · captured {s['capture_datetime']}" if s["capture_datetime"] else "")
                                           for s in snaps if s["id"] == i))
            snapshot = next(s for s in snaps if s["id"] == sid)
        with st.sidebar.expander("New snapshot", expanded=not snaps):
            st.caption("A snapshot is one round of collecting figures. A later capture of the same post goes in a new "
                       "snapshot, so history is kept rather than overwritten.")
            with st.form("new_snapshot", clear_on_submit=True):
                code = st.text_input("Snapshot ID", value=db.next_snapshot_code(conn, account["id"]))
                d = st.date_input("Capture date (if known)", value=None)
                t = st.time_input("Capture time (if known)", value=None)
                notes = st.text_input("Notes")
                if st.form_submit_button("Create snapshot"):
                    try:
                        cap = combine_dt(d, t)
                        st.session_state["next_snapshot_id"] = db.create_snapshot(conn, account["id"], code, cap, notes)
                        st.rerun()
                    except Exception as e:  # noqa: BLE001
                        st.error(f"Could not create snapshot: {e}")
    st.sidebar.divider()
    st.sidebar.caption(("OCR: " + OCR_MSG) if OCR_OK else ("OCR unavailable. " + OCR_MSG))
    st.sidebar.caption(f"Data folder: {DATA_DIR}")
    return page, account, snapshot


def combine_dt(d: date | None, t: time | None) -> str | None:
    if d is None:
        return None
    if t is None:
        return d.isoformat()
    return datetime.combine(d, t).isoformat(timespec="minutes")


def split_dt(value: str | None) -> tuple[date | None, time | None]:
    if not value:
        return None, None
    try:
        if "T" in value or " " in value:
            dt = datetime.fromisoformat(value)
            return dt.date(), dt.time()
        return date.fromisoformat(value), None
    except ValueError:
        return None, None


def to_date(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def need_context(account, snapshot) -> bool:
    if not account:
        st.info("Add an Instagram account in the sidebar to begin.")
        return False
    if not snapshot:
        st.info("Create a snapshot in the sidebar to begin.")
        return False
    return True


# --- Import --------------------------------------------------------------------

def run_ocr_for(file_row: dict) -> str:
    try:
        lines = ocr.run_ocr(DATA_DIR / file_row["stored_path"])
        db.set_ocr_result(conn, file_row["id"], "done", "tesseract",
                          "\n".join(l.text for l in lines), [[l.text, l.confidence] for l in lines])
        return "done"
    except Exception as e:  # noqa: BLE001
        db.set_ocr_result(conn, file_row["id"], "error", "tesseract", f"OCR error: {e}", None)
        return f"error: {e}"


def page_import(account, snapshot):
    st.header("Import")
    if not need_context(account, snapshot):
        return
    st.write(f"Importing into **@{account['handle']}**, snapshot **{snapshot['code']}**.")
    tab_shots, tab_csv, tab_manual = st.tabs(["Screenshots", "CSV export", "Manual entry"])

    with tab_shots:
        rtype = st.radio("What do these screenshots show?", list(RECORD_TYPE_LABELS), horizontal=True,
                         format_func=RECORD_TYPE_LABELS.get, key="shot_rtype")
        files = st.file_uploader("Screenshots (PNG/JPG)", type=["png", "jpg", "jpeg", "webp"],
                                 accept_multiple_files=True, key="shot_files")
        grouping = st.radio("Grouping", ["same", "separate"], horizontal=True,
                            format_func={"same": "All files belong to ONE post/snapshot (e.g. several scrolls of one insights screen)",
                                         "separate": "Each file is a DIFFERENT post"}.get)
        label = st.text_input("Label for the review queue (optional)", placeholder="e.g. Aja Barber book spotlight")
        use_ocr = st.checkbox("Run local OCR to suggest values", value=OCR_OK, disabled=not OCR_OK,
                              help=None if OCR_OK else OCR_MSG)
        if st.button("Import screenshots", type="primary", disabled=not files):
            group_id = None
            imported, dups = 0, []
            with st.spinner("Storing files" + (" and running local OCR" if use_ocr else "") + "..."):
                for f in files:
                    content = f.getvalue()
                    existing = db.find_source_by_hash(conn, db.sha256_bytes(content))
                    if existing:
                        dups.append(f"**{f.name}** is identical to '{existing['original_filename']}' imported "
                                    f"{existing['imported_at']} (@{existing['handle']}, snapshot {existing['snapshot_code']}). Skipped.")
                        continue
                    if group_id is None or grouping == "separate":
                        group_id = db.create_group(conn, account["id"], snapshot["id"], rtype,
                                                   label or Path(f.name).stem)
                    row, _ = db.add_source_file(conn, DATA_DIR, f.name, content, "screenshot",
                                                account["id"], snapshot["id"], group_id)
                    if use_ocr:
                        run_ocr_for(row)
                    else:
                        db.set_ocr_result(conn, row["id"], "unavailable" if not OCR_OK else "not_run")
                    imported += 1
            for d in dups:
                st.warning("Already imported: " + d)
            if imported:
                st.success(f"Imported {imported} file(s). Originals stored unmodified. Open **Review** to check and save.")

    with tab_csv:
        rtype_c = st.radio("Rows are", list(RECORD_TYPE_LABELS), horizontal=True,
                           format_func=lambda k: {"post": "Posts (one row per post)",
                                                  "account": "Account snapshots"}[k], key="csv_rtype")
        up = st.file_uploader("CSV file (Meta Business Suite export, this app's export, or your own sheet)",
                              type=["csv"], key="csv_file")
        if up is not None:
            content = up.getvalue()
            try:
                df = csv_import.read_csv_bytes(content)
            except Exception as e:  # noqa: BLE001
                st.error(f"Could not read CSV: {e}")
                return
            st.caption(f"{len(df)} row(s), {len(df.columns)} column(s). Preview:")
            st.dataframe(df.head(10), width="stretch")
            existing = db.find_source_by_hash(conn, db.sha256_bytes(content))
            if existing:
                st.warning(f"This exact file was already imported on {existing['imported_at']} as "
                           f"'{existing['original_filename']}'. Re-importing will only add rows that are not "
                           "already recorded for the same account, post and snapshot; duplicates are skipped.")
            auto = csv_import.auto_map(list(df.columns), rtype_c)
            st.subheader("Column mapping")
            st.caption("Check every mapping. Unmapped metrics are stored as 'not captured' (blank), never 0.")
            opts = ["(not mapped)"] + list(df.columns)
            mapping = {}
            targets = [(k, csv_import.FIELD_LABELS[k]) for k in csv_import.FIELD_SYNONYMS if k in auto] + \
                      [(m.key, m.label) for m in metrics_for(rtype_c)]
            cols = st.columns(3)
            for i, (k, lab) in enumerate(targets):
                cur = auto.get(k)
                choice = cols[i % 3].selectbox(lab, opts, index=opts.index(cur) if cur in opts else 0,
                                               key=f"map_{rtype_c}_{k}")
                mapping[k] = None if choice == "(not mapped)" else choice
            c1, c2, c3, c4 = st.columns(4)
            basis = c1.selectbox("Metric basis (if not in file)", list(METRIC_BASES), index=2,
                                 format_func=METRIC_BASES.get,
                                 help="Rows whose Meta 'Date' column says 'Lifetime' are recorded as lifetime.")
            ps = c2.date_input("Reporting period start (if known)", value=None, key="csv_ps")
            pe = c3.date_input("Reporting period end (if known)", value=None, key="csv_pe")
            order = c4.selectbox("Date format in file", list(csv_import.DATE_ORDERS),
                                 format_func=csv_import.DATE_ORDERS.get)
            others = csv_import.other_account_rows(df, mapping, account["handle"])
            skip_others = False
            if others:
                names = sorted({str(df.at[i, mapping["account_username"]]) for i in others})
                st.info(f"{len(others)} row(s) were posted from other accounts ({', '.join('@' + n for n in names)}), "
                        f"usually collaboration posts. Their reach and follows are often blank.")
                skip_others = st.checkbox(f"Skip these rows (keep only @{account['handle']})", value=False)
            if rtype_c == "post" and not (mapping.get("post_key") or mapping.get("post_url")):
                st.error("Map a post ID or post URL column so each row can be identified.")
            elif st.button("Import CSV rows", type="primary"):
                row, _new = db.add_source_file(conn, DATA_DIR, up.name, content, "csv", account["id"], snapshot["id"])
                res = csv_import.import_rows(conn, df, mapping, rtype_c, account["id"], snapshot["id"], row["id"],
                                             up.name, basis, ps.isoformat() if ps else None,
                                             pe.isoformat() if pe else None, order,
                                             account["handle"], skip_others)
                st.success(f"Created {len(res.created)} record(s), marked 'unreviewed'. Review them in Records.")
                for d in res.duplicates:
                    st.warning("Duplicate skipped: " + d)
                for e in res.errors:
                    st.error(e)
                for w in res.skipped:
                    st.info("Skipped: " + w)
                for w in res.warnings:
                    st.info(w)

    with tab_manual:
        rtype_m = st.radio("Record type", list(RECORD_TYPE_LABELS), horizontal=True,
                           format_func=RECORD_TYPE_LABELS.get, key="man_rtype")
        mlabel = st.text_input("Label", key="man_label")
        if st.button("Open a blank review form"):
            gid = db.create_group(conn, account["id"], snapshot["id"], rtype_m, mlabel or "manual entry")
            st.session_state["next_review_group"] = gid
            st.session_state["next_page"] = "Review"
            st.rerun()


# --- Review --------------------------------------------------------------------

def suggestions_for(group_id: int, record_type: str) -> dict:
    per_file = []
    for f in db.group_files(conn, group_id):
        if f["ocr_lines_json"]:
            lines = [ocr.OcrLine(t, c) for t, c in json.loads(f["ocr_lines_json"])]
            per_file.append(ocr.extract_metrics(lines, record_type, f["id"]))
    return ocr.merge_suggestions(per_file)


def show_checks(metrics: dict):
    for c in calc.post_checks(metrics):
        if c.status == "discrepancy":
            st.warning(f"**{c.name}**: {c.detail}")
        elif c.status == "ok" and c.reported is not None:
            st.success(f"**{c.name}**: {c.calculated:,.0f} = {c.reported:,.0f}"
                       + (" (approximate)" if c.approximate else ""))
        elif c.calculated is not None:
            st.info(f"**{c.name}**: calculated {c.calculated:,.0f}. {c.detail}")
        else:
            st.caption(f"{c.name}: not calculated. {c.detail}")


def page_review(account, snapshot):
    st.header("Review")
    groups = db.list_groups(conn, "pending")
    if not groups:
        st.info("Nothing waiting for review. Import screenshots or open a blank form from Import.")
        return
    gids = [g["id"] for g in groups]
    if st.session_state.get("review_group") not in gids:
        st.session_state["review_group"] = gids[0]
    gid = st.selectbox("Item to review", gids, key="review_group",
                       format_func=lambda i: next(
                           f"#{g['id']} · {RECORD_TYPE_LABELS[g['record_type']]} · @{g['handle']} · {g['snapshot_code']}"
                           f" · {g['label'] or ''} ({g['file_count']} file(s))" for g in groups if g["id"] == i))
    group = next(g for g in groups if g["id"] == gid)
    rtype = group["record_type"]
    files = db.group_files(conn, gid)
    sugg = suggestions_for(gid, rtype)

    left, right = st.columns([5, 6])
    with left:
        st.subheader("Source screenshots")
        if not files:
            st.caption("Manual entry: no screenshot attached.")
        for f in files:
            st.image(str(DATA_DIR / f["stored_path"]), caption=f"{f['original_filename']} (sha256 {f['sha256'][:12]}…)",
                     width="stretch")
            with st.expander(f"Raw OCR text: {f['original_filename']} [{f['ocr_status']}]"):
                st.text(f["ocr_text"] or "(no OCR text)")
                if OCR_OK and st.button("Run OCR again", key=f"reocr_{f['id']}"):
                    run_ocr_for(f)
                    st.rerun()
                others = [g for g in groups if g["id"] != gid]
                dest = st.selectbox("Move this file to", ["(stay)", "new item"] + [g["id"] for g in others],
                                    key=f"move_{f['id']}",
                                    format_func=lambda x: x if isinstance(x, str) else f"item #{x}")
                if dest != "(stay)" and st.button("Move", key=f"domove_{f['id']}"):
                    target = dest if not isinstance(dest, str) else db.create_group(
                        conn, group["account_id"], group["snapshot_id"], rtype, f["original_filename"])
                    db.move_file_to_group(conn, f["id"], target)
                    st.rerun()
        with st.expander("Discard this item"):
            st.caption("Removes it from the review queue. Stored source files are kept for traceability.")
            if st.button("Discard", key=f"discard_{gid}"):
                db.set_group_status(conn, gid, "discarded")
                st.rerun()

    with right:
        k = f"g{gid}_"
        st.subheader(RECORD_TYPE_LABELS[rtype] + " details")
        snap = next(s for s in db.list_snapshots(conn, group["account_id"]) if s["id"] == group["snapshot_id"])
        fields = {}
        picked = None
        if rtype == "post":
            in_snap = sorted((r for r in db.list_records(conn, "post")
                              if r["account_id"] == group["account_id"] and r["snapshot_id"] == group["snapshot_id"]),
                             key=lambda r: (r["published_date"] or "", r["id"]), reverse=True)
            if in_snap:
                views = {r["id"]: db.get_record(conn, r["id"])["metrics"].get("views") or {} for r in in_snap}
                by_id = {r["id"]: r for r in in_snap}
                pid = st.selectbox(
                    f"Post already in snapshot {snap['code']} (optional)", list(by_id), index=None,
                    key=k + "pick", placeholder="Choose a post to add these screenshots to, or enter a new one below",
                    format_func=lambda i: " · ".join(x for x in (
                        by_id[i]["published_date"] or "date unknown", by_id[i]["title"] or by_id[i]["post_key"],
                        f"{format_value(views[i]['value'], 'count', bool(views[i]['is_rounded']))} views"
                        if views[i].get("status") == RECORDED else None) if x),
                    help="Match the screenshot's post by its publication date, caption and view count.")
                picked = by_id.get(pid)
        if picked:
            fields["post_url"] = picked["post_url"]
            post_key = picked["post_key"]
            st.caption(f"Post ID {picked['post_key']}" + (f" · {picked['post_url']}" if picked["post_url"] else ""))
        elif rtype == "post":
            fields["post_url"] = st.text_input("Post URL", key=k + "url")
            derived = db.post_key_from_url(fields["post_url"])
            post_key = st.text_input("Stable post/content ID", key=k + "key",
                                     placeholder=derived or "shortcode from URL, or your own ID",
                                     help="Left blank, the shortcode from the post URL is used.")
            post_key = post_key.strip() or derived or ""
            fields["title"] = st.text_input("Short title", key=k + "title", value=group["label"] or "")
            c1, c2, c3 = st.columns(3)
            pub = c1.date_input("Publication date (if known)", value=None, key=k + "pub",
                                help="From the post's own date, not from event dates printed in the artwork.")
            fields["published_date"] = pub.isoformat() if pub else None
            fields["content_type"] = c2.selectbox("Content type", CONTENT_TYPES, index=None, key=k + "ctype")
            fields["paid_status"] = c3.selectbox("Paid/organic", PAID_STATUSES, key=k + "paid")
        else:
            post_key = db.ACCOUNT_POST_KEY
        match = db.find_matching_record(conn, rtype, group["account_id"], group["snapshot_id"], post_key,
                                        fields.get("post_url"))
        if match:
            what = f"this post (record #{match['id']}" + (f", {match['title']}" if match.get("title") else "") + ")" \
                if rtype == "post" else f"this account (record #{match['id']})"
            st.info(f"Snapshot {snap['code']} already has a record for {what}, imported from "
                    f"{match['source_kind'].upper()}. Saving **adds to that record**: blank metrics are filled; "
                    "values already stored are never overwritten, and differences are flagged.")
        sd, stt = split_dt(snap["capture_datetime"])
        c1, c2 = st.columns(2)
        cd = c1.date_input("Capture date (if known)", value=sd, key=k + "capd",
                           help="When the figures were on screen. Not the import date.")
        ct = c2.time_input("Capture time (if known)", value=stt, key=k + "capt")
        fields["capture_datetime"] = combine_dt(cd, ct)
        c1, c2, c3 = st.columns(3)
        fields["metric_basis"] = c1.selectbox("Metric basis", list(METRIC_BASES), index=2, key=k + "basis",
                                              format_func=METRIC_BASES.get)
        p1 = c2.date_input("Reporting period start", value=None, key=k + "ps")
        p2 = c3.date_input("Reporting period end", value=None, key=k + "pe")
        fields["period_start"] = p1.isoformat() if p1 else None
        fields["period_end"] = p2.isoformat() if p2 else None
        fields["notes"] = st.text_area("Notes", key=k + "notes", height=68)

        st.subheader("Metrics")
        st.caption("Type values exactly as shown: `5,029`, `1.6K`, `1.2%`. Use `--` if Instagram shows --, "
                   "`?` if obscured/unreadable, and leave blank if not captured. Blank is never treated as 0.")
        parsed_now, inputs = {}, {}
        current_group = None
        cols = None
        for i, m in enumerate(metrics_for(rtype)):
            if m.group != current_group:
                current_group = m.group
                st.markdown(f"**{m.group}**")
                cols = st.columns(2)
                i_in_group = 0
            s = sugg.get(m.key)
            wkey = k + "m_" + m.key
            if wkey not in st.session_state:
                st.session_state[wkey] = s.parsed.display if s and s.parsed.display else ""
            col = cols[i_in_group % 2]
            i_in_group += 1
            text = col.text_input(m.label, key=wkey, help=m.help or None)
            p = parse_display(text, m.kind)
            parsed_now[m.key] = p
            inputs[m.key] = text
            notes = []
            if p.status == RECORDED:
                notes.append(format_value(p.value, m.kind, p.is_rounded))
                if p.is_rounded:
                    notes.append("rounded")
            elif p.status != "missing":
                notes.append(p.status + (f" ({p.note})" if p.note else ""))
            if s:
                notes.append(f"OCR: '{s.source_line}'" + (f" conf {s.confidence:.0f}" if s.confidence is not None else ""))
                notes.extend(s.flags)
            if notes:
                col.caption(" · ".join(notes))

        metric_rows = {key: {"status": p.status, "value": p.value, "is_rounded": p.is_rounded}
                       for key, p in parsed_now.items()}
        if rtype == "post":
            st.subheader("Checks")
            if match:
                # Blank form fields would be filled from the record, so check the combined values.
                stored = db.get_record(conn, match["id"])["metrics"]
                metric_rows = {key: row if row["status"] != "missing" or key not in stored else stored[key]
                               for key, row in metric_rows.items()}
                st.caption(f"Including values already stored in record #{match['id']}.")
            show_checks(metric_rows)

        unreadable = [m.label for m in metrics_for(rtype) if parsed_now[m.key].status == UNREADABLE]
        if unreadable:
            st.warning("Flagged as unreadable (saved blank, marked for review): " + ", ".join(unreadable))

        def build_metric_inputs() -> dict:
            metric_inputs = {}
            for m in metrics_for(rtype):
                p = parsed_now[m.key]
                s = sugg.get(m.key)
                if s and inputs[m.key].strip() == (s.parsed.display or ""):
                    metric_inputs[m.key] = db.MetricInput(p, s.source_file_id, f"OCR line: {s.source_line}",
                                                          s.confidence, flags=list(s.flags))
                elif s:
                    metric_inputs[m.key] = db.MetricInput(
                        p, s.source_file_id, f"Entered in review; OCR had suggested {s.parsed.display!r} "
                                             f"from line {s.source_line!r}", s.confidence,
                        flags=["corrected from OCR suggestion"] if p.status != "missing" else [])
                else:
                    ref = (f"Entered in review from {', '.join(f['original_filename'] for f in files)}"
                           if files else "Entered manually") if p.status != "missing" else None
                    metric_inputs[m.key] = db.MetricInput(p, files[0]["id"] if len(files) == 1 and p.status != "missing"
                                                          else None, ref)
            return metric_inputs

        sources = {f["id"]: "screenshot" for f in files}
        if match:
            plan = db.fill_record_gaps(conn, match["id"], fields, build_metric_inputs(), dry_run=True)
            basis_clash = "unknown" not in (fields["metric_basis"], match["metric_basis"]) \
                and fields["metric_basis"] != match["metric_basis"]
            cap = (fields["capture_datetime"] or "")[:10]
            rec_cap = (match["capture_datetime"] or snap["capture_datetime"] or "")[:10]
            st.subheader(f"Adding to record #{match['id']}")
            if plan:
                st.dataframe(pd.DataFrame([{
                    "Item": r["label"], "Stored now": r["stored"] or "(blank)", "From this form": r["new"],
                    "Result": {"fill": "will be filled", "same": "matches (noted as confirmed)",
                               "conflict": "DIFFERENT: stored value kept, flagged for review"}[r["action"]]}
                    for r in plan]), hide_index=True, width="stretch")
            else:
                st.caption("Nothing to add yet: enter the values the record is missing.")
            if basis_clash:
                st.error(f"Record #{match['id']} is {METRIC_BASES[match['metric_basis']].lower()} but this form says "
                         f"{METRIC_BASES[fields['metric_basis']].lower()}. Values on different bases can't share a "
                         "record; use a separate snapshot.")
            if cap and rec_cap and cap != rec_cap:
                st.warning(f"These screenshots were captured {cap}, but the record's figures are from {rec_cap}. "
                           "Lifetime numbers grow over time, so the record would mix two moments. Prefer screenshots "
                           "taken the same day, or use a separate snapshot.")
        confirmed = st.checkbox("I have compared every value above with the source screenshot(s)"
                                if files else "I have checked these values", key=k + "confirm")
        label = f"Add to record #{match['id']}" if match else "Save record"
        if st.button(label, type="primary", disabled=not confirmed or bool(match and basis_clash), key=k + "save"):
            if rtype == "post" and not post_key:
                st.error("Enter a post URL or a stable post/content ID.")
                return
            metric_inputs = build_metric_inputs()
            if match:
                note = f"added from review item #{gid}" + (f" (captured {cap})" if cap else "") + \
                       (f"; {fields['notes']}" if fields.get("notes") else "")
                done = db.fill_record_gaps(conn, match["id"], fields, metric_inputs, sources, note)
                db.set_group_status(conn, gid, "saved", match["id"])
                counts = {a: sum(r["action"] == a for r in done) for a in ("fill", "same", "conflict")}
                st.toast(f"Record #{match['id']}: {counts['fill']} filled, {counts['same']} confirmed, "
                         f"{counts['conflict']} flagged.")
                st.rerun()
            any_ocr = any(f["ocr_status"] == "done" for f in files)
            try:
                rid = db.save_record(conn, rtype, group["account_id"], group["snapshot_id"], post_key, fields,
                                     metric_inputs, source_kind="ocr" if any_ocr else "manual",
                                     review_status=db.REVIEW_REVIEWED, group_id=gid,
                                     source_file_ids=sources)
            except (db.DuplicateRecordError, ValueError) as e:
                st.error(str(e))
                return
            db.set_group_status(conn, gid, "saved", rid)
            st.toast(f"Saved record #{rid}.")
            st.rerun()


# --- Records -------------------------------------------------------------------

def metric_detail_table(rec: dict) -> pd.DataFrame:
    rows = []
    for m in metrics_for(rec["record_type"]):
        mv = rec["metrics"].get(m.key, {})
        changed = (mv.get("orig_display_text"), mv.get("orig_status")) != (mv.get("display_text"), mv.get("status"))
        rows.append({
            "Metric": m.label,
            "Value": format_value(mv.get("value"), m.kind, bool(mv.get("is_rounded")), mv.get("status", "missing")),
            "Displayed": mv.get("display_text"),
            "Status": mv.get("status"),
            "Needs review": "yes" if mv.get("needs_review") else "",
            "Flags": mv.get("flags"),
            "Source": mv.get("source_filename"),
            "Source text": mv.get("source_ref"),
            "Originally imported": (mv.get("orig_display_text") or f"({mv.get('orig_status')})") if changed else "",
        })
    return pd.DataFrame(rows)


def page_records(account, snapshot):
    st.header("Records")
    tab_posts, tab_accounts = st.tabs(["Posts", "Account snapshots"])
    for tab, rtype in ((tab_posts, "post"), (tab_accounts, "account")):
        with tab:
            records = reports.load_records(conn, rtype)
            if not records:
                st.info("No saved records yet.")
                continue
            c1, c2, c3, c4 = st.columns(4)
            handles = sorted({r["handle"] for r in records})
            f_acc = c1.multiselect("Account", handles, key=f"fa_{rtype}")
            codes = sorted({r["snapshot_code"] for r in records})
            f_snap = c2.multiselect("Snapshot", codes, key=f"fs_{rtype}")
            f_rev = c3.multiselect("Review status", ["unreviewed", "reviewed"], key=f"fr_{rtype}")
            f_type = c4.multiselect("Content type", CONTENT_TYPES, key=f"ft_{rtype}") if rtype == "post" else []
            c5, c6 = st.columns([3, 1])
            text = c5.text_input("Search title / post ID / notes", key=f"fq_{rtype}")
            only_issues = c6.checkbox("Only items needing attention", key=f"fi_{rtype}")

            def keep(r):
                if f_acc and r["handle"] not in f_acc:
                    return False
                if f_snap and r["snapshot_code"] not in f_snap:
                    return False
                if f_rev and r["review_status"] not in f_rev:
                    return False
                if f_type and r["content_type"] not in f_type:
                    return False
                if text and text.lower() not in " ".join(str(r.get(x) or "") for x in ("title", "post_key", "notes", "post_url")).lower():
                    return False
                if only_issues:
                    issues = r["review_status"] != "reviewed" or any(m["needs_review"] for m in r["metrics"].values())
                    if rtype == "post":
                        issues = issues or any(c.status == "discrepancy" for c in calc.post_checks(r["metrics"]))
                    if not issues:
                        return False
                return True

            shown = [r for r in records if keep(r)]
            df, _ = (reports.post_details if rtype == "post" else reports.account_snapshots)(conn, shown)
            if df.empty:
                st.info("No records match the filters.")
                continue
            pct_cols = [m.label for m in metrics_for(rtype) if m.kind == "percent"]
            view = df.copy()
            for c in pct_cols:
                view[c] = view[c].map(lambda v: None if v is None or pd.isna(v) else f"{v:g}%")
            st.dataframe(view, width="stretch", hide_index=True)
            st.caption("Blank metric = not recorded (see quality columns). Rounded values are listed in 'Rounded values'.")

            rid = st.selectbox("Open record", [r["id"] for r in shown], key=f"open_{rtype}",
                               format_func=lambda i: next(
                                   f"#{r['id']} · {r['title'] or r['post_key']} · {r['snapshot_code']}" if rtype == "post"
                                   else f"#{r['id']} · @{r['handle']} · {r['snapshot_code']}" for r in shown if r["id"] == i))
            record_detail(db.get_record(conn, rid), records)


def record_detail(rec: dict, all_records: list[dict]):
    rtype = rec["record_type"]
    st.subheader(f"Record #{rec['id']}" + (f": {rec['title'] or rec['post_key']}" if rtype == "post" else ""))
    st.write(f"@{rec['handle']} · snapshot **{rec['snapshot_code']}** · basis **{METRIC_BASES[rec['metric_basis']]}**"
             f" · captured {rec['capture_datetime'] or 'unknown'} · imported {rec['imported_at']}"
             f" · source {rec['source_kind']} · **{rec['review_status']}**")
    if rec["review_status"] != "reviewed":
        st.warning("Not yet reviewed: these values are not confirmed.")
        if st.button("Mark as reviewed", key=f"rev_{rec['id']}"):
            db.set_review_status(conn, rec["id"], db.REVIEW_REVIEWED, "marked reviewed in Records")
            st.rerun()
    t1, t2, t3, t4 = st.tabs(["Values & sources", "Compare snapshots", "Edit", "History"])
    with t1:
        st.dataframe(metric_detail_table(rec), width="stretch", hide_index=True)
        if rtype == "post":
            show_checks(rec["metrics"])
        imgs = [s for s in rec["sources"] if s["kind"] == "screenshot"]
        for s in rec["sources"]:
            st.caption(f"Source: {s['original_filename']} · {s['kind']} · sha256 {s['sha256']} · imported {s['imported_at']}")
        if imgs:
            cols = st.columns(min(3, len(imgs)))
            for i, s in enumerate(imgs):
                cols[i % len(cols)].image(str(DATA_DIR / s["stored_path"]), caption=s["original_filename"])
    with t2:
        same = sorted([r for r in all_records if r["account_id"] == rec["account_id"] and r["post_key"] == rec["post_key"]],
                      key=lambda r: r["snapshot_id"])
        if len(same) < 2:
            st.info("Only one snapshot recorded for this " + ("post." if rtype == "post" else "account."))
        else:
            ids = [r["id"] for r in same]
            fmt = lambda i: next(f"{r['snapshot_code']} (#{r['id']}, {METRIC_BASES[r['metric_basis']]})" for r in same if r["id"] == i)
            c1, c2 = st.columns(2)
            a = c1.selectbox("Earlier", ids, index=0, format_func=fmt, key=f"cmpa_{rec['id']}")
            b = c2.selectbox("Later", ids, index=len(ids) - 1, format_func=fmt, key=f"cmpb_{rec['id']}")
            ra, rb = next(r for r in same if r["id"] == a), next(r for r in same if r["id"] == b)
            ok, reason = calc.comparable(ra, rb)
            (st.success if ok else st.warning)(("Comparable: " if ok else "Not comparable: ") + reason)
            ch = calc.snapshot_changes(ra, rb, [m.key for m in metrics_for(rtype)])
            labels = {m.key: m for m in metrics_for(rtype)}
            st.dataframe(pd.DataFrame([{
                "Metric": labels[c["metric"]].label,
                "Earlier": format_value(ra["metrics"][c["metric"]]["value"], labels[c["metric"]].kind,
                                        bool(ra["metrics"][c["metric"]]["is_rounded"]), ra["metrics"][c["metric"]]["status"]),
                "Later": format_value(rb["metrics"][c["metric"]]["value"], labels[c["metric"]].kind,
                                      bool(rb["metrics"][c["metric"]]["is_rounded"]), rb["metrics"][c["metric"]]["status"]),
                "Change": None if c["change"] is None else (("≈" if c["approximate"] else "") + f"{c['change']:+,g}"
                                                            + ("pp" if labels[c["metric"]].kind == "percent" else "")),
                "Note": c["note"]} for c in ch]), width="stretch", hide_index=True)
    with t3:
        with st.form(f"edit_{rec['id']}"):
            st.caption("Corrections keep the originally imported value and are logged in History.")
            changes = {}
            if rtype == "post":
                changes["post_url"] = st.text_input("Post URL", rec["post_url"] or "")
                changes["title"] = st.text_input("Short title", rec["title"] or "")
                pub = st.date_input("Publication date", value=to_date(rec["published_date"]))
                changes["published_date"] = pub.isoformat() if pub else None
                ct = rec["content_type"]
                changes["content_type"] = st.selectbox("Content type", CONTENT_TYPES,
                                                       index=CONTENT_TYPES.index(ct) if ct in CONTENT_TYPES else None)
                changes["paid_status"] = st.selectbox("Paid/organic", PAID_STATUSES,
                                                      index=PAID_STATUSES.index(rec["paid_status"] or "unknown"))
            d, t = split_dt(rec["capture_datetime"])
            c1, c2 = st.columns(2)
            cd = c1.date_input("Capture date", value=d)
            ctm = c2.time_input("Capture time", value=t)
            changes["capture_datetime"] = combine_dt(cd, ctm)
            bases = list(METRIC_BASES)
            changes["metric_basis"] = st.selectbox("Metric basis", bases, index=bases.index(rec["metric_basis"]),
                                                   format_func=METRIC_BASES.get)
            c1, c2 = st.columns(2)
            p1 = c1.date_input("Period start", value=to_date(rec["period_start"]))
            p2 = c2.date_input("Period end", value=to_date(rec["period_end"]))
            changes["period_start"] = p1.isoformat() if p1 else None
            changes["period_end"] = p2.isoformat() if p2 else None
            changes["notes"] = st.text_area("Notes", rec["notes"] or "")
            st.markdown("**Metrics** (`--` unavailable, `?` unreadable, blank = not captured)")
            new_texts = {}
            cols = st.columns(3)
            for i, m in enumerate(metrics_for(rtype)):
                mv = rec["metrics"][m.key]
                cur = mv["display_text"] or ("?" if mv["status"] == UNREADABLE else "")
                new_texts[m.key] = cols[i % 3].text_input(m.label, cur)
            reason = st.text_input("Reason for change (recorded in history)")
            if st.form_submit_button("Save corrections"):
                metric_changes = {}
                for m in metrics_for(rtype):
                    mv = rec["metrics"][m.key]
                    cur = mv["display_text"] or ("?" if mv["status"] == UNREADABLE else "")
                    if new_texts[m.key].strip() != cur:
                        metric_changes[m.key] = parse_display(new_texts[m.key], m.kind)
                n = db.update_record(conn, rec["id"], changes, metric_changes, reason)
                st.success(f"{n} change(s) saved." if n else "No changes.")
                if n:
                    st.rerun()
        with st.expander("Delete record"):
            st.caption("Removes the saved record and its edit history. Source files stay stored; a screenshot "
                       "item returns to the review queue.")
            sure = st.checkbox("Yes, delete this record", key=f"del_ok_{rec['id']}")
            if st.button("Delete", disabled=not sure, key=f"del_{rec['id']}"):
                db.delete_record(conn, rec["id"])
                st.rerun()
    with t4:
        h = db.edit_history(conn, rec["id"])
        if h:
            st.dataframe(pd.DataFrame(h).drop(columns=["id", "record_id"]), width="stretch", hide_index=True)
        else:
            st.caption("No edits since import.")


# --- Summary -------------------------------------------------------------------

def page_summary(account, snapshot):
    st.header("Summary")
    posts = reports.load_records(conn, "post")
    accts = reports.load_records(conn, "account")
    s = reports.summary(conn, posts, accts)
    view = s.copy()
    view["Value"] = view["Value"].map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v))
                                      else (f"{v:,.0f}" if isinstance(v, (int, float)) else str(v)))
    st.dataframe(view, width="stretch", hide_index=True)
    st.subheader("Items needing attention")
    rows = []
    for r in posts + accts:
        problems = []
        if r["review_status"] != "reviewed":
            problems.append("not reviewed")
        unread = [k for k, m in r["metrics"].items() if m["status"] == UNREADABLE]
        if unread:
            problems.append("unreadable: " + ", ".join(unread))
        if r["record_type"] == "post":
            problems += [c.detail for c in calc.post_checks(r["metrics"]) if c.status == "discrepancy"]
        if problems:
            rows.append({"Record": r["id"], "Type": r["record_type"],
                         "Item": r["title"] or (r["post_key"] if r["record_type"] == "post" else "@" + r["handle"]),
                         "Snapshot": r["snapshot_code"], "Issues": " | ".join(problems)})
    if rows:
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    else:
        st.success("No open issues.")
    log = reports.content_log(conn, posts)
    if not log.empty:
        st.subheader("Content log (latest snapshot per post)")
        st.dataframe(log, width="stretch", hide_index=True)


# --- Export --------------------------------------------------------------------

def page_export(account, snapshot):
    st.header("Export")
    st.caption("Files are generated on this computer. Copies are also saved in the data/exports folder.")
    tables = reports.build_tables(conn)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    xlsx = reports.to_xlsx(tables)
    zipped = reports.to_csv_zip(tables)
    c1, c2 = st.columns(2)
    if c1.download_button("Download Excel workbook (.xlsx)", xlsx, f"sfwc_instagram_metrics_{stamp}.xlsx",
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary"):
        (DATA_DIR / "exports" / f"sfwc_instagram_metrics_{stamp}.xlsx").write_bytes(xlsx)
    if c2.download_button("Download all sheets as CSV (.zip)", zipped, f"sfwc_instagram_metrics_csv_{stamp}.zip",
                          "application/zip"):
        (DATA_DIR / "exports" / f"sfwc_instagram_metrics_csv_{stamp}.zip").write_bytes(zipped)
    st.subheader("Individual CSV files")
    cols = st.columns(4)
    for i, (name, (df, _)) in enumerate(tables.items()):
        cols[i % 4].download_button(f"{name} ({len(df)} rows)", reports.to_csv(df),
                                    f"{name.lower().replace(' ', '_')}_{stamp}.csv", "text/csv", key=f"csv_{name}")
    st.caption("Google Sheets: File > Import > Upload, choose the .xlsx (keeps types and highlighting) or a CSV.")

    st.subheader("Fill an existing tracker (optional)")
    st.caption("Upload e.g. SFWC_Instagram_Metrics_Tracker.xlsx. Its headers are matched to exported columns and rows "
               "are appended to a copy. Your original file is not changed.")
    tpl = st.file_uploader("Tracker workbook", type=["xlsx"], key="tracker")
    if tpl is not None:
        try:
            filled, report = reports.fill_tracker(tpl.getvalue(), tables)
        except Exception as e:  # noqa: BLE001
            st.error(f"Could not read the workbook: {e}")
        else:
            for line in report:
                st.write("- " + line)
            st.download_button("Download filled copy", filled, f"{Path(tpl.name).stem}_filled_{stamp}.xlsx",
                               "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


PAGES = {"Import": page_import, "Review": page_review, "Records": page_records,
         "Summary": page_summary, "Export": page_export}

page, account, snapshot = sidebar()
PAGES[page](account, snapshot)

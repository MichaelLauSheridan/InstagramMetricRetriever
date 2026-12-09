import io
from datetime import date

import pandas as pd
from openpyxl import Workbook, load_workbook

from conftest import EXAMPLE_POST_VALUES, save_example
from sfwc_metrics import csv_import, db, reports

META_CSV = (
    "Post ID,Account username,Description,Publish time,Permalink,Post type,Date,Views,Reach,Likes,Shares,Follows,Comments,Saves\n"
    "111,test_account,\"Book spotlight\nlong caption\",10/21/2026 10:15,https://www.instagram.com/p/AAA111/,IG carousel,Lifetime,\"5,029\",3100,95,4,0,3,6\n"
    "222,test_account,Event recap,10/22/2026 09:00,https://www.instagram.com/reel/BBB222/,IG reel,Lifetime,1.6K,,--,0,,1,2\n"
).encode("utf-8")


def test_csv_import_meta_export(conn, ctx, tmp_path):
    df = csv_import.read_csv_bytes(META_CSV)
    mapping = csv_import.auto_map(list(df.columns), "post")
    assert mapping["views"] == "Views" and mapping["accounts_reached"] == "Reach"
    assert mapping["viewers"] is None  # Reach is never treated as Viewers
    assert mapping["post_key"] == "Post ID" and mapping["meta_date"] == "Date"
    src, _ = db.add_source_file(conn, tmp_path, "export.csv", META_CSV, "csv", ctx["account_id"], ctx["snapshot_id"])
    res = csv_import.import_rows(conn, df, mapping, "post", ctx["account_id"], ctx["snapshot_id"], src["id"],
                                 "export.csv", date_order="mdy")
    assert len(res.created) == 2 and not res.errors
    r1, r2 = (db.get_record(conn, i) for i in res.created)
    assert r1["metric_basis"] == "lifetime" and r1["published_date"] == "2026-10-21"
    assert r1["content_type"] == "carousel" and r2["content_type"] == "reel"
    assert r1["title"] == "Book spotlight..."  # caption shortened to a title, marked with ...
    assert r1["review_status"] == "unreviewed" and r1["source_kind"] == "csv"
    m2 = r2["metrics"]
    assert m2["views"]["value"] == 1600 and m2["views"]["is_rounded"]
    assert m2["accounts_reached"]["status"] == "missing"       # blank cell
    assert m2["likes"]["status"] == "unavailable"              # "--"
    assert m2["shares"]["value"] == 0 and m2["shares"]["status"] == "recorded"
    assert m2["viewers"]["status"] == "missing"                # not in file
    assert "row 3" in m2["views"]["source_ref"]

    # Re-importing the same rows into the same snapshot creates nothing new.
    again = csv_import.import_rows(conn, df, mapping, "post", ctx["account_id"], ctx["snapshot_id"], src["id"],
                                   "export.csv", date_order="mdy")
    assert again.created == [] and len(again.duplicates) == 2


def test_ambiguous_dates_not_guessed():
    assert csv_import.parse_date("03/04/2026", "auto") == (None, "ambiguous date '03/04/2026' (choose a date format)")
    assert csv_import.parse_date("25/04/2026", "auto")[0] == "2026-04-25"
    assert csv_import.parse_date("2026-04-03")[0] == "2026-04-03"


def _xlsx(conn):
    tables = reports.build_tables(conn)
    return tables, load_workbook(io.BytesIO(reports.to_xlsx(tables)))


def test_xlsx_types_and_quality_marking(conn, ctx):
    save_example(conn, **ctx, published_date="2026-10-14",
                 values=dict(EXAMPLE_POST_VALUES, viewers="3.1K", accounts_engaged="--"))
    tables, wb = _xlsx(conn)
    assert {"Summary", "Content log", "Post details", "Account snapshots", "Legend"} <= set(wb.sheetnames)
    ws = wb["Post details"]
    hdr = {c.value: c.column for c in ws[1]}
    row = 2
    cell = lambda name: ws.cell(row=row, column=hdr[name])
    assert cell("Views").value == 5029 and isinstance(cell("Views").value, int)
    assert abs(cell("Followers (% of views)").value - 0.012) < 1e-9
    assert cell("Followers (% of views)").number_format == "0.0%"
    assert cell("Viewers").value == 3100 and cell("Viewers").fill.fgColor.rgb.endswith("FFF2CC")
    assert cell("Accounts engaged").value is None  # unavailable stays blank, not 0
    assert cell("External link taps").value == 0   # genuine zero kept
    assert cell("Accounts reached").value is None
    assert cell("Publication date").value.date() == date(2026, 10, 14)
    assert cell("Calc: reported interactions minus itemized").value == 4
    assert "difference +4" in cell("Discrepancies").value
    assert "Viewers (3.1K)" in cell("Rounded values").value
    assert "Accounts engaged" in cell("Unavailable (--)").value
    assert cell("Review status").value == "reviewed"


def test_csv_export_percent_and_blanks(conn, ctx):
    save_example(conn, **ctx)
    df, _ = reports.post_details(conn)
    text = reports.to_csv(df).decode("utf-8-sig")
    back = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
    assert back.loc[0, "Followers (% of views)"] == "1.2%"
    assert back.loc[0, "Views"] == "5029"
    assert back.loc[0, "Accounts reached"] == ""
    assert back.loc[0, "External link taps"] == "0"


def test_summary_uses_latest_snapshot_and_does_not_sum_viewers(conn, ctx):
    save_example(conn, **ctx)
    s2 = db.create_snapshot(conn, ctx["account_id"], "SNAP-002")
    save_example(conn, ctx["account_id"], s2, values=dict(EXAMPLE_POST_VALUES, views="6,000"))
    save_example(conn, **ctx, post_key="OTHERPOST", values={"views": "100"})
    s = reports.summary(conn).set_index("Item")
    assert s.loc["Post records (post x snapshot)", "Value"] == 3
    assert s.loc["Posts tracked", "Value"] == 2
    assert s.loc["Sum of views", "Value"] == 6100  # 6,000 (latest) + 100, not 5,029 + 6,000 + 100
    assert pd.isna(s.loc["Viewers / accounts reached", "Value"])
    assert "1 post(s) without a recorded value" in s.loc["Sum of likes", "Notes"]


def test_csv_round_trip_of_own_export(conn, ctx, tmp_path):
    save_example(conn, **ctx, post_url="https://www.instagram.com/p/TESTFIXTURE1/")
    df, _ = reports.post_details(conn)
    content = reports.to_csv(df)
    s2 = db.create_snapshot(conn, ctx["account_id"], "SNAP-RT")
    df2 = csv_import.read_csv_bytes(content)
    mapping = csv_import.auto_map(list(df2.columns), "post")
    mapping["snapshot_code"] = None
    src, _ = db.add_source_file(conn, tmp_path, "rt.csv", content, "csv", ctx["account_id"], s2)
    res = csv_import.import_rows(conn, df2, mapping, "post", ctx["account_id"], s2, src["id"], "rt.csv")
    assert len(res.created) == 1, res
    m = db.get_record(conn, res.created[0])["metrics"]
    assert m["follower_views_pct"]["value"] == 1.2
    assert m["views"]["value"] == 5029 and m["accounts_reached"]["status"] == "missing"


def test_fill_existing_tracker(conn, ctx):
    save_example(conn, **ctx)
    wb = Workbook()
    ws = wb.active
    ws.title = "Posts"
    ws.append(["Post", "Date posted", "Snapshot", "Views", "Likes", "Follower views", "Unrelated column"])
    buf = io.BytesIO()
    wb.save(buf)
    out, report = reports.fill_tracker(buf.getvalue(), reports.build_tables(conn))
    ws2 = load_workbook(io.BytesIO(out))["Posts"]
    assert ws2.cell(row=2, column=4).value == 5029
    assert abs(ws2.cell(row=2, column=6).value - 0.012) < 1e-9
    assert ws2.cell(row=2, column=7).value is None
    assert "Unrelated column" in report[0]


def test_date_order_detected_from_unambiguous_dates():
    assert csv_import.detect_date_order(["09/09/2026 07:05", "10/30/2026 09:02"]) == "mdy"
    assert csv_import.detect_date_order(["09/09/2026", "30/10/2026"]) == "dmy"
    assert csv_import.detect_date_order(["09/09/2026", "10/06/2026"]) is None
    assert csv_import.detect_date_order(["10/30/2026", "30/10/2026"]) is None  # contradictory


def test_rows_from_other_accounts_noted_or_skipped(conn, ctx, tmp_path):
    csv = ("Post ID,Account username,Permalink,Publish time,Date,Views\n"
           "1,musey.ca,https://www.instagram.com/p/AAA/,09/09/2026 07:05,Lifetime,10\n"
           "2,partner,https://www.instagram.com/p/BBB/,10/30/2026 09:02,Lifetime,20\n").encode()
    df = csv_import.read_csv_bytes(csv)
    mapping = csv_import.auto_map(list(df.columns), "post")
    row, _ = db.add_source_file(conn, tmp_path, "e.csv", csv, "csv", ctx["account_id"], ctx["snapshot_id"])
    res = csv_import.import_rows(conn, df, mapping, "post", ctx["account_id"], ctx["snapshot_id"], row["id"],
                                 "e.csv", account_handle="@Musey.ca", skip_other_accounts=True)
    assert len(res.created) == 1 and len(res.skipped) == 1 and not res.warnings
    rec = db.get_record(conn, res.created[0])
    assert rec["published_date"] == "2026-09-09"  # order taken from the unambiguous 10/30 row
    db.delete_record(conn, rec["id"])
    res = csv_import.import_rows(conn, df, mapping, "post", ctx["account_id"], ctx["snapshot_id"], row["id"],
                                 "e.csv", account_handle="musey.ca")
    assert len(res.created) == 2
    assert "collaboration" in db.get_record(conn, res.created[1])["notes"]

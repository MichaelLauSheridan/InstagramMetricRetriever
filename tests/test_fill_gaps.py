"""Adding screenshot values to a record imported from a CSV export."""
from sfwc_metrics import csv_import, db
from sfwc_metrics.parsing import parse_display
from sfwc_metrics.metrics import POST_BY_KEY

CSV = ("Post ID,Permalink,Publish time,Date,Views,Reach,Likes,Comments,Saves,Shares\n"
       "18109770692174687,https://www.instagram.com/p/Ddoe4awlwlX/,09/23/2026 07:04,Lifetime,5029,2871,95,3,6,4\n").encode()


def mi(values, fid=None):
    return {k: db.MetricInput(parse_display(v, POST_BY_KEY[k].kind), fid, f"OCR line: {k} {v}")
            for k, v in values.items()}


def csv_record(conn, ctx, tmp_path):
    df = csv_import.read_csv_bytes(CSV)
    row, _ = db.add_source_file(conn, tmp_path, "export.csv", CSV, "csv", ctx["account_id"], ctx["snapshot_id"])
    res = csv_import.import_rows(conn, df, csv_import.auto_map(list(df.columns), "post"), "post",
                                 ctx["account_id"], ctx["snapshot_id"], row["id"], "export.csv")
    return res.created[0]


def test_screenshot_matches_csv_record_by_url(conn, ctx, tmp_path):
    rid = csv_record(conn, ctx, tmp_path)
    # Screenshot form only knows the URL shortcode; the CSV used Meta's numeric Post ID.
    m = db.find_matching_record(conn, "post", ctx["account_id"], ctx["snapshot_id"], "Ddoe4awlwlX")
    assert m and m["id"] == rid
    m = db.find_matching_record(conn, "post", ctx["account_id"], ctx["snapshot_id"], None,
                                "https://www.instagram.com/p/Ddoe4awlwlX/?img_index=1")
    assert m and m["id"] == rid
    assert db.find_matching_record(conn, "post", ctx["account_id"], ctx["snapshot_id"], "OTHER") is None


def test_save_record_refuses_same_post_under_other_id(conn, ctx, tmp_path):
    csv_record(conn, ctx, tmp_path)
    try:
        db.save_record(conn, "post", ctx["account_id"], ctx["snapshot_id"], "Ddoe4awlwlX", {}, {}, "manual")
        raise AssertionError("duplicate saved")
    except db.DuplicateRecordError:
        pass


def test_fill_gaps_never_overwrites(conn, ctx, tmp_path):
    rid = csv_record(conn, ctx, tmp_path)
    shot, _ = db.add_source_file(conn, tmp_path, "insights.png", b"png-bytes", "screenshot",
                                 ctx["account_id"], ctx["snapshot_id"])
    values = {"interactions": "112", "viewers": "2,871", "views_from_home": "4,100", "likes": "95",
              "views": "5,040", "follower_views_pct": "12.5%"}
    plan = db.fill_record_gaps(conn, rid, {"title": "Consumed"}, mi(values, shot["id"]), dry_run=True)
    assert {r["item"]: r["action"] for r in plan} == {
        "title": "fill", "interactions": "fill", "viewers": "fill", "views_from_home": "fill",
        "follower_views_pct": "fill", "likes": "same", "views": "conflict"}
    assert db.get_record(conn, rid)["metrics"]["interactions"]["status"] == "missing"  # dry run wrote nothing

    db.fill_record_gaps(conn, rid, {"title": "Consumed"}, mi(values, shot["id"]), {shot["id"]: "screenshot"}, "test")
    rec = db.get_record(conn, rid)
    met = rec["metrics"]
    assert met["interactions"]["value"] == 112 and met["interactions"]["source_file_id"] == shot["id"]
    assert met["interactions"]["orig_display_text"] == "112"  # a filled gap is its first value
    assert met["follower_views_pct"]["value"] == 12.5
    assert met["views"]["value"] == 5029 and met["views"]["needs_review"] == 1  # CSV value kept, flagged
    assert "5,040" in met["views"]["flags"]
    assert "confirmed by screenshot" in met["likes"]["flags"] and met["likes"]["needs_review"] == 0
    assert met["comments"]["value"] == 3  # untouched
    assert rec["title"] == "Consumed" and rec["source_kind"] == "csv" and rec["review_status"] == "unreviewed"
    assert {s["original_filename"] for s in rec["sources"]} == {"export.csv", "insights.png"}
    fields = [h["field"] for h in db.edit_history(conn, rid)]
    assert "metric:interactions" in fields and "conflict:views" in fields and "metric:views" not in fields


def test_fill_gaps_then_checks_run(conn, ctx, tmp_path):
    from sfwc_metrics import calc
    rid = csv_record(conn, ctx, tmp_path)
    db.fill_record_gaps(conn, rid, {}, mi({"interactions": "112"}))
    check = calc.post_checks(db.get_record(conn, rid)["metrics"])[0]
    assert check.calculated == 108 and check.difference == 4 and check.status == "discrepancy"

import pytest

from conftest import EXAMPLE_POST_VALUES, metric_inputs, save_example
from sfwc_metrics import calc, db
from sfwc_metrics.parsing import parse_display


def test_example_fixture_acceptance_checks(conn, ctx):
    rid = save_example(conn, **ctx)
    rec = db.get_record(conn, rid)
    checks = calc.post_checks(rec["metrics"])
    inter, views = checks[0], checks[1]
    assert inter.calculated == 108
    assert inter.reported == 112
    assert inter.difference == 4
    assert inter.status == "discrepancy"
    assert views.calculated == 5029 and views.difference == 0 and views.status == "ok"
    # Source values are untouched by the checks.
    assert rec["metrics"]["interactions"]["value"] == 112
    assert rec["metrics"]["follower_views_pct"]["value"] == 1.2
    assert all(c.status == "ok" for c in checks[2:])


def test_missing_vs_zero_stored(conn, ctx):
    rid = save_example(conn, **ctx, values={"views": "5,029", "follows": "0", "shares": "--"})
    m = db.get_record(conn, rid)["metrics"]
    assert m["follows"]["value"] == 0 and m["follows"]["status"] == "recorded"
    assert m["shares"]["value"] is None and m["shares"]["status"] == "unavailable"
    assert m["likes"]["value"] is None and m["likes"]["status"] == "missing"
    # Itemized total needs all four, so it is not calculated.
    assert calc.itemized_interactions(m) is None


def test_rounded_value_kept_with_display(conn, ctx):
    rid = save_example(conn, **ctx, values={"views": "1.6K"})
    v = db.get_record(conn, rid)["metrics"]["views"]
    assert v["value"] == 1600 and v["is_rounded"] == 1 and v["display_text"] == "1.6K"
    assert v["orig_display_text"] == "1.6K"


def test_unreadable_flagged_and_blank(conn, ctx):
    rid = save_example(conn, **ctx, values={"likes": "?"})
    v = db.get_record(conn, rid)["metrics"]["likes"]
    assert v["value"] is None and v["status"] == "unreadable" and v["needs_review"] == 1


def test_duplicate_record_prevented(conn, ctx):
    save_example(conn, **ctx)
    with pytest.raises(db.DuplicateRecordError):
        save_example(conn, **ctx)


def test_later_snapshot_creates_history(conn, ctx):
    r1 = save_example(conn, **ctx)
    s2 = db.create_snapshot(conn, ctx["account_id"], "SNAP-002")
    later = dict(EXAMPLE_POST_VALUES, views="6,100", likes="101")
    r2 = save_example(conn, ctx["account_id"], s2, values=later)
    assert r1 != r2
    a, b = db.get_record(conn, r1), db.get_record(conn, r2)
    assert a["metrics"]["views"]["value"] == 5029  # earlier record not overwritten
    changes = {c["metric"]: c for c in calc.snapshot_changes(a, b, ["views", "likes", "saves"])}
    assert changes["views"]["change"] == 1071
    assert changes["likes"]["change"] == 6
    assert changes["saves"]["change"] == 0


def test_snapshot_changes_require_comparable_basis(conn, ctx):
    r1 = save_example(conn, **ctx, metric_basis="lifetime")
    s2 = db.create_snapshot(conn, ctx["account_id"], "SNAP-002")
    r2 = save_example(conn, ctx["account_id"], s2, metric_basis="unknown")
    s3 = db.create_snapshot(conn, ctx["account_id"], "SNAP-003")
    r3 = save_example(conn, ctx["account_id"], s3, metric_basis="selected_period",
                      period_start="2026-10-01", period_end="2026-10-07")
    s4 = db.create_snapshot(conn, ctx["account_id"], "SNAP-004")
    r4 = save_example(conn, ctx["account_id"], s4, metric_basis="selected_period",
                      period_start="2026-10-01", period_end="2026-10-31")
    g = lambda i: db.get_record(conn, i)
    assert calc.comparable(g(r1), g(r2))[0] is False
    assert calc.comparable(g(r1), g(r3))[0] is False
    assert calc.comparable(g(r3), g(r4))[0] is False
    assert all(c["change"] is None for c in calc.snapshot_changes(g(r1), g(r2), ["views"]))


def test_reimport_same_file_detected(conn, ctx, tmp_path):
    content = b"\x89PNG fake screenshot bytes"
    row, new = db.add_source_file(conn, tmp_path, "shot.png", content, "screenshot", ctx["account_id"], ctx["snapshot_id"])
    assert new
    stored = tmp_path / row["stored_path"]
    assert stored.read_bytes() == content  # unmodified copy
    row2, new2 = db.add_source_file(conn, tmp_path, "renamed copy.png", content, "screenshot",
                                    ctx["account_id"], ctx["snapshot_id"])
    assert not new2 and row2["id"] == row["id"] and row2["original_filename"] == "shot.png"


def test_corrections_keep_original_and_history(conn, ctx):
    rid = save_example(conn, **ctx)
    n = db.update_record(conn, rid, {"title": "Corrected title"},
                         {"likes": parse_display("96")}, note="checked screenshot")
    assert n == 2
    rec = db.get_record(conn, rid)
    assert rec["metrics"]["likes"]["value"] == 96
    assert rec["metrics"]["likes"]["orig_display_text"] == "95"
    assert rec["metrics"]["likes"]["orig_value"] == 95
    hist = db.edit_history(conn, rid)
    assert {h["field"] for h in hist} == {"title", "metric:likes"}
    assert any(h["old_value"] == "95" and h["new_value"] == "96" for h in hist)


def test_account_snapshot_is_separate(conn, ctx):
    from sfwc_metrics.metrics import ACCOUNT_BY_KEY
    rid = db.save_record(conn, "account", ctx["account_id"], ctx["snapshot_id"], None,
                         {"metric_basis": "unknown"},
                         {"followers": db.MetricInput(parse_display("4.1K", ACCOUNT_BY_KEY["followers"].kind))},
                         source_kind="manual")
    rec = db.get_record(conn, rid)
    assert rec["post_key"] == db.ACCOUNT_POST_KEY
    assert rec["metrics"]["followers"]["value"] == 4100 and rec["metrics"]["followers"]["is_rounded"]
    with pytest.raises(db.DuplicateRecordError):
        db.save_record(conn, "account", ctx["account_id"], ctx["snapshot_id"], None, {}, {}, source_kind="manual")


def test_post_key_from_url():
    assert db.post_key_from_url("https://www.instagram.com/p/DAbc_12-x/?img_index=1") == "DAbc_12-x"
    assert db.post_key_from_url("https://www.instagram.com/sfwc/reel/XYZ123/") == "XYZ123"
    assert db.post_key_from_url("not a url") is None

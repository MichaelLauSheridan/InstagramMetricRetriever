"""Shared test setup.

TEST FIXTURE ONLY: the example post below is the acceptance-check record from the
project brief. It is not production data and is never written to the real database
(each test uses a temporary folder).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sfwc_metrics import db  # noqa: E402
from sfwc_metrics.parsing import parse_display  # noqa: E402
from sfwc_metrics.metrics import POST_BY_KEY  # noqa: E402

EXAMPLE_POST_TITLE = "TEST FIXTURE - Consumed by Aja Barber book spotlight"
EXAMPLE_POST_VALUES = {
    "views": "5,029",
    "viewers": "3,143",
    "interactions": "112",
    "likes": "95",
    "comments": "3",
    "saves": "6",
    "shares": "4",
    "accounts_engaged": "99",
    "follower_views_pct": "1.2%",
    "non_follower_views_pct": "98.8%",
    "views_from_home": "3,851",
    "views_from_profile": "1,087",
    "views_from_other": "91",
    "profile_activity": "3",
    "profile_visits": "3",
    "external_link_taps": "0",
    "business_address_taps": "0",
    "follows": "0",
}


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    yield c
    c.close()


@pytest.fixture
def ctx(conn):
    aid = db.create_account(conn, "@test_account")
    sid = db.create_snapshot(conn, aid, "SNAP-001", "2026-10-21T10:15")
    return {"account_id": aid, "snapshot_id": sid}


def metric_inputs(values: dict) -> dict:
    return {k: db.MetricInput(parse_display(v, POST_BY_KEY[k].kind), source_ref="test fixture")
            for k, v in values.items()}


def save_example(conn, account_id, snapshot_id, values=None, **fields):
    fields = {"title": EXAMPLE_POST_TITLE, "metric_basis": "lifetime", "content_type": "carousel", **fields}
    return db.save_record(conn, "post", account_id, snapshot_id, fields.pop("post_key", "TESTFIXTURE1"),
                          fields, metric_inputs(values or EXAMPLE_POST_VALUES), source_kind="manual",
                          review_status=db.REVIEW_REVIEWED)

"""Derived figures and consistency checks.

Nothing here changes stored values: checks only report discrepancies.
"""
from __future__ import annotations

from dataclasses import dataclass

from .metrics import POST_BY_KEY

ITEMIZED_KEYS = ("likes", "comments", "saves", "shares")
VIEW_SOURCE_KEYS = ("views_from_home", "views_from_profile", "views_from_other")
PROFILE_ACTIVITY_KEYS = ("profile_visits", "external_link_taps", "business_address_taps", "follows")


@dataclass
class Check:
    name: str
    calculated: float | None
    reported: float | None
    difference: float | None
    approximate: bool
    status: str  # "ok", "discrepancy", "not_calculable"
    detail: str


def _recorded(metrics: dict, key: str):
    """Return (value, is_rounded) if the metric has a recorded number, else None."""
    m = metrics.get(key)
    if not m or m.get("status") != "recorded" or m.get("value") is None:
        return None
    return float(m["value"]), bool(m.get("is_rounded"))


def _sum_check(metrics: dict, name: str, part_keys: tuple, total_key: str | None,
               tolerance: float = 0.0) -> Check:
    parts = [_recorded(metrics, k) for k in part_keys]
    missing = [POST_BY_KEY[k].label for k, p in zip(part_keys, parts) if p is None]
    if missing:
        return Check(name, None, None, None, False, "not_calculable",
                     "Needs all of: " + ", ".join(POST_BY_KEY[k].label for k in part_keys)
                     + ". Not recorded: " + ", ".join(missing))
    calculated = sum(p[0] for p in parts)
    approx = any(p[1] for p in parts)
    total = _recorded(metrics, total_key) if total_key else None
    if total is None:
        return Check(name, calculated, None, None, approx, "ok" if not total_key else "not_calculable",
                     f"Calculated {calculated:,.0f}; reported {POST_BY_KEY[total_key].label} not recorded" if total_key
                     else f"Calculated {calculated:,.0f}")
    approx = approx or total[1]
    diff = total[0] - calculated
    if approx:
        status = "ok" if abs(diff) <= max(tolerance, 0.05 * max(total[0], 1)) else "discrepancy"
        detail = "Uses rounded values; difference is approximate."
    else:
        status = "ok" if abs(diff) <= tolerance else "discrepancy"
        detail = ""
    if status == "discrepancy":
        detail = (f"Reported {POST_BY_KEY[total_key].label.lower()} = {total[0]:,.0f}, calculated = {calculated:,.0f}, "
                  f"difference {diff:+,.0f}. Source values are unchanged. " + detail).strip()
    return Check(name, calculated, total[0], diff, approx, status, detail)


def post_checks(metrics: dict) -> list[Check]:
    """Consistency checks for a post record's metrics dict (metric_key -> row dict)."""
    checks = [
        _sum_check(metrics, "Likes + comments + saves + shares vs reported interactions",
                   ITEMIZED_KEYS, "interactions"),
        _sum_check(metrics, "Views from Home + Profile + Other vs views", VIEW_SOURCE_KEYS, "views"),
        _sum_check(metrics, "Profile activity components vs profile activity",
                   PROFILE_ACTIVITY_KEYS, "profile_activity"),
    ]
    if checks[2].status == "discrepancy":
        checks[2].detail += " Instagram may count other actions (e.g. contact button taps) here."
    if checks[0].status == "discrepancy":
        checks[0].detail += " Instagram's total may include actions not itemized (e.g. reposts)."
    f = _recorded(metrics, "follower_views_pct")
    nf = _recorded(metrics, "non_follower_views_pct")
    if f and nf:
        total = f[0] + nf[0]
        ok = abs(total - 100) <= 0.15 or (f[1] or nf[1])
        checks.append(Check("Followers % + non-followers % = 100%", total, 100.0, total - 100,
                            f[1] or nf[1], "ok" if ok else "discrepancy",
                            "" if ok else f"Percentages add to {total:g}%"))
    return checks


def itemized_interactions(metrics: dict):
    """Likes + comments + saves + shares, or None unless all four are recorded."""
    c = post_checks(metrics)[0]
    return c.calculated


def comparable(rec_a: dict, rec_b: dict) -> tuple[bool, str]:
    """Can metrics of two snapshots of the same post be subtracted meaningfully?"""
    if rec_a["record_type"] != rec_b["record_type"] or rec_a["post_key"] != rec_b["post_key"] \
            or rec_a["account_id"] != rec_b["account_id"]:
        return False, "Different posts/accounts"
    ba, bb = rec_a.get("metric_basis") or "unknown", rec_b.get("metric_basis") or "unknown"
    if "unknown" in (ba, bb):
        return False, "Measurement basis is unknown for at least one snapshot"
    if ba != bb:
        return False, f"Different measurement bases ({ba} vs {bb})"
    if ba == "selected_period":
        pa = (rec_a.get("period_start"), rec_a.get("period_end"))
        pb = (rec_b.get("period_start"), rec_b.get("period_end"))
        if None in pa or None in pb:
            return False, "Reporting period not recorded"
        if pa != pb:
            return False, "Different reporting periods; figures cover different windows"
    return True, "Both lifetime" if ba == "lifetime" else "Same reporting period"


def snapshot_changes(rec_old: dict, rec_new: dict, keys: list[str]) -> list[dict]:
    """Per-metric change between two snapshots, only if they are comparable."""
    ok, reason = comparable(rec_old, rec_new)
    out = []
    for k in keys:
        a = _recorded(rec_old["metrics"], k)
        b = _recorded(rec_new["metrics"], k)
        if not ok:
            out.append({"metric": k, "change": None, "approximate": False, "note": reason})
        elif a is None or b is None:
            out.append({"metric": k, "change": None, "approximate": False,
                        "note": "Not recorded in both snapshots"})
        else:
            out.append({"metric": k, "change": b[0] - a[0], "approximate": a[1] or b[1],
                        "note": "Approximate (rounded value)" if (a[1] or b[1]) else ""})
    return out

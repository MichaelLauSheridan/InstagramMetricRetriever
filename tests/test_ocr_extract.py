"""Extraction from OCR text lines (no Tesseract needed: lines are synthetic)."""
from sfwc_metrics.ocr import OcrLine, extract_metrics, merge_suggestions


def lines(*texts, conf=95.0):
    return [OcrLine(t, conf) for t in texts]


INSIGHTS_TEXT = lines(
    "Post insights",
    "Oct 21, 2026",            # a date: must not become a metric or a publication date
    "Overview",
    "Views 5,029",
    "Interactions 112",
    "Profile activity 3",
    "Views",
    "5,029",
    "Followers 1.2%",
    "Non-followers 98.8%",
    "Viewers 3,143",
    "Top sources of views",
    "Home 3,851",
    "Profile 1,087",
    "Other 91",
    "Interactions",
    "Likes 95",
    "Comments 3",
    "Saves 6",
    "Shares 4",
    "Accounts engaged 99",
    "Profile visits 3",
    "External link taps 0",
    "Business address taps --",
    "Follows 0",
)


def test_extracts_labelled_values():
    s = extract_metrics(INSIGHTS_TEXT, "post", source_file_id=7)
    v = {k: x.parsed.value for k, x in s.items()}
    assert v["views"] == 5029 and v["viewers"] == 3143 and v["interactions"] == 112
    assert v["likes"] == 95 and v["comments"] == 3 and v["saves"] == 6 and v["shares"] == 4
    assert v["accounts_engaged"] == 99
    assert v["follower_views_pct"] == 1.2 and v["non_follower_views_pct"] == 98.8
    assert v["views_from_home"] == 3851 and v["views_from_profile"] == 1087 and v["views_from_other"] == 91
    assert v["profile_activity"] == 3 and v["profile_visits"] == 3
    assert v["external_link_taps"] == 0 and s["external_link_taps"].parsed.status == "recorded"
    assert v["follows"] == 0
    assert s["business_address_taps"].parsed.status == "unavailable"
    assert s["likes"].source_line == "Likes 95" and s["likes"].source_file_id == 7
    # Viewers are never put into accounts reached.
    assert "accounts_reached" not in s


def test_value_first_and_multi_pair_lines():
    s = extract_metrics(lines("1.6K Views", "Likes 95 Comments 3"), "post")
    assert s["views"].parsed.value == 1600 and s["views"].parsed.is_rounded
    assert s["likes"].parsed.value == 95 and s["comments"].parsed.value == 3


def test_low_confidence_and_garbled_values_flagged():
    s = extract_metrics([OcrLine("Saves 6", 40.0), OcrLine("Shares 4O", 90.0)], "post")
    assert any("low OCR confidence" in f for f in s["saves"].flags)
    assert "shares" not in s or s["shares"].parsed.value is None


def test_conflicting_values_across_screenshots_flagged():
    a = extract_metrics(lines("Likes 95"), "post", 1)
    b = extract_metrics(lines("Likes 96"), "post", 2)
    merged = merge_suggestions([a, b])
    assert merged["likes"].parsed.value == 95
    assert any("96" in f for f in merged["likes"].flags)


def test_unlabelled_numbers_ignored():
    s = extract_metrics(lines("95  3  4  6", "October 21 2026 event"), "post")
    assert s == {}


def test_account_followers_count_vs_percent():
    s = extract_metrics(lines("Followers 4,120", "Followers 12.5%"), "account")
    assert s["followers"].parsed.value == 4120
    assert s["account_follower_views_pct"].parsed.value == 12.5

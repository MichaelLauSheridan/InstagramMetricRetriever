"""Metric registry.

Each metric keeps the name Instagram shows for it. Similar-sounding metrics
(for example "Viewers" and "Accounts reached") are separate keys and are never
substituted for one another.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class MetricDef:
    key: str
    label: str  # the platform's wording, shown in the UI and exports
    kind: str  # "count" or "percent"
    group: str
    ocr_labels: tuple[str, ...] = ()
    csv_headers: tuple[str, ...] = field(default=())
    help: str = ""


POST_METRICS: list[MetricDef] = [
    # Core
    MetricDef("views", "Views", "count", "Core", ("views", "total views"), ("views", "plays")),
    MetricDef("viewers", "Viewers", "count", "Core", ("viewers",), ("viewers",),
              help="Instagram's 'Viewers'. Not the same metric as 'Accounts reached'."),
    MetricDef("accounts_reached", "Accounts reached", "count", "Core", ("accounts reached",),
              ("reach", "accounts reached"),
              help="Only fill if the screen/export literally says Reach / Accounts reached."),
    MetricDef("interactions", "Interactions", "count", "Core",
              ("interactions", "content interactions", "post interactions", "total interactions"),
              ("interactions", "total interactions", "content interactions")),
    MetricDef("likes", "Likes", "count", "Core", ("likes",), ("likes",)),
    MetricDef("comments", "Comments", "count", "Core", ("comments",), ("comments",)),
    MetricDef("saves", "Saves", "count", "Core", ("saves",), ("saves", "saved")),
    MetricDef("shares", "Shares", "count", "Core", ("shares",), ("shares",)),
    MetricDef("reposts", "Reposts", "count", "Core", ("reposts",), ("reposts",),
              help="Shown by Instagram on some posts; not part of the likes+comments+saves+shares check."),
    MetricDef("accounts_engaged", "Accounts engaged", "count", "Core", ("accounts engaged",),
              ("accounts engaged",)),
    # Audience / sources
    MetricDef("follower_views_pct", "Followers (% of views)", "percent", "Views breakdown",
              ("followers", "from followers"), ("follower views %", "followers %")),
    MetricDef("non_follower_views_pct", "Non-followers (% of views)", "percent", "Views breakdown",
              ("non-followers", "non followers", "nonfollowers", "from non-followers"),
              ("non-follower views %", "non-followers %")),
    MetricDef("views_from_home", "Views from Home", "count", "Views breakdown", ("home",),
              ("views from home", "home")),
    MetricDef("views_from_profile", "Views from Profile", "count", "Views breakdown", ("profile",),
              ("views from profile",)),
    MetricDef("views_from_other", "Views from Other", "count", "Views breakdown", ("other",),
              ("views from other", "other")),
    # Profile activity
    MetricDef("profile_activity", "Profile activity", "count", "Profile activity", ("profile activity",),
              ("profile activity",)),
    MetricDef("profile_visits", "Profile visits", "count", "Profile activity", ("profile visits",),
              ("profile visits",)),
    MetricDef("external_link_taps", "External link taps", "count", "Profile activity",
              ("external link taps",), ("external link taps", "link clicks")),
    MetricDef("business_address_taps", "Business address taps", "count", "Profile activity",
              ("business address taps",), ("business address taps",)),
    MetricDef("follows", "Follows", "count", "Profile activity", ("follows",), ("follows",)),
]

ACCOUNT_METRICS: list[MetricDef] = [
    MetricDef("followers", "Followers", "count", "Account", ("followers", "total followers"),
              ("followers", "total followers", "follower count")),
    MetricDef("following", "Following", "count", "Account", ("following",), ("following",)),
    MetricDef("posts_count", "Posts", "count", "Account", ("posts",), ("posts", "media count")),
    MetricDef("account_views", "Views", "count", "Period activity", ("views",), ("views",)),
    MetricDef("account_viewers", "Viewers", "count", "Period activity", ("viewers",), ("viewers",)),
    MetricDef("account_accounts_reached", "Accounts reached", "count", "Period activity",
              ("accounts reached",), ("reach", "accounts reached")),
    MetricDef("account_interactions", "Interactions", "count", "Period activity",
              ("interactions", "total interactions"), ("interactions", "total interactions")),
    MetricDef("account_accounts_engaged", "Accounts engaged", "count", "Period activity",
              ("accounts engaged",), ("accounts engaged",)),
    MetricDef("account_follower_views_pct", "Followers (% of views)", "percent", "Period activity",
              ("followers",), ("follower views %",)),
    MetricDef("account_non_follower_views_pct", "Non-followers (% of views)", "percent", "Period activity",
              ("non-followers", "non followers"), ("non-follower views %",)),
    MetricDef("account_profile_visits", "Profile visits", "count", "Period activity", ("profile visits",),
              ("profile visits",)),
    MetricDef("account_external_link_taps", "External link taps", "count", "Period activity",
              ("external link taps",), ("external link taps",)),
    MetricDef("account_new_follows", "Follows", "count", "Period activity", ("follows",), ("follows",)),
]

POST_BY_KEY = {m.key: m for m in POST_METRICS}
ACCOUNT_BY_KEY = {m.key: m for m in ACCOUNT_METRICS}

CONTENT_TYPES = ["post", "carousel", "reel", "story", "other"]
METRIC_BASES = {
    "lifetime": "Lifetime",
    "selected_period": "Selected period",
    "unknown": "Unknown",
}
PAID_STATUSES = ["unknown", "organic", "paid/boosted"]


def metrics_for(record_type: str) -> list[MetricDef]:
    return POST_METRICS if record_type == "post" else ACCOUNT_METRICS


def metric_def(record_type: str, key: str) -> MetricDef:
    return (POST_BY_KEY if record_type == "post" else ACCOUNT_BY_KEY)[key]

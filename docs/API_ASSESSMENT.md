# Optional: official Instagram API collection (assessment)

Status: **not implemented**. The local import, review and export workflow is complete and
does not depend on it. This note records what the official API can and cannot supply,
based on Meta's documentation checked on 2026-11-03:

- Media insights: https://developers.facebook.com/docs/instagram-platform/reference/instagram-media/insights
- Account insights: https://developers.facebook.com/docs/instagram-platform/api-reference/instagram-user/insights
- Overview: https://developers.facebook.com/docs/instagram-platform/insights

Check these pages again before building anything. Meta changes metric names often, and
several metrics below are marked "in development".

## Route that fits SFWC

Use the **Instagram API with Instagram Login** (host `graph.instagram.com`). It needs:

1. The SFWC Instagram account to be a **Business or Creator** (professional) account.
   Personal accounts are not supported.
2. A Meta developer app (developers.facebook.com) with the *Instagram* product added and
   "Business Login for Instagram" configured.
3. Permissions `instagram_business_basic` and `instagram_business_manage_insights`.
   **Standard Access** is enough for an account you own or manage that has been added to the app
   in the App Dashboard. Accounts you don't manage need Advanced Access and App Review.
4. Someone with admin rights on the Instagram account completes Meta's own login/consent screen
   to issue an Instagram User access token. This app would never ask for the Instagram
   password or read browser cookies.

The alternative is the **Instagram API with Facebook Login** (`graph.facebook.com`). It needs a linked
Facebook Page and the permissions `instagram_basic`, `instagram_manage_insights` and `pages_read_engagement`.
It adds `total_likes`/`total_comments`/`total_views`, which include ads.

## Metric mapping (media insights, `GET /<MEDIA_ID>/insights`)

| App metric (Instagram app wording) | API metric | Notes |
|---|---|---|
| Views | `views` | Marked "in development". Organic only, ads excluded. |
| Viewers | none | **Not available.** Don't substitute `reach`. |
| Accounts reached | `reach` | Estimated. Separate from Viewers. |
| Interactions | `total_interactions` | Marked "in development". Organic only. |
| Likes | `likes` | Feed and Reels |
| Comments | `comments` | Feed and Reels |
| Saves | `saved` | Feed and Reels |
| Shares | `shares` | |
| Reposts | `reposts` | |
| Accounts engaged | none | Not listed at media level |
| Followers / Non-followers % of views | none at media level | The account-level `views` lists a `follower_type` breakdown, but it's not documented |
| Views from Home / Profile / Other | none | **Not available.** Screenshot only. |
| Profile activity | `profile_activity` | Feed and Story. `action_type` breakdown: BIO_LINK_CLICKED, CALL, DIRECTION, EMAIL, TEXT, OTHER |
| Profile visits | `profile_visits` | Feed and Story |
| External link taps | `profile_activity` with `action_type=BIO_LINK_CLICKED` | Close, but not labelled identically. Keep it as a separate metric if added. |
| Business address taps | `profile_activity` with `action_type=DIRECTION` | Same caveat |
| Follows | `follows` | Feed and Story |

Account level (`GET /<IG_USER_ID>/insights`, `period=day`, `metric_type=total_value`):
`views`, `reach` (with `follow_type` breakdown), `accounts_engaged`, `total_interactions`, `likes`,
`comments`, `saves`, `shares`, `reposts`, `replies`, `profile_links_taps`, `follows_and_unfollows`,
and demographics. The total follower count is the `followers_count` field on the IG User node.

## Documented limitations that matter for impact reporting

- Unavailable data comes back as an **empty data set, not 0**. That matches this app's null handling.
- Data can be delayed up to 48 hours.
- Media metrics are stored for up to 2 years. Account ("user") metrics are kept for up to 90 days, so a
  scheduled pull would be needed to keep history.
- Story metrics only exist for 24 hours. Values under 5 return an error.
- Some account metrics (follower count and demographics, follows/unfollows) are missing for
  accounts with fewer than 100 followers.
- `impressions` is deprecated (for media created after 2 July 2024, and for all versions from 21 April 2025).
- Media *inside* a carousel album has no insights. Query the album itself.

## If it is added later (design notes)

- Keep the token in a `.env` file or the Windows Credential Manager, never in source control.
  `.env` is already in `.gitignore`. Redact it from logs: log only the last 4 characters.
- Use read-only GET calls only. Store each pull as a new snapshot with `source_kind='api'`,
  `metric_basis='lifetime'` and the API response as the source reference.
- Map only the metrics in the table above. Leave Viewers and the Home/Profile/Other sources blank
  (status "missing") unless they come from a screenshot.
- Records pulled from the API still appear as `unreviewed` until someone checks them.

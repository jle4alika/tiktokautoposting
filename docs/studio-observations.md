# TikTok Studio reconciliation observations

These are observations from a read-only visit to the account's Studio content page,
not a supported API contract. Do not use them alone to mark a queued post as
scheduled or published. Revalidate after interface changes.

On 2026-12-28, Studio requested `/tiktok/creator/manage/item_list/v1/` and returned
JSON containing `item_list`, `cursor`, `has_more`, and `status_code`. The item
records observed included `item_id`, `status`, `item_type`, `create_time`,
`post_time`, `schedule_time`, and `vid`. IDs and time fields were strings, while
`status` and `item_type` were integers. `has_more` was a boolean and `cursor`
was an integer. The page made multiple requests with different page sizes and
filters; inspecting a single response is insufficient to enumerate posts.

A status value of 102 appeared on existing items. In a read-only check, all
seven visible video links in each account matched item IDs with status 102.
This observation alone does not establish that status 102 always means published. `schedule_time` was nonzero even on those existing items, so a
nonzero field alone cannot be treated as evidence of a future scheduled post.
No scheduled item has yet been independently verified against this response.
Never infer absence or retry an uncertain submission from an incomplete page.

To implement reliable reconciliation, compare the Studio item identity and
state against an independently verified scheduled post, then again after it
publishes. Validate pagination, account identity, time-zone conversion,
concurrent manual uploads, inaccessible or deleted items, and changed response
shapes. Fail closed if identification is ambiguous. A submission receipt must
be tied to the exact account and media; identical captions are not sufficient.

The official Content Posting API offers a documented status endpoint for posts
created through that API using its `publish_id`; it cannot be assumed to track
uploads made through the Studio browser UI. See
https://developers.tiktok.com/docs/en/content-posting-api-track-post-status.

"""Gatekeeper approval endpoint (Lambda Function URL).

The human control plane. Three actions, all via GET:
  action=approve  + id + token : publish the pending digest
  action=reject   + id + token : keep it private
  action=view     + id         : public page, only served once published
"""

import os
import secrets
from datetime import datetime, timezone

import boto3
import markdown

table = boto3.resource("dynamodb").Table(os.environ["APPROVALS_TABLE"])

PAGE_TEMPLATE = """\
<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  body {{ font-family: -apple-system, "Segoe UI", sans-serif; margin: 0;
         background: #f5f5f4; color: #1c1917; }}
  main {{ max-width: 720px; margin: 0 auto; padding: 2rem 1.25rem 4rem; }}
  .card {{ background: #fff; border-radius: 12px; padding: 2rem;
           box-shadow: 0 1px 3px rgba(0,0,0,.08); }}
  h1, h2 {{ line-height: 1.3; }}
  a {{ color: #b45309; }}
  .meta {{ color: #78716c; font-size: .85rem; margin-bottom: 1.5rem; }}
  .badge {{ display: inline-block; padding: .15rem .6rem; border-radius: 999px;
            font-size: .8rem; font-weight: 600; }}
  .ok {{ background: #dcfce7; color: #166534; }}
  .no {{ background: #fee2e2; color: #991b1b; }}
</style>
</head>
<body><main><div class="card">{body}</div></main></body>
</html>
"""


def respond(status_code, title, body_html):
    return {
        "statusCode": status_code,
        "headers": {"Content-Type": "text/html; charset=utf-8"},
        "body": PAGE_TEMPLATE.format(title=title, body=body_html),
    }


def view_url_for(event, item_id):
    domain = event["requestContext"]["domainName"]
    return f"https://{domain}/?action=view&id={item_id}"


def handler(event, context):
    params = event.get("queryStringParameters") or {}
    action = params.get("action", "view")
    item_id = params.get("id", "")

    item = table.get_item(Key={"id": item_id}).get("Item") if item_id else None
    if item is None:
        return respond(404, "Not found", "<h1>Not found</h1>")

    if action == "view":
        if item["status"] != "published":
            return respond(
                404,
                "Not published",
                "<h1>Not published</h1><p>This digest is private. The human"
                " has not approved publishing it (or rejected it).</p>",
            )
        digest_html = markdown.markdown(item["digest_md"], extensions=["tables"])
        published_at = item.get("published_at", "")
        return respond(
            200,
            f"Gatekeeper digest {item_id}",
            f'<span class="badge ok">published</span>'
            f'<p class="meta">Drafted autonomously by Gatekeeper, published'
            f" after human approval at {published_at}.</p>{digest_html}",
        )

    token = params.get("token", "")
    if not secrets.compare_digest(token, item.get("token", "")):
        return respond(403, "Forbidden", "<h1>Forbidden</h1><p>Bad token.</p>")

    if action == "approve":
        if item["status"] == "pending":
            table.update_item(
                Key={"id": item_id},
                UpdateExpression="SET #s = :published, published_at = :now",
                ConditionExpression="#s = :pending",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":published": "published",
                    ":pending": "pending",
                    ":now": datetime.now(timezone.utc).isoformat(),
                },
            )
        elif item["status"] != "published":
            return respond(
                409,
                "Already decided",
                f"<h1>Already {item['status']}</h1><p>This digest was already"
                f" {item['status']} and cannot be published.</p>",
            )
        url = view_url_for(event, item_id)
        return respond(
            200,
            "Published",
            f'<span class="badge ok">approved</span><h1>Digest published</h1>'
            f'<p>Public URL: <a href="{url}">{url}</a></p>',
        )

    if action == "reject":
        if item["status"] == "pending":
            table.update_item(
                Key={"id": item_id},
                UpdateExpression="SET #s = :rejected, rejected_at = :now",
                ConditionExpression="#s = :pending",
                ExpressionAttributeNames={"#s": "status"},
                ExpressionAttributeValues={
                    ":rejected": "rejected",
                    ":pending": "pending",
                    ":now": datetime.now(timezone.utc).isoformat(),
                },
            )
            return respond(
                200,
                "Rejected",
                '<span class="badge no">rejected</span><h1>Kept private</h1>'
                "<p>The digest will not be published.</p>",
            )
        return respond(
            409,
            "Already decided",
            f"<h1>Already {item['status']}</h1>",
        )

    return respond(400, "Bad request", "<h1>Unknown action</h1>")

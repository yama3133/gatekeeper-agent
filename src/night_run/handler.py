"""Gatekeeper night run.

Wakes up on an EventBridge Scheduler cron, gathers signals autonomously
(app health, AWS news), drafts a morning digest with Bedrock, then queues
the only outward-facing action (publishing the digest) for human approval.
The approval gate is enforced here in code, not in the prompt: this function
has no code path that publishes anything.
"""

import json
import os
import secrets
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import boto3
from strands import Agent, tool
from strands.models import BedrockModel

JST = timezone(timedelta(hours=9))
NEWS_FEED_URL = "https://aws.amazon.com/about-aws/whats-new/recent/feed/"

WATCHED_APPS = json.loads(os.environ["WATCHED_APPS"])
TABLE_NAME = os.environ["APPROVALS_TABLE"]
TOPIC_ARN = os.environ["REPORT_TOPIC_ARN"]
MODEL_ID = os.environ["MODEL_ID"]
BEDROCK_REGION = os.environ.get("BEDROCK_REGION", "us-east-1")
APPROVE_BASE_URL = os.environ["APPROVE_BASE_URL"].rstrip("/")

dynamodb = boto3.resource("dynamodb")
sns = boto3.client("sns")

SYSTEM_PROMPT = """\
You are Gatekeeper, a night-shift assistant for a solo builder (an AWS Community
Builder focused on AI agents). You run unattended while the builder sleeps.

Your job tonight:
1. Call check_app_health to verify every production app is up.
2. Call fetch_aws_news to collect AWS announcements from the last 24 hours.
3. Write a morning digest in Markdown with exactly these sections:
   - "## App Health" — one line per app; lead with anything that is NOT HTTP 200
     or slower than 3000 ms. If all apps are healthy, say so in one line and
     list statuses compactly.
   - "## AWS News Picks" — pick at most 5 announcements that matter to a builder
     working with Bedrock, AI agents (AgentCore, Strands), Lambda, DynamoDB,
     Aurora DSQL, EventBridge, or serverless in general. For each: title as a
     Markdown link, then one sentence on why it matters to this builder.
     If nothing is relevant, say so honestly.
   - "## Suggested Actions" — up to 3 concrete, small actions for tomorrow,
     derived only from what you actually observed tonight.

Rules:
- Base every statement on tool output. Never invent an announcement or a status.
- Output ONLY the digest Markdown. No preamble, no closing remarks.
"""

TASK_PROMPT = (
    "It is the night run for {run_date} (JST). Gather tonight's signals and "
    "write the morning digest."
)

REPORT_TEMPLATE = """\
Gatekeeper ran autonomously tonight. Below is the morning digest it drafted.

The digest is NOT public yet. Publishing is an outward-facing action, so it is
waiting for your approval:

  APPROVE (publish): {approve_url}

  REJECT (keep private): {reject_url}

  Public URL after approval: {view_url}

----------------------------------------------------------------------

{digest_md}
"""


@tool
def check_app_health() -> str:
    """Check every watched production app over HTTPS and return a JSON list of
    name, url, HTTP status (or error), and latency in milliseconds."""
    results = []
    for app in WATCHED_APPS:
        started = time.monotonic()
        try:
            req = urllib.request.Request(
                app["url"], headers={"User-Agent": "gatekeeper-agent/1.0"}
            )
            with urllib.request.urlopen(req, timeout=10) as res:
                status = res.status
        except Exception as exc:  # noqa: BLE001 - report any failure as-is
            status = f"ERROR: {exc}"
        elapsed_ms = int((time.monotonic() - started) * 1000)
        results.append(
            {
                "name": app["name"],
                "url": app["url"],
                "status": status,
                "latency_ms": elapsed_ms,
            }
        )
    return json.dumps(results, ensure_ascii=False)


@tool
def fetch_aws_news() -> str:
    """Fetch AWS What's New announcements from roughly the last 24 hours and
    return a JSON list of title, link, and publication date."""
    req = urllib.request.Request(
        NEWS_FEED_URL, headers={"User-Agent": "gatekeeper-agent/1.0"}
    )
    with urllib.request.urlopen(req, timeout=15) as res:
        root = ET.fromstring(res.read())
    cutoff = datetime.now(timezone.utc) - timedelta(hours=26)
    items = []
    for item in root.iter("item"):
        pub_raw = item.findtext("pubDate", "")
        try:
            published = parsedate_to_datetime(pub_raw)
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            published = None
        if published is not None and published < cutoff:
            continue
        items.append(
            {
                "title": item.findtext("title", ""),
                "link": item.findtext("link", ""),
                "published": pub_raw,
            }
        )
    return json.dumps(items[:80], ensure_ascii=False)


def handler(event, context):
    run_date = datetime.now(JST).strftime("%Y-%m-%d")

    model = BedrockModel(model_id=MODEL_ID, region_name=BEDROCK_REGION)
    agent = Agent(model=model, tools=[check_app_health, fetch_aws_news],
                  system_prompt=SYSTEM_PROMPT)
    digest_md = str(agent(TASK_PROMPT.format(run_date=run_date))).strip()

    approval_id = f"{run_date}-{secrets.token_hex(4)}"
    token = secrets.token_urlsafe(24)
    dynamodb.Table(TABLE_NAME).put_item(
        Item={
            "id": approval_id,
            "token": token,
            "action_type": "publish_digest",
            "digest_md": digest_md,
            "status": "pending",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    )

    approve_url = f"{APPROVE_BASE_URL}/?action=approve&id={approval_id}&token={token}"
    reject_url = f"{APPROVE_BASE_URL}/?action=reject&id={approval_id}&token={token}"
    view_url = f"{APPROVE_BASE_URL}/?action=view&id={approval_id}"

    sns.publish(
        TopicArn=TOPIC_ARN,
        Subject=f"[Gatekeeper] Morning digest {run_date} - approval needed",
        Message=REPORT_TEMPLATE.format(
            approve_url=approve_url,
            reject_url=reject_url,
            view_url=view_url,
            digest_md=digest_md,
        ),
    )
    return {"approval_id": approval_id, "view_url": view_url}

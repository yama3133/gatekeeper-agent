# Gatekeeper

An always-on night agent that knows when to ask.

Gatekeeper wakes up at 03:00 JST every night on an EventBridge Scheduler cron —
no button, no human. It checks the health of 12 production apps, reads the AWS
What's New feed, and drafts a morning digest with Amazon Bedrock (Claude
Sonnet 4.6 via the Strands Agents SDK). Everything it does autonomously is
read-only. The one outward-facing action — publishing the digest to a public
URL — is queued behind a human approval link delivered by email.

The design rule: **the approval gate is enforced in code, not in the prompt.**
The night-run Lambda has no code path that publishes anything, and its IAM role
cannot touch the publish state. Only the approval endpoint, holding a
single-use token that never passes through the model, can flip a digest to
public.

## Architecture

![Architecture](docs/architecture.png)

```mermaid
flowchart LR
    S[EventBridge Scheduler<br/>cron 03:00 JST] --> N[Lambda: night-run<br/>Strands agent]
    N -->|Converse API| B[Amazon Bedrock<br/>Claude Sonnet 4.6]
    N -->|pending digest + token| D[(DynamoDB<br/>gatekeeper-approvals)]
    N -->|morning report<br/>+ approve/reject links| T[SNS email]
    T --> H((Human))
    H -->|clicks approve| A[Lambda: approve<br/>Function URL]
    A -->|status: published| D
    A -->|public digest page| P((Anyone))
```

- **EventBridge Scheduler** — the trigger. `cron(0 3 * * ? *)` in Asia/Tokyo.
- **Lambda (night-run)** — runs the Strands agent with two tools:
  `check_app_health` (HTTP checks against 12 production apps) and
  `fetch_aws_news` (AWS What's New RSS, last 24 h). The agent decides what is
  worth reporting; the handler then stores the digest as `pending` and emails
  the report.
- **Amazon Bedrock** — Claude Sonnet 4.6 (`us.anthropic.claude-sonnet-4-6`),
  called cross-region from Tokyo to us-east-1.
- **DynamoDB** — the approval queue. `pending` → `published` / `rejected`.
- **SNS** — delivers the morning report with approve / reject / view links.
- **Lambda (approve, Function URL)** — the human control plane. Validates the
  token with a constant-time compare and a conditional write, so a decision is
  made exactly once. The `view` action serves the digest publicly only after
  it has been approved.

## Deploy

Prerequisites: AWS CLI v2 (authenticated), Python 3.x, an email address for
reports. Bedrock model access to Claude Sonnet 4.6 in us-east-1.

```bash
scripts/package.sh                      # build the Lambda zip (python3.13/arm64)
scripts/deploy.sh you@example.com       # S3 upload + CloudFormation deploy (ap-northeast-1)
```

Confirm the SNS subscription email, then either wait for 03:00 JST or trigger
a run manually to test:

```bash
aws lambda invoke --function-name gatekeeper-night-run \
  --region ap-northeast-1 --payload '{}' /tmp/out.json && cat /tmp/out.json
```

Watched apps live in the `WATCHED_APPS` environment variable in
[infra/template.yaml](infra/template.yaml) — edit the list to watch your own.

## Why an approval gate

Scheduled agents run while you sleep, which is exactly when you cannot
supervise them. Splitting actions into "safe to do autonomously" (read-only
collection, drafting) and "needs a human" (anything the outside world can see)
keeps the agent useful without handing it the keys. The same pattern extends
to purchases, replies, and deployments — publishing a digest is just the
smallest honest example of it.

## License

MIT

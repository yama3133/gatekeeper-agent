#!/usr/bin/env bash
# Usage: scripts/deploy.sh <notify-email>
set -euo pipefail
cd "$(dirname "$0")/.."

NOTIFY_EMAIL="${1:?usage: scripts/deploy.sh <notify-email>}"
REGION=ap-northeast-1
STACK=gatekeeper-agent
ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
BUCKET="gatekeeper-artifacts-${ACCOUNT_ID}"
KEY="gatekeeper-$(date +%Y%m%d-%H%M%S).zip"

if ! aws s3api head-bucket --bucket "$BUCKET" --region "$REGION" 2>/dev/null; then
  aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
    --create-bucket-configuration "LocationConstraint=$REGION"
fi

aws s3 cp dist/gatekeeper.zip "s3://$BUCKET/$KEY" --region "$REGION"

aws cloudformation deploy \
  --region "$REGION" \
  --stack-name "$STACK" \
  --template-file infra/template.yaml \
  --capabilities CAPABILITY_IAM \
  --parameter-overrides \
    "ArtifactBucket=$BUCKET" \
    "ArtifactKey=$KEY" \
    "NotifyEmail=$NOTIFY_EMAIL"

aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query "Stacks[0].Outputs" --output table

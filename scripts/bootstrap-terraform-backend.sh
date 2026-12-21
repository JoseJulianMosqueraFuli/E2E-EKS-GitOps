#!/usr/bin/env bash
set -euo pipefail

fail() {
  echo "$*" >&2
  exit 1
}

ENVIRONMENT="${1:-dev}"
REGION="${2:-${AWS_REGION:-}}"
ACCOUNT_ID="${AWS_ACCOUNT_ID:-}"
MODE="${3:---preview}"
case "$ENVIRONMENT" in dev|staging|prod|account) ;; *) fail "Environment must be dev, staging, prod or account" ;; esac
[[ $# -le 3 && ( "$MODE" == --preview || "$MODE" == --execute ) ]] || fail "Usage: $0 <env> <region> [--execute]"
if [[ "$MODE" == --execute ]]; then
  [[ -n "$REGION" && -n "$ACCOUNT_ID" ]] || fail "Set AWS_ACCOUNT_ID and AWS_REGION before execution"
fi
[[ -z "$REGION" || "$REGION" =~ ^[a-z]{2}(-[a-z]+)+-[0-9]+$ ]] || fail "Invalid AWS region"
[[ -z "$ACCOUNT_ID" || ( "$ACCOUNT_ID" =~ ^[0-9]{12}$ && "$ACCOUNT_ID" != 000000000000 ) ]] || fail "Invalid AWS account"
BUCKET_NAME="mlops-terraform-state-${ENVIRONMENT}-${ACCOUNT_ID:-AWS_ACCOUNT_ID}-${REGION:-AWS_REGION}"
[[ ${#BUCKET_NAME} -le 63 ]] || fail "State bucket name exceeds 63 characters"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_FILE="$ROOT/infra/environments/$ENVIRONMENT/backend.hcl"
settings="$(cat <<EOF
bucket = "$BUCKET_NAME"
key = "$ENVIRONMENT/terraform.tfstate"
region = "${REGION:-AWS_REGION}"
allowed_account_ids = ["${ACCOUNT_ID:-AWS_ACCOUNT_ID}"]
use_lockfile = true
encrypt = true
kms_key_id = "arn:aws:kms:${REGION:-AWS_REGION}:${ACCOUNT_ID:-AWS_ACCOUNT_ID}:alias/aws/s3"
EOF
)"

if [[ "$MODE" == --preview ]]; then
  echo "Offline preview of infra/environments/$ENVIRONMENT/backend.hcl (no AWS calls or file writes)"
  printf '%s\n' "$settings"
  exit 0
fi

[[ ! -L "$BACKEND_FILE" ]] || fail "Refusing a symlink for backend.hcl"
if [[ -e "$BACKEND_FILE" ]]; then
  [[ -f "$BACKEND_FILE" && "$(cat "$BACKEND_FILE")" == "$settings" ]] || fail "Review the existing backend.hcl before changing the backend"
fi
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
caller="$(aws sts get-caller-identity --query Account --output text)"
[[ "$caller" == "$ACCOUNT_ID" ]] || fail "AWS session does not match AWS_ACCOUNT_ID"

bucket=(--bucket "$BUCKET_NAME" --expected-bucket-owner "$ACCOUNT_ID")
policy="$(cat <<EOF
{"Version":"2012-10-17","Statement":[{"Sid":"DenyInsecureTransport","Effect":"Deny","Principal":"*","Action":"s3:*","Resource":["arn:aws:s3:::$BUCKET_NAME","arn:aws:s3:::$BUCKET_NAME/*"],"Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}
EOF
)"
write_policy=true
if error="$(aws s3api head-bucket "${bucket[@]}" 2>&1)"; then
  location="$(aws s3api get-bucket-location "${bucket[@]}" --query LocationConstraint --output text)"
  case "$location" in None) location=us-east-1 ;; EU) location=eu-west-1 ;; esac
  [[ "$location" == "$REGION" ]] || fail "State bucket is in a different region"
  key="$(aws s3api get-bucket-encryption "${bucket[@]}" --query 'ServerSideEncryptionConfiguration.Rules[0].ApplyServerSideEncryptionByDefault.KMSMasterKeyID' --output text)"
  [[ "$key" == None ]] || fail "Review the existing bucket KMS key before changing encryption"
  if existing="$(aws s3api get-bucket-policy "${bucket[@]}" --query Policy --output text 2>&1)"; then
    jq -e --argjson desired "$policy" '
      def normalized: .Statement[0].Resource |= sort;
      normalized == ($desired | normalized)
    ' <<<"$existing" >/dev/null || fail "Review the existing bucket policy before changing it"
    write_policy=false
  elif [[ "$existing" != *"(NoSuchBucketPolicy)"* ]]; then
    fail "$existing"
  fi
else
  [[ "$error" == *"(404) when calling the HeadBucket operation"* ]] || fail "$error"
  create=(--bucket "$BUCKET_NAME" --region "$REGION")
  if [[ "$REGION" != us-east-1 ]]; then
    create+=(--create-bucket-configuration "LocationConstraint=$REGION")
  fi
  aws s3api create-bucket "${create[@]}"
fi

aws s3api put-public-access-block "${bucket[@]}" --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning "${bucket[@]}" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption "${bucket[@]}" --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"aws:kms"},"BucketKeyEnabled":true}]}'
if [[ "$write_policy" == true ]]; then
  aws s3api put-bucket-policy "${bucket[@]}" --policy "$policy"
fi

if [[ ! -e "$BACKEND_FILE" ]]; then
  umask 077
  (set -C; printf '%s\n' "$settings" > "$BACKEND_FILE")
fi
echo "Backend prepared. Review $BACKEND_FILE before running make init ENV=$ENVIRONMENT."
echo "If state exists, review migration separately before initializing."

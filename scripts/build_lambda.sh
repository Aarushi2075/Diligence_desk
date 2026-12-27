#!/usr/bin/env bash
# Build build/lambda.zip for the arm64 python3.12 Lambda runtime: backend code, config and dependencies.
# Only prebuilt manylinux_2_28 aarch64 wheels are used, so any build machine produces a bundle the runtime can load.
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=build/lambda
rm -rf "$OUT" build/lambda.zip
mkdir -p "$OUT"

# The runtime provides boto3 and what only boto3 needs. Our own copies would add about 20 MB and shadow the runtime's.
PROVIDED=(boto3 botocore s3transfer jmespath python-dateutil tzdata urllib3)
uv export --frozen --no-default-groups --no-hashes --format requirements-txt \
  "${PROVIDED[@]/#/--no-emit-package=}" > build/requirements.txt
# --no-deps: the export is already complete, and resolving it again would bring boto3 back.
uv pip install --quiet --no-deps --target "$OUT" --python-platform aarch64-manylinux_2_28 --python-version 3.12 \
  --only-binary=:all: -r build/requirements.txt

cp -R backend/{api,worker,diligence,adapters,common} config "$OUT/"
find "$OUT" -type d \( -name __pycache__ -o -name tests \) -prune -exec rm -rf {} +
(cd "$OUT" && zip -q -r -X ../lambda.zip .)

# Lambda accepts a direct upload of at most 50 MB.
SIZE=$(wc -c < build/lambda.zip)
[[ "$SIZE" -lt 52428800 ]] || { echo "lambda.zip is $SIZE bytes (over the 50 MB direct-upload limit)"; exit 1; }
echo "built build/lambda.zip ($(du -h build/lambda.zip | cut -f1))"

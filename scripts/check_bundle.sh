#!/usr/bin/env bash
# Start both Lambda functions from build/lambda the way Lambda does, in a clean Python 3.12 (Linux arm64 only) with only
# boto3 added, which the Lambda runtime provides. No AWS calls. Also checks the unpacked size limit.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -s)-$(uname -m)" == "Linux-aarch64" ]] || { echo "check_bundle: needs Linux aarch64 (got $(uname -sm))"; exit 2; }
SIZE_KB=$(du -sk build/lambda | cut -f1)
[[ $SIZE_KB -lt 256000 ]] || { echo "unpacked bundle ${SIZE_KB} KB exceeds the 250 MB Lambda limit"; exit 1; }
cd build/lambda
# With the function name set, each handler builds its runtime and loads its libraries on import. The values are dummies.
export AWS_LAMBDA_FUNCTION_NAME=check DD_ENV=prod DD_MODEL_MODE=bedrock DD_STORAGE=aws DD_CONFIG_DIR=config \
  DD_TABLE_NAME=check DD_DATA_BUCKET=check DD_WORKER_FUNCTION=check DD_ALLOWED_ORIGIN=https://check.invalid \
  DD_SESSION_KEY=not-a-real-key-not-a-real-key-000
for handler in api worker; do
  uv run --no-project --python 3.12 --with boto3 python -I -c "
import sys; sys.path.insert(0, '.')
import ${handler}.handler
print('${handler} starts from the bundle')"
done
echo "bundle ok (${SIZE_KB} KB unpacked)"

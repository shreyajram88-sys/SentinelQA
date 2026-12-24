#!/usr/bin/env bash
# This repository's settings for `sentinelqa gate`: its dataset and suite, and the mock provider
# whatever the environment or .env says. Exit codes are the CLI's; a wrong call also exits 3, so
# that it never looks like a result.
# Usage: scripts/prompt_gate.sh <base-revision> [prompt] [report-directory]
# Reports go to <report-directory>/base and /candidate, whether or not the gate passes.
set -euo pipefail

if [ $# -lt 1 ]; then
  echo "error: usage: prompt_gate.sh <base-revision> [prompt] [report-directory]" >&2
  exit 3
fi
export PROVIDER=mock STORE_RESPONSE_CONTENT=false

exec "${PYTHON:-python}" -m sentinelqa gate --provider mock \
  --base-ref="$1" \
  --prompt="${2:-prompts/customer_classifier/baseline.json}" \
  --report-dir="${3:-reports/gate}" \
  --dataset=datasets/golden/customer_support.json \
  --suite=suites/customer_support.json

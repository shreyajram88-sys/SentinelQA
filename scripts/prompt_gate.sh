#!/usr/bin/env bash
# Fail if the current prompt regresses against the same prompt at a base Git revision.
# Both runs use the current dataset and suite, with the mock provider. Exit codes are the CLI's.
# Usage: scripts/prompt_gate.sh <base-revision>
set -euo pipefail

prompt=prompts/customer_classifier/baseline.json
python=${PYTHON:-python}
base=${1:?usage: prompt_gate.sh <base-revision>}

git rev-parse --verify --quiet "$base^{commit}" >/dev/null || {
  echo "error: unknown base revision: $base" >&2
  exit 3
}
if ! git cat-file -e "$base:$prompt" 2>/dev/null; then
  echo "The base revision has no $prompt; nothing to compare."
  exit 0
fi

work=$(mktemp -d)
git show "$base:$prompt" >"$work/base.json"
export DATABASE_URL="sqlite:///$work/gate.db"

gate() {
  "$python" -m sentinelqa run --provider mock --report-dir reports/gate \
    --dataset datasets/golden/customer_support.json \
    --suite suites/customer_support.json "$@"
}

gate --prompt "$work/base.json" --set-baseline base
gate --prompt "$prompt" --baseline base

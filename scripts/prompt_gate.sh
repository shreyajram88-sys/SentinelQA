#!/usr/bin/env bash
# Fail if a prompt regresses against the same prompt at a base Git revision.
# Both runs use the current dataset and suite, with the mock provider. Exit codes are the CLI's;
# a wrong call also exits 3, so that it never looks like a result.
# Usage: scripts/prompt_gate.sh <base-revision> [prompt] [report-directory]
# Reports go to <report-directory>/base and /candidate, whether or not the gate passes.
set -euo pipefail

fail() {
  echo "error: $1" >&2
  exit 3
}

[ $# -ge 1 ] || fail "usage: prompt_gate.sh <base-revision> [prompt] [report-directory]"
base=$1
prompt=${2:-prompts/customer_classifier/baseline.json}
out=${3:-reports/gate}
python=${PYTHON:-python}
export PROVIDER=mock STORE_RESPONSE_CONTENT=false # whatever the environment or .env says

# Remove what an earlier run wrote here, and nothing else, so it cannot pass for this run's.
rm -f "$out/no-base"
for file in "$out"/base/* "$out"/candidate/*; do
  if [[ ${file##*/} =~ ^[0-9a-f]{32}\.(json|html)$ ]]; then rm -f "$file"; fi
done

git rev-parse --verify --quiet "$base^{commit}" >/dev/null || fail "unknown base revision: $base"
[ -f "$prompt" ] || fail "no such prompt: $prompt"
if ! git cat-file -e "$base:$prompt" 2>/dev/null; then
  echo "The base revision has no $prompt; nothing to compare."
  mkdir -p "$out"
  : >"$out/no-base"
  exit 0
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT # the database holds the prompt and dataset text
git show "$base:$prompt" >"$work/base.json"
export DATABASE_URL="sqlite:///$work/gate.db"

gate() {
  local side=$1
  shift
  "$python" -m sentinelqa run --provider mock --report-dir "$out/$side" \
    --dataset datasets/golden/customer_support.json \
    --suite suites/customer_support.json "$@"
}

gate base --prompt "$work/base.json" --set-baseline base
gate candidate --prompt "$prompt" --baseline base

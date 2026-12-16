#!/usr/bin/env bash
# Smoke tests for the production image: identity, contents, a writable volume, migrations, the API,
# invalid configuration, and secrets in the image metadata. The image is built by the caller
# (docker build --tag IMAGE .); this script only runs it. It needs Docker and nothing else: no API
# key, no provider, no host checkout inside the container, and no network except Docker's own.
# Usage: scripts/verify_docker.sh IMAGE
# It creates only containers and volumes whose names start with its own unique prefix, and removes
# exactly those on exit, whether it passes or fails. It never prunes anything.
set -euo pipefail

IMAGE="${1:-}"
if [ -z "$IMAGE" ]; then
  echo "usage: scripts/verify_docker.sh IMAGE" >&2
  exit 2
fi

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="sentinelqa-smoke-$$-$(date +%s)"
CONTAINERS=()
VOLUMES=()
COUNT=0
NAME=""
VOLUME=""
API=""

# The same command as the healthcheck in docker-compose.yml (a test keeps the two equal).
HEALTH_CODE="import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)"

cleanup() {
  local status=$?
  trap - EXIT
  set +e
  if [ "$status" -ne 0 ] && [ -n "$API" ]; then
    echo "--- logs of the API container ---" >&2
    docker logs --tail 40 "$API" >&2 2>&1
  fi
  local item
  for item in ${CONTAINERS[@]+"${CONTAINERS[@]}"}; do
    docker rm -f "$item" >/dev/null 2>&1
  done
  for item in ${VOLUMES[@]+"${VOLUMES[@]}"}; do
    docker volume rm "$item" >/dev/null 2>&1
  done
  exit "$status"
}
trap cleanup EXIT

pass() { echo "PASS  $*"; }
fail() {
  echo "FAIL  $*" >&2
  exit 1
}

# Sets NAME to a new container name and remembers it for cleanup. (Not a command substitution:
# that would run in a subshell and lose the bookkeeping.)
next_name() {
  COUNT=$((COUNT + 1))
  NAME="$PREFIX-$COUNT"
  CONTAINERS+=("$NAME")
}

# Sets VOLUME to a new volume name and remembers it for cleanup.
make_volume() {
  VOLUME="$PREFIX-vol-$1"
  VOLUMES+=("$VOLUME")
  docker volume create "$VOLUME" >/dev/null || fail "could not create the volume $VOLUME"
}

# Runs a throwaway container from the image. Arguments: docker run options, then the command.
# Sets OUTPUT and STATUS instead of failing, so that a test can expect a failure.
capture() {
  next_name
  local options=()
  while [ "$#" -gt 0 ] && [ "${1#-}" != "$1" ]; do
    options+=("$1")
    if [ "$1" = "-v" ] || [ "$1" = "-e" ]; then
      shift
      options+=("$1")
    fi
    shift
  done
  set +e
  OUTPUT="$(timeout 300 docker run --rm --name "$NAME" ${options[@]+"${options[@]}"} "$IMAGE" "$@" 2>&1)"
  STATUS=$?
  set -e
}

# Like capture, but any failure stops the script.
must() {
  local what="$1"
  shift
  capture "$@"
  if [ "$STATUS" -ne 0 ]; then
    fail "$what (exit $STATUS): $OUTPUT"
  fi
}

command -v curl >/dev/null || fail "curl is needed on the host to call the API"
docker image inspect "$IMAGE" >/dev/null 2>&1 || fail "the image $IMAGE does not exist: build it first"

# --- 1. The image runs as uid 10001 and not as root --------------------------------------------
configured="$(docker image inspect --format '{{.Config.User}}' "$IMAGE")"
[ "$configured" = "10001:10001" ] || fail "the image is configured to run as '$configured', not 10001:10001"
must "reading the process identity" python -c "import os; print(os.geteuid(), os.getegid())"
[ "$OUTPUT" = "10001 10001" ] || fail "the process runs as '$OUTPUT', expected '10001 10001'"
pass "runs as uid and gid 10001, not root"

# --- 2. The image holds the installed wheel and nothing else of the repository -----------------
read -r -d '' SCAN <<'PY' || true
import importlib.metadata as md
import json
import os
import re
import sysconfig
from pathlib import Path

problems = []
if sorted(os.listdir("/app")) != ["data"]:
    problems.append(f"/app holds {sorted(os.listdir('/app'))}, expected only ['data']")
for path in ("/build", "/wheels", "/constraints.txt", "/src", "/tests"):
    if os.path.exists(path):
        problems.append(f"{path} exists")

banned = {".env", ".env.example", "alembic.ini", ".git", ".venv", ".dockerignore", "Dockerfile",
          "docker-compose.yml"}
for folder, dirs, files in os.walk("/"):
    if folder in ("/proc", "/sys", "/dev"):
        dirs[:] = []
        continue
    for name in dirs + files:
        if name in banned:
            problems.append(f"found {os.path.join(folder, name)}")
    for name in files:
        if name.endswith(".whl") and "/ensurepip/_bundled" not in folder:
            problems.append(f"found a wheel file {os.path.join(folder, name)}")


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


installed = {norm(d.metadata["Name"]) for d in md.distributions()}
def split(requirement):
    match = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[([^\]]*)\])?", requirement)
    extras = {norm(e) for e in (match.group(2) or "").split(",") if e.strip()}
    marker = requirement.split(";", 1)[1] if ";" in requirement else ""
    needs = re.findall(r"extra\s*==\s*['\"]([^'\"]+)['\"]", marker)
    return norm(match.group(1)), extras, {norm(e) for e in needs}


# What sentinelqa needs, following an optional extra only where a package asked for it.
wanted = {"sentinelqa": set()}
changed = True
while changed:
    changed = False
    for name in list(wanted):
        try:
            requirements = md.distribution(name).requires or []
        except md.PackageNotFoundError:
            continue
        for requirement in requirements:
            dependency, extras, needs = split(requirement)
            if needs and not needs & wanted[name]:
                continue  # an optional extra that nobody asked for
            if dependency not in wanted or not extras <= wanted[dependency]:
                wanted.setdefault(dependency, set()).update(extras)
                changed = True
reachable = set(wanted)
extra = sorted(installed - reachable - {"pip"})
if extra:
    problems.append(f"installed but not required by sentinelqa: {extra}")
if "sentinelqa" not in installed:
    problems.append("sentinelqa is not installed")
else:
    direct = md.distribution("sentinelqa").read_text("direct_url.json")
    if direct and json.loads(direct).get("dir_info", {}).get("editable"):
        problems.append("sentinelqa is an editable install")
    import sentinelqa

    purelib = Path(sysconfig.get_paths()["purelib"]).resolve()
    package = Path(sentinelqa.__file__).resolve().parent
    if not package.is_relative_to(purelib):
        problems.append(f"sentinelqa is imported from {package}, not site-packages")
    for resource in ("py.typed", "storage/migrations/script.py.mako", "storage/migrations/env.py"):
        if not (package / resource).is_file():
            problems.append(f"the installed package lacks {resource}")
    if not list((package / "storage/migrations/versions").glob("0*.py")):
        problems.append("the installed package has no migration versions")

if problems:
    print("\n".join(problems))
    raise SystemExit(1)
print(f"{len(installed)} installed distributions, all required by sentinelqa or pip")
PY
must "inspecting the image contents" python -c "$SCAN"
pass "contents: $OUTPUT; /app holds only data; no .env, .git, tests, fixtures, alembic.ini or wheels"

# --- 3. A named volume at /app/data is writable by uid 10001 and survives the container --------
make_volume data
must "writing to /app/data" -v "$VOLUME:/app/data" python -c "
import pathlib
data = pathlib.Path('/app/data')
assert data.stat().st_uid == 10001, 'the data directory is owned by uid %d' % data.stat().st_uid
probe = data / 'probe.txt'
probe.write_text('hello')
assert probe.read_text() == 'hello'
probe.unlink()
assert not probe.exists()
(data / 'marker.txt').write_text('kept')
print('ok')
"
must "reading the volume from a new container" -v "$VOLUME:/app/data" python -c \
  "import pathlib; print(pathlib.Path('/app/data/marker.txt').read_text())"
[ "$OUTPUT" = "kept" ] || fail "the volume lost its data between containers: '$OUTPUT'"
pass "/app/data is writable by uid 10001 and persists across containers"

# --- 4. Migrations run without alembic.ini and are repeatable ---------------------------------
HEAD_REVISION="$(sed -n 's/^revision *= *"\([^"]*\)".*/\1/p' "$ROOT"/src/sentinelqa/storage/migrations/versions/*.py | sort | tail -n 1)"
[ -n "$HEAD_REVISION" ] || fail "could not read the expected migration revision from the checkout"
make_volume migrate
for attempt in first second; do
  must "db upgrade ($attempt run)" -v "$VOLUME:/app/data" python -m sentinelqa db upgrade
  case "$OUTPUT" in
    *"up to date"*) ;;
    *) fail "db upgrade ($attempt run) printed '$OUTPUT'" ;;
  esac
done
must "checking the migrated database" -v "$VOLUME:/app/data" python -c "
import os
import sqlite3
import sys

path = '/app/data/sentinelqa.db'
assert os.path.isfile(path), path + ' was not created'
assert not os.path.exists('/app/alembic.ini')
with sqlite3.connect(path) as db:
    rows = db.execute('select version_num from alembic_version').fetchall()
    tables = {r[0] for r in db.execute(\"select name from sqlite_master where type='table'\")}
    integrity = db.execute('pragma integrity_check').fetchone()[0]
assert rows == [(sys.argv[1],)], 'revision %r, expected %r' % (rows, sys.argv[1])
need = {'alembic_version', 'evaluation_runs', 'case_results', 'baselines', 'comparisons'}
assert need <= tables, 'missing tables %s' % sorted(need - tables)
assert integrity == 'ok', integrity
print('ok')
" "$HEAD_REVISION"
pass "db upgrade reaches revision $HEAD_REVISION twice, database intact, no alembic.ini"

# --- 5. The default command serves the API -------------------------------------------------
next_name
API="$NAME"
docker run -d --name "$API" -p 127.0.0.1::8000 "$IMAGE" >/dev/null || fail "the API container did not start"
port="$(docker inspect --format '{{(index (index .NetworkSettings.Ports "8000/tcp") 0).HostPort}}' "$API")"
[ -n "$port" ] || fail "the API container publishes no host port"
body=""
for _ in $(seq 1 60); do
  [ "$(docker inspect --format '{{.State.Running}}' "$API")" = "true" ] || fail "the API container exited"
  if body="$(curl -fsS --max-time 3 "http://127.0.0.1:$port/health" 2>/dev/null)"; then
    break
  fi
  body=""
  sleep 1
done
[ -n "$body" ] || fail "/health did not answer within 60 seconds"
case "$body" in
  *'"status":"ok"'*'"service":"SentinelQA"'*) ;;
  *) fail "/health answered '$body'" ;;
esac
docker exec "$API" python -c "$HEALTH_CODE" || fail "the Compose health check command fails inside the container"
user="$(docker exec "$API" python -c "import os; print(os.geteuid())")"
[ "$user" = "10001" ] || fail "the API runs as uid '$user'"
[ "$(docker inspect --format '{{.State.Running}}' "$API")" = "true" ] || fail "the API container stopped"
pass "the default command serves /health as uid 10001 on a random host port"

# --- 6. Invalid configuration fails cleanly and never falls back to another database ----------
make_volume invalid
must "creating a file where a folder is needed" -v "$VOLUME:/app/data" python -c \
  "open('/app/data/blocker', 'w').close()"
capture -v "$VOLUME:/app/data" -e "DATABASE_URL=sqlite:////app/data/blocker/x.db" \
  python -m sentinelqa db upgrade
[ "$STATUS" -eq 3 ] || fail "an unusable database path exited $STATUS, expected 3: $OUTPUT"
case "$OUTPUT" in *"error:"*) ;; *) fail "no clear error for an unusable database path: $OUTPUT" ;; esac
case "$OUTPUT" in *Traceback*) fail "a traceback was printed: $OUTPUT" ;; esac
capture -v "$VOLUME:/app/data" -e "LOG_LEVEL=loud" python -m sentinelqa db upgrade
[ "$STATUS" -eq 3 ] || fail "an invalid setting exited $STATUS, expected 3: $OUTPUT"
case "$OUTPUT" in *"invalid config"*) ;; *) fail "no clear error for an invalid setting: $OUTPUT" ;; esac
case "$OUTPUT" in *Traceback*) fail "a traceback was printed: $OUTPUT" ;; esac
must "listing the data directory" -v "$VOLUME:/app/data" python -c \
  "import os; print(sorted(os.listdir('/app/data')))"
[ "$OUTPUT" = "['blocker']" ] || fail "a failed command left files behind or fell back to another database: $OUTPUT"
pass "invalid database and invalid settings exit 3 with a clear error, no traceback, no fallback"

# --- 7. No secret or development file in the image metadata or history -------------------------
# GPG_KEY is the public key id that the python base image sets to verify its own download.
names="$(docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE" | cut -d= -f1 | grep -vx 'GPG_KEY' || true)"
if printf '%s\n' "$names" | grep -Eiq 'KEY|TOKEN|SECRET|PASSWORD|GROQ|DATABASE_URL'; then
  fail "the image sets an environment variable that looks like a credential or a setting"
fi
history="$(docker history --no-trunc --format '{{.CreatedBy}}' "$IMAGE")"
if printf '%s\n' "$history" | grep -Eiq 'gsk_|GROQ|API_KEY|SECRET|[ /]\.env([ /]|$)|alembic\.ini|COPY (src|tests|datasets|prompts|suites)'; then
  fail "the image history mentions a credential, .env, alembic.ini or a copied source folder (matches are not printed)"
fi
metadata="$(docker image inspect "$IMAGE")"
if printf '%s\n' "$metadata" | grep -Eiq 'gsk_|GROQ_API_KEY'; then
  fail "the image metadata mentions a credential (matches are not printed)"
fi
pass "no credential-like variable, .env or build secret in the image metadata or history"

echo "DOCKER IMAGE VERIFIED: $IMAGE"

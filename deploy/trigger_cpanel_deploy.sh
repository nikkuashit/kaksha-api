#!/usr/bin/env bash
# Ask cPanel to pull a repository and run its .cpanel.yml, then wait until the
# LIVE site reports the commit that was just pushed. Used by the GitHub
# "Deploy to cPanel" workflows; safe to run by hand too.
#
# Required environment
#   CPANEL_HOST        host name used for cPanel (port 2083), e.g. server1.example.com
#   CPANEL_USER        cPanel account user name
#   CPANEL_API_TOKEN   token from cPanel > Security > Manage API Tokens
#   REPO_ROOT          cPanel repository path, e.g. /home/USER/repositories/kaksha-api
#   BRANCH             branch to pull, e.g. main
#   EXPECTED_COMMIT    full commit sha that must be live afterwards
#   HEALTH_URL         URL returning JSON with a "commit" field
# Optional
#   WAIT_SECONDS (default 600)   POLL_SECONDS (default 15)
#
# The cPanel calls are the documented UAPI functions VersionControl::update and
# VersionControlDeployment::create. The final check on the live site is what
# decides success, so a surprise in cPanel's response cannot give a false pass.
set -euo pipefail

: "${CPANEL_HOST:?CPANEL_HOST is not set}"
: "${CPANEL_USER:?CPANEL_USER is not set}"
: "${CPANEL_API_TOKEN:?CPANEL_API_TOKEN is not set}"
: "${REPO_ROOT:?REPO_ROOT is not set}"
: "${BRANCH:?BRANCH is not set}"
: "${EXPECTED_COMMIT:?EXPECTED_COMMIT is not set}"
: "${HEALTH_URL:?HEALTH_URL is not set}"
WAIT_SECONDS="${WAIT_SECONDS:-600}"
POLL_SECONDS="${POLL_SECONDS:-15}"

# Print "ok" if a UAPI JSON response reports success, else print the errors.
check_uapi() {
  python3 - "$1" <<'PYEOF'
import json, sys
raw = sys.argv[1]
try:
    data = json.loads(raw)
except ValueError:
    print("response was not JSON:", raw[:300]); sys.exit(1)
result = data.get("result", data)          # tolerate both response shapes
if result.get("status") == 1:
    print("ok"); sys.exit(0)
print("cPanel reported failure:", json.dumps(result.get("errors") or result, ensure_ascii=False)[:500])
sys.exit(1)
PYEOF
}

call() {  # call <Module/function> [curl --data-urlencode args...]
  local path="$1"; shift
  curl -sS --max-time 180 -G \
    -H "Authorization: cpanel ${CPANEL_USER}:${CPANEL_API_TOKEN}" \
    "https://${CPANEL_HOST}:2083/execute/${path}" "$@"
}

echo "==> cPanel: updating ${REPO_ROOT} (${BRANCH}) from GitHub"
out="$(call VersionControl/update --data-urlencode "repository_root=${REPO_ROOT}" --data-urlencode "branch=${BRANCH}")" || { echo "request failed"; exit 1; }
check_uapi "$out" || exit 1

echo "==> cPanel: running the deployment (.cpanel.yml)"
out="$(call VersionControlDeployment/create --data-urlencode "repository_root=${REPO_ROOT}")" || { echo "request failed"; exit 1; }
check_uapi "$out" || exit 1

echo "==> Waiting for ${HEALTH_URL} to report ${EXPECTED_COMMIT:0:9} (up to ${WAIT_SECONDS}s)"
deadline=$(( $(date +%s) + WAIT_SECONDS ))
seen="(nothing yet)"
while :; do
  # cache-buster so a CDN or browser cache can't show a stale answer
  sep='?'; case "${HEALTH_URL}" in *\?*) sep='&';; esac
  body="$(curl -sS --max-time 20 "${HEALTH_URL}${sep}_=$(date +%s)" 2>/dev/null || true)"
  seen="$(python3 -c 'import json,sys
try: print(json.loads(sys.argv[1]).get("commit") or "(no commit reported)")
except Exception: print("(not JSON / unreachable)")' "$body")"
  if [ "$seen" = "$EXPECTED_COMMIT" ]; then
    echo "Live: ${HEALTH_URL} reports ${seen:0:9}. Deploy confirmed."
    exit 0
  fi
  [ "$(date +%s)" -ge "$deadline" ] && break
  echo "   live site reports: ${seen:0:40}; checking again in ${POLL_SECONDS}s"
  sleep "$POLL_SECONDS"
done
echo "ERROR: after ${WAIT_SECONDS}s the live site still reports '${seen}', expected '${EXPECTED_COMMIT}'." >&2
echo "cPanel accepted the request but the new version is not live. Check cPanel > Git Version Control > Manage > deployment log, and the app's stderr.log." >&2
exit 1

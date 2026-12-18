#!/usr/bin/env bash
# Sets the feed up on this machine: checks what it needs, writes feed/config.json and an access token,
# then reads your AWS account once to show what the map will see. It changes nothing in AWS.
#
#   ./install.sh                                  asks for the AWS profile and region
#   ./install.sh --profile my-profile --region eu-west-1
set -euo pipefail
cd "$(dirname "$0")"

profile="${AWS_PROFILE:-}"
region="${AWS_REGION:-${AWS_DEFAULT_REGION:-}}"
while [ $# -gt 0 ]; do
  case "$1" in
    --profile) profile="${2:?--profile needs a name}"; shift 2 ;;
    --region) region="${2:?--region needs a name}"; shift 2 ;;
    -h|--help) sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (try --help)" >&2; exit 2 ;;
  esac
done

command -v python3 >/dev/null || { echo "Missing: python3. Install Python 3.9 or newer." >&2; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "Python 3.9 or newer is needed; this one is $(python3 -V 2>&1)." >&2; exit 1; }
command -v aws >/dev/null || { echo "Missing: the AWS CLI. Install it: https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html" >&2; exit 1; }

if [ -f feed/config.json ]; then
  echo "feed/config.json exists: left as it is."
else
  [ -n "$profile" ] || read -r -p "AWS CLI profile to read with [default]: " profile
  [ -n "$region" ] || read -r -p "AWS region [eu-west-1]: " region
  # the absolute path of aws is saved because the Claude desktop app starts the feed without your shell's PATH
  python3 - "${profile:-default}" "${region:-eu-west-1}" "$(command -v aws)" <<'EOF'
import json, sys
cfg = json.load(open("feed/config.example.json"))
cfg.update(profile=sys.argv[1], region=sys.argv[2], aws=sys.argv[3])
json.dump(cfg, open("feed/config.json", "w"), indent=2)
print("Wrote feed/config.json (profile %s, region %s)." % (sys.argv[1], sys.argv[2]))
EOF
fi

if [ ! -f feed/.token ]; then
  (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > feed/.token)
  echo "Wrote a new access token to feed/.token (only you can read the file)."
fi

python3 feed/feed.py selftest

echo "Reading AWS once (read-only, takes up to half a minute)..."
python3 - <<'EOF'
import sys
sys.path.insert(0, "feed")
import feed
s = feed.snapshot()
if "alarms" in s:
    firing = sum(1 for a in s["alarms"] if a["state"] == "ALARM" and a["route"] != "scale")
    print("  %d alarms (%d firing), %d services, %d queues." % (len(s["alarms"]), firing, len(s.get("services", [])), len(s.get("queues", []))))
for e in s["errors"]:
    print("  Could not read: " + e)
if s["errors"]:
    print("  The map still works with what it could read. The README lists the permissions the profile needs.")
EOF

cat <<'EOF'

Done. Start the map with:

  python3 feed/feed.py web

then open http://127.0.0.1:8377/ and paste the token from feed/.token when the page asks.
EOF

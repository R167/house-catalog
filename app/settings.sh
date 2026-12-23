# Read by the other scripts, from this folder: what Config/ says. An environment variable of the same name wins.
setting() {     # NAME: the last value that App.xcconfig and then Local.xcconfig give it
  local v="${!1:-}"
  [ -n "$v" ] || v=$(cat Config/App.xcconfig Config/Local.xcconfig 2>/dev/null | sed -nE "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*(.*[^[:space:]])[[:space:]]*$/\1/p" | tail -1)
  echo "$v"
}
BUNDLE=$(setting APP_BUNDLE_ID)           # the app from TestFlight
DEV=$BUNDLE.dev                           # the one that phone.sh and fakes.sh build
SKILL=$(setting HOUSE_CAPTURE); SKILL=${SKILL:-../skill}
[[ $SKILL = /* ]] || SKILL=$PWD/$SKILL
READER="$SKILL/scripts/capture"
# The day and which build of that day, such as 2026.1223.1. On 5 January 2027 it is 2027.105.1: Apple reads three whole numbers, and each build has to be
# higher than the last. publish.sh tags what it uploads, and the tags say how many there were today.
DAY=$(date +%Y.%-m%d)
BUILD=$DAY.$(( $(git tag -l "app-*-$DAY.*" 2>/dev/null | sed 's/.*\.//' | sort -n | tail -1) + 1 ))
need() {        # NAME...: stops when one is not set, or still the invented one
  local n v
  for n; do v=$(setting "$n"); case "$v" in ''|*example.com|com.example.*|ABCDE12345|00000000-*) echo "set $n in Config/Local.xcconfig (see Config/Local.xcconfig.example)" >&2; exit 1;; esac; done
}

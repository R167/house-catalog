# Read by the other scripts, from the top of the repository: what Config/ says. An environment variable of the same name wins.
setting() {     # NAME: the last value that App.xcconfig and then Local.xcconfig give it
  local v="${!1:-}"
  [ -n "$v" ] || v=$(cat Config/App.xcconfig Config/Local.xcconfig 2>/dev/null | sed -nE "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*(.*[^[:space:]])[[:space:]]*$/\1/p" | tail -1)
  echo "$v"
}
BUNDLE=$(setting APP_BUNDLE_ID)           # the app from TestFlight
DEV=$BUNDLE.dev                           # the one that phone.sh and fakes.sh build
SKILL=$(setting HOUSE_CAPTURE); SKILL=${SKILL:-../../.claude/skills/house-capture}
[[ $SKILL = /* ]] || SKILL=$PWD/$SKILL
READER="$SKILL/scripts/capture"
# Rises with every commit. TestFlight takes each number of a version once.
BUILD=$(git rev-list --count HEAD 2>/dev/null || echo 1)
# Names what a full check.sh looked at: the files that git has, the reader and the compiler. Nothing while something is not committed.
checked() { [ -n "$(git status --porcelain)" ] || { git rev-parse 'HEAD^{tree}'; cat "$READER"/*.py; stat -f %m "$(xcrun -f swiftc)"; } | shasum; }
need() {        # NAME...: stops when one is not set, or still the invented one
  local n v
  for n; do v=$(setting "$n"); case "$v" in ''|*example.com|com.example.*|ABCDE12345|00000000-*) echo "set $n in Config/Local.xcconfig (see Config/Local.xcconfig.example)" >&2; exit 1;; esac; done
}

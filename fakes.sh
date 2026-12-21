#!/bin/bash
# The app in a simulator of its own, against the local stand-ins for the login page and the catalog. Nothing here reaches the real ones.
#   fakes.sh            build, start the stand-ins, put three invented captures in the app and open its list. Ctrl-C stops the stand-ins.
#   fakes.sh test       instead drive it through uitest/, all tests in one run, and keep the screenshots in build/shots/send
#   fakes.sh test NAME  only that one, such as testWalk
#   PHONE="iPhone 17e" fakes.sh ...   the same on another size of phone
# Make things go wrong while it runs, see fakes/main.go: curl 'http://127.0.0.1:CONTROL/set?speed=2000000&lose=30000000'
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh; . ./build.sh
N=roomcapture-fakes${PHONE:+-${PHONE// /-}} B=$DEV
U=$(xcrun simctl list devices available -j | /usr/bin/python3 -c "import json,sys; print(next((d['udid'] for v in json.load(sys.stdin)['devices'].values() for d in v if d['name']=='$N'),''))")
[ -n "$U" ] || U=$(xcrun simctl create $N "${PHONE:-iPhone 17 Pro}")
# One at a time, from whatever checkout: they share the simulator.
LOCK=${TMPDIR:-/tmp}/$N.pid; if [ -f "$LOCK" ] && kill -0 "$(cat "$LOCK")" 2>/dev/null; then echo "another fakes.sh is using the simulator $N" >&2; exit 1; fi; echo $$ > "$LOCK"
WALK=build/synth/2030-01-01_100000-walk
./check.sh captures
rm -rf build/capture; mkdir -p build/capture; unzip -q $WALK.zip -d build/capture
xcrun simctl boot "$U" 2>/dev/null || true          # it starts while Xcode builds
X=(-configuration Debug -destination "id=$U" -quiet)
xcodebuild build -project RoomCapture.xcodeproj -scheme RoomCapture "${X[@]}" -derivedDataPath build/sim > build/sim.log 2>&1 || { grep error: build/sim.log; exit 1; }
[ "${1:-}" != test ] || xcodebuild build-for-testing -project uitest/UITest.xcodeproj -scheme UITest "${X[@]}" -derivedDataPath build/uitest > build/uitest.log 2>&1 || { grep error: build/uitest.log; exit 1; }
standins
xcrun simctl bootstatus "$U" > /dev/null
xcrun simctl keychain "$U" reset                    # with the certificate of the last run
xcrun simctl keychain "$U" add-root-cert build/fakes/ca.der
xcrun simctl install "$U" build/sim/Build/Products/Debug-iphonesimulator/RoomCapture.app
CAPTURE=$PWD/build/capture/2030-01-01_100000-walk
if [ "${1:-}" = test ]; then
  rm -rf build/uitest.xcresult build/shots/send; mkdir -p build/shots
  R=0 T=(-only-testing:"UITest/SendTests${2:+/$2}"); [ -n "${2:-}" ] || T+=(-skip-testing:UITest/SendTests/testManyTimes)
  TEST_RUNNER_PORT=$PORT TEST_RUNNER_CONTROL=$CONTROL TEST_RUNNER_APP_BUNDLE_ID=$B TEST_RUNNER_CAPTURE=$CAPTURE xcodebuild test-without-building "${T[@]}" -project uitest/UITest.xcodeproj -scheme UITest -destination "id=$U" -derivedDataPath build/uitest \
    -parallel-testing-enabled NO -resultBundlePath build/uitest.xcresult > build/uitest.log 2>&1 || R=1
  FAULTS=$(curl -s "http://127.0.0.1:$CONTROL/" | jq -r '.faults[]'); [ -z "$FAULTS" ] || { echo "not as in fakes/openapi.json: $FAULTS"; R=1; }
  sed -i '' -E 's/[A-Za-z0-9_-]{43}/(code)/g' build/uitest.log       # what the test typed
  grep -E "Test Case.*(passed|failed)|error:|^sign-in|^Testing failed" build/uitest.log | cut -c1-6000 || true
  grep -q "Test Case.*passed" build/uitest.log || { echo "no test passed; see build/uitest.log"; R=1; }
  xcrun xcresulttool export attachments --path build/uitest.xcresult --output-path build/shots/send > /dev/null
  /usr/bin/python3 - <<'P'
import json, os, re
d = "build/shots/send/"
for t in json.load(open(d + "manifest.json")):
    for a in t["attachments"]:
        n = re.match(r"(\d+-[a-z-]+|missing)_", a["suggestedHumanReadableName"])
        os.rename(d + a["exportedFileName"], d + n[1] + ".png") if n else os.remove(d + a["exportedFileName"])
os.remove(d + "manifest.json")
P
  echo "== the slowest"; sed -nE "s/.*Test Case .*SendTests (.*)\]' passed \(([0-9.]+) seconds.*/\2 s  \1/p" build/uitest.log | sort -rn | sed 5q
  total "the screen tests"
  exit $R
fi
open -a Simulator --args -CurrentDeviceUDID "$U" || echo "open the Simulator app yourself to see it: $U"
SIMCTL_CHILD_FAKES=$PORT SIMCTL_CHILD_MAY=1 SIMCTL_CHILD_SHOW=list SIMCTL_CHILD_FRESH=$CAPTURE xcrun simctl launch "$U" $B
echo "running, controls on http://127.0.0.1:$CONTROL/; Ctrl-C stops the stand-ins"; wait $F

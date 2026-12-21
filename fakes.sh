#!/bin/bash
# The app in a simulator of its own, against the local stand-ins for the login page and the catalog. Nothing here reaches the real ones.
#   fakes.sh          build, start the stand-ins, put three invented sessions in the app and open its list. Ctrl-C stops the stand-ins.
#   PHONE="iPhone 17e" fakes.sh ...   the same on another size of phone
#   fakes.sh test     also drive it through uitest/, and keep the screenshots in build/shots/send
# Make things go wrong while it runs, see fakes/main.go: curl 'http://127.0.0.1:18480/set?speed=2000000&lose=30000000'
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh
N=roomcapture-fakes${PHONE:+-${PHONE// /-}} B=$DEV
U=$(xcrun simctl list devices available -j | /usr/bin/python3 -c "import json,sys; print(next((d['udid'] for v in json.load(sys.stdin)['devices'].values() for d in v if d['name']=='$N'),''))")
[ -n "$U" ] || U=$(xcrun simctl create $N "${PHONE:-iPhone 17 Pro}")
xcrun simctl bootstatus "$U" -b > /dev/null
curl -s -o /dev/null http://127.0.0.1:18480/ && { echo "the stand-ins are already running: stop them first"; exit 1; }
mkdir -p build/fakes build/shots/send
[ -f build/synth/2030-01-01_100000-walk.zip ] || ./check.sh > build/check.log 2>&1
(cd fakes && GOWORK=off go build -o ../build/fakes/fakes .)
xcodebuild -project RoomCapture.xcodeproj -scheme RoomCapture -configuration Debug -destination "id=$U" -derivedDataPath build/sim build > build/sim.log 2>&1 || { grep error: build/sim.log; exit 1; }
build/fakes/fakes -ca build/fakes/ca.der 2> build/fakes/log &
F=$!; trap 'kill $F' EXIT
until curl -s -o /dev/null http://127.0.0.1:18480/; do kill -0 $F || { cat build/fakes/log; exit 1; }; done
fresh() {
  xcrun simctl keychain "$U" reset          # a sign-in outlives the app in there
  xcrun simctl keychain "$U" add-root-cert build/fakes/ca.der
  xcrun simctl uninstall "$U" $B || true
  xcrun simctl install "$U" build/sim/Build/Products/Debug-iphonesimulator/RoomCapture.app
  # The tests of the first launch answer the questions themselves.
  xcrun simctl privacy "$U" reset all $B
  case "${T:-}" in testFirst*) ;; *) for p in camera microphone; do xcrun simctl privacy "$U" grant $p $B; done;; esac
  S="$(xcrun simctl get_app_container "$U" $B data)/Documents/sessions"; mkdir -p "$S"
  rm -rf build/fakes/s; mkdir build/fakes/s; unzip -q build/synth/2030-01-01_100000-walk.zip -d build/fakes/s
  cp -R build/fakes/s/2030-01-01_100000-walk "$S/2030-01-01_100000-photo"
  cp -R build/fakes/s/2030-01-01_100000-walk "$S/2030-01-03_091500-photo"
  cp -R build/fakes/s/2030-01-01_100000-walk "$S/2030-01-02_113000-walk"
  head -c 60000000 /dev/urandom > "$S/2030-01-02_113000-walk/audio.bin"       # as large as a real one, to go in parts
}
if [ "${1:-}" = test ]; then
  rm -rf build/uitest.xcresult build/shots/send/*
  R=0
  for T in ${2:-testStepByStep testBroken testIncomplete testDelete testHouses testCamera testCameraPauses testWalkHint testWalkHintLargeText testRestart testLeaving testLargeText testCode testFirstLaunch testFirstLargeText testFirstNoCamera}; do
    fresh
    TEST_RUNNER_APP_BUNDLE_ID=$B xcodebuild test -only-testing:UITest/SendTests/$T -project uitest/UITest.xcodeproj -scheme UITest -destination "id=$U" -derivedDataPath build/uitest -resultBundlePath build/uitest.xcresult > build/uitest.log 2>&1 || R=1
    sed -i '' -E 's/[A-Za-z0-9_-]{43}/(code)/g' build/uitest.log       # what the test typed
    grep -E "Test Case.*(passed|failed)|error:|^sign-in" build/uitest.log | cut -c1-6000 || true
    xcrun xcresulttool export attachments --path build/uitest.xcresult --output-path build/shots/send > /dev/null
    rm -rf build/uitest.xcresult
    /usr/bin/python3 - <<'P'
import json, os, re
d = "build/shots/send/"
for t in json.load(open(d + "manifest.json")):
    for a in t["attachments"]:
        n = re.match(r"(\d+-[a-z-]+|missing)_", a["suggestedHumanReadableName"])
        os.rename(d + a["exportedFileName"], d + n[1] + ".png") if n else os.remove(d + a["exportedFileName"])
os.remove(d + "manifest.json")
P
  done
  exit $R
fi
fresh
open -a Simulator --args -CurrentDeviceUDID "$U" || echo "open the Simulator app yourself to see it: $U"
SIMCTL_CHILD_FAKES=1 SIMCTL_CHILD_SHOW=list xcrun simctl launch "$U" $B
echo "running; Ctrl-C stops the stand-ins"; wait $F

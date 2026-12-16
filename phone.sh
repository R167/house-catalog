#!/bin/bash
# Build, sign and install Room Capture Dev on the iPhone, beside the app from TestFlight; with "test", also have the app take one photo, then copy it here and read it.
set -uo pipefail
cd "$(dirname "$0")"; . ./settings.sh
need APP_BUNDLE_ID APP_TEAM_ID LOGIN_HOST CATALOG_HOST PHONE_ID
mkdir -p build
U=$(setting PHONE_ID) B=$DEV A=build/device/Build/Products/Debug-iphoneos/RoomCapture.app
xcodebuild -project RoomCapture.xcodeproj -scheme RoomCapture -configuration Debug -destination "id=$U" -derivedDataPath build/device \
  -allowProvisioningUpdates CURRENT_PROJECT_VERSION="$BUILD" build > build/device.log 2>&1 || { grep -E 'error:' build/device.log; exit 1; }
xcrun devicectl device install app --device $U "$A" > build/install.log 2>&1 || { cat build/install.log; exit 1; }
echo "installed"
[ "${1:-}" = test ] || exit 0
xcrun devicectl device process launch --terminate-existing --device $U $B --photo-test || exit 1
sleep 25
xcrun devicectl device info processes --device $U 2>/dev/null | grep RoomCapture || echo "APP IS NOT RUNNING"
xcrun devicectl device info files --device $U --domain-type systemCrashLogs 2>/dev/null | grep RoomCapture
rm -rf build/pulled
xcrun devicectl device copy from --device $U --domain-type appDataContainer --domain-identifier $B --source Documents/sessions --destination build/pulled > build/copy.log 2>&1 || cat build/copy.log
find build/pulled -type f | sort | xargs ls -l
L=$(find build/pulled -type d -name '*-photo*' | sort | tail -1)
echo "reading $L"; .venv/bin/python -B "$READER/roomcapture.py" info "$L"

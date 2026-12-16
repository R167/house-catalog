#!/bin/bash
# Copy every capture off the iPhone (cable or Wi-Fi) into captures/ (or where CAPTURES says), then say what each new one holds.
set -uo pipefail
cd "$(dirname "$0")"; . ./settings.sh
need APP_BUNDLE_ID PHONE_ID
U=$(setting PHONE_ID) B=$BUNDLE
C=$(setting CAPTURES); C=${C:-captures}
mkdir -p "$C" build
xcrun devicectl device info files --device $U --domain-type systemCrashLogs 2>/dev/null | grep RoomCapture
list=$(xcrun devicectl device info files --device $U --domain-type appDataContainer --domain-identifier $B 2>&1) || { echo "$list"; exit 1; }
for s in $(echo "$list" | grep -oE 'Documents/sessions/[0-9_-]+-(photo|walk)(-[0-9]+)?' | sort -u | xargs -n1 basename); do
  echo "$list" | grep -q "sessions/$s/work" && echo "$s: STILL BEING FINISHED on the phone"
  [ -f "$C/$s/session.json" ] && [ ! -d "$C/$s/work" ] && continue
  rm -rf "$C/$s"
  xcrun devicectl device copy from --device $U --domain-type appDataContainer --domain-identifier $B \
    --source "Documents/sessions/$s" --destination "$C/$s" > build/copy.log 2>&1 || { cat build/copy.log; continue; }
  echo "== $s  $(du -sh "$C/$s" | cut -f1)"
  .venv/bin/python -B "$READER/roomcapture.py" info "$C/$s"
done

#!/bin/bash
# Everything that can be checked without a phone or Xcode project: generator, reader, the app's core, and both together.
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh
S=build/synth R=build/readertest PY=".venv/bin/python -B"
rm -rf "$S" "$R"; mkdir -p "$S" "$R"
# The reader is the one of the skill house-capture. reader/ gives only the generator for the app's core and the test; they run from a copy, so that no reader beside them is taken instead.
cp reader/synth.py reader/test_reader.py "$R"
export PYTHONPATH="$READER"
[ -f "$READER/roomcapture.py" ] || { echo "no reader in $READER: set HOUSE_CAPTURE in Config/Local.xcconfig" >&2; exit 1; }
$PY $R/synth.py $S/synthetic-walk
T=$S/synthetic-walk.truth.json
echo "== reader on the generated folder";          $PY $R/test_reader.py $S/synthetic-walk $T
echo "== reader with only photos and depth (no ARKit planes, no mesh)"
cp -R $S/synthetic-walk $S/bare; rm $S/bare/planes.json $S/bare/mesh.ply; $PY $R/test_reader.py $S/bare $T
echo "== the app's core"
xcrun swiftc -O -D DEBUG -target arm64-apple-macos26.0 -module-cache-path build/mc -o build/coretest RoomCapture/Core/*.swift coretest/main.swift
build/coretest $S/synthetic-walk $S
for z in $S/2030*.zip; do
  echo "== $z"; unzip -tq "$z"; $PY $R/test_reader.py "$z" $T
done
echo "== signing in and sending, against local stand-ins"; ./sendtest.sh

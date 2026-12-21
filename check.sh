#!/bin/bash
# Everything that can be checked without a phone or a simulator.
#   check.sh         all of it: the app's core, signing in, sending and deleting against local stand-ins, and the reader of the captures
#   check.sh quick   without the reader: for every change to the app
#   check.sh release   everything before a release: all of it, the screen tests and publish.sh --dry-run. It says how long it took: see the budget in CLAUDE.md
# What does not change is not made again: the invented room, and the app's core when none of its files changed.
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh; . ./build.sh
case "${1:-}" in
  ''|quick) ;;
  release)
    mkdir -p build; ./check.sh > build/check.log 2>&1 || { tail -30 build/check.log; exit 1; }; tail -1 build/check.log
    ./fakes.sh test; ./publish.sh --dry-run
    total "everything before a release"
    [ $SECONDS -le 300 ] || echo "OVER THE BUDGET of 300 s: merge or replace a test, see CLAUDE.md"
    exit 0;;
  *) sed -n '2,6s/^# //p' "$0"; exit 2;;
esac
NOW_CHECKED=$(checked)
S=build/synth R=build/readertest PY=".venv/bin/python -B"
[ -f "$READER/roomcapture.py" ] || { echo "no reader in $READER: set HOUSE_CAPTURE in Config/Local.xcconfig" >&2; exit 1; }
WALK=$S/synthetic-walk T=$S/synthetic-walk.truth.json
mkdir -p $S
if ! same $S reader/synth.py; then
  echo "== the invented room"; rm -rf $S $S.made; mkdir -p $S; $PY reader/synth.py $WALK
  cp -R $WALK $S/bare; rm $S/bare/planes.json $S/bare/mesh.ply       # only photos and depth
  made $S
fi
build
rm -rf $S/2030* $S/unfinished
echo "== the app's core"; build/coretest.run $WALK $S
echo "== signing in, sending and deleting, against local stand-ins"; ./sendtest.sh
[ -z "${1:-}" ] || { total "quick checks"; exit 0; }

# The reader is the one of the skill house-capture. reader/ gives only the generator and the test; they run from a copy, so that no reader beside them is taken instead.
rm -rf $R; mkdir -p $R; cp reader/synth.py reader/test_reader.py $R
export PYTHONPATH="$READER"
echo "== reader on the generated folder"; $PY $R/test_reader.py $WALK $T
echo "== reader with only photos and depth (no ARKit planes, no mesh)"; $PY $R/test_reader.py $S/bare $T
for z in $S/2030*.zip; do echo "== $z"; unzip -tq "$z"; $PY $R/test_reader.py "$z" $T; done
if [ -n "$NOW_CHECKED" ] && [ "$NOW_CHECKED" = "$(checked)" ]; then echo "$NOW_CHECKED" > build/checked; fi       # publish.sh does not repeat it then
total "check.sh"

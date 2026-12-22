#!/bin/bash
# Everything that can be checked without a phone. Only what a change can affect runs: a group of tests that passed on the same files and tools is skipped, see passed.sh.
#   check.sh           the app's core, signing in, sending and deleting against local stand-ins, the reader of the captures, and whether the catalog's API is as the stand-ins have it
#   check.sh quick     without the reader: for every change to the app
#   check.sh screens   the tests in uitest/, in a simulator
#   check.sh release   everything before a release: all of these and publish.sh --dry-run. It says how long it took: see the budget in ../CLAUDE.md
#   check.sh ... --all   run them all, whatever passed before
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh; . ./build.sh
ALL='' MODE=''
for a; do case $a in --all) ALL=1;; quick|screens|release|captures) MODE=$a;; *) sed -n '2,7s/^# //p' "$0"; exit 2;; esac; done
[ -f "$READER/roomcapture.py" ] || { echo "no reader in $READER: set HOUSE_CAPTURE in Config/Local.xcconfig" >&2; exit 1; }
. ./passed.sh
S=build/synth R=build/readertest PY=".venv/bin/python -B"
WALK=$S/synthetic-walk T=$S/synthetic-walk.truth.json

core() {
  mkdir -p $S; rm -f $S.by
  if ! same $S reader/synth.py; then
    echo "   the invented room"; rm -rf $S $S.made; mkdir -p $S; $PY reader/synth.py $WALK
    cp -R $WALK $S/bare; rm $S/bare/planes.json $S/bare/mesh.ply       # only photos and depth
    made $S
  fi
  build
  known core < build/core/coretest.files
  rm -rf $S/2030* $S/unfinished
  build/coretest.run $WALK $S
  key "$(inputs core)" > $S.by
}
send() { ./sendtest.sh; known send < build/core/sendtest.files; }
# The reader is the one of the skill, in ../skill. reader/ gives only the generator and the test; they run from a copy, so that no reader beside them is taken instead.
reader() {
  local z
  rm -rf $R; mkdir -p $R; cp reader/synth.py reader/test_reader.py $R
  export PYTHONPATH="$READER"
  echo "   the generated folder"; $PY $R/test_reader.py $WALK $T
  echo "   only photos and depth (no ARKit planes, no mesh)"; $PY $R/test_reader.py $S/bare $T
  for z in $S/2030*.zip; do echo "   $z"; unzip -tq "$z"; $PY $R/test_reader.py "$z" $T; done
}
screens() {
  ./fakes.sh test
  find build/sim build/uitest -name '*.SwiftFileList' -exec cat {} + | known screens
}
# The other groups read the captures that the core's tests write. They are made here when they are not there, or are from another core.
captures() {
  [ "$(cat $S.by 2>/dev/null)" != "$(key "$(inputs core)")" ] || return 0
  echo "== the captures for the tests are made anew; if this stops, see build/core.log"; mkdir -p build; core > build/core.log 2>&1       # no ||: it would switch off set -e in core
}
with() { captures; "$@"; }

[ "$MODE" != captures ] || { captures; exit 0; }
if [ "$MODE" != screens ]; then
  group core "the app's core" core
  group send "signing in, sending and deleting" with send
  [ "$MODE" = quick ] || group reader "the reader of the captures" with reader
fi
case $MODE in ''|release) ./catalog-api.sh check;; esac         # half a second: has the API moved on from the copy that the stand-in is held to?
case $MODE in screens|release) group screens "the screens" with screens;; esac
if [ "$MODE" = release ]; then
  ./publish.sh --dry-run
  [ $SECONDS -le 300 ] || echo "OVER THE BUDGET of 300 s: merge or replace a test, see ../CLAUDE.md"
fi
total "check.sh${MODE:+ $MODE}"

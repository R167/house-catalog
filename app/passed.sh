# Read by check.sh: which tests have passed on exactly what is here now, so that only those run again that a change can affect.
# A pass is kept under a hash of the group's files and of the tools, in .git, where every worktree finds it.
PASSED=$(git rev-parse --path-format=absolute --git-common-dir)/passed

# Which groups a file can affect. A file that is named nowhere here affects all of them, so a new kind of file costs a run and is never missed.
# The captures that all the others read are written by coretest, so what it is made of counts for them too.
affects() {
  case $1 in
    RoomCapture/Core/*|coretest/*|reader/synth.py) echo core send reader screens;;
    sendtest/*|sendtest.sh) echo send;;
    fakes/*) echo send screens;;
    reader/*|"$READER"/*) echo reader;;
    RoomCapture/*|RoomCapture.xcodeproj/*|Info.plist|Config/App.xcconfig|uitest/*|fakes.sh) echo screens;;
    *.md|LICENSE|NOTICE|.gitignore|Config/Local.xcconfig.example|icon/*|mactools/*|phone.sh|pull.sh|publish.sh|catalog-api.sh) ;;     # no test reads these
    *) echo core send reader screens;;
  esac
}
# The files of a group: what git has or would take, and in the folders that are built also what it ignores.
files() {
  local f
  { git ls-files -co --exclude-standard; git ls-files -o -x .DS_Store -x __pycache__ -x xcuserdata RoomCapture RoomCapture.xcodeproj coretest sendtest fakes reader uitest; ls "$READER"/*.py; } | sort -u |
    while IFS= read -r f; do case " $(affects "$f") " in *" $1 "*) [ ! -f "$f" ] || echo "$f";; esac; done
}
tools() { xcodebuild -version; xcrun swiftc --version 2>&1; go version; sw_vers -buildVersion; .venv/bin/python -VV; .venv/bin/python -m pip freeze; }
TOOLS=$(tools | shasum | cut -c1-40)
# One line for each thing that a group depends on: its hash and its name.
inputs() {
  local list; list=$(files "$1")
  # Whole paths: git reads names on stdin from the top of the repository, not from here.
  paste -d ' ' <(sed "s#^[^/]#$PWD/&#" <<< "$list" | git hash-object --no-filters --stdin-paths) <(sed "s#^$READER/#the skill's #" <<< "$list")
  echo "$TOOLS the tools"
  [ "$1" != screens ] || {
    # Of this Mac's settings all but those that only other scripts read.
    echo "$( { echo "$BUNDLE"; grep -vE '^[[:space:]]*(//|$|(PHONE_ID|CAPTURES|HOUSE_CAPTURE|CATALOG_SOURCE|AFTER_UPLOAD|UPLOAD_KEY_[A-Z]+)[[:space:]]*=)' Config/Local.xcconfig 2>/dev/null; } | shasum | cut -c1-40) Config/Local.xcconfig"
    echo "$( { echo "${PHONE:-}"; xcrun simctl list runtimes; } | shasum | cut -c1-40) the simulator"
  }
}
key() { shasum <<< "$1" | cut -c1-40; }
why() {         # GROUP INPUTS: what is not as it was at the last pass
  local last; last=$(ls -t "$PASSED/$1" 2>/dev/null | head -1)
  [ -n "$last" ] || { echo "it has not passed yet"; return; }
  diff "$PASSED/$1/$last" - <<< "$2" | sed -nE 's/^[<>] [0-9a-f]+ //p' | sort -u | awk 'NR<=3 {s = s (NR>1 ? ", " : "") $0} END {print s (NR>3 ? " and " NR-3 " more" : "") " changed"}'
}
# What the compiler was given has to be among the group's files: else `affects` is wrong, and a later change would be missed.
known() {       # GROUP, and files on stdin
  local f
  while IFS= read -r f; do f=${f#"$PWD"/}; case $f in /*|build/*) continue;; esac
    case " $(affects "$f") " in *" $1 "*) ;; *) echo "$f is built into the tests of '$1': say so in affects, in passed.sh" >&2; return 1;; esac
  done
}
group() {       # GROUP TITLE COMMAND...: runs the command, unless it passed on this already
  local g=$1 title=$2 now k f start=$SECONDS; shift 2
  now=$(inputs "$g"); k=$(key "$now")
  if [ -z "$ALL" ] && [ -f "$PASSED/$g/$k" ]; then touch "$PASSED/$g/$k"; echo "== $title: skipped, it passed on exactly this"; return; fi      # the newest is what why compares with
  echo "== $title: run, $([ -n "$ALL" ] && echo "because of --all" || why "$g" "$now")"
  mkdir -p build "$PASSED/$g"; touch build/started
  "$@"
  while IFS= read -r f; do [ ! "$f" -nt build/started ] || now=; done <<< "$(files "$g")"
  if [ "$now" = "$(inputs "$g")" ]; then
    echo "$now" > "$PASSED/$g/$k"; ls -t "$PASSED/$g" | sed 1,30d | while read -r f; do rm "$PASSED/$g/$f"; done
  else echo "   a file changed meanwhile: this pass does not count"; fi
  echo "   $((SECONDS - start)) s"
}

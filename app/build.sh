# Read by the other scripts. `build` makes the core of the app once, as a library, and both test programs on top of it. What has not changed since is not made again.
same() { NOW=$( (cat build.sh "${@:2}"; stat -f %m "$(xcrun -f swiftc)") | shasum); [ "$(cat "$1.made" 2>/dev/null)" = "$NOW" ]; }     # WHAT FILE...: was it made of these very files?
made() { echo "$NOW" > "$1.made"; }
build() {
  local c=build/core t flags=(-O -wmo -num-threads 8 -D DEBUG -D FAULTS -target arm64-apple-macos26.0 -module-cache-path build/mc)
  mkdir -p $c
  printf '%s\n' RoomCapture/Core/*.swift coretest/*.swift > $c/coretest.files; printf '%s\n' RoomCapture/Core/*.swift sendtest/*.swift > $c/sendtest.files      # check.sh compares them with passed.sh
  if ! same $c/core RoomCapture/Core/*.swift; then
    rm -f $c/*.made
    xcrun swiftc "${flags[@]}" -enable-testing -parse-as-library -module-name Core -emit-library -static -emit-module -emit-module-path $c/Core.swiftmodule -o $c/libCore.a RoomCapture/Core/*.swift
    made $c/core
  fi
  for t in coretest sendtest; do
    same $c/$t $t/*.swift || { xcrun swiftc "${flags[@]}" -suppress-warnings -module-name $t -I $c -L $c -lCore -o build/$t.run $t/*.swift; made $c/$t; }
  done
}

# Starts the stand-ins for the login page and the catalog, in Go, until the script ends. They take free ports: $PORT and, to steer them, $CONTROL.
standins() {
  mkdir -p build/fakes; rm -f build/fakes/ports
  (cd fakes && GOWORK=off go build -o ../build/fakes/fakes .)
  build/fakes/fakes -ca build/fakes/ca.der -ports build/fakes/ports 2> build/fakes/log &
  F=$!; trap 'kill $F' EXIT
  local looks=0
  until [ -s build/fakes/ports ]; do
    kill -0 $F || { cat build/fakes/log; exit 1; }
    [ $((looks += 1)) -le 600 ] || { echo "the stand-ins wrote no ports to build/fakes/ports within 30 s" >&2; cat build/fakes/log >&2; exit 1; }
    sleep 0.05
  done
  . build/fakes/ports
}

# What a step took. With `total`, how much of the budget is gone: see ../CLAUDE.md.
SECONDS=0
total() { printf '== %s: %d s\n' "$1" $SECONDS; }

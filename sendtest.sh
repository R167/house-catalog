#!/bin/bash
# The app's sign-in and sending against the local stand-ins in fakes/. Needs the generated sessions check.sh makes.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/fakes build/sendtest
(cd fakes && GOWORK=off go vet . && GOWORK=off go test . && GOWORK=off go build -o ../build/fakes/fakes .)
xcrun swiftc -O -D DEBUG -D FAULTS -target arm64-apple-macos26.0 -module-cache-path build/mc -o build/sendtest/sendtest RoomCapture/Core/*.swift sendtest/main.swift
rm -rf build/sendtest/sessions; mkdir -p build/sendtest/sessions
unzip -q build/synth/2030-01-01_100000-walk.zip -d build/sendtest/sessions
curl -s -o /dev/null http://127.0.0.1:18480/ && { echo "the stand-ins are already running: stop them first"; exit 1; }
build/fakes/fakes -ca build/fakes/ca.der 2> build/fakes/log &
trap "kill $!" EXIT
until curl -s -o /dev/null http://127.0.0.1:18480/; do kill -0 $! || exit 1; done
# What iapclient.RequestCheck gives for this challenge, worked out independently.
want=$(.venv/bin/python -c 'import base64,hashlib; s=base64.b32encode(hashlib.sha256(b"iap login request\0E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM").digest()[:5]).decode(); print(s[:4]+"-"+s[4:])')
build/sendtest/sendtest build/fakes/ca.der build/sendtest/sessions/2030-01-01_100000-walk "$want"

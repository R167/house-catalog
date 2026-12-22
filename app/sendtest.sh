#!/bin/bash
# The app's sign-in, sending and deleting against the local stand-ins in fakes/. Needs the capture that check.sh makes.
set -euo pipefail
cd "$(dirname "$0")"; . ./build.sh
build
(cd fakes && GOWORK=off go vet . && GOWORK=off go test .)
rm -rf build/sendtest; mkdir -p build/sendtest
unzip -q build/synth/2030-01-01_100000-walk.zip -d build/sendtest
standins
# What iapclient.RequestCheck gives for this challenge, worked out independently.
want=$(.venv/bin/python -c 'import base64,hashlib; s=base64.b32encode(hashlib.sha256(b"iap login request\0E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM").digest()[:5]).decode(); print(s[:4]+"-"+s[4:])')
mkdir build/sendtest/tmp; TMPDIR=$PWD/build/sendtest/tmp/ PORT=$PORT CONTROL=$CONTROL build/sendtest.run build/fakes/ca.der build/sendtest/2030-01-01_100000-walk "$want"

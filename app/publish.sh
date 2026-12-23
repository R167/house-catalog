#!/bin/bash
# Build what git has and send it to TestFlight.
#   publish.sh --dry-run   everything up to the upload. Nothing leaves this Mac, and nothing changes at Apple.
#   publish.sh             also upload it, with the account that is signed in to Xcode or the key in UPLOAD_KEY_PATH, and tag the commit
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh
case "${1:-}" in ''|--dry-run) ;; *) sed -n '2,4s/^# //p' "$0"; exit 2;; esac
need APP_BUNDLE_ID APP_TEAM_ID LOGIN_HOST CATALOG_HOST
VERSION=$(setting MARKETING_VERSION) TEAM=$(setting APP_TEAM_ID)
TAG=app-$VERSION-$BUILD OUT=build/publish
# An API key instead of the account in Xcode, which cannot be read while the screen is locked. All three settings or none.
KEY=() KEY_PATH=$(setting UPLOAD_KEY_PATH) KEY_ID=$(setting UPLOAD_KEY_ID) KEY_ISSUER=$(setting UPLOAD_KEY_ISSUER)
if [ -n "$KEY_PATH$KEY_ID$KEY_ISSUER" ]; then
  [ -n "$KEY_PATH" ] && [ -n "$KEY_ID" ] && [ -n "$KEY_ISSUER" ] || { echo "set all of UPLOAD_KEY_PATH, UPLOAD_KEY_ID and UPLOAD_KEY_ISSUER, or none" >&2; exit 1; }
  [[ $KEY_PATH = /* ]] || KEY_PATH=$PWD/$KEY_PATH
  [ -f "$KEY_PATH" ] && [ -r "$KEY_PATH" ] || { echo "cannot read the file that UPLOAD_KEY_PATH names" >&2; exit 1; }
  KEY=(-authenticationKeyPath "$KEY_PATH" -authenticationKeyID "$KEY_ID" -authenticationKeyIssuerID "$KEY_ISSUER")
fi
[ -z "$(git status --porcelain .)" ] || { echo "there are changes to the app that are not committed:"; git status --short .; exit 1; }
DONE=$(git tag -l "app-$VERSION-*" --points-at HEAD)
[ -z "$DONE" ] || { echo "this commit is published already, as $DONE: the next one needs a new commit"; exit 1; }

# What is new for testers: an upload needs entries under Unreleased. NOTES, for AFTER_UPLOAD, is those entries unless it is set already.
if [ "${1:-}" != --dry-run ]; then
  NEW=$(/usr/bin/python3 ../scripts/changelog.py CHANGELOG.md Unreleased) || { echo "say under ## [Unreleased] in app/CHANGELOG.md what is new, and commit" >&2; exit 1; }
  export NOTES="${NOTES:-$(sed '/^#/d;/^$/d' <<< "$NEW")}"
fi

mkdir -p build
./check.sh > build/check.log 2>&1 || { tail -30 build/check.log; exit 1; }
grep '^== ' build/check.log

echo "== archive of $VERSION ($BUILD)"
rm -rf "$OUT"; mkdir -p "$OUT"
# Signed for development here. The upload signs it again, for the store. Only then may Xcode renew or make profiles at Apple.
MAY=(-allowProvisioningUpdates); [ "${1:-}" = --dry-run ] && MAY=()
xcodebuild archive -project RoomCapture.xcodeproj -scheme RoomCapture -configuration Release -destination generic/platform=iOS \
  -derivedDataPath build/release -archivePath "$OUT/RoomCapture.xcarchive" ${MAY[@]+"${MAY[@]}"} CURRENT_PROJECT_VERSION="$BUILD" > "$OUT/archive.log" 2>&1 || { grep error: "$OUT/archive.log"; exit 1; }
grep 'warning: ' "$OUT/archive.log" | grep -v appintentsmetadataprocessor | sort -u || true

echo "== what is in it"
APP="$OUT/RoomCapture.xcarchive/Products/Applications/RoomCapture.app" BAD=0
bad() { echo "  NOT RIGHT: $1"; BAD=1; }
is() { local v; v=$(plutil -extract "$1" raw "$APP/Info.plist" 2>/dev/null || true); [ "$v" = "$2" ] && echo "  $1: $v" || bad "$1 is '$v', not '$2'"; }
is CFBundleIdentifier "$BUNDLE"
is CFBundleDisplayName "Room Capture"
is CFBundleShortVersionString "$VERSION"
is CFBundleVersion "$BUILD"
is LoginAddress "https://$(setting LOGIN_HOST)"
is CatalogAddress "https://$(setting CATALOG_HOST)"
is ITSAppUsesNonExemptEncryption false
is CFBundleIcons.CFBundlePrimaryIcon.CFBundleIconName AppIcon
[ -f "$APP/PrivacyInfo.xcprivacy" ] || bad "no privacy manifest"
[ -f "$APP/Assets.car" ] || bad "no icon"
codesign --verify --strict "$APP" || bad "the signature"
# Test hooks read the environment or the command line, or name the stand-ins. Short texts do not show up in the program, these do.
nm -u "$APP/RoomCapture" > "$OUT/uses.txt"; strings -a "$APP/RoomCapture" > "$OUT/strings.txt"
if grep -q 'CommandLine' "$OUT/uses.txt" || grep -qE '^environment$|localhost' "$OUT/strings.txt"; then bad "there are test hooks in it"; else echo "  no test hooks"; fi
for i in RoomCapture/Assets.xcassets/AppIcon.appiconset/*.png; do sips -g hasAlpha -g pixelWidth "$i" | tr -d '\n' | grep -q 'hasAlpha: no.*pixelWidth: 1024' || bad "$i has to be 1024 px, without transparency"; done
# The app names two private addresses, the login page and the catalog: it could not send without them. No other, and nothing of this Mac or phone.
/usr/bin/python3 - "$APP" "$(setting LOGIN_HOST)" "$(setting CATALOG_HOST)" "$HOME" "$(setting PHONE_ID)" <<'P' || BAD=1
import os, plistlib, re, sys
app, *allowed = sys.argv[1:4]
mine = [x.encode() for x in sys.argv[4:] if x]
# The login page answers to the app itself on the phone; the other one stands for "not set". The signature and Xcode's files name Apple's.
allowed += ["127.0.0.1", "not-set.invalid"]
ours = b".".join(re.escape(x.encode()) for x in allowed[0].split(".")[-2:])
bad = []
for d, _, files in os.walk(app):
    for f in files:
        if f == "embedded.mobileprovision" or f.endswith(".md"):        # the upload puts the store's profile in its place
            if f.endswith(".md"): bad.append(f"the document {f}")
            continue
        data = open(os.path.join(d, f), "rb").read()
        if data.startswith(b"bplist"): data = plistlib.dumps(plistlib.loads(data))      # in the packed form one text runs into the next
        hosts = set(re.findall(rb"https?://([A-Za-z0-9.-]+)", data)) | set(re.findall(rb"[A-Za-z0-9.-]*\." + ours + rb"\b", data))
        bad += [f"the address {h.decode()} in {f}" for h in sorted(hosts) if h.decode() not in allowed and not h.endswith(b".apple.com")]
        bad += [f"this Mac's folder or the phone's identifier in {f}" for m in mine if m in data]
for b in bad: print("  NOT RIGHT:", b)
if bad: sys.exit(1)
print("  no address but", allowed[0], "and", allowed[1])
P
[ $BAD = 0 ] || exit 1
[ "${1:-}" = --dry-run ] && { echo "ready; nothing was sent. The archive is $OUT/RoomCapture.xcarchive"; exit 0; }

echo "== upload with $([ -n "$KEY_PATH" ] && echo "the API key" || echo "the account in Xcode")"
cat > "$OUT/options.plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
	<key>method</key><string>app-store-connect</string>
	<key>destination</key><string>upload</string>
	<key>teamID</key><string>$TEAM</string>
	<key>signingStyle</key><string>automatic</string>
	<key>manageAppVersionAndBuildNumber</key><false/>
	<key>uploadSymbols</key><true/>
</dict></plist>
P
# The system's own tools only: Xcode packs with rsync, and with Homebrew's it fails with "Copy failed".
PATH=/usr/bin:/bin:/usr/sbin:/sbin xcodebuild -exportArchive -archivePath "$OUT/RoomCapture.xcarchive" -exportOptionsPlist "$OUT/options.plist" -exportPath "$OUT/export" -allowProvisioningUpdates ${KEY[@]+"${KEY[@]}"} > "$OUT/upload.log" 2>&1 \
  || { grep -iE 'error' "$OUT/upload.log"; echo "not uploaded; all of it is in $OUT/upload.log"; exit 1; }
git tag -a "$TAG" -m "TestFlight: $VERSION ($BUILD)"
echo "uploaded and tagged $TAG. App Store Connect works on it for some minutes before testers can have it."
echo "now rename [Unreleased] in app/CHANGELOG.md to [$VERSION ($BUILD)] - $(date +%F), with an empty [Unreleased] above and the links at the bottom, and commit."
# What Local.xcconfig wants done with the build that was just uploaded, such as giving it to testers.
AFTER=$(setting AFTER_UPLOAD); AFTER=${AFTER//\$BUILD/$BUILD}; AFTER=${AFTER//\$VERSION/$VERSION}
[ -n "$AFTER" ] || exit 0
echo "== after the upload"; echo "  $AFTER"
bash -c "$AFTER" || { echo "that failed. The upload is done: do not publish again, run only the command above, from $PWD"; exit 1; }

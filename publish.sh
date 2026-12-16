#!/bin/bash
# Build what git has and send it to TestFlight.
#   publish.sh --dry-run   everything up to the upload. Nothing leaves this Mac, and nothing changes at Apple.
#   publish.sh             also upload it, with the account that is signed in to Xcode, and tag the commit
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh
case "${1:-}" in ''|--dry-run) ;; *) sed -n '2,4s/^# //p' "$0"; exit 2;; esac
need APP_BUNDLE_ID APP_TEAM_ID LOGIN_HOST CATALOG_HOST
VERSION=$(setting MARKETING_VERSION) TEAM=$(setting APP_TEAM_ID)
TAG=v$VERSION-$BUILD OUT=build/publish
[ -z "$(git status --porcelain)" ] || { echo "there are changes that are not committed:"; git status --short; exit 1; }
if git rev-parse -q --verify "refs/tags/$TAG" > /dev/null; then echo "$TAG is published already: the next one needs a new commit"; exit 1; fi

mkdir -p build
echo "== checks"; ./check.sh > build/check.log 2>&1 || { tail -20 build/check.log; exit 1; }

echo "== archive of $VERSION ($BUILD)"
rm -rf "$OUT"; mkdir -p "$OUT"
# Signed for development here. The upload signs it again, for the store.
xcodebuild archive -project RoomCapture.xcodeproj -scheme RoomCapture -configuration Release -destination generic/platform=iOS \
  -derivedDataPath build/release -archivePath "$OUT/RoomCapture.xcarchive" CURRENT_PROJECT_VERSION="$BUILD" > "$OUT/archive.log" 2>&1 || { grep error: "$OUT/archive.log"; exit 1; }
grep -E '(warning|note): ' "$OUT/archive.log" | grep -v appintentsmetadataprocessor | sort -u || true

echo "== what is in it"
APP="$OUT/RoomCapture.xcarchive/Products/Applications/RoomCapture.app" BAD=0
bad() { echo "  NOT RIGHT: $1"; BAD=1; }
is() { local v; v=$(plutil -extract "$1" raw "$APP/Info.plist" 2>/dev/null || true); [ "$v" = "$2" ] && echo "  $1: $v" || bad "$1 is '$v', not '$2'"; }
is CFBundleIdentifier "$BUNDLE"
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
if grep -q 'CommandLine' "$OUT/uses.txt" || grep -qE '^environment$|localhost|18443|18480' "$OUT/strings.txt"; then bad "there are test hooks in it"; else echo "  no test hooks"; fi
[ $BAD = 0 ] || exit 1
[ "${1:-}" = --dry-run ] && { echo "ready; nothing was sent. The archive is $OUT/RoomCapture.xcarchive"; exit 0; }

echo "== upload"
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
xcodebuild -exportArchive -archivePath "$OUT/RoomCapture.xcarchive" -exportOptionsPlist "$OUT/options.plist" -exportPath "$OUT/export" -allowProvisioningUpdates > "$OUT/upload.log" 2>&1 \
  || { grep -iE 'error' "$OUT/upload.log"; echo "not uploaded; all of it is in $OUT/upload.log"; exit 1; }
git tag -a "$TAG" -m "TestFlight: $VERSION ($BUILD)"
echo "uploaded and tagged $TAG. App Store Connect works on it for some minutes before testers can have it."

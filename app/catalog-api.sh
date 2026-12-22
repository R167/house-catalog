#!/bin/bash
# Copies the part of the catalog's API that the app uses, out of the catalog's source, to fakes/openapi.json. The stand-in in fakes/ is held to it.
#   catalog-api.sh          make the copy anew, after the API or what the app uses of it has changed
#   catalog-api.sh check    say what is not in the catalog any more as it is in the copy; it stops with 1 then
# The source is where CATALOG_SOURCE says. Descriptions are left out, but for the kinds of refusal in them.
set -euo pipefail
cd "$(dirname "$0")"; . ./settings.sh
CALLS=listEntities,getEntity,getCapture,createAttachment,getUpload,putUploadPart,finishUpload
COPY=$PWD/fakes/openapi.json
case ${1:-} in ''|check) ;; *) sed -n '2,5s/^# //p' "$0"; exit 2;; esac
SOURCE=$(setting CATALOG_SOURCE); SOURCE=${SOURCE:-$(git rev-parse --path-format=absolute --git-common-dir)/../../../apps/catalog}
[ -d "$SOURCE/cmd/openapi" ] || { echo "not compared with the catalog's API: no source in $SOURCE, see CATALOG_SOURCE in Config/Local.xcconfig.example" >&2; [ "${1:-}" = check ]; exit; }
NEW=$PWD/build/openapi.json; mkdir -p build
(cd "$SOURCE" && go run ./cmd/openapi -only $CALLS -o -) |
  jq --indent 1 '{openapi, info: (.info | {title, version}), servers, paths, components: {schemas: .components.schemas}}
    | walk(if type == "object" then with_entries(select((.value | type) == "object" or (.key | IN("summary", "tags", "description") | not) or (.value | type == "string" and contains("(kind: ")))) else . end)' > "$NEW"
if [ "${1:-}" != check ]; then cp "$NEW" "$COPY"; echo "wrote fakes/openapi.json; now ./sendtest.sh"
elif diff -u "$COPY" "$NEW"; then echo "the catalog's API is as in fakes/openapi.json"
else echo "the catalog's API is not as in fakes/openapi.json any more: ./catalog-api.sh, then ./sendtest.sh" >&2; exit 1; fi

#!/bin/sh
# Download upscale model weights listed in tools/upscale/models.json into ~/models/esrgan.
# Only the user runs this (it downloads). Idempotent: a file already on disk whose SHA256
# matches its pin is skipped. Trust on first use: the first download's SHA256 is appended to
# tools/upscale/models.sha256 (review and commit it); later downloads must match it.
#
#   tools/upscale/fetch-models.sh                         the two recommended models
#   tools/upscale/fetch-models.sh 4x-PBRify_UpscalerV4 4x-UltraSharpV2
#   tools/upscale/fetch-models.sh --all                   every non-builtin model
#   UPSCALE_MODELS_DIR=/other/dir tools/upscale/fetch-models.sh ...
set -eu

HERE="$( cd "$( dirname "$0" )" && pwd )"
REG="$HERE/models.json"
PINS="$HERE/models.sha256"
DIR="${UPSCALE_MODELS_DIR:-$HOME/models/esrgan}"
DEFAULT="4x-PBRify_UpscalerV4 4x-UltraSharpV2"

# name -> "file<TAB>url<TAB>size_mb<TAB>licence" (python3 stdlib only)
lookup() {
	python3 - "$REG" "$1" <<'EOF'
import json, sys
reg = json.load(open(sys.argv[1]))
for m in reg["models"]:
    if m["name"].lower() == sys.argv[2].lower():
        if m["kind"] == "builtin":
            print("BUILTIN"); break
        if m["kind"] == "external":
            print("EXTERNAL"); break
        print("\t".join([m["file"], m["url"], str(m.get("size_mb", "?")), m.get("licence", "")])); break
else:
    print("UNKNOWN")
EOF
}

if [ "${1:-}" = "--all" ]; then
	set -- $(python3 -c "import json,sys; print(' '.join(m['name'] for m in json.load(open(sys.argv[1]))['models'] if m['kind'] not in ('builtin','external')))" "$REG")
elif [ $# -eq 0 ]; then
	set -- $DEFAULT
fi

mkdir -p "$DIR"
touch "$PINS"
status=0
for name in "$@"; do
	info=$(lookup "$name")
	case "$info" in
		UNKNOWN) echo "unknown model: $name (see $REG)" >&2; status=1; continue ;;
		BUILTIN) echo "$name: built in, nothing to download"; continue ;;
		EXTERNAL) echo "$name: external runner; weights are set up by tools/upscale/ext-setup.sh"; continue ;;
	esac
	file=$(printf '%s' "$info" | cut -f1)
	url=$(printf '%s' "$info" | cut -f2)
	size=$(printf '%s' "$info" | cut -f3)
	lic=$(printf '%s' "$info" | cut -f4)
	dst="$DIR/$file"
	pin=$(awk -v f="$file" '$2 == f { print $1 }' "$PINS")

	if [ -f "$dst" ]; then
		have=$(shasum -a 256 "$dst" | cut -d' ' -f1)
		if [ -n "$pin" ] && [ "$have" = "$pin" ]; then
			echo "$name: present, SHA256 matches pin"
			continue
		fi
		if [ -z "$pin" ]; then
			echo "$have  $file" >> "$PINS"
			echo "$name: present, SHA256 $have pinned in $(basename "$PINS")"
			continue
		fi
		echo "$name: $dst SHA256 $have does not match pin $pin; re-downloading" >&2
	fi

	echo "$name: downloading ~${size} MB from $url"
	echo "   licence: $lic"
	tmp="$dst.part"
	curl -fL --retry 3 -o "$tmp" "$url"
	have=$(shasum -a 256 "$tmp" | cut -d' ' -f1)
	if [ -n "$pin" ] && [ "$have" != "$pin" ]; then
		echo "$name: downloaded SHA256 $have does not match pin $pin; kept as $tmp, not installed" >&2
		status=1
		continue
	fi
	mv "$tmp" "$dst"
	[ -n "$pin" ] || echo "$have  $file" >> "$PINS"
	echo "$name: $dst  SHA256 $have"
done

( cd "$DIR" && shasum -a 256 *.pth *.safetensors > SHA256SUMS 2>/dev/null || true )
exit $status

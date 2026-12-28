#!/usr/bin/env bash
# Build out/ally-companion-<version>.zip in the Decky layout ("Ally Companion/...").
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
NAME="Ally Companion"
VERSION="$(python3 -c "import json;print(json.load(open('package.json'))['version'])")"
[ -f dist/index.js ] || { echo "dist/index.js missing: run pnpm build" >&2; exit 1; }
grep -Fq "\"$VERSION\"" src/version.ts || { echo "src/version.ts does not match package.json ($VERSION): run pnpm build" >&2; exit 1; }
[ -d bin/lv2/lsp-plugins.lv2 ] || scripts/fetch-lsp.sh
WANT_COMMIT="$(git -C third_party/speaker-tuning-to-easyeffects rev-parse --short HEAD 2>/dev/null || true)"
HAVE_COMMIT="$(cat defaults/converter/COMMIT 2>/dev/null || true)"
if [ ! -f defaults/converter/dolby_to_pipewire.py ] || { [ -n "$WANT_COMMIT" ] && [ "$HAVE_COMMIT" != "$WANT_COMMIT" ]; }; then
  scripts/assemble-converter.sh
fi
rm -rf out; mkdir -p "out/$NAME/dist" "out/$NAME/bin" "out/$NAME/licenses"
cp plugin.json package.json main.py decky.pyi LICENSE THIRD_PARTY_LICENSES.md README.md minisign.pub "out/$NAME/"
cp third_party/licenses/*.txt "out/$NAME/licenses/"
cp dist/index.js "out/$NAME/dist/"
cp -R py_modules defaults "out/$NAME/"
cp bin/ally_ff.bpf.o bin/amdxc64.dll "out/$NAME/bin/"
cp -R bin/lv2 "out/$NAME/bin/"
find "out/$NAME" -name "__pycache__" -type d -prune -exec rm -rf {} +
chmod -R u=rwX,go=rX "out/$NAME"
(cd out && COPYFILE_DISABLE=1 zip -qr "ally-companion-$VERSION.zip" "$NAME" -x "*/._*" "*/.DS_Store")
(cd out && (sha256sum "ally-companion-$VERSION.zip" 2>/dev/null || shasum -a 256 "ally-companion-$VERSION.zip") > SHA256SUMS)
echo "built out/ally-companion-$VERSION.zip ($(du -h "out/ally-companion-$VERSION.zip" | cut -f1))"; cat out/SHA256SUMS

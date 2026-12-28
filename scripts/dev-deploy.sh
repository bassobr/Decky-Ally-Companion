#!/usr/bin/env bash
# Build, copy to the handheld and restart Decky Loader.
# Usage: scripts/dev-deploy.sh deck@<host>
# Key auth required. sudo uses DECK_SUDO_PASS from the environment if set (never stored), else sudo -n.
set -euo pipefail
HOST="${1:?usage: dev-deploy.sh user@host}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"; cd "$ROOT"
NAME="Ally Companion"
export PATH="/opt/homebrew/bin:$PATH"
pnpm build >/dev/null
[ -d bin/lv2/lsp-plugins.lv2 ] || scripts/fetch-lsp.sh
WANT_COMMIT="$(git -C third_party/speaker-tuning-to-easyeffects rev-parse --short HEAD 2>/dev/null || true)"
HAVE_COMMIT="$(cat defaults/converter/COMMIT 2>/dev/null || true)"
if [ ! -f defaults/converter/dolby_to_pipewire.py ] || { [ -n "$WANT_COMMIT" ] && [ "$HAVE_COMMIT" != "$WANT_COMMIT" ]; }; then
  scripts/assemble-converter.sh >/dev/null
fi
rm -rf out/deploy; mkdir -p "out/deploy/$NAME/dist" "out/deploy/$NAME/bin" "out/deploy/$NAME/licenses"
cp plugin.json package.json main.py decky.pyi LICENSE THIRD_PARTY_LICENSES.md README.md minisign.pub "out/deploy/$NAME/"
cp third_party/licenses/*.txt "out/deploy/$NAME/licenses/"
cp dist/index.js "out/deploy/$NAME/dist/"
cp -R py_modules defaults "out/deploy/$NAME/"
cp bin/ally_ff.bpf.o bin/amdxc64.dll "out/deploy/$NAME/bin/"
cp -R bin/lv2 "out/deploy/$NAME/bin/"
find "out/deploy/$NAME" -name "__pycache__" -type d -prune -exec rm -rf {} +
# tar keeps the checkout's modes; with a umask of 077 the user could not read the plugin after the
# chown to root (the DSP worker runs as the user from py_modules/).
chmod -R u=rwX,go=rX "out/deploy/$NAME"
ssh "$HOST" 'rm -rf /tmp/ally-companion-deploy && mkdir -p /tmp/ally-companion-deploy'
COPYFILE_DISABLE=1 tar --no-xattrs -C out/deploy --exclude "._*" --exclude ".DS_Store" -cf - "$NAME" | ssh "$HOST" 'tar -C /tmp/ally-companion-deploy -xf -'
INSTALL='set -e; D="$HOME/homebrew/plugins/Ally Companion"; $S rm -rf "$D"; $S mv "/tmp/ally-companion-deploy/Ally Companion" "$D"; $S chown -R root:root "$D"; $S systemctl restart plugin_loader; echo "deployed, plugin_loader restarted"'
if [ -n "${DECK_SUDO_PASS:-}" ]; then
  # The password goes over the ssh channel to sudo -S once per call and is cached for the session.
  printf '%s\n' "$DECK_SUDO_PASS" | ssh "$HOST" "sudo -S -p '' -v && S='sudo -n' && $INSTALL"
else
  ssh "$HOST" "S='sudo -n'; $INSTALL"
fi

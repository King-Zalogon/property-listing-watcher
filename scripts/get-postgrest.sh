#!/usr/bin/env bash
# Download the PostgREST binary the local Supabase emulator
# (watcher/devtools/cloudstack.py) needs into .tools/ (git-ignored).
# Linux x64 only; on Windows the emulator is optional (CI and cloud
# sessions run it).
set -euo pipefail
VERSION="${POSTGREST_VERSION:-v12.2.3}"
DEST="$(cd "$(dirname "$0")/.." && pwd)/.tools"
mkdir -p "$DEST"
if [ -x "$DEST/postgrest" ]; then exit 0; fi
curl -sSL --retry 3 -o "$DEST/postgrest.tar.xz" \
  "https://github.com/PostgREST/postgrest/releases/download/${VERSION}/postgrest-${VERSION}-linux-static-x64.tar.xz"
tar -xJf "$DEST/postgrest.tar.xz" -C "$DEST"
rm "$DEST/postgrest.tar.xz"
chmod +x "$DEST/postgrest"
echo "postgrest installed at $DEST/postgrest"

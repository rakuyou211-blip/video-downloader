#!/bin/bash
# Download yt-dlp into vendor/ so the app can start fully offline from source.
# (The .app from Releases already bundles yt-dlp; this is only for running from source.)
set -eu
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERROR] python3 not found. Install Python 3 from https://www.python.org/downloads/"
    exit 1
fi

echo "Downloading yt-dlp into vendor/ ..."
python3 -m pip install --target vendor --upgrade yt-dlp
echo
echo "Done. yt-dlp is now bundled in vendor/ for offline use."

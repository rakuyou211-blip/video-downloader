#!/bin/bash
# Build a standalone macOS app (runs without Python installed).
# Output: dist/VideoDownloader.app (and dist/VideoDownloader)
# Note: no .icns icon is set; add "--icon youricon.icns" if you have one.
set -eu
cd "$(dirname "$0")"

# Build inside a throwaway venv so PEP 668 (externally-managed-environment on
# Homebrew / Debian Python) can't block the pip install.
python3 -m venv .build-venv
# shellcheck disable=SC1091
. .build-venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --upgrade pyinstaller yt-dlp curl_cffi

python -m PyInstaller --noconfirm --clean --onefile --windowed \
  --name VideoDownloader \
  --add-data "icon.png:." \
  video_downloader.py

deactivate || true
echo
echo "Done. App: dist/VideoDownloader.app"

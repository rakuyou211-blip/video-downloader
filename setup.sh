#!/bin/bash
# One-time setup for macOS / Linux: installs Python packages,
# and offers to install ffmpeg / aria2 (Homebrew on macOS).
set -u
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERROR] python3 not found. Install Python 3 from https://www.python.org/downloads/"
    exit 1
fi

echo "Installing Python packages (yt-dlp, curl_cffi)..."
# Try a normal --user install; on PEP 668 externally-managed Python
# (Homebrew / Debian) retry with --break-system-packages.
python3 -m pip install --user --upgrade yt-dlp curl_cffi \
  || python3 -m pip install --user --break-system-packages --upgrade yt-dlp curl_cffi \
  || echo "[WARN] pip install failed. Check your internet connection. The app can also install yt-dlp itself on first launch."

install_tool() {
    local tool="$1" pkg="$2"
    if command -v "$tool" >/dev/null 2>&1; then
        return
    fi
    echo
    echo "$tool was not found."
    if [ "$(uname)" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
        read -r -p "Install $pkg via Homebrew? [y/N] " ans
        case "$ans" in [yY]*) brew install "$pkg" ;; esac
    else
        echo "Install it with your package manager, e.g.:"
        echo "  macOS : brew install $pkg   (https://brew.sh)"
        echo "  Ubuntu: sudo apt install $pkg"
    fi
}

install_tool ffmpeg ffmpeg
install_tool aria2c aria2

echo
echo "Setup complete. Start the app by double-clicking 起動.command"
echo "(or run: python3 video_downloader.py)"

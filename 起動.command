#!/bin/bash
# macOS launcher: double-click to start the video downloader GUI
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 が見つかりません。https://www.python.org/downloads/ から導入してください。"
    echo "(何かキーを押すと閉じます)"
    read -n 1
    exit 1
fi

# tkinter が無いと起動時に落ちる（Homebrew python は別途 python-tk が必要）
if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
    echo "GUI に必要な tkinter が見つかりません。"
    echo "  Homebrew の場合:  brew install python-tk"
    echo "  または python.org の公式インストーラの Python をお使いください。"
    echo "(何かキーを押すと閉じます)"
    read -n 1
    exit 1
fi

# 失敗しても原因が追えるよう、ログを残して起動する
LOG="${TMPDIR:-/tmp}/videodownloader.log"
nohup python3 video_downloader.py >"$LOG" 2>&1 &

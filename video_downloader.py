# -*- coding: utf-8 -*-
"""
かんたん動画ダウンローダー
- URL を貼り付け → 解析 → 解像度を選んで ダウンロード
- 複数のURLを「一覧（キュー）」に追加して、順番にまとめてダウンロードできます
- クリップボード監視: コピーしたURLを自動で一覧に追加できます
- 成功した項目は一覧から自動で消え、失敗分だけ残ります（そのまま再試行できます）
- 区間指定（0:30-1:45 など）で一部分だけの保存、MP3音質の選択もできます
- 音声は MP3（変換）／M4A（無変換・高速・ffmpeg不要）から選べます
- プレイリストは範囲（1-10 など）を指定して一部だけ取得できます
- ffmpeg 未導入でも「ffmpeg を導入」ボタンから自動で導入できます
- ブラウザCookie「自動」: ログインが必要なときだけ使います
- ブラウザ偽装(impersonate): 403/Cloudflare で弾かれるときに自動で再試行します
- 設定（ブラウザ・保存先・各チェック・残りの一覧）は次回起動時に復元されます
- Windows / macOS / Linux で動作。EXE/app 版は yt-dlp 内蔵で完全オフライン
- ソースから使う場合も、fetch_vendor で vendor/ に取り込めばオフライン起動できます
- pip 版 yt-dlp が入っていればそちらを優先（「yt-dlp を更新」で最新化）
"""
import os
import re
import sys
import glob
import json
import copy
import queue
import threading
import subprocess
from shutil import which

import webbrowser

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
IS_FROZEN = bool(getattr(sys, "frozen", False))   # PyInstaller 等で EXE 化されている

# サブプロセスを窓無しで起動するためのフラグ（Windows。他OSでは 0）
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

if IS_FROZEN:
    # EXE 版: 設定などは EXE と同じフォルダへ、同梱リソースは展開先から読む
    _HERE = os.path.dirname(os.path.abspath(sys.executable))
    _RES = getattr(sys, "_MEIPASS", _HERE)
else:
    _HERE = os.path.dirname(os.path.abspath(__file__))
    _RES = _HERE
VENDOR_DIR = os.path.join(_HERE, "vendor")   # 同梱の yt-dlp（オフライン用）


def open_path(path):
    """ファイル/フォルダをOS標準の方法で開く。"""
    try:
        if IS_WIN:
            os.startfile(path)
        elif IS_MAC:
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def run_pip_install(pkgs, upgrade=False):
    """pip install を環境に合わせて実行する（venv では --user を外し、
    PEP 668 の externally-managed 環境では --break-system-packages で再試行）。
    subprocess.CompletedProcess を返す。"""
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    base = [sys.executable, "-m", "pip", "install"]
    if upgrade:
        base.append("--upgrade")

    def attempt(extra):
        return subprocess.run(base + extra + list(pkgs),
                              capture_output=True, text=True,
                              creationflags=_NO_WINDOW)

    extra = [] if in_venv else ["--user"]
    cp = attempt(extra)
    combined = ((cp.stderr or "") + (cp.stdout or "")).lower()
    if cp.returncode != 0 and "externally-managed-environment" in combined:
        cp = attempt(extra + ["--break-system-packages"])
    return cp


def _bootstrap_ytdlp():
    """yt-dlp 未導入時に、その場でインストールを提案する（初回セットアップ）。"""
    r = tk.Tk(); r.withdraw()
    if IS_FROZEN:
        # EXE版で内蔵yt-dlpを読めない＝pip不可（sys.executable はGUI自身）。再DLを案内。
        messagebox.showerror(
            "起動エラー",
            "内蔵の yt-dlp を読み込めませんでした。\n"
            "お手数ですが、配布ページからアプリを再ダウンロードしてください。")
        r.destroy()
        sys.exit(1)
    ok = messagebox.askyesno(
        "初回セットアップ",
        "動作に必要な yt-dlp が見つかりません。\n\n"
        "今すぐ自動でインストールしますか？\n"
        "（インターネット接続を使用し、1分ほどかかることがあります）")
    if not ok:
        r.destroy()
        sys.exit(1)
    cp = run_pip_install(["yt-dlp"])
    if cp.returncode != 0:
        messagebox.showerror(
            "セットアップ失敗",
            "yt-dlp のインストールに失敗しました。\n"
            "コマンドで  python -m pip install --user yt-dlp  を実行してください。\n\n"
            + (cp.stderr or cp.stdout or "")[-500:])
        r.destroy()
        sys.exit(1)
    r.destroy()


try:
    import yt_dlp
except Exception:
    # オフライン対応: pip 版が無ければ同梱の vendor/ を使う
    if os.path.isdir(VENDOR_DIR) and VENDOR_DIR not in sys.path:
        sys.path.insert(0, VENDOR_DIR)
    try:
        import yt_dlp
    except Exception:
        _bootstrap_ytdlp()
        try:
            import site
            import importlib
            importlib.reload(site)   # --user サイトパッケージのパスを取り込み直す
            import yt_dlp
        except Exception:
            r = tk.Tk(); r.withdraw()
            messagebox.showinfo("セットアップ完了",
                                "yt-dlp をインストールしました。\n"
                                "このアプリを開き直してください。")
            sys.exit(0)

# ダウンロード中止用の例外（バージョン差を吸収）
try:
    from yt_dlp.utils import DownloadCancelled as _Cancelled
except Exception:
    class _Cancelled(Exception):
        pass

try:
    from yt_dlp.utils import DownloadError as _DownloadError
except Exception:
    _DownloadError = Exception

# 区間ダウンロード用（古い yt-dlp には無い）
try:
    from yt_dlp.utils import download_range_func
except Exception:
    download_range_func = None

APP_VERSION = "1.7.0"


def _user_data_dir():
    """OS標準の「アプリ別ユーザーデータ」フォルダ。"""
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif IS_MAC:
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or \
            os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "KantanVideoDownloader")


# EXE版は書き込めない場所（Program Files / .app 内）に置かれ得るので、
# 設定・履歴はユーザーデータフォルダへ。ソース実行時はスクリプト隣（開発の都合）。
if IS_FROZEN:
    DATA_DIR = _user_data_dir()
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
    except Exception:
        DATA_DIR = _HERE
else:
    DATA_DIR = _HERE

SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
ARCHIVE_PATH = os.path.join(DATA_DIR, "download_archive.txt")
ICON_PATH = os.path.join(_RES, "icon.ico")
ICON_PNG_PATH = os.path.join(_RES, "icon.png")

# 旧バージョンが EXE 隣に作った設定があれば一度だけ引き継ぐ
if IS_FROZEN and DATA_DIR != _HERE:
    _old = os.path.join(_HERE, "settings.json")
    if os.path.exists(_old) and not os.path.exists(SETTINGS_PATH):
        try:
            import shutil
            shutil.copy(_old, SETTINGS_PATH)
        except Exception:
            pass

# 「ログイン/会員/年齢制限が必要」っぽいエラー
_AUTH_HINTS = ("sign in", "log in", "login", "logged", "account", "age",
               "confirm your age", "private", "members-only", "members only",
               "registered", "subscribe", "subscriber", "premium",
               "this video is available")
# 「アクセス拒否/ブロック」っぽいエラー（ブラウザ偽装で再試行する対象）
_BLOCK_HINTS = ("403", "forbidden", "blocked", "cloudflare", "captcha",
                "access denied", "rate-limit", "rate limit", "429",
                "too many requests", "got error", "unable to download webpage")
# 「ネット未接続/名前解決不可」っぽいエラー（オフラインの可能性）
_NET_HINTS = ("getaddrinfo failed", "failed to resolve", "name resolution",
              "network is unreachable", "errno 11001", "nodename nor servname",
              "no route to host", "urlopen error", "connection refused",
              "timed out", "timeout")


def _is_auth_error(e):
    low = str(e).lower()
    return any(h in low for h in _AUTH_HINTS)


def _is_block_error(e):
    low = str(e).lower()
    return any(h in low for h in _BLOCK_HINTS)


def _is_net_error(e):
    low = str(e).lower()
    return any(h in low for h in _NET_HINTS)


def _extract_urls(text):
    """テキストから http(s) URL を抜き出す（空白/改行区切り）。"""
    return [t for t in re.split(r"\s+", (text or "").strip())
            if t.startswith("http://") or t.startswith("https://")]


def _parse_time(s):
    """'1:23:45' / '23:45' / '45' → 秒。数字以外は None。"""
    parts = s.strip().split(":")
    if not (1 <= len(parts) <= 3) or not all(p.isdigit() for p in parts):
        return None
    parts = [int(p) for p in parts]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, sec = parts
    return h * 3600 + m * 60 + sec


def parse_section(text):
    """区間指定 '0:30-1:45' → (30, 105)。空欄は None。不正なら ValueError。
    '-1:45'（先頭から）や '0:30-'（末尾まで）も可。"""
    t = (text or "").strip().replace("〜", "-").replace("～", "-")
    if not t:
        return None
    if "-" not in t:
        raise ValueError(t)
    a, b = t.split("-", 1)
    start = _parse_time(a) if a.strip() else 0
    end = _parse_time(b) if b.strip() else None
    if start is None or (b.strip() and end is None):
        raise ValueError(t)
    if end is not None and end <= start:
        raise ValueError(t)
    return (start, end)


def _detect_impersonate():
    """ブラウザ偽装が使えるなら ImpersonateTarget を返す（curl_cffi 必須）。"""
    try:
        import curl_cffi  # noqa: F401
        from yt_dlp.networking.impersonate import ImpersonateTarget
        return ImpersonateTarget.from_str("chrome")
    except Exception:
        return None


IMPERSONATE_TARGET = _detect_impersonate()


def load_settings():
    try:
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_settings(d):
    # 一時ファイルに書いてから置換（途中で失敗しても既存の設定を壊さない）
    tmp = SETTINGS_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, SETTINGS_PATH)
    except Exception:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


# ----------------------------------------------------------------------
# 外部ツール検出（PATH → winget / Homebrew の配置場所 を順に探す）
# ----------------------------------------------------------------------
def _find_winget_exe(package_glob, exe):
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""),
                        "Microsoft", "WinGet", "Packages")
    hits = glob.glob(os.path.join(base, package_glob, "**", exe), recursive=True)
    return hits[0] if hits else None


# GUI アプリは PATH が最小構成で起動されることがある（特に macOS）ため明示的に探す
_UNIX_TOOL_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin")


def _find_unix_exe(exe):
    for d in _UNIX_TOOL_DIRS:
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    return None


def find_ffmpeg_dir():
    p = which("ffmpeg")
    if p:
        return os.path.dirname(p)
    if IS_WIN:
        hit = _find_winget_exe("Gyan.FFmpeg*", "ffmpeg.exe")
        return os.path.dirname(hit) if hit else None
    hit = _find_unix_exe("ffmpeg")
    return os.path.dirname(hit) if hit else None


def find_aria2c():
    p = which("aria2c")
    if p:
        return p
    if IS_WIN:
        return _find_winget_exe("aria2.aria2*", "aria2c.exe")
    return _find_unix_exe("aria2c")


FFMPEG_DIR = find_ffmpeg_dir()
ARIA2C = find_aria2c()


def _add_to_path(d):
    """検出したツールを PATH に足す（yt-dlp が ffmpeg/aria2c を名前で探す経路のため）。"""
    if d and d not in os.environ.get("PATH", ""):
        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


_add_to_path(FFMPEG_DIR)
_add_to_path(os.path.dirname(ARIA2C) if ARIA2C else None)

CHOICE_BEST = "最高画質（自動・推奨）"
CHOICE_AUDIO = "音声のみ（MP3で保存）"
CHOICE_AUDIO_M4A = "音声のみ（M4A・高速/無変換）"

COOKIE_BROWSERS = {
    "使わない": None, "Chrome": "chrome", "Edge": "edge", "Firefox": "firefox",
    "Brave": "brave", "Opera": "opera", "Vivaldi": "vivaldi",
}
if IS_MAC:
    COOKIE_BROWSERS["Safari"] = "safari"

# 速度制限（MB/s）。0 は制限なし
SPEED_CHOICES = {"制限なし": 0, "1 MB/s": 1, "3 MB/s": 3,
                 "5 MB/s": 5, "10 MB/s": 10}

MP3_QUALITIES = ("128", "192", "320")

# ---------------- テーマ（ライト/ダーク） ----------------
_LIGHT_COLORS = {"bg": "#f0f0f0", "fg": "#202124", "muted": "#888888",
                 "accent": "#1664c0", "field": "#ffffff", "button": "#e1e1e1",
                 "select": "#0a64d0"}
_DARK_COLORS = {"bg": "#202124", "fg": "#e8eaed", "muted": "#9aa0a6",
                "accent": "#8ab4f8", "field": "#303134", "button": "#3c4043",
                "select": "#5f6368"}
DARK = False


def _detect_dark(pref="auto"):
    """OSのダーク設定を検出。settings.json の "theme": "dark"/"light" で固定可。"""
    if pref == "dark":
        return True
    if pref == "light":
        return False
    try:
        if IS_WIN:
            import winreg
            key = (r"Software\Microsoft\Windows\CurrentVersion"
                   r"\Themes\Personalize")
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
        if IS_MAC:
            cp = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                capture_output=True, text=True)
            return "dark" in (cp.stdout or "").lower()
    except Exception:
        pass
    return False


def theme_colors():
    return _DARK_COLORS if DARK else _LIGHT_COLORS


def setup_theme(root, pref="auto"):
    """テーマを決定し ttk スタイルへ反映する（App 生成前に呼ぶ）。"""
    global DARK
    DARK = _detect_dark(pref)
    if not DARK:
        if IS_WIN:
            try:
                ttk.Style(root).theme_use("vista")
            except Exception:
                pass
        return
    c = _DARK_COLORS
    try:
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", background=c["bg"], foreground=c["fg"])
        style.configure("TFrame", background=c["bg"])
        style.configure("TLabel", background=c["bg"], foreground=c["fg"])
        style.configure("TCheckbutton", background=c["bg"], foreground=c["fg"],
                        indicatorbackground=c["field"],
                        indicatorforeground=c["accent"])
        style.map("TCheckbutton", background=[("active", c["bg"])],
                  indicatorbackground=[("selected", c["field"])])
        style.configure("TButton", background=c["button"], foreground=c["fg"],
                        bordercolor="#5f6368")
        style.map("TButton",
                  background=[("active", "#4a4e52"), ("disabled", "#2a2b2e")],
                  foreground=[("disabled", "#777777")])
        style.configure("TEntry", fieldbackground=c["field"], foreground=c["fg"],
                        insertcolor=c["fg"], bordercolor="#5f6368")
        style.configure("TCombobox", fieldbackground=c["field"],
                        background=c["button"], foreground=c["fg"],
                        arrowcolor=c["fg"], bordercolor="#5f6368")
        style.map("TCombobox",
                  fieldbackground=[("readonly", c["field"])],
                  foreground=[("readonly", c["fg"])])
        style.configure("TProgressbar", background="#4caf50",
                        troughcolor=c["field"], bordercolor=c["bg"])
        for sb in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            style.configure(sb, background=c["button"], troughcolor=c["bg"],
                            arrowcolor=c["fg"], bordercolor=c["bg"])
        root.configure(bg=c["bg"])
        root.option_add("*TCombobox*Listbox.background", c["field"])
        root.option_add("*TCombobox*Listbox.foreground", c["fg"])
        root.option_add("*TCombobox*Listbox.selectBackground", c["select"])
        root.option_add("*Menu.background", c["field"])
        root.option_add("*Menu.foreground", c["fg"])
        root.option_add("*Menu.activeBackground", c["select"])
        root.option_add("*Menu.activeForeground", c["fg"])
    except Exception:
        pass


def _geometry_fits(root, geo):
    """'WxH+X+Y' が画面内に収まる妥当な値なら True（前回位置の復元用）。"""
    try:
        m = re.match(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$", geo or "")
        if not m:
            return False
        w, h, x, y = (int(v) for v in m.groups())
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        return (0 <= x <= sw - 100 and 0 <= y <= sh - 60
                and 400 <= w <= sw and 300 <= h <= sh)
    except Exception:
        return False


def build_format(choice):
    if choice == CHOICE_AUDIO:
        return "AUDIO_MP3"
    if choice == CHOICE_AUDIO_M4A:
        return "AUDIO_M4A"
    if choice == CHOICE_BEST:
        return ("bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
                "bestvideo*+bestaudio/best")
    h = "".join(ch for ch in choice if ch.isdigit())
    if not h:
        return "best"
    return (f"bestvideo[height<={h}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<={h}]+bestaudio/"
            f"best[height<={h}]/best")


class QueueLogger:
    """yt-dlp のメッセージを GUI のログ欄へ流すロガー（別スレッドから安全に queue 経由）。"""
    def __init__(self, q):
        self.q = q

    def _emit(self, m):
        if not m:
            return
        m = str(m).strip()
        if not m or m.startswith("[debug]") or " ETA " in m:
            return
        self.q.put(("log", m))

    def debug(self, m, *a, **k):
        self._emit(m)

    def info(self, m, *a, **k):
        self._emit(m)

    def warning(self, m, *a, **k):
        self._emit("⚠ " + str(m))

    def error(self, m, *a, **k):
        self._emit("⛔ " + str(m))


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.worker = None
        self.info = None
        self.info_url = None
        self.cancel_evt = threading.Event()
        self._qpos = None
        self._busy = False
        self._last_saved_dir = None
        self.logger = QueueLogger(self.q)
        st = load_settings()
        c = theme_colors()

        # 高DPI環境（拡大率125%/150%等）でも見切れないよう、倍率に応じて拡大
        try:
            sc = max(1.0, root.winfo_fpixels("1i") / 96.0)
        except Exception:
            sc = 1.0
        self._scale = sc
        wrap = int(740 * sc)

        root.title("かんたん動画ダウンローダー")
        try:
            if IS_WIN and os.path.isfile(ICON_PATH):
                root.iconbitmap(ICON_PATH)
            elif os.path.isfile(ICON_PNG_PATH):
                root.iconphoto(True, tk.PhotoImage(file=ICON_PNG_PATH))
        except Exception:
            pass
        w = min(int(780 * sc), root.winfo_screenwidth() - 40)
        h = min(int(880 * sc), root.winfo_screenheight() - 140)
        if h < int(880 * sc):
            # 画面が低い場合は上寄せ・中央配置でフッターまで見えるように
            x = max(0, (root.winfo_screenwidth() - w) // 2)
            root.geometry(f"{w}x{h}+{x}+10")
        else:
            root.geometry(f"{w}x{h}")
        root.minsize(min(int(700 * sc), w), min(int(740 * sc), h))
        # 前回のウィンドウサイズ・位置を復元（画面内に収まる妥当な値のときだけ）
        if _geometry_fits(root, st.get("geometry")):
            try:
                root.geometry(st["geometry"])
            except Exception:
                pass
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        if IS_MAC:
            # macOS の Cmd+Q / アプリメニューの「終了」は WM_DELETE_WINDOW を
            # 経由しないので、Quit ハンドラも登録して設定を保存する
            try:
                root.createcommand("::tk::mac::Quit", self._on_close)
            except Exception:
                pass

        main = ttk.Frame(root, padding=12)
        main.pack(fill="both", expand=True)

        # --- URL 行 ---
        url_row = ttk.Frame(main)
        url_row.pack(fill="x")
        ttk.Label(url_row, text="動画のURL：").pack(side="left")
        self.url_var = tk.StringVar()
        self.url_var.trace_add("write", self._on_url_change)
        self.url_entry = ttk.Entry(url_row, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(4, 6))
        self.url_entry.bind("<Return>", lambda e: self.add_to_queue())
        ttk.Button(url_row, text="貼り付け", command=self.paste).pack(side="left")
        self.analyze_btn = ttk.Button(url_row, text="解析", command=self.analyze)
        self.analyze_btn.pack(side="left", padx=(6, 0))
        self.add_btn = ttk.Button(url_row, text="＋一覧に追加", command=self.add_to_queue)
        self.add_btn.pack(side="left", padx=(6, 0))

        # --- ダウンロード一覧（キュー：複数DL）---
        self.queue_label_var = tk.StringVar()
        ttk.Label(main, textvariable=self.queue_label_var).pack(anchor="w", pady=(10, 2))
        q_frame = ttk.Frame(main)
        q_frame.pack(fill="x")
        self.queue_list = tk.Listbox(q_frame, height=5, selectmode="extended",
                                     activestyle="none")
        if DARK:
            self.queue_list.config(bg=c["field"], fg=c["fg"],
                                   selectbackground=c["select"],
                                   selectforeground=c["fg"],
                                   highlightbackground=c["bg"])
        self.queue_list.pack(side="left", fill="both", expand=True)
        qsb = ttk.Scrollbar(q_frame, command=self.queue_list.yview)
        qsb.pack(side="left", fill="y")
        self.queue_list.config(yscrollcommand=qsb.set)
        q_btns = ttk.Frame(q_frame)
        q_btns.pack(side="left", fill="y", padx=(6, 0))
        self.del_btn = ttk.Button(q_btns, text="選択を削除", width=12,
                                  command=self.remove_selected)
        self.del_btn.pack(fill="x")
        self.clr_btn = ttk.Button(q_btns, text="全部クリア", width=12,
                                  command=self.clear_queue)
        self.clr_btn.pack(fill="x", pady=(4, 0))
        self.up_btn = ttk.Button(q_btns, text="↑ 上へ", width=12,
                                 command=lambda: self.move_selected(-1))
        self.up_btn.pack(fill="x", pady=(4, 0))
        self.down_btn = ttk.Button(q_btns, text="↓ 下へ", width=12,
                                   command=lambda: self.move_selected(1))
        self.down_btn.pack(fill="x", pady=(4, 0))
        for u in st.get("queue", []):   # 前回終了時に残っていた一覧を復元
            if u:
                self.queue_list.insert("end", u)
        self._update_queue_label()

        # 一覧の右クリックメニュー
        self.q_menu = tk.Menu(root, tearoff=0)
        self.q_menu.add_command(label="URLをコピー", command=self.copy_selected_urls)
        self.q_menu.add_command(label="ブラウザで開く", command=self.open_selected_urls)
        self.q_menu.add_separator()
        self.q_menu.add_command(label="選択を削除", command=self.remove_selected)
        self.queue_list.bind("<Button-3>", self._popup_queue_menu)
        # ダブルクリックで、その項目をブラウザで開いて中身を確認できる
        self.queue_list.bind("<Double-Button-1>",
                             lambda e: self.open_selected_urls())
        if IS_MAC:
            # macOS では右クリック/2本指タップは Button-2、Control+クリックも文脈メニュー
            self.queue_list.bind("<Button-2>", self._popup_queue_menu)
            self.queue_list.bind("<Control-Button-1>", self._popup_queue_menu)

        # --- オプション行1（Cookie / プレイリスト / 字幕）---
        opt_row = ttk.Frame(main)
        opt_row.pack(fill="x", pady=(10, 0))
        ttk.Label(opt_row, text="ブラウザCookie：").pack(side="left")
        cb = st.get("cookie_browser", "使わない")
        if cb not in COOKIE_BROWSERS:
            cb = "使わない"
        self.cookie_var = tk.StringVar(value=cb)
        ttk.Combobox(opt_row, textvariable=self.cookie_var,
                     values=list(COOKIE_BROWSERS.keys()),
                     state="readonly", width=10).pack(side="left", padx=(2, 6))
        self.cookie_auto_var = tk.BooleanVar(value=st.get("cookie_auto", True))
        ttk.Checkbutton(opt_row, text="必要なときだけ使う（自動）",
                        variable=self.cookie_auto_var).pack(side="left", padx=(0, 14))
        self.playlist_var = tk.BooleanVar(value=st.get("playlist", False))
        ttk.Checkbutton(opt_row, text="プレイリスト全体",
                        variable=self.playlist_var,
                        command=self._invalidate_cache).pack(side="left")
        ttk.Label(opt_row, text="範囲").pack(side="left", padx=(6, 0))
        self.plrange_var = tk.StringVar(value=st.get("playlist_items", ""))
        ttk.Entry(opt_row, textvariable=self.plrange_var, width=9).pack(side="left")
        ttk.Label(opt_row, text="(例 1-10)",
                  foreground=c["muted"]).pack(side="left", padx=(1, 0))
        self.subs_var = tk.BooleanVar(value=st.get("subs", False))
        ttk.Checkbutton(opt_row, text="字幕",
                        variable=self.subs_var).pack(side="left", padx=(10, 0))

        # --- オプション行2（偽装 / スキップ）---
        opt_row2 = ttk.Frame(main)
        opt_row2.pack(fill="x", pady=(4, 0))
        imp_default = st.get("impersonate", bool(IMPERSONATE_TARGET))
        self.imp_var = tk.BooleanVar(value=imp_default and bool(IMPERSONATE_TARGET))
        imp_state = "normal" if IMPERSONATE_TARGET else "disabled"
        ttk.Checkbutton(opt_row2,
                        text="ブロックされた時に自動で回避（推奨）" if IMPERSONATE_TARGET
                        else "自動回避（curl_cffi 未導入のため無効）",
                        variable=self.imp_var, state=imp_state).pack(side="left")
        self.skip_done_var = tk.BooleanVar(value=st.get("skip_done", False))
        ttk.Checkbutton(opt_row2, text="ダウンロード済みはスキップ",
                        variable=self.skip_done_var).pack(side="left", padx=(14, 0))

        # --- オプション行3（クリップボード監視 / 完了後にフォルダ / 速度制限）---
        opt_row3 = ttk.Frame(main)
        opt_row3.pack(fill="x", pady=(4, 0))
        self.clip_watch_var = tk.BooleanVar(value=st.get("clip_watch", False))
        ttk.Checkbutton(opt_row3, text="コピーしたURLを自動で一覧に追加",
                        variable=self.clip_watch_var,
                        command=self._on_clip_toggle).pack(side="left")
        self.open_done_var = tk.BooleanVar(value=st.get("open_done", False))
        ttk.Checkbutton(opt_row3, text="完了後にフォルダを開く",
                        variable=self.open_done_var).pack(side="left", padx=(14, 0))
        ttk.Label(opt_row3, text="速度制限：").pack(side="left", padx=(14, 0))
        sp = st.get("speed_limit", "制限なし")
        if sp not in SPEED_CHOICES:
            sp = "制限なし"
        self.speed_var = tk.StringVar(value=sp)
        ttk.Combobox(opt_row3, textvariable=self.speed_var,
                     values=list(SPEED_CHOICES.keys()),
                     state="readonly", width=8).pack(side="left")

        ttk.Label(main,
                  text="※ Cookie「自動」: まずCookie無しで試し、ログインが必要なときだけ選んだブラウザのCookieで再試行。"
                       "／ 自動回避: サイトにブロック(403)されたとき、ブラウザのふりをして取り直します。",
                  foreground=c["muted"], wraplength=wrap, justify="left").pack(
            fill="x", pady=(4, 0))

        # --- タイトル表示 ---
        self.title_var = tk.StringVar(
            value="（URLを貼り付けて「⬇ ダウンロード開始」でOK。画質を選びたいときは「解析」を押してください）")
        ttk.Label(main, textvariable=self.title_var, foreground=c["accent"],
                  wraplength=wrap, justify="left").pack(fill="x", pady=(10, 2))

        # --- 解像度／画質選択・MP3音質・区間 ---
        q_row = ttk.Frame(main)
        q_row.pack(fill="x", pady=(6, 0))
        ttk.Label(q_row, text="解像度：").pack(side="left")
        self.quality_var = tk.StringVar(value=CHOICE_BEST)
        self.quality_box = ttk.Combobox(q_row, textvariable=self.quality_var,
                                        values=[CHOICE_BEST, CHOICE_AUDIO,
                                                CHOICE_AUDIO_M4A],
                                        state="readonly", width=26)
        self.quality_box.pack(side="left", padx=(4, 0))
        ttk.Label(q_row, text="MP3音質：").pack(side="left", padx=(10, 0))
        mq = str(st.get("mp3_quality", "192"))
        if mq not in MP3_QUALITIES:
            mq = "192"
        self.mp3_var = tk.StringVar(value=mq)
        ttk.Combobox(q_row, textvariable=self.mp3_var,
                     values=[f"{q}" for q in MP3_QUALITIES],
                     state="readonly", width=5).pack(side="left", padx=(2, 0))
        ttk.Label(q_row, text="kbps").pack(side="left", padx=(2, 0))
        ttk.Label(q_row, text="区間：").pack(side="left", padx=(10, 0))
        self.section_var = tk.StringVar()
        ttk.Entry(q_row, textvariable=self.section_var,
                  width=13).pack(side="left")
        ttk.Label(q_row, text="（例 0:30-1:45・空欄=全体）",
                  foreground=c["muted"]).pack(side="left", padx=(4, 0))

        # --- 保存先 ---
        out_row = ttk.Frame(main)
        out_row.pack(fill="x", pady=(8, 0))
        ttk.Label(out_row, text="保存先：").pack(side="left")
        # 保存した保存先がこのPCに存在しない場合は既定の Downloads に戻す
        default_dir = st.get("outdir")
        if not default_dir or not os.path.isdir(default_dir):
            default_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        self.out_var = tk.StringVar(value=default_dir)
        ttk.Entry(out_row, textvariable=self.out_var).pack(
            side="left", fill="x", expand=True, padx=(4, 6))
        ttk.Button(out_row, text="参照", command=self.choose_dir).pack(side="left")
        ttk.Button(out_row, text="フォルダを開く",
                   command=self.open_dir).pack(side="left", padx=(6, 0))

        # --- ダウンロード／中止ボタン ---
        btn_row = ttk.Frame(main)
        btn_row.pack(fill="x", pady=(12, 4))
        self.dl_btn = ttk.Button(btn_row, text="⬇  ダウンロード開始", command=self.download)
        self.dl_btn.pack(side="left", fill="x", expand=True)
        self.cancel_btn = ttk.Button(btn_row, text="中止", width=8,
                                     command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=(6, 0))

        # --- 進捗バー ---
        self.progress = ttk.Progressbar(main, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.status_var = tk.StringVar(
            value="URLを貼り付けて「⬇ ダウンロード開始」を押してください")
        ttk.Label(main, textvariable=self.status_var).pack(anchor="w", pady=(2, 6))

        # --- ログ ---
        ttk.Label(main, text="ログ：").pack(anchor="w")
        log_frame = ttk.Frame(main)
        log_frame.pack(fill="both", expand=True)
        self.log = tk.Text(log_frame, height=7, wrap="word", state="disabled",
                           bg="#1e1e1e", fg="#d4d4d4", font=("Consolas", 9))
        self.log.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(log_frame, command=self.log.yview)
        sb.pack(side="right", fill="y")
        self.log.config(yscrollcommand=sb.set)

        # --- フッター ---
        foot = ttk.Frame(main)
        foot.pack(fill="x", pady=(6, 0))
        self.update_btn = ttk.Button(foot, text="yt-dlp を更新（新サイト対応）",
                                     command=self.update_ytdlp)
        self.update_btn.pack(side="left")
        ttk.Button(foot, text="ログをコピー",
                   command=self.copy_log).pack(side="left", padx=(6, 0))
        self.ffmpeg_btn = None
        if not FFMPEG_DIR:
            self.ffmpeg_btn = ttk.Button(foot, text="ffmpeg を導入（推奨）",
                                         command=self.install_ffmpeg)
            self.ffmpeg_btn.pack(side="left", padx=(6, 0))
        ver = getattr(yt_dlp.version, "__version__", "?")
        exe_tag = "（EXE版）" if IS_FROZEN else ""
        ttk.Label(foot, text=f"v{APP_VERSION}{exe_tag}  /  yt-dlp {ver}",
                  foreground=c["muted"]).pack(side="right")

        if not FFMPEG_DIR:
            self.log_write("※ 高画質のダウンロードやMP3保存には、補助ツール「ffmpeg」があると便利です。"
                           "下の「ffmpeg を導入（推奨）」ボタンを押すと自動で入ります。")
        if ARIA2C:
            self.log_write("高速ダウンローダ aria2c を検出（自動で使用します）。")
        if not IMPERSONATE_TARGET:
            self.log_write("※ ブラウザ偽装は curl_cffi 未導入のため無効です"
                           "（python -m pip install --user curl_cffi）。")
        if "vendor" in os.path.normpath(getattr(yt_dlp, "__file__", "")).split(os.sep):
            self.log_write("同梱の yt-dlp を使用中（オフライン動作）。"
                           "「yt-dlp を更新」を押すと最新版を導入して優先的に使います。")

        # 初回起動（設定がまだ無い）だけ、やさしい使い方を1行そっと出す
        if not st:
            self.log_write("はじめまして。使い方はかんたんです。"
                           "URLを貼り付けて「⬇ ダウンロード開始」を押すだけ（「解析」は押さなくてもOK）。")

        try:
            self._last_clip = self.root.clipboard_get()
        except Exception:
            self._last_clip = ""
        # コピー済みのURLが1件だけなら、URL欄にそっと入れておく（実行はしない）
        if not self.url_var.get() and not self.queue_list.size():
            clip_urls = _extract_urls(self._last_clip)
            if len(clip_urls) == 1:
                self.url_var.set(clip_urls[0])
        self.root.after(1000, self._watch_clipboard)
        self.root.after(100, self.pump)

    # ---------------- 設定の保存 ----------------
    def _collect_settings(self):
        return {
            "cookie_browser": self.cookie_var.get(),
            "cookie_auto": self.cookie_auto_var.get(),
            "playlist": self.playlist_var.get(),
            "subs": self.subs_var.get(),
            "impersonate": self.imp_var.get(),
            "skip_done": self.skip_done_var.get(),
            "clip_watch": self.clip_watch_var.get(),
            "open_done": self.open_done_var.get(),
            "speed_limit": self.speed_var.get(),
            "mp3_quality": self.mp3_var.get(),
            "playlist_items": self.plrange_var.get(),
            "outdir": self.out_var.get(),
            "queue": list(self.queue_list.get(0, "end")),
            "geometry": self.root.geometry(),
        }

    def _on_close(self):
        if self.worker is not None and self.worker.is_alive():
            if not messagebox.askokcancel(
                    "確認", "ダウンロード中です。中止して終了しますか？\n"
                            "（作成中のファイルは未完成のまま残ることがあります）"):
                return
            # yt-dlp が子プロセス(ffmpeg/aria2c)を片付けられるよう、中止して少し待つ
            self.cancel_evt.set()
            try:
                self.worker.join(timeout=4)
            except Exception:
                pass
        save_settings(self._collect_settings())
        self.root.destroy()

    # ---------------- UI ヘルパ ----------------
    def _invalidate_cache(self, *_):
        self.info = None
        self.info_url = None

    def _on_url_change(self, *_):
        if self.url_var.get().strip() != (self.info_url or ""):
            self._invalidate_cache()

    def paste(self):
        if self._busy_block():
            return
        try:
            text = self.root.clipboard_get()
        except Exception:
            return
        urls = _extract_urls(text)
        if len(urls) >= 2:
            self._add_urls(urls)
        elif len(urls) == 1:
            self.url_var.set(urls[0])
        else:
            self.url_var.set((text or "").strip())

    def choose_dir(self):
        d = filedialog.askdirectory(initialdir=self.out_var.get() or os.path.expanduser("~"))
        if d:
            self.out_var.set(d)

    def open_dir(self):
        d = self.out_var.get()
        if os.path.isdir(d):
            open_path(d)
        else:
            messagebox.showinfo("情報", "保存先フォルダがまだありません。")

    def log_write(self, text):
        self.log.config(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def copy_log(self):
        """ログ全文をクリップボードへ（不具合報告用）。"""
        text = self.log.get("1.0", "end").strip()
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._last_clip = text   # クリップボード監視が誤反応しないように
        self.status_var.set("ログをコピーしました")

    def _notify_done(self):
        """完了をユーザーに知らせる（通知音＋タスクバー/Dockでの注意喚起）。"""
        try:
            self.root.bell()
        except Exception:
            pass
        if IS_WIN:
            try:
                import ctypes
                hwnd = ctypes.windll.user32.GetAncestor(self.root.winfo_id(), 2)  # GA_ROOT
                if hwnd:
                    ctypes.windll.user32.FlashWindow(hwnd, True)
            except Exception:
                pass
        elif IS_MAC:
            try:
                subprocess.Popen(
                    ["osascript", "-e",
                     'display notification "ダウンロードが完了しました" '
                     'with title "かんたん動画ダウンローダー"'])
            except Exception:
                pass
        else:
            try:
                self.root.attributes("-topmost", True)
                self.root.after(150, lambda: self.root.attributes("-topmost", False))
            except Exception:
                pass

    def _busy_block(self):
        """ダウンロード中の一覧編集を弾く（True を返したら呼び出し側は中断）。"""
        if self._busy:
            self.status_var.set("ダウンロード中は一覧を編集できません")
            return True
        return False

    def set_busy(self, busy, downloading=False):
        self._busy = bool(busy)
        state = "disabled" if busy else "normal"
        btns = [self.analyze_btn, self.dl_btn, self.add_btn, self.del_btn,
                self.clr_btn, self.up_btn, self.down_btn, self.update_btn]
        if self.ffmpeg_btn:
            btns.append(self.ffmpeg_btn)
        for b in btns:
            b.config(state=state)
        self.cancel_btn.config(state="normal" if (busy and downloading) else "disabled")

    # ---------------- キュー（複数DL） ----------------
    def _add_urls(self, urls):
        existing = set(self.queue_list.get(0, "end"))
        added = 0
        for u in urls:
            if u and u not in existing:
                self.queue_list.insert("end", u)
                existing.add(u)
                added += 1
        self._update_queue_label()
        if added:
            self.log_write(f"{added} 件を一覧に追加しました。")
        return added

    def add_to_queue(self):
        if self._busy_block():
            return
        raw = self.url_var.get().strip()
        if not raw:
            return
        urls = _extract_urls(raw) or [raw]
        if self._add_urls(urls):
            self.url_var.set("")

    def remove_selected(self):
        if self._busy_block():
            return
        for i in reversed(self.queue_list.curselection()):
            self.queue_list.delete(i)
        self._update_queue_label()

    def clear_queue(self):
        if self._busy_block():
            return
        n = self.queue_list.size()
        # ある程度たまっているときだけ、うっかり全消しを一度だけ確認する
        if n >= 3 and not messagebox.askyesno(
                "確認", f"一覧の {n} 件をすべて削除しますか？"):
            return
        self.queue_list.delete(0, "end")
        self._update_queue_label()

    def _popup_queue_menu(self, e):
        if not self.queue_list.size():
            return
        if not self.queue_list.curselection():
            i = self.queue_list.nearest(e.y)
            if i >= 0:
                self.queue_list.selection_clear(0, "end")
                self.queue_list.selection_set(i)
        try:
            self.q_menu.tk_popup(e.x_root, e.y_root)
        finally:
            self.q_menu.grab_release()

    def copy_selected_urls(self):
        urls = [self.queue_list.get(i) for i in self.queue_list.curselection()]
        if not urls:
            return
        text = "\n".join(urls)
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._last_clip = text   # クリップボード監視が誤反応しないように
        self.status_var.set(f"{len(urls)} 件のURLをコピーしました")

    def open_selected_urls(self):
        sel = list(self.queue_list.curselection())[:5]   # 開きすぎ防止
        for i in sel:
            webbrowser.open(self.queue_list.get(i))

    def move_selected(self, delta):
        """選択項目を上（delta=-1）/下（delta=+1）へ移動する。"""
        if self._busy_block():
            return
        sel = list(self.queue_list.curselection())
        if not sel:
            return
        items = list(self.queue_list.get(0, "end"))
        if (delta < 0 and sel[0] == 0) or (delta > 0 and sel[-1] == len(items) - 1):
            return
        for i in (sel if delta < 0 else reversed(sel)):
            items[i], items[i + delta] = items[i + delta], items[i]
        self.queue_list.delete(0, "end")
        for it in items:
            self.queue_list.insert("end", it)
        for i in sel:
            self.queue_list.selection_set(i + delta)

    # ---------------- クリップボード監視 ----------------
    def _on_clip_toggle(self):
        # ONにした瞬間、既にコピー済みの古い内容を拾わないよう基準を取り直す
        try:
            self._last_clip = self.root.clipboard_get()
        except Exception:
            self._last_clip = ""
        if self.clip_watch_var.get():
            self.log_write("クリップボード監視ON: URLをコピーすると自動で一覧に追加します。")

    def _watch_clipboard(self):
        if self.clip_watch_var.get() and not self._busy:
            try:
                text = self.root.clipboard_get()
            except Exception:
                text = None
            if text is not None and text != self._last_clip:
                self._last_clip = text
                urls = _extract_urls(text)
                if urls:
                    self._add_urls(urls)
        self.root.after(1000, self._watch_clipboard)

    def _update_queue_label(self):
        self.queue_label_var.set(
            f"ダウンロード一覧（複数可・空ならURL欄の1件）：{self.queue_list.size()} 件")

    def _targets(self):
        items = list(self.queue_list.get(0, "end"))
        if items:
            return items
        u = self.url_var.get().strip()
        return [u] if u else []

    def _cookie_opt(self):
        key = COOKIE_BROWSERS.get(self.cookie_var.get())
        return {"cookiesfrombrowser": (key,)} if key else {}

    # ---------------- 解析 ----------------
    def analyze(self):
        url = self.url_var.get().strip()
        if not url:
            messagebox.showinfo("情報", "解析する動画のURLをURL欄に入力してください。")
            return
        self.set_busy(True)
        self.status_var.set("解析中…")
        self.title_var.set("解析中…")
        playlist = self.playlist_var.get()
        cookie = self._cookie_opt()
        cookie_auto = self.cookie_auto_var.get()
        imp = IMPERSONATE_TARGET if self.imp_var.get() else None
        threading.Thread(target=self._analyze_worker,
                         args=(url, playlist, cookie, cookie_auto, imp),
                         daemon=True).start()

    def _analyze_worker(self, url, playlist, cookie, cookie_auto, imp):
        base = {"quiet": True, "no_warnings": True, "skip_download": True,
                "noplaylist": not playlist, "logger": self.logger}
        if playlist:
            base["extract_flat"] = "in_playlist"

        def run(extra):
            with yt_dlp.YoutubeDL({**base, **extra}) as ydl:
                return ydl.extract_info(url, download=False)

        try:
            info = self._run_strategy(run, cookie, cookie_auto, imp)
            self.q.put(("analyzed", (url, info, playlist)))
        except _Cancelled:
            self.q.put(("cancelled", None))
        except Exception as e:
            self.q.put(("error", self._friendly_error(e)))

    # ---------------- 再試行ポリシー（Cookie 自動 ＋ 偽装） ----------------
    def _run_strategy(self, run, cookie, cookie_auto, imp):
        """run(extra) を実行し、失敗の種類に応じて Cookie/偽装を足して再試行する。"""
        extra = {}
        tried_cookie = tried_imp = False
        if cookie and not cookie_auto:      # 常用設定なら最初から Cookie
            extra.update(cookie)
            tried_cookie = True
        while True:
            try:
                return run(dict(extra))
            except _Cancelled:
                raise
            except Exception as e:
                if cookie and cookie_auto and not tried_cookie and _is_auth_error(e):
                    self.q.put(("info", "ログインが必要なようです → ブラウザCookieで再試行します。"))
                    extra.update(cookie)
                    tried_cookie = True
                    continue
                if imp is not None and not tried_imp and _is_block_error(e):
                    self.q.put(("info", "アクセスが拒否されました → ブラウザ偽装で再試行します。"))
                    extra["impersonate"] = imp
                    tried_imp = True
                    continue
                raise

    # ---------------- ダウンロード ----------------
    def download(self):
        targets = self._targets()
        if not targets:
            messagebox.showinfo("情報", "URLを入力するか、一覧に追加してください。")
            return
        outdir = self.out_var.get().strip()
        if not outdir:
            messagebox.showinfo(
                "情報", "保存先フォルダを指定してください（「参照」から選べます）。")
            return
        try:
            os.makedirs(outdir, exist_ok=True)
        except Exception as e:
            messagebox.showerror(
                "エラー",
                "保存先フォルダを用意できませんでした。\n"
                "USB/外付けドライブなら接続を確認するか、別の保存先（例: デスクトップ）を選んでください。\n\n"
                f"詳細: {e}")
            return
        try:
            section = parse_section(self.section_var.get())
        except ValueError:
            messagebox.showerror(
                "エラー",
                "区間の指定が正しくありません。\n"
                "例: 0:30-1:45 ／ -1:45（先頭から）／ 0:30-（末尾まで）")
            return
        if section:
            if download_range_func is None:
                messagebox.showerror(
                    "エラー", "区間ダウンロードにはより新しい yt-dlp が必要です。\n"
                              "「yt-dlp を更新」を押してから開き直してください。")
                return
            if not FFMPEG_DIR:
                messagebox.showerror(
                    "エラー", "区間ダウンロードには ffmpeg が必要です。\n"
                              "下の「ffmpeg を導入」ボタンから導入できます。")
                return
        # MP3保存は ffmpeg 必須。無い状態で選ばれたら、落とす前に教えてあげる
        if self.quality_var.get() == CHOICE_AUDIO and not FFMPEG_DIR:
            messagebox.showerror(
                "エラー",
                "MP3で保存するには補助ツール「ffmpeg」が必要です。\n"
                "下の「ffmpeg を導入（推奨）」ボタンで入れるか、\n"
                "画質の選択を「音声のみ（M4A・高速/無変換）」に変えてください（ffmpeg不要で音だけ保存できます）。")
            return
        fmt = build_format(self.quality_var.get())
        playlist = self.playlist_var.get()
        subs = self.subs_var.get()

        # プレイリスト範囲（例 1-10, 1,3,5）。数字/カンマ/ハイフン/コロン のみ許可
        plitems = self.plrange_var.get().strip()
        if plitems:
            if not re.fullmatch(r"[0-9,\-: ]+", plitems):
                messagebox.showerror(
                    "エラー", "プレイリストの範囲指定が正しくありません。\n"
                              "例: 1-10 ／ 1,3,5 ／ 2-  のように入力してください。")
                return
            if not playlist:
                messagebox.showinfo(
                    "情報", "範囲指定は「プレイリスト全体」ONのときだけ有効です。")
        plitems = plitems if (plitems and playlist) else None

        # 区間指定が複数動画/プレイリストに一括適用されるときは確認（付けっぱなし事故防止）
        if section and (playlist or len(targets) > 1):
            where = "プレイリストの全動画" if playlist else f"{len(targets)} 件すべて"
            if not messagebox.askyesno(
                    "確認",
                    f"区間指定（{self.section_var.get().strip()}）を{where}に適用します。\n"
                    "よろしいですか？"):
                return
        cookie = self._cookie_opt()
        cookie_auto = self.cookie_auto_var.get()
        imp = IMPERSONATE_TARGET if self.imp_var.get() else None
        skip_done = self.skip_done_var.get()
        limit = SPEED_CHOICES.get(self.speed_var.get(), 0)
        mp3q = self.mp3_var.get()
        cached = None
        if (len(targets) == 1 and not playlist and self.info
                and self.info_url == targets[0]
                and not self.info.get("entries")):
            cached = copy.deepcopy(self.info)

        if section:
            self.log_write(f"区間 {self.section_var.get().strip()} を適用します。")

        self.cancel_evt.clear()
        self._qpos = None
        self.set_busy(True, downloading=True)
        self.progress.config(value=0)
        self.status_var.set("準備中…")
        self.worker = threading.Thread(
            target=self._download_worker,
            args=(targets, outdir, fmt, cached, playlist, subs,
                  cookie, cookie_auto, imp, skip_done, limit, section, mp3q,
                  plitems),
            daemon=True)
        self.worker.start()

    def _build_base_opts(self, outdir, fmt, playlist, subs, skip_done, limit,
                         section=None, mp3q="192", plitems=None):
        if playlist:
            name_tmpl = os.path.join("%(playlist_title|Playlist)s",
                                     "%(playlist_index|0)03d - %(title)s [%(id)s].%(ext)s")
        else:
            # 別動画でタイトルが同じでも上書きしないよう id を付与
            name_tmpl = "%(title)s [%(id)s].%(ext)s"

        base = {
            "outtmpl": os.path.join(outdir, name_tmpl),
            "noplaylist": not playlist,
            # プレイリスト内の個別失敗のみ許容。トップレベルの失敗は例外にして
            # 「成功扱い」を防ぎ、Cookie/偽装の再試行も効かせる
            "ignoreerrors": ("only_download" if playlist else False),
            "progress_hooks": [self._hook],
            "postprocessor_hooks": [self._pp_hook],
            "logger": self.logger,
            "quiet": False,
            "no_warnings": False,
            "noprogress": True,
            "windowsfilenames": True,
            "concurrent_fragment_downloads": 5,
            "retries": 10,
            "fragment_retries": 10,
        }
        if plitems:
            base["playlist_items"] = plitems
        if limit:
            base["ratelimit"] = limit * 1024 * 1024
        if section and download_range_func is not None:
            start, end = section
            base["download_ranges"] = download_range_func(
                None, [(start, end if end is not None else float("inf"))])
        if FFMPEG_DIR:
            base["ffmpeg_location"] = FFMPEG_DIR
        if ARIA2C:
            aria_args = ["-x", "16", "-s", "16", "-k", "1M"]
            if limit:
                aria_args.append(f"--max-download-limit={limit}M")
            base["external_downloader"] = {"default": "aria2c"}
            base["external_downloader_args"] = {"aria2c": aria_args}
        if skip_done:
            base["download_archive"] = ARCHIVE_PATH

        if fmt == "AUDIO_M4A":
            # 無変換の高速音声保存（ffmpeg 不要）。m4a が無ければ最良の音声を素のまま
            base["format"] = "bestaudio[ext=m4a]/bestaudio/best"
            pps = []
            if FFMPEG_DIR:
                pps.append({"key": "FFmpegMetadata"})
                base["writethumbnail"] = True
                pps.append({"key": "EmbedThumbnail"})
            if pps:
                base["postprocessors"] = pps
        elif fmt == "AUDIO_MP3":
            base["format"] = "bestaudio/best"
            pps = [{"key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": str(mp3q)}]
            if FFMPEG_DIR:
                pps.append({"key": "FFmpegMetadata"})       # 曲名等のメタデータ
                base["writethumbnail"] = True
                pps.append({"key": "EmbedThumbnail"})        # カバー画像を埋め込み
            base["postprocessors"] = pps
        else:
            base["format"] = fmt
            base["merge_output_format"] = "mp4"
            pps = []
            if subs:
                base["writesubtitles"] = True
                base["writeautomaticsub"] = True
                base["subtitleslangs"] = ["ja", "en"]
                if FFMPEG_DIR:
                    pps.append({"key": "FFmpegEmbedSubtitle",
                                "already_have_subtitle": False})
            if FFMPEG_DIR:
                pps.append({"key": "FFmpegMetadata"})
            if pps:
                base["postprocessors"] = pps
        return base

    def _download_worker(self, urls, outdir, fmt, cached, playlist, subs,
                         cookie, cookie_auto, imp, skip_done, limit,
                         section=None, mp3q="192", plitems=None):
        base = self._build_base_opts(outdir, fmt, playlist, subs, skip_done,
                                     limit, section, mp3q, plitems)
        total = len(urls)
        ok = fail = 0
        for i, url in enumerate(urls, 1):
            if self.cancel_evt.is_set():
                break
            self.q.put(("queue_status", (i, total, url)))
            use_cached = cached if (total == 1 and cached is not None) else None
            try:
                res = self._download_one(url, base, use_cached,
                                         cookie, cookie_auto, imp)
                # プレイリストで全エントリ失敗（非公開/地域制限/年齢制限など）だと
                # res は非None でも1本も保存されない → 「成功」と誤カウントしない
                if playlist and not skip_done and isinstance(res, dict):
                    entries = res.get("entries")
                    if isinstance(entries, list) and entries and not any(entries):
                        raise _DownloadError(
                            "プレイリスト内の動画をどれも取得できませんでした"
                            "（非公開・地域制限・年齢制限などの可能性）")
                ok += 1
                self.q.put(("item_ok", url))
            except _Cancelled:
                self.q.put(("cancelled", (ok, fail)))
                return
            except Exception as e:
                fail += 1
                self.q.put(("item_error", (url, self._friendly_error(e))))
        # ループ後: 中止フラグが立っていれば「完了」ではなく「中止」を通知する
        if self.cancel_evt.is_set():
            self.q.put(("cancelled", (ok, fail)))
        else:
            self.q.put(("done_all", (ok, fail)))

    def _download_one(self, url, base, cached, cookie, cookie_auto, imp):
        def run(extra):
            with yt_dlp.YoutubeDL({**base, **extra}) as ydl:
                if cached is not None:
                    return ydl.process_ie_result(cached, download=True)
                return ydl.extract_info(url, download=True)
        res = self._run_strategy(run, cookie, cookie_auto, imp)
        # ignoreerrors により失敗が None として返ることがある（プレイリスト以外）
        if res is None and cached is None:
            raise _DownloadError("取得に失敗しました（詳細はログを参照）")
        return res

    def cancel(self):
        self.cancel_evt.set()
        self.status_var.set("中止しています…")
        self.cancel_btn.config(state="disabled")

    def _hook(self, d):
        if self.cancel_evt.is_set():
            raise _Cancelled()
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes", 0)
            pct = (done / total * 100) if total else 0
            spd = d.get("speed") or 0
            eta = d.get("eta")
            info = d.get("info_dict") or {}
            idx = info.get("playlist_index")
            n = info.get("n_entries") or info.get("playlist_count")
            self.q.put(("progress", (pct, spd, eta, idx, n)))
        elif d["status"] == "finished":
            # 実際に保存されたフォルダを覚えておく（プレイリストのサブフォルダ対応）
            self.q.put(("post", os.path.dirname(d.get("filename") or "")))

    def _pp_hook(self, d):
        # 後処理（結合/変換/埋め込み）中も中止を検知
        if self.cancel_evt.is_set():
            raise _Cancelled()

    # ---------------- ffmpeg 導入 ----------------
    def install_ffmpeg(self):
        if IS_WIN:
            if not which("winget"):
                messagebox.showerror(
                    "エラー", "winget が見つかりません。\n"
                              "https://www.gyan.dev/ffmpeg/builds/ などから手動で導入してください。")
                return
            cmd = ["winget", "install", "-e", "--id", "Gyan.FFmpeg",
                   "--accept-package-agreements", "--accept-source-agreements"]
            via = "winget"
        elif IS_MAC:
            brew = which("brew") or _find_unix_exe("brew")
            if not brew:
                messagebox.showerror(
                    "エラー", "Homebrew が見つかりません。\n"
                              "https://brew.sh からHomebrewを導入後、\n"
                              "ターミナルで  brew install ffmpeg  を実行してください。")
                return
            cmd = [brew, "install", "ffmpeg"]
            via = "Homebrew"
        else:
            messagebox.showinfo(
                "情報", "お使いのディストリビューションのパッケージで導入してください。\n"
                        "例:  sudo apt install ffmpeg")
            return
        self.set_busy(True)
        self.status_var.set("ffmpeg を導入中…（数分かかることがあります）")
        self.log_write(f"ffmpeg を {via} で導入しています…")
        threading.Thread(target=self._ffmpeg_worker, args=(cmd,),
                         daemon=True).start()

    def _ffmpeg_worker(self, cmd):
        global FFMPEG_DIR
        try:
            cp = subprocess.run(cmd, capture_output=True, text=True,
                                creationflags=_NO_WINDOW)
            FFMPEG_DIR = find_ffmpeg_dir()
            _add_to_path(FFMPEG_DIR)
            ok = bool(FFMPEG_DIR)
            detail = FFMPEG_DIR or (cp.stdout or cp.stderr or "")[-300:]
            self.q.put(("ffmpeg_done", (ok, detail)))
        except Exception as e:
            self.q.put(("ffmpeg_done", (False, str(e))))

    # ---------------- yt-dlp 更新 ----------------
    def update_ytdlp(self):
        if IS_FROZEN:
            messagebox.showinfo(
                "情報", "EXE版は yt-dlp を内蔵しているため、ここからは更新できません。\n"
                        "最新版が必要な場合は、配布ページから新しいEXEを\n"
                        "ダウンロードしてください。")
            return
        self.set_busy(True)
        self.status_var.set("yt-dlp を更新中…")
        self.log_write("yt-dlp を更新しています…（pip）")
        threading.Thread(target=self._update_worker, daemon=True).start()

    def _update_worker(self):
        try:
            cp = run_pip_install(["yt-dlp"], upgrade=True)
            out = (cp.stdout or "") + (cp.stderr or "")
            tail = "\n".join(line for line in out.splitlines() if line.strip())[-1500:]
            self.q.put(("updated", (cp.returncode == 0, tail)))
        except Exception as e:
            self.q.put(("updated", (False, str(e))))

    # ---------------- メインスレッドで queue を処理 ----------------
    def pump(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "analyzed":
                    url, info, playlist = payload
                    self.info, self.info_url = info, url
                    self._show_info(info, playlist)
                    self.set_busy(False)
                    self.status_var.set("解析完了")
                elif kind == "queue_status":
                    i, total, url = payload
                    self._qpos = (i, total)
                    self.progress.config(value=0)
                    if total > 1:
                        self.log_write(f"［{i}/{total}件目］ {url}")
                    self.status_var.set("ダウンロード中…")
                elif kind == "progress":
                    pct, spd, eta, idx, n = payload
                    self.progress.config(value=pct)
                    mbs = spd / 1024 / 1024 if spd else 0
                    head = ""
                    if self._qpos and self._qpos[1] > 1:
                        head += f"【{self._qpos[0]}/{self._qpos[1]}件】"
                    if idx and n:
                        head += f"［{idx}/{n}本目］"
                    if head:
                        head += " "
                    eta_s = ""
                    if eta:
                        m, s = divmod(int(eta), 60)
                        h, m = divmod(m, 60)
                        eta_s = (f"   残り {h}:{m:02d}:{s:02d}" if h
                                 else f"   残り {m}:{s:02d}")
                    self.status_var.set(
                        f"ダウンロード中… {head}{pct:4.1f}%   {mbs:4.1f} MB/s{eta_s}")
                elif kind == "post":
                    if payload:
                        self._last_saved_dir = payload
                    self.status_var.set("仕上げ中です…（音声と映像をまとめています。もう少しお待ちください）")
                elif kind == "log":
                    self.log_write(payload)
                elif kind == "info":
                    self.log_write(payload)
                elif kind == "item_ok":
                    # 成功した項目は一覧から外す（失敗分だけ残して再試行しやすく）
                    items = list(self.queue_list.get(0, "end"))
                    if payload in items:
                        self.queue_list.delete(items.index(payload))
                        self._update_queue_label()
                    if payload == self.url_var.get().strip():
                        self.url_var.set("")
                elif kind == "item_error":
                    url, msg = payload
                    self.log_write(f"⚠ 失敗: {url}\n   {msg}")
                elif kind == "done_all":
                    ok, fail = payload
                    self.progress.config(value=100)
                    if fail == 0:
                        self.status_var.set(f"✅ 完了しました（{ok} 件）")
                        self.log_write(f"✅ すべて完了（成功 {ok} 件）")
                    else:
                        self.status_var.set(f"完了：成功 {ok} 件 / 失敗 {fail} 件")
                        self.log_write(f"完了：成功 {ok} 件 / 失敗 {fail} 件"
                                       "（失敗分は一覧に残っています。原因を直してもう一度開始できます）")
                    self.set_busy(False)
                    self._notify_done()
                    if ok > 0 and self.open_done_var.get():
                        # 実際に保存されたフォルダを優先（無ければ保存先）
                        d = self._last_saved_dir
                        if not (d and os.path.isdir(d)):
                            d = self.out_var.get()
                        if os.path.isdir(d):
                            open_path(d)
                elif kind == "cancelled":
                    self.progress.config(value=0)
                    self.status_var.set("■ 中止しました")
                    if isinstance(payload, tuple):
                        ok, fail = payload
                        self.log_write(
                            f"■ 中止しました（成功 {ok} 件 / 失敗 {fail} 件、"
                            "残りは一覧に残っています）")
                    else:
                        self.log_write("■ ダウンロードを中止しました")
                    self.set_busy(False)
                elif kind == "ffmpeg_done":
                    ok, detail = payload
                    self.set_busy(False)
                    if ok:
                        self.status_var.set("✅ ffmpeg を導入しました")
                        self.log_write(f"✅ ffmpeg を導入しました: {detail}")
                        if self.ffmpeg_btn:
                            self.ffmpeg_btn.destroy()
                            self.ffmpeg_btn = None
                    else:
                        self.status_var.set("⚠ ffmpeg の導入に失敗")
                        if IS_WIN:
                            man = "コマンドで  winget install Gyan.FFmpeg  をお試しください。"
                        elif IS_MAC:
                            man = "ターミナルで  brew install ffmpeg  をお試しください。"
                        else:
                            man = "パッケージ管理で ffmpeg を導入してください（例 sudo apt install ffmpeg）。"
                        self.log_write(f"⚠ ffmpeg の導入に失敗しました。{man}\n{detail}")
                elif kind == "updated":
                    success, tail = payload
                    self.log_write(tail)
                    self.set_busy(False)
                    if success:
                        self.status_var.set("✅ yt-dlp を更新しました")
                        messagebox.showinfo("更新完了",
                                            "yt-dlp を更新しました。\n"
                                            "反映するにはこのアプリを一度閉じて開き直してください。")
                    else:
                        self.status_var.set("⚠ 更新に失敗")
                        messagebox.showwarning("更新", "更新に失敗しました。ログを確認してください。")
                elif kind == "error":
                    self.status_var.set("⚠ エラー")
                    self.log_write(payload)
                    messagebox.showerror("エラー", payload)
                    self.set_busy(False)
        except queue.Empty:
            pass
        finally:
            # ハンドラが例外を投げても pump 自体は止めない（次回も必ず再スケジュール）
            try:
                self.root.after(100, self.pump)
            except Exception:
                pass

    def _show_info(self, info, playlist):
        entries = info.get("entries")
        if entries is not None:
            entries = [e for e in entries if e]
            title = info.get("title", "（プレイリスト）")
            self.title_var.set(f"📃 {title}  —  {len(entries)} 本")
            choices = [CHOICE_BEST, CHOICE_AUDIO, CHOICE_AUDIO_M4A]
            cur = self.quality_var.get()
            self.quality_box.config(values=choices)
            self.quality_var.set(cur if cur in choices else CHOICE_BEST)
            self.log_write(f"プレイリスト解析OK: {title} （{len(entries)} 本）")
            for e in entries[:20]:
                self.log_write("  ・" + (e.get("title") or e.get("url") or "?"))
            if len(entries) > 20:
                self.log_write(f"  …ほか {len(entries) - 20} 本")
            return

        title = info.get("title", "（タイトル不明）")
        dur = info.get("duration")
        dur_s = ""
        if dur:
            m, s = divmod(int(dur), 60)
            h, m = divmod(m, 60)
            dur_s = f"  [{h:d}:{m:02d}:{s:02d}]" if h else f"  [{m:d}:{s:02d}]"
        self.title_var.set(f"🎬 {title}{dur_s}")

        # 生放送・公開前は、固まったように見えるので先に知らせる（ダウンロードは止めない）
        live = info.get("live_status")
        if info.get("is_live") or live == "is_live":
            self.title_var.set(f"🔴 生放送中  {title}")
            self.log_write("※ 生配信中です。配信が終わるまで終わらない／うまく保存できないことがあります。")
        elif live == "is_upcoming":
            self.log_write("※ まだ公開前（配信予定）です。公開後にお試しください。")

        heights = sorted({f.get("height") for f in info.get("formats", [])
                          if f.get("height")}, reverse=True)
        choices = ([CHOICE_BEST] + [f"{h}p" for h in heights]
                   + [CHOICE_AUDIO, CHOICE_AUDIO_M4A])
        cur = self.quality_var.get()
        self.quality_box.config(values=choices)
        # ユーザーの選択が新しい候補にもあれば維持（音声のみ→動画に化けるのを防ぐ）
        self.quality_var.set(cur if cur in choices else CHOICE_BEST)
        if heights:
            self.log_write("選べる解像度: " + ", ".join(f"{h}p" for h in heights))
        self.log_write(f"解析OK: {title}")

    # ---------------- エラー文の補助 ----------------
    @staticmethod
    def _friendly_error(e):
        msg = str(e)
        low = msg.lower()
        hint = ""
        if _is_net_error(e):
            hint = ("\n\nヒント: サーバーに接続できませんでした。"
                    "インターネット接続を確認してください（オフラインの可能性があります）。"
                    "接続に問題がなければ、時間をおいて再試行してください。")
        elif "cookie" in low and ("permission" in low or "could not" in low
                                or "locked" in low or "unable to" in low
                                or "failed to" in low):
            hint = ("\n\nヒント: ブラウザのCookieを読めませんでした。"
                    "対象ブラウザを完全に閉じてから再試行するか、別のブラウザを選んでください。")
        elif _is_auth_error(e):
            hint = ("\n\nヒント: ログイン/年齢制限が必要そうです。"
                    "そのサイトにログイン済みのブラウザを「ブラウザCookie」で選んでください"
                    "（「自動」ONなら必要時に自動で使います）。")
        elif "ffmpeg" in low:
            hint = "\n\nヒント: 高画質の結合/MP3変換には ffmpeg が必要です。"
        elif "unsupported url" in low or "no video" in low or "unable to extract" in low:
            hint = ("\n\nヒント: このサイト/URLは未対応か仕様変更の可能性があります。"
                    "「yt-dlp を更新」を試すか、動画の個別ページのURLか確認してください。")
        elif _is_block_error(e):
            hint = ("\n\nヒント: サイトにブロックされたようです。"
                    "「ブロックされた時に自動で回避」をONにして再試行してください。")
        elif "drm" in low or "this video is protected" in low:
            hint = "\n\nヒント: DRM保護された配信は取得できません。"
        elif ("no space left" in low or "not enough space" in low
              or "errno 28" in low or "winerror 112" in low):
            hint = ("\n\nヒント: 保存先の空き容量が足りないようです。"
                    "不要なファイルを消すか、空きのある別のドライブ/フォルダを保存先に選んでください。")
        elif ("permission denied" in low or "errno 13" in low
              or "winerror 5" in low or "access is denied" in low):
            hint = ("\n\nヒント: 保存先に書き込めませんでした。"
                    "別の保存先（例: デスクトップ）を選ぶか、フォルダの書き込み権限を確認してください。")
        elif ("file name too long" in low or "filename too long" in low
              or "winerror 206" in low or "errno 36" in low or "errno 63" in low):
            hint = ("\n\nヒント: 保存先やファイル名が長すぎるようです。"
                    "保存先を浅い場所（例: デスクトップ直下）にすると解決することがあります。")
        if not hint:
            # どの型にも当てはまらない失敗でも、必ず次の一手を示す
            hint = ("\n\nヒント: 少し時間をおいてもう一度お試しください。"
                    "直らないときは「yt-dlp を更新」を押すか、"
                    "「ログをコピー」で記録を貼って相談してください。")
        return f"失敗しました: {msg}{hint}"


def main():
    if IS_WIN:
        # 高DPIディスプレイで文字がぼやけないようにする（失敗しても続行）
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    setup_theme(root, load_settings().get("theme", "auto"))
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apple-music-folder-sync · 把本地或云盘文件夹里的 MP3 自动同步到 macOS Apple Music 歌单。

用法：
    python3 apple-music-folder-sync.py [通用参数]                    交互菜单
    python3 apple-music-folder-sync.py [通用参数] sync [--dry-run] [--no-cover]
    python3 apple-music-folder-sync.py [通用参数] status
    python3 apple-music-folder-sync.py [通用参数] list

通用参数（也可通过环境变量传入）：
    --root PATH             扫描根目录（默认 ~/Music/SyncInbox 或 MUSICSYNC_ROOT）
    --prefix TEXT           子目录歌单前缀（默认 本地同步· 或 MUSICSYNC_PREFIX）
    --all-playlist TEXT     总歌单名（默认 <prefix>全部 或 MUSICSYNC_ALL_PLAYLIST）
    --state-dir PATH        状态与日志目录（默认 ~/.local/share/apple-music-folder-sync 或 MUSICSYNC_STATE）
"""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HOME = Path.home()
DEFAULT_ROOT = Path(os.environ.get("MUSICSYNC_ROOT", str(HOME / "Music/SyncInbox"))).expanduser()
DEFAULT_PREFIX = os.environ.get("MUSICSYNC_PREFIX", "本地同步·")
DEFAULT_ALL_PL = os.environ.get("MUSICSYNC_ALL_PLAYLIST", "")
DEFAULT_STATE_DIR = Path(
    os.environ.get("MUSICSYNC_STATE", str(HOME / ".local/share/apple-music-folder-sync"))
).expanduser()

MUSIC_ROOT = DEFAULT_ROOT
PL_PREFIX = DEFAULT_PREFIX
ALL_PL = DEFAULT_ALL_PL or (PL_PREFIX + "全部")
STATE_DIR = DEFAULT_STATE_DIR
STATE_FILE = STATE_DIR / "state.json"
LOG_FILE = STATE_DIR / "musicsync.log"
TMP_DIR = STATE_DIR / "tmp"

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)


def _which(name):
    found = shutil.which(name)
    if found:
        return found
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


FFMPEG = _which("ffmpeg")
FFPROBE = _which("ffprobe")
_BOOT_VOLUME = None

IS_TTY = sys.stdout.isatty()
R = "\033[31m" if IS_TTY else ""
G = "\033[32m" if IS_TTY else ""
Y = "\033[33m" if IS_TTY else ""
B = "\033[36m" if IS_TTY else ""
D = "\033[2m" if IS_TTY else ""
N = "\033[0m" if IS_TTY else ""


def configure(root=None, prefix=None, all_playlist=None, state_dir=None):
    global MUSIC_ROOT, PL_PREFIX, ALL_PL, STATE_DIR, STATE_FILE, LOG_FILE, TMP_DIR
    if root is not None:
        MUSIC_ROOT = Path(root).expanduser()
    if prefix is not None:
        PL_PREFIX = prefix
    if all_playlist is not None and all_playlist != "":
        ALL_PL = all_playlist
    elif prefix is not None:
        ALL_PL = PL_PREFIX + "全部"
    if state_dir is not None:
        STATE_DIR = Path(state_dir).expanduser()
        STATE_FILE = STATE_DIR / "state.json"
        LOG_FILE = STATE_DIR / "musicsync.log"
        TMP_DIR = STATE_DIR / "tmp"


# ---------------------------------------------------------------- 基础

def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S") + " " + msg
    print(line, flush=True)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"version": 1, "files": {}}


def save_state(st):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def scan_music(root=None):
    """返回 [(relpath, fullpath, size, mtime)]，递归扫描所有子目录里的 .mp3。"""
    target_root = Path(root) if root is not None else MUSIC_ROOT
    out = []
    if not target_root.is_dir():
        return out
    for dp, _dn, fn in os.walk(target_root):
        for f in fn:
            if not f.lower().endswith(".mp3"):
                continue
            fp = os.path.join(dp, f)
            try:
                stt = os.stat(fp)
            except OSError:
                continue
            rel = os.path.relpath(fp, target_root)
            out.append((rel, fp, stt.st_size, int(stt.st_mtime)))
    out.sort()
    return out


def subdir_of(rel):
    """一级子目录名；根目录直放的文件返回 None。"""
    parts = rel.split(os.sep)
    return parts[0] if len(parts) > 1 else None


def playlist_name(sub, prefix=None, all_pl=None):
    use_prefix = PL_PREFIX if prefix is None else prefix
    use_all = ALL_PL if all_pl is None else all_pl
    return (use_prefix + sub) if sub else use_all


def diff(rows, state):
    """rows = scan_music() → (new, changed, gone)。"""
    seen = state.get("files", {})
    new, changed = [], []
    cur = {r[0]: r for r in rows}
    for rel, fp, size, mtime in rows:
        old = seen.get(rel)
        if old is None:
            new.append((rel, fp, size, mtime))
        elif old.get("size") != size or old.get("mtime") != mtime:
            changed.append((rel, fp, size, mtime))
    gone = [k for k in seen if k not in cur]
    return new, changed, gone


# ---------------------------------------------------------------- osascript 封装

def osa(script, argv=None):
    """运行 osascript，业务参数通过 argv 传入，避免引号转义问题。"""
    cmd = ["/usr/bin/osascript", "-"]
    if argv:
        cmd += [str(a) for a in argv]
    r = subprocess.run(cmd, input=script, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:500])
    return r.stdout.strip()


def osa_esc(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def boot_volume_prefix():
    """动态获取 macOS 启动卷 HFS 前缀（如 'Macintosh HD:'），失败时回退默认值。"""
    global _BOOT_VOLUME
    if _BOOT_VOLUME is not None:
        return _BOOT_VOLUME
    try:
        out = subprocess.run(
            ["/usr/bin/osascript", "-e", 'POSIX file "/" as text'],
            capture_output=True,
            text=True,
            timeout=5,
        )
        val = (out.stdout or "").strip()
        if out.returncode == 0 and val.endswith(":"):
            _BOOT_VOLUME = val
            return _BOOT_VOLUME
    except (OSError, subprocess.SubprocessError):
        pass
    _BOOT_VOLUME = "Macintosh HD:"
    return _BOOT_VOLUME


def mac_path_of(posix_path, volume_prefix=None):
    p = os.path.realpath(posix_path)
    prefix = boot_volume_prefix() if volume_prefix is None else volume_prefix
    parts = [part for part in p.split("/") if part]
    return prefix + ":".join(parts)


def music_running():
    r = subprocess.run(["/usr/bin/pgrep", "-x", "Music"], capture_output=True)
    return r.returncode == 0


def playlist_exists(name):
    s = (
        'tell application "Music" to return count of '
        '(every playlist whose name is "%s")' % osa_esc(name)
    )
    return osa(s).strip() not in ("", "0")


def ensure_playlist(name):
    if not playlist_exists(name):
        s = 'tell application "Music" to make new playlist with properties {name:"%s"}' % osa_esc(name)
        osa(s)
        log("新建播放列表 %s" % name)


def find_track_by_location(macp):
    s = """on run argv
  set macp to item 1 of argv
  tell application "Music"
    set ts to (every track of library playlist 1)
    set n to 0
    repeat with t in ts
      if ((location of t) as text) = macp then set n to n + 1
    end repeat
    return n as text
  end tell
end run"""
    return int(osa(s, [macp]) or 0)


def add_track(fpath):
    s = """on run argv
  set fpath to item 1 of argv
  tell application "Music"
    add (POSIX file fpath)
    delay 0.6
    return "added"
  end tell
end run"""
    return osa(s, [fpath])


def get_track_info(fpath):
    s = """on run argv
  set macp to item 2 of argv
  tell application "Music"
    set ts to (every track of library playlist 1)
    repeat with t in ts
      if ((location of t) as text) = macp then
        set ac to (count of artworks of t)
        set kd to ""
        if ac > 0 then set kd to (kind of artwork 1 of t as text)
        return (ac as text) & tab & kd & tab & (persistent ID of t as text)
      end if
    end repeat
    return "NONE"
  end tell
end run"""
    out = osa(s, [fpath, mac_path_of(fpath)])
    if out == "NONE" or not out:
        return None
    p = out.split("\t")
    return {
        "artcount": int(p[0] or 0),
        "kind": p[1].strip() if len(p) > 1 else "",
        "pid": p[2].strip() if len(p) > 2 else "",
    }


def delete_and_readd(fpath, macp):
    """删除并重新添加异常曲目，修复 Apple Music 偶发 kind != 0 不显示封面的问题。"""
    s = """on run argv
  set fpath to item 1 of argv
  set macp to item 2 of argv
  tell application "Music"
    set ts to (every track of library playlist 1)
    set hits to {}
    repeat with t in ts
      if ((location of t) as text) = macp then set end of hits to (contents of t)
    end repeat
    repeat with t in hits
      delete t
    end repeat
    delay 0.3
    add (POSIX file fpath)
    delay 0.8
    return (count of hits) as text
  end tell
end run"""
    return osa(s, [fpath, macp])


def duplicate_to_playlist(macp, plname):
    s = """on run argv
  set macp to item 1 of argv
  set plname to item 2 of argv
  tell application "Music"
    set ts to (every track of library playlist 1)
    set hit to missing value
    repeat with t in ts
      if ((location of t) as text) = macp then
        set hit to (contents of t)
        exit repeat
      end if
    end repeat
    if hit is missing value then return "NOHIT"
    set dup to false
    set pts to (tracks of playlist plname)
    repeat with q in pts
      if ((location of q) as text) = macp then
        set dup to true
        exit repeat
      end if
    end repeat
    if dup then return "ALREADY"
    duplicate hit to playlist plname
    return "OK"
  end tell
end run"""
    return osa(s, [macp, plname])


# ---------------------------------------------------------------- 封面查找与写入

def tags_of(path):
    if not FFPROBE:
        return {}
    r = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format_tags", "-of", "json", path],
        capture_output=True,
        text=True,
    )
    try:
        return json.loads(r.stdout)["format"].get("tags", {})
    except Exception:
        return {}


def has_cover(path):
    if not FFPROBE:
        return False
    r = subprocess.run(
        [
            FFPROBE,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "csv=p=0",
            path,
        ],
        capture_output=True,
        text=True,
    )
    return bool(r.stdout.strip())


def norm(s):
    if not s:
        return ""
    s = s.lower()
    s = re.sub(r"[\(（\[].*?[\)）\]]", "", s)
    s = re.sub(r"[\s\-_+&/|'.·,，、!！?？]", "", s)
    return s.strip()


def http_json(url, timeout=15):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Referer": "https://music.163.com/"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def search_163(query, limit=8):
    u = "https://music.163.com/api/search/get?" + urllib.parse.urlencode(
        {"s": query, "type": 1, "limit": limit}
    )
    try:
        d = http_json(u)
        return d.get("result", {}).get("songs", []) or []
    except Exception:
        return []


def pic_url_163(song_id):
    c = urllib.parse.quote(json.dumps([{"id": song_id}]))
    d = http_json("https://music.163.com/api/v3/song/detail?c=" + c)
    for s in d.get("songs", []):
        al = s.get("al") or s.get("album") or {}
        u = al.get("picUrl") or ""
        if u:
            return u
    return ""


def find_cover_163(tags):
    title = (tags.get("title") or "").strip()
    artist = (tags.get("artist") or "").strip()
    album = (tags.get("album") or "").strip()
    if not title:
        return None
    nt = norm(title)
    nartists = [norm(x) for x in re.split(r"[/&,、]", artist) if x.strip()]
    queries = []
    if artist and album:
        queries.append(title + " " + artist.replace("/", " ") + " " + album)
    if artist:
        queries.append(title + " " + artist.replace("/", " "))
    queries.append(title)
    for q in queries:
        for s in search_163(q):
            st = norm(s.get("name", ""))
            if not st or not (st == nt or st in nt or nt in st):
                continue
            if nartists:
                hit = False
                for a in s.get("artists") or []:
                    na = norm(a.get("name", ""))
                    for b in nartists:
                        if b and (na == b or na in b or b in na):
                            hit = True
                            break
                    if hit:
                        break
                if not hit:
                    continue
            try:
                u = pic_url_163(s.get("id"))
            except Exception:
                u = ""
            if u:
                return u
    return None


def find_cover_itunes(tags):
    title = (tags.get("title") or "").strip()
    artist = (tags.get("artist") or "").strip()
    if not title:
        return None
    for country in ("hk", "tw", "cn"):
        try:
            u = "https://itunes.apple.com/search?" + urllib.parse.urlencode(
                {
                    "term": (title + " " + artist).strip(),
                    "country": country,
                    "entity": "song",
                    "limit": 25,
                }
            )
            req = urllib.request.Request(u, headers={"User-Agent": UA})
            d = json.loads(urllib.request.urlopen(req, timeout=20).read())
        except Exception:
            continue
        for r in d.get("results", []):
            tn = norm(r.get("trackName", ""))
            if not tn or not (tn == norm(title) or norm(title) in tn or tn in norm(title)):
                continue
            an = norm(r.get("artistName", ""))
            if norm(artist) and not (
                an == norm(artist) or norm(artist) in an or an in norm(artist)
            ):
                continue
            au = r.get("artworkUrl100", "")
            if au:
                return au.replace("100x100bb", "500x500bb")
    return None


def download_to(url, dest):
    u = url + ("?param=500y500" if "?" not in url and "music.126.net" in url else "")
    req = urllib.request.Request(u, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    if len(data) < 1000:
        raise ValueError("封面图片过小: %d bytes" % len(data))
    with open(dest, "wb") as f:
        f.write(data)
    return len(data)


def embed_cover(mp3, img):
    """使用 ffmpeg -c copy 校验后原地写回字节，保留 inode 与 FileProvider xattr。"""
    if not FFMPEG or not FFPROBE:
        raise RuntimeError("未找到 ffmpeg/ffprobe，请先运行 `brew install ffmpeg` 或加上 --no-cover")
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    tmp = str(TMP_DIR / ("embed_%d.mp3" % os.getpid()))
    try:
        r = subprocess.run(
            [
                FFMPEG,
                "-v",
                "error",
                "-y",
                "-i",
                mp3,
                "-i",
                img,
                "-map",
                "0:a",
                "-map",
                "1:v",
                "-c",
                "copy",
                "-id3v2_version",
                "3",
                "-metadata:s:v",
                "comment=Cover (front)",
                tmp,
            ],
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            raise RuntimeError("ffmpeg: " + r.stderr[-300:])
        if not has_cover(tmp):
            raise RuntimeError("嵌入封面后校验未发现图像流")
        with open(tmp, "rb") as src, open(mp3, "r+b") as dst:
            dst.seek(0)
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
            dst.truncate()
            dst.flush()
            os.fsync(dst.fileno())
        return os.path.getsize(mp3)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def ensure_cover(fpath):
    """没有内嵌封面就自动找图写回。返回 'had' / 'ok' / 'fail' / 'skip'。"""
    if not FFMPEG or not FFPROBE:
        return "skip"
    if has_cover(fpath):
        return "had"
    tags = tags_of(fpath)
    url = None
    for finder in (find_cover_163, find_cover_itunes):
        try:
            url = finder(tags)
        except Exception:
            url = None
        if url:
            break
    if not url:
        return "fail"
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    img = str(TMP_DIR / "cover.bin")
    try:
        download_to(url, img)
        embed_cover(fpath, img)
        return "ok"
    except Exception as exc:
        log("  封面写入失败 %s: %s" % (os.path.basename(fpath), exc))
        return "fail"


# ---------------------------------------------------------------- 同步主流程

def sync(dry=False, verbose_only=False, no_cover=False):
    if not MUSIC_ROOT.is_dir():
        print("%s✗%s 找不到音乐目录：%s" % (R, N, MUSIC_ROOT))
        return 1
    if not (verbose_only or dry) and not music_running():
        print("%s✗%s Apple Music 未在运行，请先打开「音乐」App 再试。" % (R, N))
        return 1
    if not (verbose_only or dry or no_cover) and (not FFMPEG or not FFPROBE):
        print(
            "%s!%s 未检测到 ffmpeg / ffprobe，将跳过自动补封面（安装：brew install ffmpeg，或显式传 --no-cover）"
            % (Y, N)
        )
        no_cover = True

    st = load_state()
    rows = scan_music()
    new, changed, gone = diff(rows, st)
    pending = new + changed

    print("%s扫描 %s%s" % (D, MUSIC_ROOT, N))
    print("  共 %d 个 mp3，新 %d，改过 %d，消失 %d" % (len(rows), len(new), len(changed), len(gone)))

    if verbose_only or dry:
        for rel, _fp, size, _mtime in pending:
            print("  + %s  (%.1f MB)" % (rel, size / 1048576))
        for k in gone:
            print("  - %s （目录里已移除，不会自动从 Apple Music 删除）" % k)
        if not pending:
            print("  没有待同步的新歌。")
        return 0

    if not pending and not gone:
        print("%s没有新歌需要同步。%s" % (G, N))
        return 0

    ok = fail = 0
    for i, (rel, fp, size, mtime) in enumerate(pending, 1):
        sub = subdir_of(rel)
        pl_sub = playlist_name(sub)
        macp = mac_path_of(fp)
        print("[%d/%d] %s" % (i, len(pending), rel))
        try:
            if not no_cover:
                cstat = ensure_cover(fp)
                if cstat == "ok":
                    print("    封面: 已自动补全")
                elif cstat == "fail":
                    print("    %s!%s 暂未找到匹配封面，仍会加入（可稍后手补）" % (Y, N))

            if find_track_by_location(macp) > 0:
                print("    已在资料库里，检查播放列表…")
            else:
                add_track(fp)
                print("    已加入资料库")

            info = get_track_info(fp)
            if info and info["artcount"] > 0 and info["kind"] not in ("0", ""):
                print("    kind=%s（封面显示异常）→ 自动删掉重加" % info["kind"])
                delete_and_readd(fp, macp)

            if sub:
                ensure_playlist(PL_PREFIX + sub)
            ensure_playlist(ALL_PL)
            r1 = duplicate_to_playlist(macp, pl_sub)
            r2 = duplicate_to_playlist(macp, ALL_PL) if pl_sub != ALL_PL else "SKIP"
            print("    歌单: %s → %s, %s → %s" % (pl_sub, r1, ALL_PL, r2))

            try:
                cur_st = os.stat(fp)
                cur_size, cur_mtime = cur_st.st_size, int(cur_st.st_mtime)
            except OSError:
                cur_size, cur_mtime = size, mtime
            st.setdefault("files", {})[rel] = {
                "size": cur_size,
                "mtime": cur_mtime,
                "ts": int(time.time()),
            }
            save_state(st)
            ok += 1
        except Exception as exc:
            fail += 1
            print("    %s✗%s %s" % (R, N, exc))

    if gone:
        print()
        print("%s目录里已移除 %d 个文件（只增不删，未改动 Apple Music）：%s" % (Y, len(gone), N))
        for k in gone[:30]:
            print("  - %s" % k)
        if len(gone) > 30:
            print("  … 还有 %d 个" % (len(gone) - 30))

    print()
    print("%s完成：同步成功 %d，失败 %d%s" % (G if fail == 0 else Y, ok, fail, N))
    log("SYNC ok=%d fail=%d new=%d changed=%d gone=%d" % (ok, fail, len(new), len(changed), len(gone)))
    return 0 if fail == 0 else 1


def status():
    st = load_state()
    rows = scan_music()
    new, changed, gone = diff(rows, st)
    print("音乐目录: %s" % MUSIC_ROOT)
    print("歌单命名: 子目录 → %s<子目录名> | 总歌单 → %s" % (PL_PREFIX, ALL_PL))
    print(
        "  当前 %d 个 mp3 | 已同步 %d | 待同步 %d（新 %d / 改过 %d）"
        % (len(rows), len(st.get("files", {})), len(new) + len(changed), len(new), len(changed))
    )
    if gone:
        print("  目录里已移除: %d（只增不删，不会自动删）" % len(gone))
    print("Apple Music 运行中: %s" % ("是" if music_running() else "否"))
    print("自动补封面依赖 (ffmpeg/ffprobe): %s" % ("已就绪" if (FFMPEG and FFPROBE) else "未安装"))
    if st.get("files"):
        last = max(v.get("ts", 0) for v in st["files"].values())
        print("上次同步: %s" % time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(last)))
    return 0


def menu():
    while True:
        print("\n━━ Apple Music 文件夹同步 ━━")
        status()
        print("────────────")
        print("  1  预览待同步歌曲（不修改）")
        print("  2  执行同步（含自动补封面）")
        print("  3  执行同步（跳过补封面）")
        print("  0  退出")
        key = input("请选择：").strip().lower()
        if key in ("0", "q", "exit"):
            return 0
        if key == "1":
            print()
            sync(dry=True)
        elif key == "2":
            print()
            sync(no_cover=False)
        elif key == "3":
            print()
            sync(no_cover=True)
        if key in ("1", "2", "3"):
            input("\n按回车返回菜单...")


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--root", default=argparse.SUPPRESS, help="扫描根目录（默认 ~/Music/SyncInbox）"
    )
    common.add_argument(
        "--prefix", default=argparse.SUPPRESS, help="子目录歌单前缀（默认 本地同步·）"
    )
    common.add_argument(
        "--all-playlist",
        default=argparse.SUPPRESS,
        help="总歌单名称（默认 <prefix>全部）",
    )
    common.add_argument(
        "--state-dir", default=argparse.SUPPRESS, help="状态与日志目录"
    )

    parser = argparse.ArgumentParser(
        prog="apple-music-folder-sync.py",
        parents=[common],
        description="把本地或云盘文件夹里的 MP3 按子目录同步到 macOS Apple Music 歌单。",
    )
    sub = parser.add_subparsers(dest="command")
    p_sync = sub.add_parser("sync", parents=[common], help="执行同步")
    p_sync.add_argument("--dry-run", action="store_true", help="仅预览，不改动音乐库")
    p_sync.add_argument("--no-cover", action="store_true", help="跳过封面查找与嵌入")
    sub.add_parser("status", parents=[common], help="查看待同步现状")
    sub.add_parser("list", parents=[common], help="仅列出待同步的新歌或改动文件")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    configure(
        root=getattr(args, "root", None),
        prefix=getattr(args, "prefix", None),
        all_playlist=getattr(args, "all_playlist", None),
        state_dir=getattr(args, "state_dir", None),
    )
    if args.command is None:
        return menu()
    if args.command == "status":
        return status()
    if args.command == "list":
        return sync(verbose_only=True)
    if args.command == "sync":
        return sync(dry=args.dry_run, no_cover=args.no_cover)
    parser.error("未知命令")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (EOFError, KeyboardInterrupt):
        print()

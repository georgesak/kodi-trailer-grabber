"""Download a YouTube trailer into the PreShow folder and keep it trimmed."""

import json
import os
import re
import subprocess
import traceback
import urllib.parse

import xbmc

from . import config, ffmpeg_loader, kodi_compat, ytdlp_loader

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v")
PART_EXTENSIONS = (".part", ".ytdl", ".temp")


class DownloadError(Exception):
    pass


def safe_name(text):
    """Filesystem-safe, remote-friendly filename fragment."""
    text = re.sub(r"[^\w\s.-]", "", text, flags=re.UNICODE).strip()
    text = re.sub(r"\s+", " ", text)
    return text[:120] or "trailer"


def find_local_trailer(title, year):
    """Return the absolute path of the local trailer if it exists, else None."""
    folder = config.trailer_dir()
    if not folder or not os.path.isdir(folder):
        return None
    stem = safe_name("%s (%s)" % (title, year)).lower()
    for name in os.listdir(folder):
        lower = name.lower()
        if lower.endswith(PART_EXTENSIONS):
            continue
        if lower.startswith(stem) and lower.endswith(VIDEO_EXTENSIONS):
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return path
    return None


def already_have(title, year):
    """True if a trailer for this title/year is already in the folder."""
    return find_local_trailer(title, year) is not None


def delete_local_trailer(title, year):
    """Delete local trailer file if found. Returns True if deleted, else False."""
    path = find_local_trailer(title, year)
    if path and os.path.isfile(path):
        try:
            os.remove(path)
            xbmc.log("[trailergrabber] deleted %s" % path, xbmc.LOGINFO)
            return True
        except OSError as exc:
            xbmc.log(
                "[trailergrabber] could not delete %s: %s" % (path, exc),
                xbmc.LOGWARNING,
            )
            return False
    return False


def _format_selector(max_height, have_ffmpeg):
    """Pick a format expression suited to what we can actually assemble.

    With ffmpeg we can merge a video-only and an audio-only stream, which is
    the only way to get anything above 360p: YouTube no longer publishes
    progressive (video+audio) streams beyond that. Without it we are limited
    to whatever single file is on offer.
    """
    if have_ffmpeg:
        # Ask for H.264 video and AAC audio before anything else. YouTube's
        # actual "best" at these heights is AV1 plus Opus, which only recent
        # hardware decodes natively; avc1/mp4a plays everywhere Kodi does.
        return (
            "bestvideo[height<=%(h)d][vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
            "bestvideo[height<=%(h)d]+bestaudio/"
            "best[height<=%(h)d]/"
            "best" % {"h": max_height}
        )
    return (
        "best[vcodec!=none][acodec!=none][height<=%(h)d]/"
        "best[vcodec!=none][acodec!=none]" % {"h": max_height}
    )


def _client_args(have_ffmpeg):
    """Which YouTube clients to ask, and why.

    Some videos are refused by the default clients ("This video is not
    available") but served fine to the android one, so with ffmpeg we offer
    both and let yt-dlp pick the best format across the pool. The default
    clients stay first: android alone caps everything at its 360p
    progressive stream. Without ffmpeg that stream is all we can use anyway.
    """
    if have_ffmpeg:
        return {"youtube": {"player_client": ["default", "android"]}}
    return {"youtube": {"player_client": ["android"]}}


def _base_options(ffmpeg_dir, max_height):
    """Options shared by probe() and download(), so the two agree on what a
    given video would produce."""
    options = {
        "format": _format_selector(max_height, bool(ffmpeg_dir)),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "retries": 3,
        "socket_timeout": 20,
        "postprocessors": [],
        "extractor_args": _client_args(bool(ffmpeg_dir)),
    }
    if ffmpeg_dir:
        options["ffmpeg_location"] = ffmpeg_dir
        options["merge_output_format"] = "mp4"
    return options


def _selected_height(info):
    """Height of what yt-dlp would actually write, merged streams included."""
    if not info:
        return 0
    parts = info.get("requested_formats") or [info]
    return max((part.get("height") or 0) for part in parts)


def probe(youtube_key):
    """Ask what we would get for this video without downloading it.

    Returns (height, error). height is 0 when the video cannot be used at
    all, with error holding YouTube's reason. Deliberately runs the same
    options as download(), so a video that probes at 1080p downloads at
    1080p.
    """
    kodi_compat.apply()

    yt_dlp = ytdlp_loader.load()
    if yt_dlp is None:
        return 0, "yt-dlp is not installed"

    options = _base_options(ffmpeg_loader.find(), config.max_height())
    url = "https://www.youtube.com/watch?v=%s" % youtube_key
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - any failure means unusable
        return 0, str(exc)

    return _selected_height(info), ""


def get_stream_url(youtube_key):
    """Resolve a playable direct stream URL for previewing in Kodi.

    Returns (url, error). On success error is empty; on failure url is None.
    """
    kodi_compat.apply()

    yt_dlp = ytdlp_loader.load()
    if yt_dlp is None:
        return None, "yt-dlp is not installed"

    options = {
        "format": "best[vcodec!=none][acodec!=none]/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "retries": 2,
        "socket_timeout": 15,
        "extractor_args": {
            "youtube": {"player_client": ["android", "default"]}
        },
    }
    url = "https://www.youtube.com/watch?v=%s" % youtube_key
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)

    if not info:
        return None, "No video info returned"

    stream_url = info.get("url")
    if not stream_url:
        for fmt in info.get("formats", []):
            if (
                fmt.get("vcodec") != "none"
                and fmt.get("acodec") != "none"
                and fmt.get("url")
            ):
                stream_url = fmt["url"]
                break

    if not stream_url:
        return None, "No playable stream URL found"

    headers = info.get("http_headers") or {}
    if headers.get("User-Agent"):
        stream_url += "|User-Agent=" + urllib.parse.quote(headers["User-Agent"])

    return stream_url, ""


def download(youtube_key, title, year, progress_cb=None):
    """Fetch one trailer. Returns the path to the downloaded file."""
    # Must happen before yt-dlp is imported and used: it parses YouTube's
    # upload date through datetime.strptime, which Kodi leaves broken.
    kodi_compat.apply()

    yt_dlp = ytdlp_loader.load()
    if yt_dlp is None:
        raise DownloadError(
            "yt-dlp is not installed. Open the add-on settings and run "
            "'Install / update yt-dlp'."
        )

    folder = config.trailer_dir()
    if not folder:
        raise DownloadError("No trailer folder set in the add-on settings.")
    if not os.path.isdir(folder):
        try:
            os.makedirs(folder)
        except OSError as exc:
            raise DownloadError("Cannot create %s: %s" % (folder, exc))

    stem = safe_name("%s (%s)" % (title, year))
    outtmpl = os.path.join(folder, stem + ".%(ext)s")
    produced = []

    def hook(status):
        if status.get("status") == "downloading" and progress_cb:
            total = status.get("total_bytes") or status.get(
                "total_bytes_estimate"
            )
            done = status.get("downloaded_bytes") or 0
            pct = int(done * 100 / total) if total else 0
            progress_cb(min(pct, 99), title)
        elif status.get("status") == "finished":
            produced.append(status.get("filename"))
            if progress_cb:
                progress_cb(100, title)

    options = _base_options(ffmpeg_loader.find(), config.max_height())
    options["outtmpl"] = outtmpl
    options["progress_hooks"] = [hook]

    url = "https://www.youtube.com/watch?v=%s" % youtube_key
    info = None
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:  # yt-dlp raises a wide range of its own errors
        # str(exc) alone is often useless ("'NoneType' object is not
        # callable"); the traceback is what identifies the caller.
        xbmc.log(
            "[trailergrabber] download failed for %s" % url, xbmc.LOGERROR
        )
        xbmc.log(traceback.format_exc(), xbmc.LOGERROR)
        raise DownloadError(str(exc))

    # After a merge the finished file is not the one the progress hook saw,
    # so trust yt-dlp's own record of what it wrote and keep the hook as a
    # fallback for the progressive path.
    path = None
    for entry in (info or {}).get("requested_downloads") or []:
        path = entry.get("filepath") or entry.get("_filename")
        if path:
            break
    if not path and produced:
        path = produced[0]
    if not path or not os.path.isfile(path):
        raise DownloadError("yt-dlp finished but produced no file")
    xbmc.log("[trailergrabber] downloaded %s" % path, xbmc.LOGINFO)

    if config.normalize_audio() and ffmpeg_loader.installed():
        if progress_cb:
            progress_cb(100, "Normalizing audio...")
        ok, err = normalize_audio(path)
        if not ok:
            xbmc.log(
                "[trailergrabber] audio normalization skipped/failed on %s: %s"
                % (path, err),
                xbmc.LOGWARNING,
            )

    return path


def prune(cap=None):
    """Keep only the newest `cap` trailers. Returns the number deleted."""
    folder = config.trailer_dir()
    if not folder or not os.path.isdir(folder):
        return 0
    cap = cap or config.trailer_cap()

    entries = []
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        lower = name.lower()
        if lower.endswith(PART_EXTENSIONS):
            continue
        if not lower.endswith(VIDEO_EXTENSIONS):
            continue
        try:
            entries.append((os.path.getmtime(path), path))
        except OSError:
            continue

    if len(entries) <= cap:
        return 0

    entries.sort()  # oldest first
    removed = 0
    for _mtime, path in entries[: len(entries) - cap]:
        try:
            os.remove(path)
            removed += 1
            xbmc.log("[trailergrabber] pruned %s" % path, xbmc.LOGINFO)
        except OSError as exc:
            xbmc.log(
                "[trailergrabber] could not prune %s: %s" % (path, exc),
                xbmc.LOGWARNING,
            )
    return removed


def count_trailers():
    folder = config.trailer_dir()
    if not folder or not os.path.isdir(folder):
        return 0
    return sum(
        1
        for name in os.listdir(folder)
        if name.lower().endswith(VIDEO_EXTENSIONS)
    )


def _subprocess_kwargs():
    kwargs = {}
    if os.name == "nt":
        # Prevent console window from flashing on Windows
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0x08000000
        )
    return kwargs


def normalize_audio(
    path, target_i=-16.0, target_tp=-1.5, target_lra=11.0, progress_cb=None
):
    """Normalize audio loudness on a video file using ffmpeg EBU R128 (loudnorm).

    Performs a two-pass linear normalization if analysis succeeds, or falls back
    to single-pass dynamic normalization. The video stream is copied untouched
    (-c:v copy), so the process is fast and preserves 100% video quality.

    Returns (ok, message).
    """
    ffmpeg_bin = ffmpeg_loader.binary()
    if not ffmpeg_bin:
        return False, "ffmpeg binary not found"
    if not os.path.isfile(path):
        return False, "File not found: %s" % path

    extra_kwargs = _subprocess_kwargs()
    devnull = "NUL" if os.name == "nt" else "/dev/null"

    # Pass 1: measure audio loudness parameters without video decoding
    filter_arg = "loudnorm=I=%.1f:TP=%.1f:LRA=%.1f" % (
        target_i,
        target_tp,
        target_lra,
    )
    cmd_pass1 = [
        ffmpeg_bin,
        "-y",
        "-nostdin",
        "-i",
        path,
        "-vn",
        "-sn",
        "-af",
        "%s:print_format=json" % filter_arg,
        "-f",
        "null",
        devnull,
    ]

    try:
        proc1 = subprocess.run(
            cmd_pass1,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=90,
            **extra_kwargs
        )
        match = re.search(
            r"\{[^{}]*\"input_i\"[^{}]*\}", proc1.stderr, re.DOTALL
        )
        if match:
            stats = json.loads(match.group(0))
            filter_arg = (
                "loudnorm=I=%.1f:TP=%.1f:LRA=%.1f"
                ":measured_I=%s"
                ":measured_TP=%s"
                ":measured_LRA=%s"
                ":measured_thresh=%s"
                ":offset=%s"
                ":linear=true"
                % (
                    target_i,
                    target_tp,
                    target_lra,
                    stats.get("input_i", "-24.0"),
                    stats.get("input_tp", "-2.0"),
                    stats.get("input_lra", "11.0"),
                    stats.get("input_thresh", "-34.0"),
                    stats.get("target_offset", "0.0"),
                )
            )
            xbmc.log(
                "[trailergrabber] ffmpeg loudnorm two-pass stats: %s" % stats,
                xbmc.LOGINFO,
            )
        else:
            xbmc.log(
                "[trailergrabber] ffmpeg loudnorm pass 1 JSON not found; "
                "using single-pass fallback",
                xbmc.LOGINFO,
            )
    except Exception as exc:
        xbmc.log(
            "[trailergrabber] ffmpeg pass 1 analysis error (%s); "
            "using single-pass fallback" % exc,
            xbmc.LOGWARNING,
        )

    folder, fname = os.path.split(path)
    root, ext = os.path.splitext(fname)
    tmp_path = os.path.join(folder, "%s.norm_tmp%s" % (root, ext))

    cmd_pass2 = [
        ffmpeg_bin,
        "-y",
        "-nostdin",
        "-i",
        path,
        "-c:v",
        "copy",
        "-af",
        filter_arg,
        "-c:a",
        "aac",
        "-b:a",
        "192k",
    ]
    if ext.lower() in (".mp4", ".m4v", ".mov"):
        cmd_pass2.extend(["-movflags", "+faststart"])
    cmd_pass2.append(tmp_path)

    try:
        proc2 = subprocess.run(
            cmd_pass2,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=180,
            **extra_kwargs
        )
        if proc2.returncode != 0:
            err = proc2.stderr or "ffmpeg exited with code %d" % proc2.returncode
            xbmc.log(
                "[trailergrabber] ffmpeg normalization failed: %s" % err,
                xbmc.LOGERROR,
            )
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            return False, err

        if not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) == 0:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            return False, "ffmpeg produced empty output"

        # Atomically replace original file
        os.replace(tmp_path, path)
        xbmc.log("[trailergrabber] audio normalized for %s" % path, xbmc.LOGINFO)
        return True, ""
    except Exception as exc:
        if os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        xbmc.log(
            "[trailergrabber] audio normalization error: %s" % exc,
            xbmc.LOGERROR,
        )
        return False, str(exc)


def normalize_all(progress_cb=None):
    """Normalize audio on all trailers in the trailer folder.

    Returns (success_count, fail_count).
    """
    folder = config.trailer_dir()
    if not folder or not os.path.isdir(folder):
        return 0, 0
    if not ffmpeg_loader.installed():
        return 0, 0

    files = [
        os.path.join(folder, name)
        for name in os.listdir(folder)
        if name.lower().endswith(VIDEO_EXTENSIONS)
        and not name.lower().endswith(PART_EXTENSIONS)
        and ".norm_tmp" not in name.lower()
    ]
    if not files:
        return 0, 0

    success = 0
    failed = 0
    total = len(files)
    for idx, fpath in enumerate(files):
        if progress_cb:
            pct = int((idx / total) * 100)
            progress_cb(pct, os.path.basename(fpath))
        ok, _ = normalize_audio(fpath)
        if ok:
            success += 1
        else:
            failed += 1

    if progress_cb:
        progress_cb(100, "Done")

    return success, failed


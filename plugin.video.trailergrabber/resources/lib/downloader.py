"""Download a YouTube trailer into the PreShow folder and keep it trimmed."""

import os
import re
import traceback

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


def already_have(title, year):
    """True if a trailer for this title/year is already in the folder."""
    folder = config.trailer_dir()
    if not folder or not os.path.isdir(folder):
        return False
    stem = safe_name("%s (%s)" % (title, year)).lower()
    for name in os.listdir(folder):
        if name.lower().startswith(stem):
            return True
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

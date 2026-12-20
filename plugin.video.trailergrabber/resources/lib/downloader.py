"""Download a YouTube trailer into the PreShow folder and keep it trimmed."""

import copy
import json
import math
import os
import re
import subprocess
import time
import traceback
import urllib.parse

import xbmc

from . import config, ffmpeg_loader, kodi_compat, ytdlp_loader

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v")
PART_EXTENSIONS = (".part", ".ytdl", ".temp")


class DownloadError(Exception):
    pass


class CancelledError(DownloadError):
    pass


def safe_name(text):
    """Filesystem-safe, remote-friendly filename fragment."""
    text = re.sub(r"[^\w\s.-]", "", text, flags=re.UNICODE).strip()
    text = re.sub(r"\s+", " ", text)
    return text[:120] or "trailer"


def format_movie_label(title, year):
    """Human-readable 'Title (Year)' or 'Title' when year is empty."""
    year = (year or "").strip()
    return "%s (%s)" % (title, year) if year else title


def trailer_stem(title, year):
    """Filesystem-safe filename stem for a movie trailer."""
    return safe_name(format_movie_label(title, year))


def _is_trailer_filename(name):
    lower = name.lower()
    if lower.endswith(PART_EXTENSIONS):
        return False
    if ".norm_tmp" in lower:
        return False
    return lower.endswith(VIDEO_EXTENSIONS)


def _iter_trailer_files(folder):
    """Yield (filename, full_path) for valid trailer files in a local folder."""
    if not folder or config.is_vfs_path(folder) or not os.path.isdir(folder):
        return
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if not _is_trailer_filename(name):
            continue
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            yield name, path


def find_local_trailer(title, year):
    """Return the absolute path of the local trailer if it exists, else None."""
    stem = trailer_stem(title, year).lower()
    for name, path in _iter_trailer_files(config.trailer_dir()):
        if os.path.splitext(name)[0].lower() == stem:
            return path
    return None


def already_have(title, year):
    """True if a trailer for this title/year is already in the folder."""
    return find_local_trailer(title, year) is not None


def local_trailer_index(folder=None):
    """Return {stem_lower: full_path} for all local trailers in a single scan."""
    target = config.trailer_dir() if folder is None else folder
    index = {}
    for name, path in _iter_trailer_files(target):
        stem = os.path.splitext(name)[0].lower()
        index.setdefault(stem, path)
    return index


def list_local_trailers(folder=None):
    """Return metadata dicts for all local trailers, sorted newest-first."""
    target = config.trailer_dir() if folder is None else folder
    items = []
    for name, path in _iter_trailer_files(target):
        try:
            st = os.stat(path)
        except OSError:
            continue
        items.append(
            {
                "name": name,
                "stem": os.path.splitext(name)[0],
                "path": path,
                "size": st.st_size,
                "mtime": st.st_mtime,
            }
        )
    items.sort(key=lambda entry: (entry["mtime"], entry["name"]), reverse=True)
    return items


def resolve_local_trailer_name(filename):
    """Resolve a basename inside trailer_dir to a valid trailer file path, or None."""
    if not filename:
        return None
    base = os.path.basename(filename)
    if base != filename or not _is_trailer_filename(base):
        return None
    folder = config.trailer_dir()
    if not folder or config.is_vfs_path(folder) or not os.path.isdir(folder):
        return None
    path = os.path.join(folder, base)
    return path if os.path.isfile(path) else None


def delete_local_file(filename):
    """Delete a specific trailer basename inside trailer_dir. Returns True if deleted."""
    path = resolve_local_trailer_name(filename)
    if not path:
        return False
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
            "best[height<=%(h)d][vcodec^=avc1]/"
            "best[height<=%(h)d]/"
            "best" % {"h": max_height}
        )
    return (
        "best[protocol=https][vcodec!=none][acodec!=none][height<=%(h)d]/"
        "best[protocol=https][vcodec!=none][acodec!=none]/"
        "best[vcodec!=none][acodec!=none][height<=%(h)d]/"
        "best[vcodec!=none][acodec!=none]" % {"h": max_height}
    )


def _client_args(have_ffmpeg=True):
    """Which YouTube clients to ask, and why.

    YouTube now enforces PO Tokens / SABR on the android client and
    aggressively bot-walls anonymous watch-page clients (including visionos)
    on studio trailers. Offering web_embedded first bypasses that wall on
    embeddable trailers, with yt-dlp's default pool as fallback.
    """
    return {"youtube": {"player_client": ["web_embedded", "default"]}}


def _runtime_options():
    """JS runtime, EJS remote fallback, and persistent cache options."""
    opts = {
        "js_runtimes": ytdlp_loader.js_runtimes(),
        "remote_components": ["ejs:github"],
    }
    if config.PROFILE_PATH:
        opts["cachedir"] = os.path.join(config.PROFILE_PATH, "cache")
    return opts


def _base_options(ffmpeg_dir, max_height):
    """Options shared by probe() and download(), so the two agree on what a
    given video would produce."""
    options = {
        "format": _format_selector(max_height, bool(ffmpeg_dir)),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": config.allow_insecure_ssl(),
        "retries": 3,
        "socket_timeout": 20,
        "postprocessors": [],
        "extractor_args": _client_args(bool(ffmpeg_dir)),
    }
    options.update(_runtime_options())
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


def probe_info(youtube_key):
    """Ask what we would get for this video without downloading it.

    Returns (height, raw_info, error). `raw_info` can be passed to
    `download(..., pre_extracted_info=raw_info)` to avoid a second YouTube
    extraction round-trip.
    """
    kodi_compat.apply()

    yt_dlp = ytdlp_loader.load()
    if yt_dlp is None:
        return 0, None, "yt-dlp is not installed"
    yt_dlp = ytdlp_loader.ensure_companions(yt_dlp)

    options = _base_options(ffmpeg_loader.find(), config.max_height())
    url = "https://www.youtube.com/watch?v=%s" % youtube_key
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            try:
                raw_info = ydl.extract_info(
                    url, download=False, process=False
                )
            except TypeError:
                info = ydl.extract_info(url, download=False)
                return _selected_height(info), info, ""
            if hasattr(ydl, "process_ie_result") and raw_info is not None:
                processed = ydl.process_ie_result(
                    copy.deepcopy(raw_info), download=False
                )
                return _selected_height(processed), raw_info, ""
            return _selected_height(raw_info), raw_info, ""
    except Exception as exc:  # noqa: BLE001 - any failure means unusable
        return 0, None, str(exc)


def probe(youtube_key):
    """Ask what we would get for this video without downloading it.

    Returns (height, error).
    """
    height, _info, error = probe_info(youtube_key)
    return height, error


def get_stream_url(youtube_key):
    """Resolve a playable direct stream URL for previewing in Kodi.

    Returns (url, error). On success error is empty; on failure url is None.
    """
    kodi_compat.apply()

    yt_dlp = ytdlp_loader.load()
    if yt_dlp is None:
        return None, "yt-dlp is not installed"
    yt_dlp = ytdlp_loader.ensure_companions(yt_dlp)

    max_h = config.max_height()
    options = {
        "format": (
            "best[vcodec^=avc1][acodec!=none][height<=%(h)d]/"
            "best[vcodec!=none][acodec!=none][height<=%(h)d]/"
            "best[vcodec!=none][acodec!=none]/"
            "best" % {"h": max_h}
        ),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": config.allow_insecure_ssl(),
        "retries": 2,
        "socket_timeout": 15,
        "extractor_args": _client_args(True),
    }
    options.update(_runtime_options())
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
        fallback_url = None
        for fmt in reversed(info.get("formats") or []):
            if (
                fmt.get("vcodec") != "none"
                and fmt.get("acodec") != "none"
                and fmt.get("url")
            ):
                if (fmt.get("height") or 0) <= max_h:
                    stream_url = fmt["url"]
                    break
                if fallback_url is None:
                    fallback_url = fmt["url"]
        if not stream_url:
            stream_url = fallback_url

    if not stream_url:
        return None, "No playable stream URL found"

    headers = info.get("http_headers") or {}
    if headers.get("User-Agent"):
        stream_url += "|User-Agent=" + urllib.parse.quote(headers["User-Agent"])

    return stream_url, ""


def _remove_stale_siblings(folder, stem, keep_path):
    """Remove pre-existing trailer files with the same stem and another extension."""
    keep_norm = os.path.normcase(os.path.abspath(keep_path))
    stem_lower = stem.lower()
    for name, candidate in _iter_trailer_files(folder):
        if os.path.splitext(name)[0].lower() != stem_lower:
            continue
        if os.path.normcase(os.path.abspath(candidate)) == keep_norm:
            continue
        try:
            os.remove(candidate)
            xbmc.log(
                "[trailergrabber] removed superseded trailer %s" % candidate,
                xbmc.LOGINFO,
            )
        except OSError as exc:
            xbmc.log(
                "[trailergrabber] could not remove %s: %s" % (candidate, exc),
                xbmc.LOGWARNING,
            )


def _cleanup_partial_files(folder, stem):
    """Remove leftover partial/temp files created for `stem` after cancellation."""
    if not folder or config.is_vfs_path(folder) or not os.path.isdir(folder):
        return
    prefix = stem.lower() + "."
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        lower = name.lower()
        if not lower.startswith(prefix):
            continue
        is_partial = (
            lower.endswith(PART_EXTENSIONS)
            or ".norm_tmp" in lower
            or re.search(r"\.f\d+\.[a-z0-9]+$", lower) is not None
        )
        if not is_partial:
            continue
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            try:
                os.remove(path)
                xbmc.log(
                    "[trailergrabber] cleaned partial file %s" % path,
                    xbmc.LOGINFO,
                )
            except OSError:
                pass


def download(
    youtube_key,
    title,
    year,
    progress_cb=None,
    cancel_cb=None,
    pre_extracted_info=None,
):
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
    yt_dlp = ytdlp_loader.ensure_companions(yt_dlp)

    folder = config.trailer_dir()
    if not folder:
        raise DownloadError("No trailer folder set in the add-on settings.")
    if config.is_vfs_path(folder):
        scheme = folder.split("://", 1)[0]
        raise DownloadError(
            "Trailer folder must be a local or OS-mounted path (not %s://)."
            % scheme
        )
    if not os.path.isdir(folder):
        try:
            os.makedirs(folder)
        except OSError as exc:
            raise DownloadError("Cannot create %s: %s" % (folder, exc))

    stem = trailer_stem(title, year)
    outtmpl = os.path.join(folder, stem + ".%(ext)s")
    produced = []

    def hook(status):
        if cancel_cb and cancel_cb():
            raise CancelledError("Cancelled")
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
    options["overwrites"] = True
    options["progress_hooks"] = [hook]

    url = "https://www.youtube.com/watch?v=%s" % youtube_key
    info = None
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            if pre_extracted_info is not None and hasattr(
                ydl, "process_ie_result"
            ):
                try:
                    info = ydl.process_ie_result(
                        copy.deepcopy(pre_extracted_info), download=True
                    )
                except Exception as exc:  # noqa: BLE001
                    if (
                        isinstance(exc, CancelledError)
                        or str(exc) == "Cancelled"
                        or bool(cancel_cb and cancel_cb())
                    ):
                        raise
                    xbmc.log(
                        "[trailergrabber] cached info download failed (%s); "
                        "retrying full extract" % exc,
                        xbmc.LOGINFO,
                    )
                    info = ydl.extract_info(url, download=True)
            else:
                info = ydl.extract_info(url, download=True)
    except Exception as exc:  # yt-dlp raises a wide range of its own errors
        is_cancelled = (
            isinstance(exc, CancelledError)
            or str(exc) == "Cancelled"
            or bool(cancel_cb and cancel_cb())
        )
        if is_cancelled:
            _cleanup_partial_files(folder, stem)
            xbmc.log(
                "[trailergrabber] download cancelled for %s" % url,
                xbmc.LOGINFO,
            )
            raise CancelledError("Cancelled")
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
    _remove_stale_siblings(folder, stem, keep_path=path)
    xbmc.log("[trailergrabber] downloaded %s" % path, xbmc.LOGINFO)

    if config.normalize_audio() and ffmpeg_loader.installed():
        if progress_cb:
            progress_cb(100, "Normalizing audio...")
        ok, err = normalize_audio(path, cancel_cb=cancel_cb)
        if not ok:
            if err == "Cancelled":
                xbmc.log(
                    "[trailergrabber] audio normalization cancelled on %s"
                    % path,
                    xbmc.LOGINFO,
                )
            else:
                xbmc.log(
                    "[trailergrabber] audio normalization skipped/failed on %s: %s"
                    % (path, err),
                    xbmc.LOGWARNING,
                )

    return path


def prune(cap=None):
    """Keep only the newest `cap` trailers. Returns the number deleted."""
    folder = config.trailer_dir()
    cap = cap or config.trailer_cap()

    entries = []
    for _name, path in _iter_trailer_files(folder):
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
    return sum(1 for _ in _iter_trailer_files(config.trailer_dir()))


def _subprocess_kwargs():
    kwargs = {}
    if os.name == "nt":
        # Prevent console window from flashing on Windows
        kwargs["creationflags"] = getattr(
            subprocess, "CREATE_NO_WINDOW", 0x08000000
        )
    return kwargs


def _finite_float(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _run_ffmpeg(cmd, timeout, cancel_cb=None):
    """Run ffmpeg via Popen, polling for cancellation and enforcing timeout."""
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        **_subprocess_kwargs()
    )
    deadline = time.monotonic() + timeout
    while True:
        if cancel_cb and cancel_cb():
            proc.kill()
            proc.communicate()
            raise CancelledError("Cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            proc.kill()
            proc.communicate()
            raise subprocess.TimeoutExpired(cmd, timeout)
        try:
            stdout, stderr = proc.communicate(timeout=min(0.25, remaining))
            return proc.returncode, stdout, stderr
        except subprocess.TimeoutExpired:
            continue


def normalize_audio(
    path,
    target_i=-16.0,
    target_tp=-1.5,
    target_lra=11.0,
    progress_cb=None,
    cancel_cb=None,
):
    """Normalize audio loudness on a video file using ffmpeg EBU R128 (loudnorm).

    Performs a two-pass linear normalization if analysis succeeds, or falls back
    to single-pass dynamic normalization. The video stream is copied untouched
    (-c:v copy), so the process is fast and preserves 100% video quality.

    Returns (ok, message).
    """
    if cancel_cb and cancel_cb():
        return False, "Cancelled"
    ffmpeg_bin = ffmpeg_loader.binary()
    if not ffmpeg_bin:
        return False, "ffmpeg binary not found"
    if not os.path.isfile(path):
        return False, "File not found: %s" % path

    orig_stat = os.stat(path)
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
        _rc1, _out1, err1 = _run_ffmpeg(
            cmd_pass1, timeout=90, cancel_cb=cancel_cb
        )
        match = re.search(
            r"\{[^{}]*\"input_i\"[^{}]*\}", err1 or "", re.DOTALL
        )
        if match:
            stats = json.loads(match.group(0))
            raw_input_i = str(stats.get("input_i", "")).strip().lower()
            if raw_input_i == "-inf":
                xbmc.log(
                    "[trailergrabber] skipping normalization on silent audio: %s"
                    % path,
                    xbmc.LOGINFO,
                )
                return True, "Skipped silent audio"
            in_i = _finite_float(stats.get("input_i"))
            in_tp = _finite_float(stats.get("input_tp"))
            in_lra = _finite_float(stats.get("input_lra"))
            in_thresh = _finite_float(stats.get("input_thresh"))
            offset = _finite_float(stats.get("target_offset"))
            if None not in (in_i, in_tp, in_lra, in_thresh, offset):
                if abs(in_i - target_i) <= 0.5 and in_tp <= target_tp + 0.2:
                    xbmc.log(
                        "[trailergrabber] audio already normalized "
                        "(I=%.1f LUFS, TP=%.1f dBTP) for %s"
                        % (in_i, in_tp, path),
                        xbmc.LOGINFO,
                    )
                    return True, "Already normalized"
                filter_arg = (
                    "loudnorm=I=%.1f:TP=%.1f:LRA=%.1f"
                    ":measured_I=%.2f"
                    ":measured_TP=%.2f"
                    ":measured_LRA=%.2f"
                    ":measured_thresh=%.2f"
                    ":offset=%.2f"
                    ":linear=true"
                    % (
                        target_i,
                        target_tp,
                        target_lra,
                        in_i,
                        in_tp,
                        in_lra,
                        in_thresh,
                        offset,
                    )
                )
                xbmc.log(
                    "[trailergrabber] ffmpeg loudnorm two-pass stats: %s"
                    % stats,
                    xbmc.LOGINFO,
                )
            else:
                xbmc.log(
                    "[trailergrabber] ffmpeg loudnorm pass 1 had non-finite "
                    "measurements; using single-pass fallback",
                    xbmc.LOGINFO,
                )
        else:
            xbmc.log(
                "[trailergrabber] ffmpeg loudnorm pass 1 JSON not found; "
                "using single-pass fallback",
                xbmc.LOGINFO,
            )
    except CancelledError:
        xbmc.log(
            "[trailergrabber] audio normalization cancelled during pass 1: %s"
            % path,
            xbmc.LOGINFO,
        )
        return False, "Cancelled"
    except Exception as exc:
        xbmc.log(
            "[trailergrabber] ffmpeg pass 1 analysis error (%s); "
            "using single-pass fallback" % exc,
            xbmc.LOGWARNING,
        )

    if cancel_cb and cancel_cb():
        return False, "Cancelled"

    folder, fname = os.path.split(path)
    root, ext = os.path.splitext(fname)
    tmp_path = os.path.join(folder, "%s.norm_tmp%s" % (root, ext))
    audio_codec = "libopus" if ext.lower() == ".webm" else "aac"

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
        "-ar",
        "48000",
        "-c:a",
        audio_codec,
        "-b:a",
        "192k",
    ]
    if ext.lower() in (".mp4", ".m4v", ".mov"):
        cmd_pass2.extend(["-movflags", "+faststart"])
    cmd_pass2.append(tmp_path)

    try:
        rc2, _out2, err2 = _run_ffmpeg(
            cmd_pass2, timeout=180, cancel_cb=cancel_cb
        )
        if rc2 != 0:
            err = err2 or "ffmpeg exited with code %d" % rc2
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

        # Atomically replace original file and preserve mtime for FIFO pruning
        os.replace(tmp_path, path)
        try:
            os.utime(path, (orig_stat.st_atime, orig_stat.st_mtime))
        except OSError:
            pass
        xbmc.log("[trailergrabber] audio normalized for %s" % path, xbmc.LOGINFO)
        return True, ""
    except CancelledError:
        if os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        xbmc.log(
            "[trailergrabber] audio normalization cancelled: %s" % path,
            xbmc.LOGINFO,
        )
        return False, "Cancelled"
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


def normalize_all(progress_cb=None, cancel_cb=None):
    """Normalize audio on all trailers in the trailer folder.

    Returns (success_count, fail_count).
    """
    folder = config.trailer_dir()
    if not ffmpeg_loader.installed():
        return 0, 0

    files = [path for _name, path in _iter_trailer_files(folder)]
    if not files:
        return 0, 0

    success = 0
    failed = 0
    cancelled = False
    total = len(files)
    for idx, fpath in enumerate(files):
        if cancel_cb and cancel_cb():
            cancelled = True
            break
        if progress_cb:
            pct = int((idx / total) * 100)
            progress_cb(pct, os.path.basename(fpath))
        ok, err = normalize_audio(fpath, cancel_cb=cancel_cb)
        if not ok and err == "Cancelled":
            cancelled = True
            break
        if ok:
            success += 1
        else:
            failed += 1

    if progress_cb and not cancelled:
        progress_cb(100, "Done")

    return success, failed


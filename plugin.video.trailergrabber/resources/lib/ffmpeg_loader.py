"""Locate ffmpeg, or fetch a static build into our own profile directory.

YouTube stopped serving progressive (video+audio in one file) streams above
360p, so anything better has to be merged from a video-only and an audio-only
stream, and merging needs an ffmpeg binary. LibreELEC has none: Kodi links
ffmpeg as libraries, not as a callable binary. So we vendor a static build
beside yt-dlp, using the same writable-profile trick.

This is optional. Without it the add-on falls back to the 360p progressive
stream, which still works everywhere.
"""

import json
import os
import platform
import shutil
import stat
import tarfile
import urllib.request
import zipfile

from . import config, http_util

RELEASE_JSON = (
    "https://api.github.com/repos/yt-dlp/FFmpeg-Builds/releases/latest"
)
TIMEOUT = 30
WANTED = ("ffmpeg", "ffprobe")

# yt-dlp publishes static builds per OS and architecture.
ASSET_SUFFIXES = {
    ("linux", "x86_64"): "linux64-gpl.tar.xz",
    ("linux", "amd64"): "linux64-gpl.tar.xz",
    ("linux", "aarch64"): "linuxarm64-gpl.tar.xz",
    ("linux", "arm64"): "linuxarm64-gpl.tar.xz",
    ("windows", "amd64"): "win64-gpl.zip",
    ("windows", "x86_64"): "win64-gpl.zip",
    ("windows", "arm64"): "winarm64-gpl.zip",
    ("windows", "aarch64"): "winarm64-gpl.zip",
}


def _exe_name(is_windows=None):
    if is_windows is None:
        is_windows = os.name == "nt"
    return "ffmpeg.exe" if is_windows else "ffmpeg"


def _wanted_binaries(is_windows=None):
    if is_windows is None:
        is_windows = os.name == "nt"
    return ("ffmpeg.exe", "ffprobe.exe") if is_windows else WANTED


def _bin_dir():
    return os.path.join(config.VENDOR_PATH, "ffmpeg")


def find():
    """Return the directory holding an ffmpeg binary, or None.

    yt-dlp wants the directory, not the executable path.
    """
    local = _bin_dir()
    if os.path.isfile(os.path.join(local, _exe_name())):
        return local
    system = shutil.which("ffmpeg")
    if system:
        return os.path.dirname(system)
    return None


def binary():
    """Return the absolute path to the ffmpeg executable, or None."""
    ffmpeg_dir = find()
    if not ffmpeg_dir:
        return None
    candidate = os.path.join(ffmpeg_dir, _exe_name())
    if os.path.isfile(candidate):
        return candidate
    return shutil.which("ffmpeg", path=ffmpeg_dir) or shutil.which("ffmpeg")


def installed():
    return find() is not None


def _extract_binaries(archive_path, target, wanted, is_zip=None):
    if is_zip is None:
        is_zip = archive_path.endswith(".zip")
    found = []
    if is_zip:
        with zipfile.ZipFile(archive_path) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                norm = member.filename.replace("\\", "/")
                name = os.path.basename(norm)
                if name not in wanted or "/bin/" not in norm:
                    continue
                dest = os.path.join(target, name)
                with archive.open(member) as source, open(dest, "wb") as handle:
                    shutil.copyfileobj(source, handle)
                found.append(name)
        return found

    with tarfile.open(archive_path, "r:xz") as archive:
        for member in archive:
            if not member.isfile():
                continue
            name = os.path.basename(member.name)
            if name not in wanted or "/bin/" not in member.name:
                continue
            source = archive.extractfile(member)
            if source is None:
                continue
            dest = os.path.join(target, name)
            with open(dest, "wb") as handle:
                shutil.copyfileobj(source, handle)
            if os.name != "nt":
                os.chmod(
                    dest,
                    stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP
                    | stat.S_IROTH | stat.S_IXOTH,
                )
            found.append(name)
    return found


def bootstrap(progress_cb=None, cancel_cb=None):
    """Download a static ffmpeg build and unpack it into vendor/ffmpeg.

    Returns (ok, message). Safe to re-run; it replaces the previous copy.
    """
    def report(pct, msg):
        if progress_cb:
            progress_cb(pct, msg)

    def cancelled():
        return bool(cancel_cb and cancel_cb())

    config.ensure_dirs()

    system = platform.system().lower()
    machine = platform.machine().lower()
    suffix = ASSET_SUFFIXES.get((system, machine))
    if not suffix:
        return False, (
            "No static ffmpeg build for %s/%s. Install ffmpeg yourself and "
            "it will be picked up from PATH." % (system, machine)
        )

    archive_name = "ffmpeg.zip" if suffix.endswith(".zip") else "ffmpeg.tar.xz"
    archive_path = os.path.join(config.PROFILE_PATH, archive_name + ".tmp")
    stage_dir = os.path.join(config.VENDOR_PATH, ".ffmpeg_stage")
    target = _bin_dir()
    backup = os.path.join(config.VENDOR_PATH, ".ffmpeg_backup")

    try:
        if cancelled():
            return False, "Cancelled"

        report(5, "Looking up the latest ffmpeg build")
        request = urllib.request.Request(
            RELEASE_JSON,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": http_util.USER_AGENT,
            },
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:
            meta = json.loads(resp.read().decode("utf-8"))

        asset = None
        for item in meta.get("assets", []):
            if item.get("name", "").endswith(suffix):
                asset = item
                break
        if asset is None:
            return False, "No %s asset in the latest release" % suffix

        raw_digest = asset.get("digest")
        expected_sha256 = None
        if isinstance(raw_digest, str) and raw_digest.lower().startswith("sha256:"):
            expected_sha256 = raw_digest.split(":", 1)[1]

        expected_size = asset.get("size") or 0
        size_mb = expected_size / (1024.0 * 1024.0)
        dl_label = "Downloading ffmpeg (%.0f MB)" % size_mb
        report(10, dl_label)
        http_util.download_to_file(
            asset["browser_download_url"],
            archive_path,
            timeout=TIMEOUT,
            expected_sha256=expected_sha256,
            expected_size=expected_size,
            progress_cb=progress_cb,
            start_pct=10,
            end_pct=70,
            label=dl_label,
            cancel_cb=cancel_cb,
        )

        if cancelled():
            raise http_util.TransferCancelled("Cancelled")

        report(70, "Unpacking")
        if os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir)
        os.makedirs(stage_dir)

        # The archive holds a single top-level folder; we want only the two
        # binaries out of its bin/ directory, not the whole 300 MB tree.
        is_win = system == "windows"
        found = _extract_binaries(
            archive_path,
            stage_dir,
            _wanted_binaries(is_win),
            is_zip=suffix.endswith(".zip"),
        )

        if _exe_name(is_win) not in found:
            return False, "The archive contained no ffmpeg binary"

        if os.path.isdir(backup):
            shutil.rmtree(backup)
        if os.path.isdir(target):
            os.replace(target, backup)
        os.replace(stage_dir, target)
        if os.path.isdir(backup):
            shutil.rmtree(backup)

        report(100, "Done")
        return True, "ffmpeg installed (%s)" % ", ".join(sorted(found))

    except http_util.TransferCancelled:
        return False, "Cancelled"
    except Exception as exc:  # noqa: BLE001 - surfaced to the user verbatim
        return False, str(exc)
    finally:
        if os.path.isfile(archive_path):
            try:
                os.remove(archive_path)
            except OSError:
                pass
        if os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir, ignore_errors=True)
        if os.path.isdir(backup) and os.path.isdir(target):
            shutil.rmtree(backup, ignore_errors=True)

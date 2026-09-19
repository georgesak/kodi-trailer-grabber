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

from . import config

RELEASE_JSON = (
    "https://api.github.com/repos/yt-dlp/FFmpeg-Builds/releases/latest"
)
TIMEOUT = 30
WANTED = ("ffmpeg", "ffprobe")

# yt-dlp publishes static builds per architecture; these are the two Kodi
# runs on in practice.
ASSET_SUFFIXES = {
    "x86_64": "linux64-gpl.tar.xz",
    "amd64": "linux64-gpl.tar.xz",
    "aarch64": "linuxarm64-gpl.tar.xz",
    "arm64": "linuxarm64-gpl.tar.xz",
}


def _bin_dir():
    return os.path.join(config.VENDOR_PATH, "ffmpeg")


def find():
    """Return the directory holding an ffmpeg binary, or None.

    yt-dlp wants the directory, not the executable path.
    """
    local = _bin_dir()
    for name in ("ffmpeg", "ffmpeg.exe"):
        if os.path.isfile(os.path.join(local, name)):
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
    for name in ("ffmpeg", "ffmpeg.exe"):
        candidate = os.path.join(ffmpeg_dir, name)
        if os.path.isfile(candidate):
            return candidate
    return shutil.which("ffmpeg", path=ffmpeg_dir) or shutil.which("ffmpeg")


def installed():
    return find() is not None


def bootstrap(progress_cb=None):
    """Download a static ffmpeg build and unpack it into vendor/ffmpeg.

    Returns (ok, message). Safe to re-run; it replaces the previous copy.
    """
    def report(pct, msg):
        if progress_cb:
            progress_cb(pct, msg)

    config.ensure_dirs()

    machine = platform.machine().lower()
    suffix = ASSET_SUFFIXES.get(machine)
    if not suffix:
        return False, (
            "No static ffmpeg build for this architecture (%s). Install "
            "ffmpeg yourself and it will be picked up from PATH." % machine
        )

    try:
        report(5, "Looking up the latest ffmpeg build")
        request = urllib.request.Request(
            RELEASE_JSON, headers={"Accept": "application/vnd.github+json"}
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

        size_mb = (asset.get("size") or 0) / (1024.0 * 1024.0)
        report(10, "Downloading ffmpeg (%.0f MB)" % size_mb)
        tar_path = os.path.join(config.PROFILE_PATH, "ffmpeg.tar.xz")
        with urllib.request.urlopen(
            asset["browser_download_url"], timeout=TIMEOUT
        ) as resp:
            with open(tar_path, "wb") as handle:
                shutil.copyfileobj(resp, handle)

        report(70, "Unpacking")
        target = _bin_dir()
        if os.path.isdir(target):
            shutil.rmtree(target)
        os.makedirs(target)

        # The archive holds a single top-level folder; we want only the two
        # binaries out of its bin/ directory, not the whole 300 MB tree.
        found = []
        with tarfile.open(tar_path, "r:xz") as archive:
            for member in archive:
                if not member.isfile():
                    continue
                name = os.path.basename(member.name)
                if name not in WANTED or "/bin/" not in member.name:
                    continue
                source = archive.extractfile(member)
                if source is None:
                    continue
                dest = os.path.join(target, name)
                with open(dest, "wb") as handle:
                    shutil.copyfileobj(source, handle)
                os.chmod(
                    dest,
                    stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP
                    | stat.S_IROTH | stat.S_IXOTH,
                )
                found.append(name)
        os.remove(tar_path)

        if "ffmpeg" not in found:
            return False, "The archive contained no ffmpeg binary"

        report(100, "Done")
        return True, "ffmpeg installed (%s)" % ", ".join(sorted(found))

    except Exception as exc:  # noqa: BLE001 - surfaced to the user verbatim
        return False, str(exc)

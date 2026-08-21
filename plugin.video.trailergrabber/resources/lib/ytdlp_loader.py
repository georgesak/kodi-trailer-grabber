"""Locate yt-dlp, or fetch it into our own writable profile directory.

LibreELEC's root filesystem is read-only, so we cannot pip install anything.
The add-on profile directory (under userdata) *is* writable, so we drop the
pure-python yt-dlp wheel there and put it on sys.path. That keeps everything
self-contained on the box with no Docker and no system packages.
"""

import json
import os
import shutil
import sys
import urllib.request
import zipfile

from . import config

PYPI_JSON = "https://pypi.org/pypi/yt-dlp/json"
TIMEOUT = 30


def _vendor_on_path():
    if config.VENDOR_PATH not in sys.path:
        sys.path.insert(0, config.VENDOR_PATH)


def load():
    """Return the yt_dlp module, or None if it is not available yet."""
    _vendor_on_path()
    try:
        import yt_dlp  # noqa: F401
        return yt_dlp
    except ImportError:
        return None


def installed_version():
    module = load()
    if module is None:
        return None
    # Recent yt-dlp no longer re-exports __version__ at package level, so
    # fall back to the version module it is always defined in.
    version = getattr(module, "__version__", None)
    if version:
        return version
    try:
        from yt_dlp.version import __version__ as version
        return version
    except Exception:
        return "unknown"


def bootstrap(progress_cb=None):
    """Download the latest yt-dlp wheel from PyPI and unpack it into vendor/.

    Returns (ok, message). Safe to re-run; it replaces the previous copy.
    """
    def report(pct, msg):
        if progress_cb:
            progress_cb(pct, msg)

    config.ensure_dirs()

    try:
        report(5, "Looking up the latest yt-dlp release")
        with urllib.request.urlopen(PYPI_JSON, timeout=TIMEOUT) as resp:
            meta = json.loads(resp.read().decode("utf-8"))

        version = meta["info"]["version"]
        wheel_url = None
        for item in meta["urls"]:
            filename = item.get("filename", "")
            if filename.endswith(".whl") and "py3-none-any" in filename:
                wheel_url = item["url"]
                break
        if not wheel_url:
            return False, "No pure-python wheel found on PyPI"

        report(25, "Downloading yt-dlp %s" % version)
        wheel_path = os.path.join(config.PROFILE_PATH, "yt_dlp.whl")
        with urllib.request.urlopen(wheel_url, timeout=TIMEOUT) as resp:
            with open(wheel_path, "wb") as handle:
                shutil.copyfileobj(resp, handle)

        report(70, "Unpacking")
        target = os.path.join(config.VENDOR_PATH, "yt_dlp")
        if os.path.isdir(target):
            shutil.rmtree(target)
        with zipfile.ZipFile(wheel_path) as archive:
            for name in archive.namelist():
                if name.startswith("yt_dlp/"):
                    archive.extract(name, config.VENDOR_PATH)
        os.remove(wheel_path)

        report(95, "Verifying")
        # Drop any stale import so the fresh copy is picked up.
        for name in list(sys.modules):
            if name == "yt_dlp" or name.startswith("yt_dlp."):
                del sys.modules[name]
        if load() is None:
            return False, "Unpacked, but yt_dlp still will not import"

        report(100, "Done")
        return True, "yt-dlp %s installed" % version

    except Exception as exc:  # noqa: BLE001 - surfaced to the user verbatim
        return False, str(exc)

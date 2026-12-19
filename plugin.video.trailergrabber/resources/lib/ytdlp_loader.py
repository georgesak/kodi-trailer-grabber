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

from . import config, http_util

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


def bootstrap(progress_cb=None, cancel_cb=None):
    """Download the latest yt-dlp wheel from PyPI and unpack it into vendor/.

    Returns (ok, message). Safe to re-run; it replaces the previous copy.
    """
    def report(pct, msg):
        if progress_cb:
            progress_cb(pct, msg)

    def cancelled():
        return bool(cancel_cb and cancel_cb())

    config.ensure_dirs()

    wheel_path = os.path.join(config.PROFILE_PATH, "yt_dlp.whl.tmp")
    stage_dir = os.path.join(config.VENDOR_PATH, ".yt_dlp_stage")
    target = os.path.join(config.VENDOR_PATH, "yt_dlp")
    backup = os.path.join(config.VENDOR_PATH, ".yt_dlp_backup")

    try:
        if cancelled():
            return False, "Cancelled"

        report(5, "Looking up the latest yt-dlp release")
        req = urllib.request.Request(
            PYPI_JSON, headers={"User-Agent": http_util.USER_AGENT}
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            meta = json.loads(resp.read().decode("utf-8"))

        version = meta["info"]["version"]
        wheel_url = None
        expected_sha256 = None
        expected_size = 0
        for item in meta["urls"]:
            filename = item.get("filename", "")
            if filename.endswith(".whl") and "py3-none-any" in filename:
                wheel_url = item["url"]
                expected_sha256 = (item.get("digests") or {}).get("sha256")
                expected_size = item.get("size") or 0
                break
        if not wheel_url:
            return False, "No pure-python wheel found on PyPI"

        report(25, "Downloading yt-dlp %s" % version)
        http_util.download_to_file(
            wheel_url,
            wheel_path,
            timeout=TIMEOUT,
            expected_sha256=expected_sha256,
            expected_size=expected_size,
            progress_cb=progress_cb,
            start_pct=25,
            end_pct=70,
            label="Downloading yt-dlp %s" % version,
            cancel_cb=cancel_cb,
        )

        if cancelled():
            return False, "Cancelled"

        report(70, "Unpacking")
        if os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir)
        os.makedirs(stage_dir)
        with zipfile.ZipFile(wheel_path) as archive:
            for name in archive.namelist():
                if name.startswith("yt_dlp/"):
                    archive.extract(name, stage_dir)

        staged_pkg = os.path.join(stage_dir, "yt_dlp")
        if not os.path.isdir(staged_pkg):
            return False, "The wheel contained no yt_dlp package"

        if os.path.isdir(backup):
            shutil.rmtree(backup)
        if os.path.isdir(target):
            os.replace(target, backup)
        os.replace(staged_pkg, target)

        report(95, "Verifying")
        # Drop any stale import so the fresh copy is picked up.
        for name in list(sys.modules):
            if name == "yt_dlp" or name.startswith("yt_dlp."):
                del sys.modules[name]
        if load() is None:
            if os.path.isdir(target):
                shutil.rmtree(target)
            if os.path.isdir(backup):
                os.replace(backup, target)
                for name in list(sys.modules):
                    if name == "yt_dlp" or name.startswith("yt_dlp."):
                        del sys.modules[name]
            return False, "Unpacked, but yt_dlp still will not import"

        if os.path.isdir(backup):
            shutil.rmtree(backup)

        report(100, "Done")
        return True, "yt-dlp %s installed" % version

    except http_util.TransferCancelled:
        return False, "Cancelled"
    except Exception as exc:  # noqa: BLE001 - surfaced to the user verbatim
        return False, str(exc)
    finally:
        if os.path.isfile(wheel_path):
            try:
                os.remove(wheel_path)
            except OSError:
                pass
        if os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir, ignore_errors=True)
        if os.path.isdir(backup) and os.path.isdir(target):
            shutil.rmtree(backup, ignore_errors=True)

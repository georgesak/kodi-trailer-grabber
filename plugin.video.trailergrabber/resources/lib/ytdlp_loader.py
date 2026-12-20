"""Locate yt-dlp, or fetch it into our own writable profile directory.

LibreELEC's root filesystem is read-only, so we cannot pip install anything.
The add-on profile directory (under userdata) *is* writable, so we drop the
pure-python yt-dlp wheel there (along with yt-dlp-ejs, certifi, and a static
QuickJS runtime for YouTube JS challenge solving) and put it on sys.path. That
keeps everything self-contained on the box with no Docker and no system
packages.
"""

import importlib
import json
import os
import platform
import re
import shutil
import stat
import sys
import urllib.request
import zipfile

import xbmc

from . import config, http_util

PYPI_JSON = "https://pypi.org/pypi/yt-dlp/json"
EJS_PYPI_JSON = "https://pypi.org/pypi/yt-dlp-ejs/json"
CERTIFI_PYPI_JSON = "https://pypi.org/pypi/certifi/json"
QJS_RELEASE_JSON = (
    "https://api.github.com/repos/quickjs-ng/quickjs/releases/latest"
)
TIMEOUT = 30

# quickjs-ng publishes standalone static binaries per OS and architecture.
QJS_ASSETS = {
    ("linux", "x86_64"): "qjs-linux-x86_64",
    ("linux", "amd64"): "qjs-linux-x86_64",
    ("linux", "aarch64"): "qjs-linux-aarch64",
    ("linux", "arm64"): "qjs-linux-aarch64",
    ("linux", "armv7l"): "qjs-linux-armv7",
    ("linux", "armv8l"): "qjs-linux-armv7",
    ("linux", "armv7"): "qjs-linux-armv7",
    ("linux", "i686"): "qjs-linux-x86",
    ("linux", "i386"): "qjs-linux-x86",
    ("linux", "x86"): "qjs-linux-x86",
    ("linux", "riscv64"): "qjs-linux-riscv64",
    ("windows", "amd64"): "qjs-windows-x86_64.exe",
    ("windows", "x86_64"): "qjs-windows-x86_64.exe",
    ("windows", "x86"): "qjs-windows-x86.exe",
    ("windows", "i386"): "qjs-windows-x86.exe",
    ("windows", "i686"): "qjs-windows-x86.exe",
    ("darwin", "arm64"): "qjs-darwin-arm64",
    ("darwin", "aarch64"): "qjs-darwin-arm64",
    ("darwin", "x86_64"): "qjs-darwin-x86_64",
    ("darwin", "amd64"): "qjs-darwin-x86_64",
}

_SPEC_RE = re.compile(
    r"^(>=|<=|!=|==|~=|(?![=])[><])\s*(\d+(?:\.\d+)*(?:\.\*)?)$"
)
_COMPANIONS_CHECKED = False


def _vendor_on_path():
    if config.VENDOR_PATH not in sys.path:
        sys.path.insert(0, config.VENDOR_PATH)


def _clear_modules(include_companions=False):
    prefixes = (
        ("yt_dlp", "yt_dlp_ejs", "certifi")
        if include_companions
        else ("yt_dlp",)
    )
    for name in list(sys.modules):
        if any(name == p or name.startswith(p + ".") for p in prefixes):
            del sys.modules[name]
    sys.path_importer_cache.pop(config.VENDOR_PATH, None)
    importlib.invalidate_caches()


def reset_companion_check():
    """Reset the per-session companion check guard (for testing)."""
    global _COMPANIONS_CHECKED
    _COMPANIONS_CHECKED = False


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


def _python_matches(requires_python, py_version=None):
    """Evaluate a PEP 440 Requires-Python specifier against `py_version`."""
    if not requires_python:
        return True
    if py_version is None:
        py_version = tuple(sys.version_info[:3])
    else:
        py_version = tuple(py_version)

    for raw_clause in str(requires_python).split(","):
        clause = raw_clause.strip()
        if not clause:
            continue
        match = _SPEC_RE.match(clause)
        if not match:
            continue
        op, ver_str = match.group(1), match.group(2)
        if ver_str.endswith(".*"):
            prefix = tuple(int(p) for p in ver_str[:-2].split("."))
            py_prefix = py_version[: len(prefix)]
            if op == "==" and py_prefix != prefix:
                return False
            if op == "!=" and py_prefix == prefix:
                return False
            continue

        target = tuple(int(p) for p in ver_str.split("."))
        width = max(len(py_version), len(target))
        lhs = py_version + (0,) * (width - len(py_version))
        rhs = target + (0,) * (width - len(target))

        if op == ">=" and not (lhs >= rhs):
            return False
        elif op == "<=" and not (lhs <= rhs):
            return False
        elif op == ">" and not (lhs > rhs):
            return False
        elif op == "<" and not (lhs < rhs):
            return False
        elif op == "==" and not (lhs == rhs):
            return False
        elif op == "!=" and not (lhs != rhs):
            return False
        elif op == "~=":
            prefix_len = max(1, len(target) - 1)
            if not (lhs >= rhs and py_version[:prefix_len] == target[:prefix_len]):
                return False

    return True


def _parse_stable_version(ver_str):
    """Parse a dot-separated numeric release version, skipping pre/dev builds."""
    if not ver_str or any(ch.isalpha() for ch in ver_str):
        return None
    try:
        return tuple(int(part) for part in ver_str.split("."))
    except ValueError:
        return None


def _select_wheel(meta, py_version=None, exact_version=None):
    """Pick a compatible pure-python wheel from PyPI JSON metadata.

    Returns (version, wheel_url, sha256, size), or (None, None, None, 0).
    """
    def _pick_item(items, fallback_rp=""):
        for item in items or []:
            if item.get("yanked"):
                continue
            filename = item.get("filename", "")
            if not (filename.endswith(".whl") and "none-any" in filename):
                continue
            req_py = item.get("requires_python") or fallback_rp
            if not _python_matches(req_py, py_version):
                continue
            return (
                item["url"],
                (item.get("digests") or {}).get("sha256"),
                item.get("size") or 0,
            )
        return None

    info = meta.get("info") or {}
    info_version = info.get("version") or ""
    info_rp = info.get("requires_python") or ""
    releases = meta.get("releases") or {}

    if exact_version:
        fallback_rp = info_rp if info_version == exact_version else ""
        picked = _pick_item(releases.get(exact_version), fallback_rp=fallback_rp)
        if picked is None and info_version == exact_version:
            picked = _pick_item(meta.get("urls"), fallback_rp=info_rp)
        if picked is not None:
            return (exact_version, picked[0], picked[1], picked[2])
        return None, None, None, 0

    picked = _pick_item(meta.get("urls"), fallback_rp=info_rp)
    if picked is not None:
        return (info_version, picked[0], picked[1], picked[2])

    candidates = []
    for ver_str in releases:
        key = _parse_stable_version(ver_str)
        if key is not None:
            candidates.append((key, ver_str))
    candidates.sort(reverse=True)

    for _key, ver_str in candidates:
        picked = _pick_item(releases.get(ver_str))
        if picked is not None:
            return (ver_str, picked[0], picked[1], picked[2])

    return None, None, None, 0


def _qjs_exe_name(is_windows=None):
    if is_windows is None:
        is_windows = os.name == "nt"
    return "qjs.exe" if is_windows else "qjs"


def _qjs_dir():
    return os.path.join(config.VENDOR_PATH, "qjs")


def qjs_binary():
    """Return the path to the vendored or system QuickJS (`qjs`) executable."""
    local = os.path.join(_qjs_dir(), _qjs_exe_name())
    if os.path.isfile(local):
        return local
    return shutil.which("qjs")


def js_runtimes():
    """Return yt-dlp `js_runtimes` configuration preferring vendored QuickJS."""
    runtimes = {}
    qjs_path = qjs_binary()
    if qjs_path:
        runtimes["quickjs"] = {"path": qjs_path}
    for name in ("deno", "node", "bun"):
        found = shutil.which(name)
        if found:
            runtimes[name] = {"path": found}
    if not runtimes:
        return {"deno": {}, "quickjs": {}, "node": {}, "bun": {}}
    return runtimes


def _required_ejs_version(yt_dlp_pkg_dir):
    """Read yt-dlp's expected `yt-dlp-ejs` version from its vendored _info.py."""
    info_path = os.path.join(
        yt_dlp_pkg_dir,
        "extractor",
        "youtube",
        "jsc",
        "_builtin",
        "vendor",
        "_info.py",
    )
    if not os.path.isfile(info_path):
        return None
    try:
        with open(info_path, "r", encoding="utf-8") as handle:
            text = handle.read()
    except OSError:
        return None
    match = re.search(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]", text, re.MULTILINE)
    return match.group(1) if match else None


def _installed_ejs_version():
    """Return the installed `yt-dlp-ejs` version, or None if unavailable."""
    ver_path = os.path.join(config.VENDOR_PATH, "yt_dlp_ejs", "_version.py")
    if os.path.isfile(ver_path):
        try:
            with open(ver_path, "r", encoding="utf-8") as handle:
                text = handle.read()
            match = re.search(r"version\s*=\s*['\"]([^'\"]+)['\"]", text)
            if match:
                return match.group(1)
        except OSError:
            pass
    _vendor_on_path()
    try:
        import yt_dlp_ejs  # noqa: F401
        return getattr(yt_dlp_ejs, "version", None)
    except Exception:
        return None


def _have_certifi():
    _vendor_on_path()
    try:
        import certifi
        return bool(os.path.isfile(certifi.where()))
    except Exception:
        return False


def _install_pypi_package(
    pypi_url,
    pkg_name,
    exact_version=None,
    progress_cb=None,
    start_pct=0,
    end_pct=0,
    label="",
    cancel_cb=None,
):
    """Fetch and atomically unpack a pure-python wheel into vendor/<pkg_name>."""
    req = urllib.request.Request(
        pypi_url, headers={"User-Agent": http_util.USER_AGENT}
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        meta = json.loads(resp.read().decode("utf-8"))

    ver, wheel_url, expected_sha256, expected_size = _select_wheel(
        meta, exact_version=exact_version
    )
    if not wheel_url and exact_version:
        ver, wheel_url, expected_sha256, expected_size = _select_wheel(meta)
    if not wheel_url:
        raise RuntimeError("No compatible %s wheel found" % pkg_name)

    wheel_path = os.path.join(config.PROFILE_PATH, "%s.whl.tmp" % pkg_name)
    stage_dir = os.path.join(config.VENDOR_PATH, ".%s_stage" % pkg_name)
    target = os.path.join(config.VENDOR_PATH, pkg_name)
    backup = os.path.join(config.VENDOR_PATH, ".%s_backup" % pkg_name)

    try:
        http_util.download_to_file(
            wheel_url,
            wheel_path,
            timeout=TIMEOUT,
            expected_sha256=expected_sha256,
            expected_size=expected_size,
            progress_cb=progress_cb,
            start_pct=start_pct,
            end_pct=end_pct,
            label=label or ("Downloading %s %s" % (pkg_name, ver)),
            cancel_cb=cancel_cb,
        )
        if os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir)
        os.makedirs(stage_dir)
        prefix = pkg_name + "/"
        with zipfile.ZipFile(wheel_path) as archive:
            for name in archive.namelist():
                if name.startswith(prefix):
                    archive.extract(name, stage_dir)

        staged_pkg = os.path.join(stage_dir, pkg_name)
        if not os.path.isdir(staged_pkg):
            raise RuntimeError(
                "The %s wheel contained no %s package" % (pkg_name, pkg_name)
            )

        if os.path.isdir(backup):
            shutil.rmtree(backup)
        if os.path.isdir(target):
            os.replace(target, backup)
        os.replace(staged_pkg, target)
        importlib.invalidate_caches()
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        return ver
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


def _install_qjs(progress_cb=None, start_pct=0, end_pct=0, cancel_cb=None):
    """Download a static quickjs-ng binary into vendor/qjs/."""
    system = platform.system().lower()
    machine = platform.machine().lower()
    asset_name = QJS_ASSETS.get((system, machine))
    if not asset_name:
        return None

    request = urllib.request.Request(
        QJS_RELEASE_JSON,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": http_util.USER_AGENT,
        },
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:
        meta = json.loads(resp.read().decode("utf-8"))

    asset = None
    for item in meta.get("assets", []):
        if item.get("name") == asset_name:
            asset = item
            break
    if asset is None:
        raise RuntimeError(
            "No %s asset in latest quickjs-ng release" % asset_name
        )

    raw_digest = asset.get("digest")
    expected_sha256 = None
    if isinstance(raw_digest, str) and raw_digest.lower().startswith("sha256:"):
        expected_sha256 = raw_digest.split(":", 1)[1]

    bin_tmp = os.path.join(config.PROFILE_PATH, "qjs.bin.tmp")
    stage_dir = os.path.join(config.VENDOR_PATH, ".qjs_stage")
    target = _qjs_dir()
    backup = os.path.join(config.VENDOR_PATH, ".qjs_backup")
    exe_name = _qjs_exe_name(system == "windows")

    try:
        http_util.download_to_file(
            asset["browser_download_url"],
            bin_tmp,
            timeout=TIMEOUT,
            expected_sha256=expected_sha256,
            expected_size=asset.get("size") or 0,
            progress_cb=progress_cb,
            start_pct=start_pct,
            end_pct=end_pct,
            label="Downloading QuickJS runtime",
            cancel_cb=cancel_cb,
        )
        if os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir)
        os.makedirs(stage_dir)
        staged_bin = os.path.join(stage_dir, exe_name)
        shutil.copy2(bin_tmp, staged_bin)
        if os.name != "nt":
            os.chmod(
                staged_bin,
                stat.S_IRWXU
                | stat.S_IRGRP
                | stat.S_IXGRP
                | stat.S_IROTH
                | stat.S_IXOTH,
            )

        if os.path.isdir(backup):
            shutil.rmtree(backup)
        if os.path.isdir(target):
            os.replace(target, backup)
        os.replace(stage_dir, target)
        if os.path.isdir(backup):
            shutil.rmtree(backup)
        return meta.get("tag_name") or "latest"
    finally:
        if os.path.isfile(bin_tmp):
            try:
                os.remove(bin_tmp)
            except OSError:
                pass
        if os.path.isdir(stage_dir):
            shutil.rmtree(stage_dir, ignore_errors=True)
        if os.path.isdir(backup) and os.path.isdir(target):
            shutil.rmtree(backup, ignore_errors=True)


def ensure_companions(module=None):
    """Best-effort install missing certifi, yt-dlp-ejs, and QuickJS once."""
    global _COMPANIONS_CHECKED
    mod = module if module is not None else load()
    if mod is None:
        return None
    if _COMPANIONS_CHECKED:
        return mod

    mod_file = getattr(mod, "__file__", None)
    if not mod_file or not os.path.isfile(mod_file):
        return mod

    _COMPANIONS_CHECKED = True
    pkg_dir = os.path.dirname(os.path.abspath(mod_file))
    ejs_ver = _required_ejs_version(pkg_dir)
    if ejs_ver is None:
        return mod

    need_certifi = not _have_certifi()
    need_ejs = _installed_ejs_version() != ejs_ver
    platform_key = (platform.system().lower(), platform.machine().lower())
    need_qjs = (qjs_binary() is None) and (platform_key in QJS_ASSETS)

    if not (need_certifi or need_ejs or need_qjs):
        return mod

    config.ensure_dirs()
    reinstalled_py = False

    if need_certifi:
        try:
            ver = _install_pypi_package(CERTIFI_PYPI_JSON, "certifi")
            xbmc.log(
                "[trailergrabber] installed companion certifi %s" % ver,
                xbmc.LOGINFO,
            )
            reinstalled_py = True
        except Exception as exc:  # noqa: BLE001
            xbmc.log(
                "[trailergrabber] optional companion install skipped (certifi): %s"
                % exc,
                xbmc.LOGWARNING,
            )

    if need_ejs:
        try:
            ver = _install_pypi_package(
                EJS_PYPI_JSON, "yt_dlp_ejs", exact_version=ejs_ver
            )
            xbmc.log(
                "[trailergrabber] installed companion yt-dlp-ejs %s" % ver,
                xbmc.LOGINFO,
            )
            reinstalled_py = True
        except Exception as exc:  # noqa: BLE001
            xbmc.log(
                "[trailergrabber] optional companion install skipped (yt-dlp-ejs): %s"
                % exc,
                xbmc.LOGWARNING,
            )

    if need_qjs:
        try:
            tag = _install_qjs()
            if tag:
                xbmc.log(
                    "[trailergrabber] installed companion QuickJS %s" % tag,
                    xbmc.LOGINFO,
                )
        except Exception as exc:  # noqa: BLE001
            xbmc.log(
                "[trailergrabber] optional companion install skipped (qjs): %s"
                % exc,
                xbmc.LOGWARNING,
            )

    if reinstalled_py:
        _clear_modules(include_companions=True)
        mod = load() or mod
    return mod


def bootstrap(progress_cb=None, cancel_cb=None):
    """Download the latest compatible yt-dlp wheel (and companions) into vendor/.

    Returns (ok, message). Safe to re-run; it replaces the previous copy.
    """
    global _COMPANIONS_CHECKED
    _COMPANIONS_CHECKED = False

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

        version, wheel_url, expected_sha256, expected_size = _select_wheel(meta)
        if not wheel_url:
            return False, "No pure-python wheel found on PyPI"

        report(15, "Downloading yt-dlp %s" % version)
        http_util.download_to_file(
            wheel_url,
            wheel_path,
            timeout=TIMEOUT,
            expected_sha256=expected_sha256,
            expected_size=expected_size,
            progress_cb=progress_cb,
            start_pct=15,
            end_pct=55,
            label="Downloading yt-dlp %s" % version,
            cancel_cb=cancel_cb,
        )

        if cancelled():
            return False, "Cancelled"

        report(55, "Unpacking")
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

        ejs_ver = _required_ejs_version(staged_pkg)
        extras = []

        if ejs_ver is not None:
            for comp_name, installer in (
                (
                    "certifi",
                    lambda: _install_pypi_package(
                        CERTIFI_PYPI_JSON,
                        "certifi",
                        progress_cb=progress_cb,
                        start_pct=58,
                        end_pct=66,
                        label="Downloading certifi CA bundle",
                        cancel_cb=cancel_cb,
                    ),
                ),
                (
                    "yt-dlp-ejs",
                    lambda: _install_pypi_package(
                        EJS_PYPI_JSON,
                        "yt_dlp_ejs",
                        exact_version=ejs_ver,
                        progress_cb=progress_cb,
                        start_pct=66,
                        end_pct=75,
                        label="Downloading yt-dlp-ejs %s" % ejs_ver,
                        cancel_cb=cancel_cb,
                    ),
                ),
                (
                    "qjs",
                    lambda: _install_qjs(
                        progress_cb=progress_cb,
                        start_pct=75,
                        end_pct=92,
                        cancel_cb=cancel_cb,
                    ),
                ),
            ):
                if cancelled():
                    return False, "Cancelled"
                try:
                    installed = installer()
                    if comp_name == "yt-dlp-ejs" and installed:
                        extras.append("EJS %s" % installed)
                    elif comp_name == "qjs" and installed:
                        extras.append("QuickJS")
                except http_util.TransferCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    xbmc.log(
                        "[trailergrabber] optional companion install skipped (%s): %s"
                        % (comp_name, exc),
                        xbmc.LOGWARNING,
                    )
        elif not _have_certifi():
            try:
                _install_pypi_package(
                    CERTIFI_PYPI_JSON,
                    "certifi",
                    progress_cb=progress_cb,
                    start_pct=60,
                    end_pct=80,
                    label="Downloading certifi CA bundle",
                    cancel_cb=cancel_cb,
                )
            except http_util.TransferCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                xbmc.log(
                    "[trailergrabber] optional companion install skipped (certifi): %s"
                    % exc,
                    xbmc.LOGWARNING,
                )

        if os.path.isdir(backup):
            shutil.rmtree(backup)
        if os.path.isdir(target):
            os.replace(target, backup)
        os.replace(staged_pkg, target)

        report(95, "Verifying")
        # Drop any stale import so the fresh copy and companions are picked up.
        _clear_modules(include_companions=True)
        if load() is None:
            if os.path.isdir(target):
                shutil.rmtree(target)
            if os.path.isdir(backup):
                os.replace(backup, target)
                _clear_modules(include_companions=True)
            return False, "Unpacked, but yt_dlp still will not import"

        if os.path.isdir(backup):
            shutil.rmtree(backup)

        report(100, "Done")
        msg = "yt-dlp %s installed" % version
        if extras:
            msg += " (%s)" % ", ".join(extras)
        return True, msg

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

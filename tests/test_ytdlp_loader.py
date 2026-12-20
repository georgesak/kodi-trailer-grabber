"""Unit tests for resources.lib.ytdlp_loader atomic, verified bootstrap."""

import hashlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
import zipfile
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

from resources.lib import config, ytdlp_loader  # noqa: E402


class _FakeResponse:
    def __init__(self, data):
        self._buf = io.BytesIO(data)

    def read(self, size=-1):
        return self._buf.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestYtdlpLoader(unittest.TestCase):
    def setUp(self):
        STATE.reset()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.profile_patch = mock.patch.object(
            config, "PROFILE_PATH", self.tmpdir.name
        )
        self.vendor_patch = mock.patch.object(
            config, "VENDOR_PATH", os.path.join(self.tmpdir.name, "vendor")
        )
        self.profile_patch.start()
        self.vendor_patch.start()
        ytdlp_loader.reset_companion_check()
        self._clear_ytdlp_modules()

    def tearDown(self):
        ytdlp_loader.reset_companion_check()
        self._clear_ytdlp_modules()
        if config.VENDOR_PATH in sys.path:
            sys.path.remove(config.VENDOR_PATH)
        self.vendor_patch.stop()
        self.profile_patch.stop()
        self.tmpdir.cleanup()

    def _clear_ytdlp_modules(self):
        for name in list(sys.modules):
            if name == "yt_dlp" or name.startswith("yt_dlp.") or name == "yt_dlp_ejs" or name.startswith("yt_dlp_ejs."):
                del sys.modules[name]
            elif name == "certifi" or name.startswith("certifi."):
                mod = sys.modules.get(name)
                mod_file = getattr(mod, "__file__", None) or ""
                if mod_file.startswith(self.tmpdir.name):
                    del sys.modules[name]

    def _make_wheel_bytes(self, init_source='__version__ = "2026.01.01"\n', extra_files=None):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("yt_dlp/__init__.py", init_source)
            for rel, content in (extra_files or {}).items():
                archive.writestr(rel, content)
        return buf.getvalue()

    def _make_pkg_wheel(self, files):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            for rel, content in files.items():
                archive.writestr(rel, content)
        return buf.getvalue()

    def _meta_for(self, wheel_bytes, sha256=None):
        digest = sha256 or hashlib.sha256(wheel_bytes).hexdigest()
        return {
            "info": {"version": "2026.01.01"},
            "urls": [
                {
                    "filename": "yt_dlp-2026.01.01-py3-none-any.whl",
                    "url": "https://example.invalid/yt_dlp.whl",
                    "size": len(wheel_bytes),
                    "digests": {"sha256": digest},
                }
            ],
        }

    def test_bootstrap_success_with_valid_sha256(self):
        wheel_bytes = self._make_wheel_bytes()
        meta = self._meta_for(wheel_bytes)
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=[
                _FakeResponse(json.dumps(meta).encode("utf-8")),
                _FakeResponse(wheel_bytes),
            ],
        ):
            ok, message = ytdlp_loader.bootstrap()

        self.assertTrue(ok, message)
        self.assertEqual(ytdlp_loader.installed_version(), "2026.01.01")
        self.assertFalse(
            os.path.exists(os.path.join(config.PROFILE_PATH, "yt_dlp.whl.tmp"))
        )

    def test_bootstrap_sha256_mismatch_preserves_existing_and_cleans_tmp(self):
        pkg_dir = os.path.join(config.VENDOR_PATH, "yt_dlp")
        os.makedirs(pkg_dir)
        init_path = os.path.join(pkg_dir, "__init__.py")
        with open(init_path, "w", encoding="utf-8") as handle:
            handle.write('__version__ = "old"\n')

        wheel_bytes = self._make_wheel_bytes()
        meta = self._meta_for(wheel_bytes, sha256="0" * 64)
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=[
                _FakeResponse(json.dumps(meta).encode("utf-8")),
                _FakeResponse(wheel_bytes),
            ],
        ):
            ok, message = ytdlp_loader.bootstrap()

        self.assertFalse(ok)
        self.assertIn("SHA-256", message)
        with open(init_path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), '__version__ = "old"\n')
        self.assertFalse(
            os.path.exists(os.path.join(config.PROFILE_PATH, "yt_dlp.whl.tmp"))
        )

    def test_bootstrap_unimportable_wheel_rolls_back(self):
        pkg_dir = os.path.join(config.VENDOR_PATH, "yt_dlp")
        os.makedirs(pkg_dir)
        init_path = os.path.join(pkg_dir, "__init__.py")
        with open(init_path, "w", encoding="utf-8") as handle:
            handle.write('__version__ = "old"\n')

        bad_wheel = self._make_wheel_bytes("raise ImportError('broken')\n")
        meta = self._meta_for(bad_wheel)
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=[
                _FakeResponse(json.dumps(meta).encode("utf-8")),
                _FakeResponse(bad_wheel),
            ],
        ):
            ok, message = ytdlp_loader.bootstrap()

        self.assertFalse(ok)
        self.assertIn("will not import", message)
        with open(init_path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), '__version__ = "old"\n')
        self.assertEqual(ytdlp_loader.installed_version(), "old")

    def test_bootstrap_cancel_preserves_existing_and_cleans_tmp(self):
        pkg_dir = os.path.join(config.VENDOR_PATH, "yt_dlp")
        os.makedirs(pkg_dir)
        init_path = os.path.join(pkg_dir, "__init__.py")
        with open(init_path, "w", encoding="utf-8") as handle:
            handle.write('__version__ = "old"\n')

        with mock.patch("urllib.request.urlopen") as urlopen_mock:
            ok, message = ytdlp_loader.bootstrap(cancel_cb=lambda: True)

        self.assertFalse(ok)
        self.assertEqual(message, "Cancelled")
        urlopen_mock.assert_not_called()
        with open(init_path, "r", encoding="utf-8") as handle:
            self.assertEqual(handle.read(), '__version__ = "old"\n')
        self.assertFalse(
            os.path.exists(os.path.join(config.PROFILE_PATH, "yt_dlp.whl.tmp"))
        )

    def test_python_matches_and_select_wheel_fallback_for_older_python(self):
        self.assertTrue(ytdlp_loader._python_matches(">=3.11", (3, 12, 0)))
        self.assertFalse(ytdlp_loader._python_matches(">=3.11", (3, 10, 12)))
        self.assertTrue(ytdlp_loader._python_matches(">=3.8,<3.11", (3, 8, 15)))
        self.assertFalse(ytdlp_loader._python_matches(">=3.8,<3.11", (3, 11, 0)))
        self.assertTrue(ytdlp_loader._python_matches("==3.10.*", (3, 10, 9)))
        self.assertFalse(ytdlp_loader._python_matches("!=3.10.*", (3, 10, 9)))
        self.assertTrue(ytdlp_loader._python_matches("~=3.10.2", (3, 10, 5)))
        self.assertFalse(ytdlp_loader._python_matches("~=3.10.2", (3, 11, 0)))

        def whl(name, req_py, yanked=False):
            return {
                "filename": name,
                "url": "https://example.invalid/" + name,
                "size": 100,
                "digests": {"sha256": "a" * 64},
                "requires_python": req_py,
                "yanked": yanked,
            }

        meta = {
            "info": {"version": "2026.12.12", "requires_python": ">=3.11"},
            "urls": [whl("yt_dlp-2026.12.12-py3-none-any.whl", ">=3.11")],
            "releases": {
                "2026.12.12": [whl("yt_dlp-2026.12.12-py3-none-any.whl", ">=3.11")],
                "2026.12.13.dev0": [whl("yt_dlp-2026.12.13.dev0-py3-none-any.whl", ">=3.8")],
                "2026.10.25": [whl("yt_dlp-2026.10.25-py3-none-any.whl", ">=3.10", yanked=True)],
                "2026.10.21": [whl("yt_dlp-2026.10.21-py3-none-any.whl", ">=3.10")],
                "2024.10.22": [whl("yt_dlp-2024.10.22-py3-none-any.whl", ">=3.8")],
            },
        }
        ver312, url312, _, _ = ytdlp_loader._select_wheel(meta, py_version=(3, 12, 0))
        self.assertEqual(ver312, "2026.12.12")
        self.assertIn("2026.12.12", url312)

        ver310, url310, _, _ = ytdlp_loader._select_wheel(meta, py_version=(3, 10, 12))
        self.assertEqual(ver310, "2026.10.21")
        self.assertIn("2026.10.21", url310)

        ver38, url38, _, _ = ytdlp_loader._select_wheel(meta, py_version=(3, 8, 15))
        self.assertEqual(ver38, "2024.10.22")
        self.assertIn("2024.10.22", url38)

    def test_bootstrap_installs_ejs_certifi_and_qjs_when_jsc_vendor_info_present(self):
        ytdlp_bytes = self._make_wheel_bytes(
            '__version__ = "2026.12.12"\n',
            extra_files={
                "yt_dlp/extractor/youtube/jsc/_builtin/vendor/_info.py": "VERSION = '0.9.0'\n"
            },
        )
        certifi_bytes = self._make_pkg_wheel(
            {
                "certifi/__init__.py": "from .core import where\n",
                "certifi/core.py": (
                    "import os\n"
                    "def where():\n"
                    "    return os.path.join(os.path.dirname(__file__), 'cacert.pem')\n"
                ),
                "certifi/cacert.pem": "FAKE-CA\n",
            }
        )
        ejs_bytes = self._make_pkg_wheel(
            {
                "yt_dlp_ejs/__init__.py": "from ._version import version\n",
                "yt_dlp_ejs/_version.py": "version = '0.9.0'\n",
            }
        )
        qjs_bytes = b"fake-static-qjs-binary"

        def sha(b):
            return hashlib.sha256(b).hexdigest()

        ytdlp_meta = {
            "info": {"version": "2026.12.12", "requires_python": ">=3.11"},
            "urls": [
                {
                    "filename": "yt_dlp-2026.12.12-py3-none-any.whl",
                    "url": "https://example.invalid/yt_dlp.whl",
                    "size": len(ytdlp_bytes),
                    "digests": {"sha256": sha(ytdlp_bytes)},
                }
            ],
        }
        certifi_meta = {
            "info": {"version": "2026.11.20", "requires_python": ">=3.7"},
            "urls": [
                {
                    "filename": "certifi-2026.11.20-py3-none-any.whl",
                    "url": "https://example.invalid/certifi.whl",
                    "size": len(certifi_bytes),
                    "digests": {"sha256": sha(certifi_bytes)},
                }
            ],
        }
        ejs_meta = {
            "info": {"version": "0.9.0", "requires_python": ">=3.11"},
            "urls": [
                {
                    "filename": "yt_dlp_ejs-0.9.0-py3-none-any.whl",
                    "url": "https://example.invalid/ejs.whl",
                    "size": len(ejs_bytes),
                    "digests": {"sha256": sha(ejs_bytes)},
                }
            ],
            "releases": {
                "0.9.0": [
                    {
                        "filename": "yt_dlp_ejs-0.9.0-py3-none-any.whl",
                        "url": "https://example.invalid/ejs.whl",
                        "size": len(ejs_bytes),
                        "digests": {"sha256": sha(ejs_bytes)},
                        "requires_python": ">=3.11",
                    }
                ]
            },
        }
        qjs_meta = {
            "tag_name": "v0.18.0",
            "assets": [
                {
                    "name": "qjs-linux-x86_64",
                    "size": len(qjs_bytes),
                    "digest": "sha256:" + sha(qjs_bytes),
                    "browser_download_url": "https://example.invalid/qjs",
                }
            ],
        }
        responses = {
            ytdlp_loader.PYPI_JSON: json.dumps(ytdlp_meta).encode("utf-8"),
            "https://example.invalid/yt_dlp.whl": ytdlp_bytes,
            ytdlp_loader.CERTIFI_PYPI_JSON: json.dumps(certifi_meta).encode("utf-8"),
            "https://example.invalid/certifi.whl": certifi_bytes,
            ytdlp_loader.EJS_PYPI_JSON: json.dumps(ejs_meta).encode("utf-8"),
            "https://example.invalid/ejs.whl": ejs_bytes,
            ytdlp_loader.QJS_RELEASE_JSON: json.dumps(qjs_meta).encode("utf-8"),
            "https://example.invalid/qjs": qjs_bytes,
        }

        def fake_urlopen(req, timeout=30):
            url = req.full_url if hasattr(req, "full_url") else req
            return _FakeResponse(responses[url])

        with mock.patch("platform.system", return_value="Linux"), \
                mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            ok, message = ytdlp_loader.bootstrap()

        self.assertTrue(ok, message)
        self.assertEqual(message, "yt-dlp 2026.12.12 installed (EJS 0.9.0, QuickJS)")
        self.assertTrue(os.path.isfile(os.path.join(config.VENDOR_PATH, "certifi", "cacert.pem")))
        self.assertEqual(ytdlp_loader._installed_ejs_version(), "0.9.0")
        qjs_path = ytdlp_loader.qjs_binary()
        self.assertEqual(
            qjs_path,
            os.path.join(config.VENDOR_PATH, "qjs", ytdlp_loader._qjs_exe_name()),
        )
        self.assertTrue(os.path.isfile(qjs_path))
        self.assertEqual(ytdlp_loader.js_runtimes()["quickjs"], {"path": qjs_path})

    def test_ensure_companions_noop_on_mock_and_installs_missing_on_real_pkg(self):
        fake_mod = types.SimpleNamespace(YoutubeDL=object)
        with mock.patch("urllib.request.urlopen") as urlopen_mock:
            self.assertIs(ytdlp_loader.ensure_companions(fake_mod), fake_mod)
        urlopen_mock.assert_not_called()

        # Real yt_dlp package layout missing yt_dlp_ejs and qjs
        pkg_dir = os.path.join(config.VENDOR_PATH, "yt_dlp")
        info_dir = os.path.join(
            pkg_dir, "extractor", "youtube", "jsc", "_builtin", "vendor"
        )
        os.makedirs(info_dir)
        with open(os.path.join(pkg_dir, "__init__.py"), "w", encoding="utf-8") as handle:
            handle.write('__version__ = "2026.12.12"\n')
        with open(os.path.join(info_dir, "_info.py"), "w", encoding="utf-8") as handle:
            handle.write("VERSION = '0.9.0'\n")

        mod = ytdlp_loader.load()
        with mock.patch("platform.system", return_value="Linux"), \
                mock.patch("platform.machine", return_value="x86_64"), \
                mock.patch.object(ytdlp_loader, "_have_certifi", return_value=True), \
                mock.patch.object(ytdlp_loader, "qjs_binary", return_value=None), \
                mock.patch.object(
                    ytdlp_loader, "_install_pypi_package", return_value="0.9.0"
                ) as pypi_mock, \
                mock.patch.object(
                    ytdlp_loader, "_install_qjs", return_value="v0.18.0"
                ) as qjs_mock:
            ytdlp_loader.ensure_companions(mod)
            # Second call is guarded by _COMPANIONS_CHECKED
            ytdlp_loader.ensure_companions(mod)

        pypi_mock.assert_called_once_with(
            ytdlp_loader.EJS_PYPI_JSON, "yt_dlp_ejs", exact_version="0.9.0"
        )
        qjs_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()

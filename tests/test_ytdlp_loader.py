"""Unit tests for resources.lib.ytdlp_loader atomic, verified bootstrap."""

import hashlib
import io
import json
import os
import sys
import tempfile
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
        self._clear_ytdlp_modules()

    def tearDown(self):
        self._clear_ytdlp_modules()
        if config.VENDOR_PATH in sys.path:
            sys.path.remove(config.VENDOR_PATH)
        self.vendor_patch.stop()
        self.profile_patch.stop()
        self.tmpdir.cleanup()

    def _clear_ytdlp_modules(self):
        for name in list(sys.modules):
            if name == "yt_dlp" or name.startswith("yt_dlp."):
                del sys.modules[name]

    def _make_wheel_bytes(self, init_source='__version__ = "2026.01.01"\n'):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("yt_dlp/__init__.py", init_source)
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


if __name__ == "__main__":
    unittest.main()

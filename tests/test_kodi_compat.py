"""Unit tests for resources.lib.kodi_compat datetime.strptime workaround."""

import datetime
import unittest
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

from resources.lib import kodi_compat  # noqa: E402


class TestKodiCompat(unittest.TestCase):
    def setUp(self):
        STATE.reset()

    def test_patched_strptime_matches_stdlib(self):
        cases = (
            ("2026-09-19", "%Y-%m-%d"),
            ("2026-09-19T10:03:35Z", "%Y-%m-%dT%H:%M:%S%z"),
            ("2026-09-19T10:03:35+0200", "%Y-%m-%dT%H:%M:%S%z"),
            ("2026-09-19T10:03:35-0500", "%Y-%m-%dT%H:%M:%S%z"),
        )
        for text, fmt in cases:
            with self.subTest(text=text, fmt=fmt):
                expected = kodi_compat._real_datetime.strptime(text, fmt)
                actual = kodi_compat._PatchedDatetime.strptime(text, fmt)
                self.assertEqual(actual, expected)
                self.assertEqual(actual.tzinfo is None, expected.tzinfo is None)
                if expected.tzinfo is not None:
                    self.assertEqual(actual.utcoffset(), expected.utcoffset())

    def test_patched_strptime_raises_value_error_on_mismatch(self):
        with self.assertRaises(ValueError):
            kodi_compat._PatchedDatetime.strptime("not-a-date", "%Y-%m-%d")

    def test_apply_patches_broken_strptime_and_is_idempotent(self):
        original = datetime.datetime

        class BrokenDatetime(kodi_compat._real_datetime):
            @classmethod
            def strptime(cls, date_string, format):
                raise TypeError("'NoneType' object is not callable")

        try:
            with mock.patch.object(kodi_compat, "_real_datetime", BrokenDatetime):
                self.assertTrue(kodi_compat.apply())
                self.assertIs(datetime.datetime, kodi_compat._PatchedDatetime)
                self.assertFalse(kodi_compat.apply())
        finally:
            datetime.datetime = original


if __name__ == "__main__":
    unittest.main()

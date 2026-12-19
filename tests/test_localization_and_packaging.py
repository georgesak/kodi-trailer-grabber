"""Tests for Phase 5: localization integrity, v3.0.0 metadata, icon.png, and build.py."""

import ast
import hashlib
import os
import re
import struct
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest import mock

from tests import kodi_mocks

STATE = kodi_mocks.install_kodi_mocks()

import build  # noqa: E402
from resources.lib import config  # noqa: E402

REPO_ROOT = kodi_mocks.REPO_ROOT
ADDON_ROOT = kodi_mocks.ADDON_ROOT
PO_PATH = os.path.join(
    ADDON_ROOT, "resources", "language", "resource.language.en_gb", "strings.po"
)


def _parse_po(path):
    entries = {}
    duplicates = []
    current_id = None
    reading_msgid = False
    msgid_parts = []

    def flush():
        nonlocal current_id, reading_msgid, msgid_parts
        if current_id is not None:
            text = "".join(msgid_parts)
            if current_id in entries:
                duplicates.append(current_id)
            entries[current_id] = text
        current_id = None
        reading_msgid = False
        msgid_parts = []

    with open(path, "r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                flush()
                continue
            m_ctx = re.match(r'^msgctxt\s+"#(\d+)"$', line)
            if m_ctx:
                flush()
                current_id = int(m_ctx.group(1))
                continue
            m_id = re.match(r'^msgid\s+(".*")$', line)
            if m_id and current_id is not None:
                reading_msgid = True
                msgid_parts = [ast.literal_eval(m_id.group(1))]
                continue
            if line.startswith("msgstr"):
                reading_msgid = False
                continue
            if reading_msgid and line.startswith('"') and line.endswith('"'):
                msgid_parts.append(ast.literal_eval(line))
    flush()
    return entries, duplicates


class TestLocalizationAndPackaging(unittest.TestCase):
    def test_strings_po_has_no_duplicates_and_covers_settings_and_code(self):
        entries, duplicates = _parse_po(PO_PATH)
        self.assertEqual(duplicates, [], "Duplicate msgctxt IDs in strings.po")

        # Every numeric label/help/heading in settings.xml must exist in strings.po
        settings_root = ET.parse(
            os.path.join(ADDON_ROOT, "resources", "settings.xml")
        ).getroot()
        for elem in settings_root.iter():
            for attr in ("label", "help"):
                val = elem.attrib.get(attr, "")
                if val.isdigit():
                    self.assertIn(int(val), entries, "Missing #%s in strings.po" % val)
            if elem.tag == "heading" and elem.text and elem.text.strip().isdigit():
                sid = int(elem.text.strip())
                self.assertIn(sid, entries, "Missing heading #%s in strings.po" % sid)

        # Every tr(ID, FALLBACK) / config.tr(ID, FALLBACK) call must match strings.po
        checked = 0
        for py_path in (
            os.path.join(ADDON_ROOT, "addon.py"),
            os.path.join(ADDON_ROOT, "resources", "lib", "genres.py"),
        ):
            with open(py_path, "r", encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), filename=py_path)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                is_tr = (
                    (isinstance(node.func, ast.Name) and node.func.id == "tr")
                    or (
                        isinstance(node.func, ast.Attribute)
                        and node.func.attr == "tr"
                    )
                )
                if not is_tr:
                    continue
                self.assertEqual(len(node.args), 2, "Expected tr(id, fallback)")
                sid_node, fb_node = node.args
                self.assertIsInstance(sid_node, ast.Constant)
                self.assertIsInstance(sid_node.value, int)
                self.assertIsInstance(fb_node, ast.Constant)
                self.assertIsInstance(fb_node.value, str)
                sid = sid_node.value
                self.assertIn(sid, entries, "Missing #%d referenced in %s" % (sid, py_path))
                self.assertEqual(
                    entries[sid],
                    fb_node.value,
                    "Mismatch for #%d in %s" % (sid, py_path),
                )
                checked += 1
        self.assertGreater(checked, 50)

    def test_config_tr_uses_localized_text_or_fallback(self):
        with mock.patch.object(config.ADDON, "getLocalizedString", return_value="Localized"):
            self.assertEqual(config.tr(32001, "Fallback"), "Localized")
        with mock.patch.object(config.ADDON, "getLocalizedString", return_value=""):
            self.assertEqual(config.tr(32001, "Fallback"), "Fallback")

    def test_addon_xml_v3_metadata_and_rgb_icon(self):
        root = ET.parse(os.path.join(ADDON_ROOT, "addon.xml")).getroot()
        self.assertEqual(root.attrib["version"], "3.0.0")
        py_req = root.find("./requires/import[@addon='xbmc.python']")
        self.assertIsNotNone(py_req)
        self.assertEqual(py_req.attrib["version"], "3.0.1")
        meta = root.find("./extension[@point='xbmc.addon.metadata']")
        self.assertIsNotNone(meta)
        for tag in ("website", "source", "news"):
            el = meta.find(tag)
            self.assertIsNotNone(el, "Missing <%s> in addon.xml" % tag)
            self.assertTrue((el.text or "").strip())

        icon_path = os.path.join(ADDON_ROOT, "resources", "icon.png")
        with open(icon_path, "rb") as handle:
            data = handle.read(33)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(data[12:16], b"IHDR")
        width, height, bit_depth, color_type = struct.unpack(">IIBB", data[16:26])
        self.assertEqual((width, height, bit_depth, color_type), (512, 512, 8, 2))

    def test_repo_hygiene_and_build_py_archive(self):
        self.assertFalse(os.path.exists(os.path.join(ADDON_ROOT, "README.md")))
        self.assertTrue(os.path.isfile(os.path.join(REPO_ROOT, "README.md")))
        self.assertTrue(os.path.isfile(os.path.join(REPO_ROOT, "LICENSE")))
        self.assertTrue(os.path.isfile(os.path.join(REPO_ROOT, ".gitignore")))

        with tempfile.TemporaryDirectory() as tmpdir:
            zip_path = build.build_addon(out_dir=tmpdir, skip_syntax_check=True)
            self.assertEqual(
                os.path.basename(zip_path),
                "plugin.video.trailergrabber-3.0.0.zip",
            )
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = zf.namelist()
            self.assertIn("plugin.video.trailergrabber/addon.xml", names)
            self.assertIn("plugin.video.trailergrabber/README.md", names)
            self.assertIn("plugin.video.trailergrabber/LICENSE", names)
            for name in names:
                self.assertTrue(name.startswith("plugin.video.trailergrabber/"))
                self.assertNotIn("\\", name)
                self.assertNotIn("__pycache__", name)
                self.assertFalse(name.endswith(".pyc"))
                self.assertNotIn("/tests/", name)

    def test_build_repo_generates_valid_kodi_repository_tree(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            result = build.build_repo(out_dir=tmpdir, skip_syntax_check=True)
            pages_dir = result["pages_dir"]
            self.assertEqual(
                os.path.basename(result["plugin_zip"]),
                "plugin.video.trailergrabber-3.0.0.zip",
            )
            self.assertEqual(
                os.path.basename(result["repo_zip"]),
                "repository.trailergrabber-1.0.0.zip",
            )
            for rel in (
                ".nojekyll",
                "addons.xml",
                "addons.xml.md5",
                "index.html",
                "repository.trailergrabber-1.0.0.zip",
                "plugin.video.trailergrabber/plugin.video.trailergrabber-3.0.0.zip",
                "plugin.video.trailergrabber/plugin.video.trailergrabber-3.0.0.zip.md5",
                "plugin.video.trailergrabber/addon.xml",
                "plugin.video.trailergrabber/resources/icon.png",
                "plugin.video.trailergrabber/resources/fanart.jpg",
                "repository.trailergrabber/repository.trailergrabber-1.0.0.zip",
                "repository.trailergrabber/repository.trailergrabber-1.0.0.zip.md5",
                "repository.trailergrabber/addon.xml",
                "repository.trailergrabber/resources/icon.png",
            ):
                self.assertTrue(
                    os.path.isfile(os.path.join(pages_dir, rel)),
                    "Missing %s in generated Kodi repository site" % rel,
                )

            addons_xml_path = os.path.join(pages_dir, "addons.xml")
            addons_root = ET.parse(addons_xml_path).getroot()
            versions = {
                el.attrib["id"]: el.attrib["version"]
                for el in addons_root.findall("addon")
            }
            self.assertEqual(
                versions,
                {
                    "plugin.video.trailergrabber": "3.0.0",
                    "repository.trailergrabber": "1.0.0",
                },
            )
            with open(addons_xml_path, "rb") as handle:
                expected_md5 = hashlib.md5(handle.read()).hexdigest()
            with open(
                os.path.join(pages_dir, "addons.xml.md5"), "r", encoding="utf-8"
            ) as handle:
                self.assertEqual(handle.read().strip(), expected_md5)

            with open(
                os.path.join(pages_dir, "index.html"), "r", encoding="utf-8"
            ) as handle:
                html = handle.read()
            self.assertTrue(html.startswith("<!DOCTYPE html>"))
            anchors = re.findall(r"<a\s+[^>]*>.*?</a>", html, flags=re.DOTALL)
            self.assertEqual(
                anchors,
                [
                    '<a href="repository.trailergrabber-1.0.0.zip">'
                    "repository.trailergrabber-1.0.0.zip</a>"
                ],
            )


if __name__ == "__main__":
    unittest.main()

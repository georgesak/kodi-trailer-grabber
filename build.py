#!/usr/bin/env python3
"""Cross-platform stdlib packager for Kodi Trailer Grabber."""

import argparse
import fnmatch
import os
import py_compile
import shutil
import xml.etree.ElementTree as ET
import zipfile

EXCLUDE_DIRS = {
    "__pycache__",
    ".git",
    ".github",
    ".svn",
    ".vs",
    ".vscode",
    ".idea",
    "dist",
    "build",
    "test",
    "tests",
}

EXCLUDE_PATTERNS = (
    "build.ps1",
    "build.bat",
    "build.py",
    "*.pyc",
    "*.pyo",
    "*.zip",
    ".gitignore",
    ".gitattributes",
    "Thumbs.db",
    ".DS_Store",
    "*.bak",
    "*.orig",
    "*~",
)


def _find_addon_root(start):
    if os.path.isfile(os.path.join(start, "addon.xml")):
        return os.path.abspath(start)
    found = []
    for name in sorted(os.listdir(start)):
        candidate = os.path.join(start, name)
        if os.path.isdir(candidate) and os.path.isfile(
            os.path.join(candidate, "addon.xml")
        ):
            found.append(os.path.abspath(candidate))
    if len(found) == 1:
        return found[0]
    if len(found) > 1:
        names = ", ".join(os.path.basename(p) for p in found)
        raise RuntimeError(
            "Found %d add-ons under '%s' (%s). Pass --source to pick one."
            % (len(found), start, names)
        )
    raise RuntimeError(
        "No addon.xml found in '%s' or directly beneath it." % start
    )


def _is_excluded(rel_posix):
    parts = rel_posix.split("/")
    if any(part in EXCLUDE_DIRS for part in parts[:-1]):
        return True
    name = parts[-1]
    return any(fnmatch.fnmatch(name, pat) for pat in EXCLUDE_PATTERNS)


def _remove_pycache(root):
    for dirpath, dirnames, _filenames in os.walk(root):
        if "__pycache__" in dirnames:
            shutil.rmtree(os.path.join(dirpath, "__pycache__"), ignore_errors=True)
            dirnames.remove("__pycache__")


def build_addon(source=None, out_dir=None, clean=False, skip_syntax_check=False):
    repo_root = os.path.dirname(os.path.abspath(__file__))
    if source:
        source_root = os.path.abspath(source)
        if not os.path.isfile(os.path.join(source_root, "addon.xml")):
            raise RuntimeError(
                "No addon.xml found in '%s'." % source_root
            )
    else:
        source_root = _find_addon_root(repo_root)

    addon_xml_path = os.path.join(source_root, "addon.xml")
    addon_tree = ET.parse(addon_xml_path)
    addon_el = addon_tree.getroot()
    addon_id = (addon_el.attrib.get("id") or "").strip()
    addon_version = (addon_el.attrib.get("version") or "").strip()
    addon_name = (addon_el.attrib.get("name") or "").strip()
    if not addon_id or not addon_version:
        raise RuntimeError("addon.xml must define id and version attributes.")

    settings_xml_path = os.path.join(source_root, "resources", "settings.xml")
    if os.path.isfile(settings_xml_path):
        ET.parse(settings_xml_path)

    print("==> %s (%s) version %s" % (addon_name, addon_id, addon_version))

    if not skip_syntax_check:
        py_files = []
        for dirpath, dirnames, filenames in os.walk(source_root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
            for filename in sorted(filenames):
                if filename.endswith(".py"):
                    py_files.append(os.path.join(dirpath, filename))
        for py_file in py_files:
            py_compile.compile(py_file, doraise=True)
        print("    %d Python file(s) compiled cleanly" % len(py_files))

    _remove_pycache(source_root)

    entries = []
    seen_entry_names = set()
    for dirpath, dirnames, filenames in os.walk(source_root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for filename in sorted(filenames):
            full_path = os.path.join(dirpath, filename)
            rel_posix = os.path.relpath(full_path, source_root).replace(
                os.sep, "/"
            )
            if _is_excluded(rel_posix):
                continue
            entry_name = "%s/%s" % (addon_id, rel_posix)
            entries.append((full_path, entry_name))
            seen_entry_names.add(entry_name)

    parent_root = os.path.dirname(source_root)
    for extra in ("README.md", "LICENSE"):
        extra_path = os.path.join(parent_root, extra)
        extra_entry = "%s/%s" % (addon_id, extra)
        if os.path.isfile(extra_path) and extra_entry not in seen_entry_names:
            entries.append((extra_path, extra_entry))
            seen_entry_names.add(extra_entry)

    if "%s/addon.xml" % addon_id not in seen_entry_names:
        raise RuntimeError("addon.xml missing from package entries.")

    entries.sort(key=lambda item: item[1])

    target_dir = os.path.abspath(out_dir or os.path.join(repo_root, "dist"))
    if clean and os.path.isdir(target_dir):
        shutil.rmtree(target_dir)
    os.makedirs(target_dir, exist_ok=True)

    zip_path = os.path.join(target_dir, "%s-%s.zip" % (addon_id, addon_version))
    if os.path.exists(zip_path):
        os.remove(zip_path)

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for full_path, entry_name in entries:
            zf.write(full_path, arcname=entry_name)

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        bad = [
            n for n in names if not n.startswith(addon_id + "/") or "\\" in n
        ]
        if bad:
            raise RuntimeError("Malformed zip entries: %s" % ", ".join(bad))
        if "%s/addon.xml" % addon_id not in names:
            raise RuntimeError("%s/addon.xml missing from archive." % addon_id)

    size_kb = os.path.getsize(zip_path) / 1024.0
    print(
        "Built %s (%d entries, %.1f KB)"
        % (os.path.basename(zip_path), len(entries), size_kb)
    )
    print("  %s" % zip_path)
    return zip_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Folder holding addon.xml")
    parser.add_argument("--out-dir", help="Output directory (default: dist)")
    parser.add_argument(
        "--clean", action="store_true", help="Empty output directory first"
    )
    parser.add_argument(
        "--skip-syntax-check",
        action="store_true",
        help="Skip py_compile syntax verification",
    )
    args = parser.parse_args()
    build_addon(
        source=args.source,
        out_dir=args.out_dir,
        clean=args.clean,
        skip_syntax_check=args.skip_syntax_check,
    )


if __name__ == "__main__":
    main()

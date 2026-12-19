#!/usr/bin/env python3
"""Cross-platform stdlib packager for Kodi Trailer Grabber."""

import argparse
import fnmatch
import hashlib
import os
import py_compile
import re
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
    "repository",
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
    is_top_level = os.path.abspath(parent_root) == os.path.abspath(repo_root)
    for extra in ("README.md", "LICENSE"):
        extra_entry = "%s/%s" % (addon_id, extra)
        if extra_entry in seen_entry_names:
            continue
        extra_path = os.path.join(parent_root, extra)
        if not os.path.isfile(extra_path) and extra == "LICENSE":
            extra_path = os.path.join(repo_root, extra)
        if not os.path.isfile(extra_path):
            continue
        if extra == "README.md" and not is_top_level:
            continue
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


def _md5_hex(path):
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_repo(out_dir=None, site_dir=None, clean=False, skip_syntax_check=False):
    """Build both add-on zips and a GitHub Pages Kodi repository tree."""
    repo_root = os.path.dirname(os.path.abspath(__file__))
    target_dir = os.path.abspath(out_dir or os.path.join(repo_root, "dist"))
    pages_dir = os.path.abspath(site_dir or os.path.join(target_dir, "gh-pages"))

    plugin_source = _find_addon_root(repo_root)
    repo_source = os.path.join(
        repo_root, "repository", "repository.trailergrabber"
    )
    if not os.path.isfile(os.path.join(repo_source, "addon.xml")):
        raise RuntimeError(
            "Repository add-on not found at '%s'." % repo_source
        )

    plugin_zip = build_addon(
        source=plugin_source,
        out_dir=target_dir,
        clean=clean,
        skip_syntax_check=skip_syntax_check,
    )
    repo_zip = build_addon(
        source=repo_source,
        out_dir=target_dir,
        clean=False,
        skip_syntax_check=skip_syntax_check,
    )

    if os.path.isdir(pages_dir):
        shutil.rmtree(pages_dir)
    os.makedirs(pages_dir, exist_ok=True)

    with open(os.path.join(pages_dir, ".nojekyll"), "wb"):
        pass

    xml_bodies = []
    for addon_dir, zip_path in (
        (plugin_source, plugin_zip),
        (repo_source, repo_zip),
    ):
        addon_xml_path = os.path.join(addon_dir, "addon.xml")
        addon_root = ET.parse(addon_xml_path).getroot()
        addon_id = addon_root.attrib["id"].strip()

        dest_addon_dir = os.path.join(pages_dir, addon_id)
        os.makedirs(dest_addon_dir, exist_ok=True)

        zip_name = os.path.basename(zip_path)
        dest_zip = os.path.join(dest_addon_dir, zip_name)
        shutil.copy2(zip_path, dest_zip)
        with open(dest_zip + ".md5", "w", encoding="utf-8") as handle:
            handle.write(_md5_hex(dest_zip))

        shutil.copy2(addon_xml_path, os.path.join(dest_addon_dir, "addon.xml"))

        assets_el = addon_root.find(
            "./extension[@point='xbmc.addon.metadata']/assets"
        )
        if assets_el is not None:
            for asset in assets_el:
                rel_asset = (asset.text or "").strip().replace("\\", "/")
                if not rel_asset:
                    continue
                src_asset = os.path.join(
                    addon_dir, *rel_asset.split("/")
                )
                if os.path.isfile(src_asset):
                    dst_asset = os.path.join(
                        dest_addon_dir, *rel_asset.split("/")
                    )
                    os.makedirs(os.path.dirname(dst_asset), exist_ok=True)
                    shutil.copy2(src_asset, dst_asset)

        with open(addon_xml_path, "r", encoding="utf-8") as handle:
            raw_xml = handle.read().strip()
        body = re.sub(r"^<\?xml[^?]*\?>\s*", "", raw_xml)
        xml_bodies.append(body)

    repo_zip_name = os.path.basename(repo_zip)
    shutil.copy2(repo_zip, os.path.join(pages_dir, repo_zip_name))

    addons_xml_text = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        "<addons>\n"
        + "\n".join(xml_bodies)
        + "\n</addons>\n"
    )
    addons_xml_bytes = addons_xml_text.encode("utf-8")
    ET.fromstring(addons_xml_bytes)

    with open(os.path.join(pages_dir, "addons.xml"), "wb") as handle:
        handle.write(addons_xml_bytes)
    with open(
        os.path.join(pages_dir, "addons.xml.md5"), "w", encoding="utf-8"
    ) as handle:
        handle.write(hashlib.md5(addons_xml_bytes).hexdigest())

    index_html = (
        "<!DOCTYPE html>\n"
        "<html>\n"
        "<head>\n"
        '  <meta charset="utf-8">\n'
        "  <title>Kodi Trailer Grabber Repository</title>\n"
        "</head>\n"
        "<body>\n"
        "  <h1>Kodi Trailer Grabber Repository</h1>\n"
        "  <ul>\n"
        '    <li><a href="%(zip)s">%(zip)s</a></li>\n'
        "  </ul>\n"
        "  <p>Add this URL as a source in Kodi File Manager, then install "
        "the repository zip above to receive automatic updates for Trailer "
        "Grabber.</p>\n"
        "</body>\n"
        "</html>\n" % {"zip": repo_zip_name}
    )
    with open(
        os.path.join(pages_dir, "index.html"), "w", encoding="utf-8"
    ) as handle:
        handle.write(index_html)

    print("Built Kodi repository site at %s" % pages_dir)
    return {
        "plugin_zip": plugin_zip,
        "repo_zip": repo_zip,
        "pages_dir": pages_dir,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="Folder holding addon.xml")
    parser.add_argument("--out-dir", help="Output directory (default: dist)")
    parser.add_argument(
        "--site-dir",
        help="GitHub Pages output directory when using --repo "
        "(default: <out-dir>/gh-pages)",
    )
    parser.add_argument(
        "--repo",
        action="store_true",
        help="Build both add-on zips and the GitHub Pages Kodi repository",
    )
    parser.add_argument(
        "--clean", action="store_true", help="Empty output directory first"
    )
    parser.add_argument(
        "--skip-syntax-check",
        action="store_true",
        help="Skip py_compile syntax verification",
    )
    args = parser.parse_args()
    if args.repo:
        build_repo(
            out_dir=args.out_dir,
            site_dir=args.site_dir,
            clean=args.clean,
            skip_syntax_check=args.skip_syntax_check,
        )
    else:
        build_addon(
            source=args.source,
            out_dir=args.out_dir,
            clean=args.clean,
            skip_syntax_check=args.skip_syntax_check,
        )


if __name__ == "__main__":
    main()

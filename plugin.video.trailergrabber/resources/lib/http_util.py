"""Shared HTTP download helper with progress reporting, cancellation, and SHA-256."""

import hashlib
import os
import urllib.request

USER_AGENT = "Kodi-Trailer-Grabber/3.0.0"
CHUNK_SIZE = 64 * 1024


class TransferCancelled(Exception):
    pass


def download_to_file(
    url,
    dest_path,
    timeout=30,
    expected_sha256=None,
    expected_size=0,
    progress_cb=None,
    start_pct=10,
    end_pct=70,
    label="Downloading",
    cancel_cb=None,
):
    """Stream `url` into `dest_path`, optionally checking SHA-256 and cancellation."""
    if cancel_cb and cancel_cb():
        raise TransferCancelled("Cancelled")

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    hasher = hashlib.sha256()
    downloaded = 0
    last_pct = -1

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            headers = getattr(resp, "headers", None)
            total = 0
            if headers is not None:
                raw_len = headers.get("Content-Length")
                if raw_len:
                    try:
                        total = int(raw_len)
                    except (TypeError, ValueError):
                        total = 0
            if not total:
                total = expected_size or 0

            with open(dest_path, "wb") as handle:
                while True:
                    if cancel_cb and cancel_cb():
                        raise TransferCancelled("Cancelled")
                    chunk = resp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    hasher.update(chunk)
                    downloaded += len(chunk)
                    if progress_cb and total > 0:
                        span = end_pct - start_pct
                        pct = start_pct + int((downloaded / total) * span)
                        pct = max(start_pct, min(end_pct, pct))
                        if pct != last_pct:
                            last_pct = pct
                            progress_cb(pct, label)
    except Exception:
        if os.path.isfile(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        raise

    if expected_sha256:
        expected = expected_sha256.strip().lower()
        if expected.startswith("sha256:"):
            expected = expected.split(":", 1)[1]
        actual = hasher.hexdigest().lower()
        if actual != expected:
            if os.path.isfile(dest_path):
                try:
                    os.remove(dest_path)
                except OSError:
                    pass
            raise ValueError("SHA-256 checksum mismatch for downloaded archive")

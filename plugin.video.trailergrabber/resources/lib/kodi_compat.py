"""Work around datetime.strptime being unusable inside Kodi.

CPython's C implementation of datetime.strptime imports the _strptime module
once and caches it in a C-level static. Kodi builds a fresh Python interpreter
for every add-on invocation and finalises the previous one, but that static
outlives the teardown and keeps pointing at the finalised module, whose
globals have been cleared. Every later call therefore invokes None:

    TypeError: 'NoneType' object is not callable

It fails on the very first call in the interpreter, and reloading _strptime
does not help - the stale reference is a C static, unreachable from Python.
time.strptime does not go through that path and works normally, so we route
datetime.strptime through it instead.

yt-dlp reaches strptime as `dt.datetime.strptime`, a dynamic attribute lookup
on the datetime module (all 26 of its modules use `import datetime as dt`, none
use `from datetime import datetime`), so replacing the module's `datetime`
attribute is enough to cover every call site.
"""

import datetime
import time

import xbmc

_real_datetime = datetime.datetime


class _PatchedDatetime(_real_datetime):
    """datetime.datetime with a strptime that works under Kodi."""

    @classmethod
    def strptime(cls, date_string, format):
        # time.strptime raises ValueError on a mismatch just as
        # datetime.strptime does, which is what callers expect to catch.
        parsed = time.strptime(date_string, format)
        tz = None
        gmtoff = getattr(parsed, "tm_gmtoff", None)
        if gmtoff is not None:
            delta = datetime.timedelta(seconds=gmtoff)
            zone = getattr(parsed, "tm_zone", None)
            tz = (
                datetime.timezone(delta, zone)
                if zone
                else datetime.timezone(delta)
            )
        return cls(*parsed[0:6], 0, tz)


def apply():
    """Patch datetime.strptime if this interpreter has the broken one.

    Idempotent, and a no-op where strptime works (desktop Kodi builds, the
    standalone interpreter), so the stock implementation stays in use
    wherever it is healthy. Returns True if the patch was applied.
    """
    if datetime.datetime is _PatchedDatetime:
        return False

    try:
        _real_datetime.strptime("2001-01-01", "%Y-%m-%d")
    except TypeError:
        datetime.datetime = _PatchedDatetime
        xbmc.log(
            "[trailergrabber] patched datetime.strptime (Kodi's is broken)",
            xbmc.LOGINFO,
        )
        return True

    return False

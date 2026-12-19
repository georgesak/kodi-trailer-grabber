"""Lightweight Kodi module stubs for running unit tests outside Kodi."""

import os
import sys
import tempfile
import types

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADDON_ROOT = os.path.join(REPO_ROOT, "plugin.video.trailergrabber")

_DEFAULT_PROFILE = tempfile.mkdtemp(prefix="trailergrabber_test_profile_")


class State:
    def __init__(self):
        self.reset()

    def reset(self):
        self.settings = {}
        self.addon_info = {
            "id": "plugin.video.trailergrabber",
            "name": "Trailer Grabber",
            "path": ADDON_ROOT,
            "profile": _DEFAULT_PROFILE,
        }
        self.logs = []
        self.notifications = []
        self.ok_dialogs = []
        self.yesno_response = True
        self.textviewer_dialogs = []
        self.select_responses = []
        self.contextmenu_response = -1
        self.progress_canceled = False
        self.progress_updates = []
        self.end_of_directory_calls = []
        self.directory_items = []
        self.executed_builtins = []
        self.played = []
        self.cond_visibility = {}
        self.abort_requested = False
        self.wait_calls = []
        self.input_responses = []
        self.numeric_responses = []


STATE = State()


class _FakeInfoTagVideo:
    def __init__(self):
        self.data = {}

    def setTitle(self, value):
        self.data["title"] = value

    def setPlot(self, value):
        self.data["plot"] = value

    def setGenres(self, value):
        self.data["genres"] = value

    def setRating(self, value):
        self.data["rating"] = value

    def setYear(self, value):
        self.data["year"] = value

    def setPremiered(self, value):
        self.data["premiered"] = value

    def setMediaType(self, value):
        self.data["mediatype"] = value


class _FakeListItem:
    def __init__(self, label="", label2="", path="", offscreen=False):
        self.label = label
        self.label2 = label2
        self.path = path
        self.offscreen = offscreen
        self.art = {}
        self.context_menu = []
        self._info = _FakeInfoTagVideo()

    def setArt(self, art):
        self.art.update(art)

    def getVideoInfoTag(self):
        return self._info

    def addContextMenuItems(self, items):
        self.context_menu.extend(items)


class _FakeDialog:
    def notification(self, heading, message, icon="info", time_ms=5000):
        STATE.notifications.append((heading, message, icon, time_ms))

    def ok(self, heading, message):
        STATE.ok_dialogs.append((heading, message))
        return True

    def yesno(self, heading, message):
        return STATE.yesno_response

    def textviewer(self, heading, text):
        STATE.textviewer_dialogs.append((heading, text))

    def select(self, heading, items):
        if STATE.select_responses:
            return STATE.select_responses.pop(0)
        return -1

    def multiselect(self, heading, items, preselect=None):
        return None

    def contextmenu(self, items):
        return STATE.contextmenu_response

    def input(self, heading, defaultt="", *args, **kwargs):
        if STATE.input_responses:
            return STATE.input_responses.pop(0)
        return ""

    def numeric(self, dlg_type, heading, defaultt="", *args, **kwargs):
        if STATE.numeric_responses:
            return STATE.numeric_responses.pop(0)
        return ""


class _FakeDialogProgress:
    def __init__(self):
        self.closed = False

    def create(self, heading, message=""):
        STATE.progress_updates.append(("create", heading, message))

    def update(self, percent, message=""):
        STATE.progress_updates.append(("update", percent, message))

    def iscanceled(self):
        return STATE.progress_canceled

    def close(self):
        self.closed = True


class _FakePlayer:
    def play(self, item="", listitem=None):
        STATE.played.append((item, listitem))


class _FakeMonitor:
    def waitForAbort(self, seconds=0):
        STATE.wait_calls.append(seconds)
        return STATE.abort_requested

    def abortRequested(self):
        return STATE.abort_requested


class _FakeAddon:
    def __init__(self, addon_id=None):
        self._id = addon_id

    def getAddonInfo(self, key):
        return STATE.addon_info.get(key, "")

    def getSetting(self, key):
        return STATE.settings.get(key, "")

    def setSetting(self, key, value):
        STATE.settings[key] = str(value)

    def getLocalizedString(self, string_id):
        return ""

    def openSettings(self):
        pass


def install_kodi_mocks():
    if ADDON_ROOT not in sys.path:
        sys.path.insert(0, ADDON_ROOT)

    if "xbmc" not in sys.modules:
        xbmc = types.ModuleType("xbmc")
        xbmc.LOGDEBUG = 0
        xbmc.LOGINFO = 1
        xbmc.LOGWARNING = 2
        xbmc.LOGERROR = 3
        xbmc.log = lambda msg, level=1: STATE.logs.append((level, msg))
        xbmc.executebuiltin = lambda cmd: STATE.executed_builtins.append(cmd)
        xbmc.getCondVisibility = lambda cond: STATE.cond_visibility.get(cond, False)
        xbmc.Player = _FakePlayer
        xbmc.Monitor = _FakeMonitor
        sys.modules["xbmc"] = xbmc

    if "xbmcgui" not in sys.modules:
        xbmcgui = types.ModuleType("xbmcgui")
        xbmcgui.NOTIFICATION_INFO = "info"
        xbmcgui.NOTIFICATION_WARNING = "warning"
        xbmcgui.NOTIFICATION_ERROR = "error"
        xbmcgui.INPUT_ALPHANUM = 0
        xbmcgui.INPUT_NUMERIC = 1
        xbmcgui.ListItem = _FakeListItem
        xbmcgui.Dialog = _FakeDialog
        xbmcgui.DialogProgress = _FakeDialogProgress
        sys.modules["xbmcgui"] = xbmcgui

    if "xbmcplugin" not in sys.modules:
        xbmcplugin = types.ModuleType("xbmcplugin")
        xbmcplugin.SORT_METHOD_NONE = 0
        xbmcplugin.setPluginCategory = lambda handle, category: None
        xbmcplugin.setContent = lambda handle, content: None
        xbmcplugin.addSortMethod = lambda handle, method: None
        xbmcplugin.addDirectoryItem = (
            lambda handle, url, item, isFolder=False: (
                STATE.directory_items.append((handle, url, item, isFolder))
                or True
            )
        )
        xbmcplugin.endOfDirectory = (
            lambda handle, succeeded=True, cacheToDisc=True: (
                STATE.end_of_directory_calls.append(
                    (handle, succeeded, cacheToDisc)
                )
            )
        )
        sys.modules["xbmcplugin"] = xbmcplugin

    if "xbmcaddon" not in sys.modules:
        xbmcaddon = types.ModuleType("xbmcaddon")
        xbmcaddon.Addon = _FakeAddon
        sys.modules["xbmcaddon"] = xbmcaddon

    if "xbmcvfs" not in sys.modules:
        xbmcvfs = types.ModuleType("xbmcvfs")
        xbmcvfs.translatePath = lambda path: path
        sys.modules["xbmcvfs"] = xbmcvfs

    return STATE

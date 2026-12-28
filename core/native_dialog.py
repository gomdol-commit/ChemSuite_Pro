"""Dependency-free native file/folder dialogs for Windows.

Last-resort fallback when pywebview's dialog is unavailable and tkinter is not
bundled (the PyInstaller build here has no tkinter). Uses only ctypes + the
Windows common-dialog APIs, so it works inside the onefile exe.
"""

import os
import sys
from ctypes import (
    Structure, byref, cast, sizeof, c_void_p, c_wchar_p, c_int, c_uint, c_ulong,
    c_ushort, c_long, create_unicode_buffer, windll, WinDLL, WINFUNCTYPE,
)


def _is_windows():
    return sys.platform == "win32"


def _ensure_com():
    """Initialise COM for the calling thread if needed.

    Native shell dialogs (SHBrowseForFolderW in particular) require COM. When
    called from a pywebview js_api worker thread COM is often not initialised,
    which makes the dialog silently fail -- the "click does nothing" symptom.
    Returns True only when *we* initialised COM (caller must then release it).
    """
    try:
        ole = WinDLL("ole32")
        ole.CoInitializeEx.argtypes = [c_void_p, c_ulong]
        ole.CoInitializeEx.restype = c_long
        hr = ole.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        return hr == 0  # S_OK => we own it; S_FALSE(1) => already initialised
    except Exception:
        return False


def _release_com(owned):
    if owned:
        try:
            WinDLL("ole32").CoUninitialize()
        except Exception:
            pass


class NativeDialogError(RuntimeError):
    """A real native dialog failure, distinct from a user cancellation."""


def _comm_dlg_error():
    """0 = user cancelled; non-zero = a real Win32 common-dialog failure."""
    try:
        return int(windll.comdlg32.CommDlgExtendedError())
    except Exception:
        return 0


class _OPENFILENAMEW(Structure):
    _fields_ = [
        ("lStructSize", c_ulong),
        ("hwndOwner", c_void_p),
        ("hInstance", c_void_p),
        ("lpstrFilter", c_wchar_p),
        ("lpstrCustomFilter", c_wchar_p),
        ("nMaxCustFilter", c_ulong),
        ("nFilterIndex", c_ulong),
        ("lpstrFile", c_void_p),        # writable buffer, NOT c_wchar_p
        ("nMaxFile", c_ulong),
        ("lpstrFileTitle", c_void_p),
        ("nMaxFileTitle", c_ulong),
        ("lpstrInitialDir", c_wchar_p),
        ("lpstrTitle", c_wchar_p),
        ("Flags", c_ulong),
        ("nFileOffset", c_ushort),   # Win32 WORD: must be 2 bytes, not c_uint
        ("nFileExtension", c_ushort),  # same; c_uint shifts every later field
        ("lpstrDefExt", c_wchar_p),
        ("lCustData", c_void_p),
        ("lpfnHook", c_void_p),
        ("lpTemplateName", c_wchar_p),
        ("pvReserved", c_void_p),
        ("dwReserved", c_ulong),
        ("FlagsEx", c_ulong),
    ]


OFN_EXPLORER = 0x00080000
OFN_FILEMUSTEXIST = 0x00001000
OFN_PATHMUSTEXIST = 0x00000800
OFN_ENABLESIZING = 0x00800000
OFN_ALLOWMULTISELECT = 0x00020000


def _first_selected_path(buf, allow_multiple=False):
    """Extract the first full path from a Win32 GetOpenFileNameW buffer.

    Single-select stores one NUL-terminated path; multi-select stores a
    NUL-separated directory + names terminated by a second NUL. ``buf.value``
    stops at the first NUL, so the multi-select case must read the full buffer.
    """
    if not allow_multiple:
        return buf.value or None
    raw = "".join(buf[:len(buf)])
    parts = []
    for part in raw.split("\0"):
        if not part:
            break
        parts.append(part)
    if len(parts) >= 2:
        return os.path.join(parts[0], parts[1])
    if len(parts) == 1:
        return parts[0]
    return None


def open_file(title="选择文件", initial_dir=None, file_types=None, allow_multiple=False,
              hwnd_owner=None):
    """Return a selected file path (or first path of a multi-selection), or None."""
    if not _is_windows():
        return None
    owned = _ensure_com()
    try:
        if hwnd_owner is None:
            try:
                hwnd_owner = windll.user32.GetForegroundWindow()
            except Exception:
                hwnd_owner = None
        buf = create_unicode_buffer(32768)
        title_buf = create_unicode_buffer(1024)  # lpstrFileTitle needs a buffer too
        filters = ""
        if file_types:
            parts = []
            for label, pattern in file_types:
                parts.extend([label, pattern])
            filters = "\0".join(parts) + "\0\0"

        ofn = _OPENFILENAMEW()
        ofn.lStructSize = sizeof(_OPENFILENAMEW)
        ofn.hwndOwner = hwnd_owner
        ofn.lpstrFilter = filters or None
        ofn.lpstrFile = cast(byref(buf), c_void_p)
        ofn.nMaxFile = len(buf)
        ofn.lpstrFileTitle = cast(byref(title_buf), c_void_p)
        ofn.nMaxFileTitle = len(title_buf)
        ofn.lpstrTitle = title
        ofn.lpstrInitialDir = initial_dir if initial_dir and os.path.isdir(initial_dir) else None
        flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_ENABLESIZING
        if allow_multiple:
            flags |= OFN_ALLOWMULTISELECT
        ofn.Flags = flags

        ok = windll.comdlg32.GetOpenFileNameW(byref(ofn))
        if not ok:
            # Cancelling returns 0 with CommDlgExtendedError()==0. Any other
            # value is a real failure -- raise so the caller can fall back to
            # pywebview/tkinter instead of misreporting it as a user cancel.
            error = _comm_dlg_error()
            if error:
                raise NativeDialogError(f"GetOpenFileNameW 失败，代码 {error}")
            return None
        return _first_selected_path(buf, allow_multiple)
    except NativeDialogError:
        raise
    except Exception as exc:
        raise NativeDialogError(str(exc)) from exc
    finally:
        _release_com(owned)


# SHBrowseForFolder callback: IPCF initial-folder navigation
_BFFCALLBACK = WINFUNCTYPE(c_int, c_void_p, c_uint, c_void_p, c_void_p)


class _BROWSEINFOW(Structure):
    _fields_ = [
        ("hwndOwner", c_void_p),
        ("pidlRoot", c_void_p),
        ("pszDisplayName", c_void_p),
        ("lpszTitle", c_wchar_p),
        ("ulFlags", c_uint),
        ("lpfn", c_void_p),
        ("lParam", c_void_p),
        ("iImage", c_int),
    ]


BIF_RETURNONLYFSDIRS = 0x00000001
BIF_NEWDIALOGSTYLE = 0x00000040
BIF_EDITBOX = 0x00000010


def open_folder(title="选择文件夹", initial_dir=None, hwnd_owner=None):
    """Return a selected folder path, or None if cancelled."""
    if not _is_windows():
        return None
    owned = _ensure_com()
    try:
        if hwnd_owner is None:
            try:
                hwnd_owner = windll.user32.GetForegroundWindow()
            except Exception:
                hwnd_owner = None
        display = create_unicode_buffer(1024)
        bi = _BROWSEINFOW()
        bi.hwndOwner = hwnd_owner
        bi.pszDisplayName = cast(byref(display), c_void_p)
        bi.lpszTitle = title
        bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_NEWDIALOGSTYLE | BIF_EDITBOX
        shell = WinDLL("shell32", use_last_error=True)
        shell.SHGetPathFromIDListW.argtypes = [c_void_p, c_wchar_p]
        shell.SHGetPathFromIDListW.restype = c_int
        # v1.38: declare the pointer return explicitly. ctypes defaults to
        # c_long (32-bit) and truncates the 64-bit PIDLIST_ABSOLUTE pointer,
        # causing a bogus cancellation or an invalid pointer to CoTaskMemFree.
        shell.SHBrowseForFolderW.restype = c_void_p
        shell.SHBrowseForFolderW.argtypes = [c_void_p]
        pidl = shell.SHBrowseForFolderW(byref(bi))
        if not pidl:
            return None
        pathbuf = create_unicode_buffer(32768)
        ok = shell.SHGetPathFromIDListW(pidl, pathbuf)
        try:
            ole = WinDLL("ole32")
            ole.CoTaskMemFree.argtypes = [c_void_p]
            ole.CoTaskMemFree(pidl)
        except Exception:
            pass
        return pathbuf.value if ok else None
    except NativeDialogError:
        raise
    except Exception as exc:
        raise NativeDialogError(str(exc)) from exc
    finally:
        _release_com(owned)

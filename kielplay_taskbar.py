# Copyright (C) 2026 KielTech
# SPDX-License-Identifier: GPL-2.0-or-later

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtGui import QImage, QPixmap


class _Guid(ctypes.Structure):
    _fields_ = (
        ("data1", ctypes.c_uint32),
        ("data2", ctypes.c_uint16),
        ("data3", ctypes.c_uint16),
        ("data4", ctypes.c_ubyte * 8),
    )


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = (
        ("size", ctypes.c_uint32),
        ("width", ctypes.c_int32),
        ("height", ctypes.c_int32),
        ("planes", ctypes.c_uint16),
        ("bit_count", ctypes.c_uint16),
        ("compression", ctypes.c_uint32),
        ("size_image", ctypes.c_uint32),
        ("x_pixels_per_meter", ctypes.c_int32),
        ("y_pixels_per_meter", ctypes.c_int32),
        ("colors_used", ctypes.c_uint32),
        ("colors_important", ctypes.c_uint32),
    )


class _RgbQuad(ctypes.Structure):
    _fields_ = (
        ("blue", ctypes.c_ubyte),
        ("green", ctypes.c_ubyte),
        ("red", ctypes.c_ubyte),
        ("reserved", ctypes.c_ubyte),
    )


class _BitmapInfo(ctypes.Structure):
    _fields_ = (
        ("header", _BitmapInfoHeader),
        ("colors", _RgbQuad * 1),
    )


class _IconInfo(ctypes.Structure):
    _fields_ = (
        ("is_icon", wintypes.BOOL),
        ("hotspot_x", wintypes.DWORD),
        ("hotspot_y", wintypes.DWORD),
        ("mask", wintypes.HBITMAP),
        ("color", wintypes.HBITMAP),
    )


class _ThumbButton(ctypes.Structure):
    _fields_ = (
        ("mask", wintypes.DWORD),
        ("button_id", wintypes.UINT),
        ("bitmap_index", wintypes.UINT),
        ("icon", wintypes.HICON),
        ("tooltip", wintypes.WCHAR * 260),
        ("flags", wintypes.DWORD),
    )


class TaskbarButtonCreatedEventFilter(QAbstractNativeEventFilter):
    def __init__(self, message_id, window_handle, callback):
        super().__init__()
        self._message_id = message_id
        self._window_handle = window_handle
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        if sys.platform != "win32" or not self._message_id:
            return False, 0
        native_message = ctypes.cast(
            int(message),
            ctypes.POINTER(wintypes.MSG),
        ).contents
        if (
            native_message.message == self._message_id
            and int(native_message.hWnd) == self._window_handle()
        ):
            self._callback()
        return False, 0


class WindowsTaskbarThumbnailToolbar:
    PREVIOUS_BUTTON = 1
    PLAY_PAUSE_BUTTON = 2
    NEXT_BUTTON = 3

    CLSID_TASKBAR_LIST = _Guid(
        0x56FDF344,
        0xFD6D,
        0x11D0,
        (ctypes.c_ubyte * 8)(0x95, 0x8A, 0x00, 0x60, 0x97, 0xC9, 0xA0, 0x90),
    )
    IID_TASKBAR_LIST3 = _Guid(
        0xEA1AFB91,
        0x9E28,
        0x4B86,
        (ctypes.c_ubyte * 8)(0x90, 0xE9, 0x9E, 0x9F, 0x8A, 0x5E, 0xEF, 0x5A),
    )

    THB_ICON = 0x0002
    THB_TOOLTIP = 0x0004
    THB_FLAGS = 0x0008
    THBF_DISABLED = 0x0001

    def __init__(self):
        self.initialized = False
        self.init_attempted = False
        self._interface = ctypes.c_void_p()
        self._window_handle = 0
        self._icons = {}
        self._ole32 = None
        self._user32 = None
        self._gdi32 = None
        self._owns_com_apartment = False
        self.taskbar_button_created_message = 0
        if sys.platform == "win32":
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            register_message = user32.RegisterWindowMessageW
            register_message.argtypes = (wintypes.LPCWSTR,)
            register_message.restype = wintypes.UINT
            self.taskbar_button_created_message = register_message(
                "TaskbarButtonCreated"
            )

    def initialize(self, window_handle, icons, play_state, enabled):
        if sys.platform != "win32" or self.init_attempted:
            return False
        self.init_attempted = True
        self._window_handle = int(window_handle)

        self._ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        try:
            self._configure_api()
            self._initialize_com()
            result = self._ole32.CoCreateInstance(
                ctypes.byref(self.CLSID_TASKBAR_LIST),
                None,
                1,
                ctypes.byref(self.IID_TASKBAR_LIST3),
                ctypes.byref(self._interface),
            )
            self._check_hresult(result, "Create taskbar toolbar")
            self._check_hresult(
                self._call(3, ()),
                "Initialize taskbar toolbar",
            )

            for name, pixmap in icons.items():
                self._icons[name] = self._create_icon(pixmap)
            buttons = self._make_buttons(play_state, enabled)
            self._check_hresult(
                self._call(
                    15,
                    (
                        wintypes.HWND,
                        wintypes.UINT,
                        ctypes.POINTER(_ThumbButton),
                    ),
                    self._window_handle,
                    len(buttons),
                    buttons,
                ),
                "Add taskbar thumbnail buttons",
            )
            self.initialized = True
            return True
        except OSError:
            self.close()
            self.init_attempted = False
            raise

    def update(self, play_state, enabled):
        if not self.initialized:
            return False
        buttons = self._make_buttons(play_state, enabled)
        result = self._call(
            16,
            (
                wintypes.HWND,
                wintypes.UINT,
                ctypes.POINTER(_ThumbButton),
            ),
            self._window_handle,
            len(buttons),
            buttons,
        )
        self._check_hresult(result, "Update taskbar thumbnail buttons")
        return True

    def close(self):
        self.initialized = False
        if self._interface and self._interface.value:
            pointer = ctypes.cast(
                self._interface,
                ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
            )
            release = ctypes.WINFUNCTYPE(
                wintypes.ULONG,
                ctypes.c_void_p,
            )(pointer.contents[2])
            release(self._interface)
            self._interface = ctypes.c_void_p()
        if self._user32 is not None:
            for icon in self._icons.values():
                self._user32.DestroyIcon(icon)
        self._icons.clear()
        if self._owns_com_apartment and self._ole32 is not None:
            self._ole32.CoUninitialize()
        self._owns_com_apartment = False

    def _configure_api(self):
        self._ole32.CoInitializeEx.argtypes = (
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        self._ole32.CoInitializeEx.restype = ctypes.c_long
        self._ole32.CoCreateInstance.argtypes = (
            ctypes.POINTER(_Guid),
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_Guid),
            ctypes.POINTER(ctypes.c_void_p),
        )
        self._ole32.CoCreateInstance.restype = ctypes.c_long
        self._ole32.CoUninitialize.argtypes = ()
        self._ole32.CoUninitialize.restype = None

        self._gdi32.CreateDIBSection.argtypes = (
            wintypes.HDC,
            ctypes.POINTER(_BitmapInfo),
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE,
            wintypes.DWORD,
        )
        self._gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        self._gdi32.CreateBitmap.argtypes = (
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
        )
        self._gdi32.CreateBitmap.restype = wintypes.HBITMAP
        self._gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
        self._gdi32.DeleteObject.restype = wintypes.BOOL

        self._user32.CreateIconIndirect.argtypes = (
            ctypes.POINTER(_IconInfo),
        )
        self._user32.CreateIconIndirect.restype = wintypes.HICON
        self._user32.DestroyIcon.argtypes = (wintypes.HICON,)
        self._user32.DestroyIcon.restype = wintypes.BOOL

    def _initialize_com(self):
        result = self._ole32.CoInitializeEx(None, 2)
        if result >= 0:
            self._owns_com_apartment = True
        elif result != -2147417850:
            self._check_hresult(result, "Initialize COM")

    def _create_icon(self, pixmap):
        image = pixmap.toImage().convertToFormat(
            QImage.Format.Format_ARGB32
        )
        width = image.width()
        height = image.height()
        bitmap_info = _BitmapInfo()
        bitmap_info.header.size = ctypes.sizeof(_BitmapInfoHeader)
        bitmap_info.header.width = width
        bitmap_info.header.height = -height
        bitmap_info.header.planes = 1
        bitmap_info.header.bit_count = 32
        bitmap_info.header.compression = 0
        bits = ctypes.c_void_p()
        color_bitmap = self._gdi32.CreateDIBSection(
            None,
            ctypes.byref(bitmap_info),
            0,
            ctypes.byref(bits),
            None,
            0,
        )
        if not color_bitmap or not bits.value:
            raise ctypes.WinError(ctypes.get_last_error())
        mask_bitmap = None
        try:
            pixels = image.constBits().tobytes()
            ctypes.memmove(bits, pixels, image.sizeInBytes())
            mask_row_size = ((width + 15) // 16) * 2
            mask_bits = (ctypes.c_ubyte * (mask_row_size * height))()
            mask_bitmap = self._gdi32.CreateBitmap(
                width,
                height,
                1,
                1,
                ctypes.cast(mask_bits, ctypes.c_void_p),
            )
            if not mask_bitmap:
                raise ctypes.WinError(ctypes.get_last_error())
            icon_info = _IconInfo(
                True,
                0,
                0,
                mask_bitmap,
                color_bitmap,
            )
            icon = self._user32.CreateIconIndirect(
                ctypes.byref(icon_info)
            )
            if not icon:
                raise ctypes.WinError(ctypes.get_last_error())
            return icon
        finally:
            self._gdi32.DeleteObject(color_bitmap)
            if mask_bitmap:
                self._gdi32.DeleteObject(mask_bitmap)

    def _make_buttons(self, play_state, enabled):
        play_icon = (
            self._icons["pause"]
            if play_state == "Pause"
            else self._icons["play"]
        )
        entries = (
            (self.PREVIOUS_BUTTON, self._icons["previous"], "Previous"),
            (
                self.PLAY_PAUSE_BUTTON,
                play_icon,
                "Pause" if play_state == "Pause" else "Play",
            ),
            (self.NEXT_BUTTON, self._icons["next"], "Next"),
        )
        buttons = (_ThumbButton * len(entries))()
        for button, (button_id, icon, tooltip) in zip(buttons, entries):
            button.mask = self.THB_ICON | self.THB_TOOLTIP | self.THB_FLAGS
            button.button_id = button_id
            button.icon = icon
            button.tooltip = tooltip
            button.flags = 0 if enabled else self.THBF_DISABLED
        return buttons

    def _call(self, slot, argument_types, *arguments):
        pointer = ctypes.cast(
            self._interface,
            ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)),
        )
        function = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_void_p,
            *argument_types,
        )(pointer.contents[slot])
        return function(self._interface, *arguments)

    @staticmethod
    def _check_hresult(result, operation):
        if result < 0:
            raise OSError(
                f"{operation} failed with HRESULT "
                f"0x{result & 0xFFFFFFFF:08X}"
            )

import ctypes
import unittest
from unittest.mock import Mock, patch

from kielplay_qt import HomeWindow
from kielplay_taskbar import (
    TaskbarButtonCreatedEventFilter,
    WindowsTaskbarThumbnailToolbar,
)


class WindowsTaskbarThumbnailToolbarTests(unittest.TestCase):
    def setUp(self):
        self.toolbar = WindowsTaskbarThumbnailToolbar()
        self.toolbar._icons = {
            "previous": 11,
            "play": 12,
            "pause": 13,
            "next": 14,
        }

    def test_buttons_use_pause_icon_while_playing(self):
        buttons = self.toolbar._make_buttons("Pause", True)

        self.assertEqual(
            [button.button_id for button in buttons],
            [
                self.toolbar.PREVIOUS_BUTTON,
                self.toolbar.PLAY_PAUSE_BUTTON,
                self.toolbar.NEXT_BUTTON,
            ],
        )
        self.assertEqual(buttons[1].icon, self.toolbar._icons["pause"])
        self.assertEqual(buttons[1].tooltip, "Pause")
        self.assertEqual([button.flags for button in buttons], [0, 0, 0])

    def test_buttons_use_play_icon_and_disable_without_queue(self):
        buttons = self.toolbar._make_buttons("Replay", False)

        self.assertEqual(buttons[1].icon, self.toolbar._icons["play"])
        self.assertEqual(buttons[1].tooltip, "Play")
        self.assertEqual(
            [button.flags for button in buttons],
            [self.toolbar.THBF_DISABLED] * 3,
        )

    def test_failed_initialization_can_be_retried(self):
        registration_user32 = Mock()
        registration_user32.RegisterWindowMessageW.return_value = 0xC001
        ole32 = Mock()
        ole32.CoInitializeEx.return_value = 0
        ole32.CoCreateInstance.return_value = -2147467259
        taskbar_user32 = Mock()
        gdi32 = Mock()

        with (
            patch("kielplay_taskbar.sys.platform", "win32"),
            patch(
                "kielplay_taskbar.ctypes.WinDLL",
                create=True,
                side_effect=[
                    registration_user32,
                    ole32,
                    taskbar_user32,
                    gdi32,
                ],
            ),
        ):
            toolbar = WindowsTaskbarThumbnailToolbar()
            with self.assertRaises(OSError):
                toolbar.initialize(123, {}, "Play", False)

        self.assertFalse(toolbar.initialized)
        self.assertFalse(toolbar.init_attempted)


class TaskbarButtonCreatedEventFilterTests(unittest.TestCase):
    def test_only_dispatches_for_the_registered_target_window(self):
        target_handle = 0x1234
        message_id = 0xC001
        callback = Mock()
        event_filter = TaskbarButtonCreatedEventFilter(
            message_id,
            lambda: target_handle,
            callback,
        )
        message = ctypes.wintypes.MSG()
        message.hWnd = target_handle
        message.message = message_id

        with patch("kielplay_taskbar.sys.platform", "win32"):
            result = event_filter.nativeEventFilter(
                b"windows_generic_MSG",
                ctypes.addressof(message),
            )

        self.assertEqual(result, (False, 0))
        callback.assert_called_once_with()

        callback.reset_mock()
        message.hWnd = target_handle + 1
        with patch("kielplay_taskbar.sys.platform", "win32"):
            event_filter.nativeEventFilter(
                b"windows_generic_MSG",
                ctypes.addressof(message),
            )
        callback.assert_not_called()


class WindowsTaskbarActionDispatchTests(unittest.TestCase):
    def test_previous_and_next_buttons_use_existing_transport_actions(self):
        window = Mock()

        HomeWindow.handle_windows_taskbar_thumbnail_button(
            window,
            WindowsTaskbarThumbnailToolbar.PREVIOUS_BUTTON,
        )
        HomeWindow.handle_windows_taskbar_thumbnail_button(
            window,
            WindowsTaskbarThumbnailToolbar.NEXT_BUTTON,
        )

        window.previous_track.assert_called_once_with()
        window.next_track.assert_called_once_with()

    def test_play_button_starts_queue_or_toggles_active_media(self):
        window = Mock()
        window.current_video_item = None
        window.playback_items = ["track.mp3"]
        window.playback_index = -1

        HomeWindow.handle_windows_taskbar_thumbnail_button(
            window,
            WindowsTaskbarThumbnailToolbar.PLAY_PAUSE_BUTTON,
        )

        window.play_queue_item.assert_called_once_with(0)
        window.toggle_playback.assert_not_called()

        window.current_video_item = {"local_path": "track.mp3"}
        window.play_queue_item.reset_mock()
        window.toggle_playback.reset_mock()
        HomeWindow.handle_windows_taskbar_thumbnail_button(
            window,
            WindowsTaskbarThumbnailToolbar.PLAY_PAUSE_BUTTON,
        )

        window.toggle_playback.assert_called_once_with()
        window.play_queue_item.assert_not_called()


if __name__ == "__main__":
    unittest.main()

import base64
import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, Mock, call, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (
    QAbstractAnimation,
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QSize,
    Qt,
)
from PySide6.QtGui import (
    QColor,
    QIcon,
    QImage,
    QMouseEvent,
    QPalette,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QMenu,
    QWidget,
)

import kielplay_services as services
import kielplay_qt as qt_module
from kielplay_qt import (
    DownloadCancelled,
    DownloadFormatWorker,
    DownloadedMediaWorker,
    DownloadWorker,
    HomeWindow,
    HomeFeedModel,
    HomeFeedWorker,
    MusicArtworkWorker,
    SmoothScrollArea,
    SmoothScrollListWidget,
    SourceDownloadPrepareWorker,
    StartupOverlay,
    VlcVideoFrameBridge,
    VlcVideoFrameRenderer,
    VideoLibraryCardDelegate,
    VideoLibraryList,
    VideoMetadataWorker,
    VideoGridView,
    VlcPlaybackWorker,
    build_download_format_choices,
    create_app_window_icon,
    create_home_icon,
    create_music_note_icon,
    download_error_message,
    create_navigation_icon,
    create_playlist_cover,
    create_playlist_entry_icon,
    create_round_app_icon,
    create_volume_icon,
    configure_vlc_runtime,
    download_runtime_options,
    find_usable_ffmpeg,
    is_youtube_download_info,
    is_youtube_download_url,
    present_startup_window,
)


class HomeFeedWorkerTests(unittest.TestCase):
    def fetch_worker(self, offset, label="All", page_cursors=None):
        calls = []
        results = []

        def fetch_source(
            source, query, page_offset, page_size, instance, endpoint, cursor
        ):
            calls.append((source, query, page_offset, page_size, cursor))
            return (
                [{
                    "id": source,
                    "source": source,
                    "title": source,
                }],
                source == "PeerTube",
                "youtube-next-page" if source == services.YOUTUBE_SOURCE else None,
            )

        worker = HomeFeedWorker(
            7,
            offset,
            label,
            "trending videos",
            page_cursors,
        )
        worker.signals.loaded.connect(lambda *args: results.append(args))
        with patch.object(
            services.MediaServices,
            "fetch_source_query_page",
            side_effect=fetch_source,
        ):
            worker.run()
        return calls, results

    def test_initial_all_feed_loads_providers_and_interleaves_results(self):
        calls, emitted = self.fetch_worker(0)

        providers = [call[0] for call in calls]
        self.assertIn(services.YOUTUBE_SOURCE, providers)
        self.assertIn(services.KINO_CHECK_SOURCE, providers)
        nasa_call = next(call for call in calls if call[0] == "NASA")
        self.assertEqual(nasa_call[1], "space")
        self.assertEqual(len(emitted), 1)
        request_id, items, has_more, errors, _page_cursors = emitted[0]
        self.assertEqual(request_id, 7)
        self.assertEqual(len(items), len(providers))
        self.assertTrue(has_more)
        self.assertEqual(errors, [])

    def test_later_page_includes_paginated_youtube_and_pixabay_results(self):
        calls, _emitted = self.fetch_worker(
            services.HOME_PAGE_SIZE,
            page_cursors={
                services.YOUTUBE_SOURCE: "youtube-next-page",
            },
        )
        providers = {call[0] for call in calls}

        self.assertIn("Pixabay", providers)
        self.assertIn(services.YOUTUBE_SOURCE, providers)
        self.assertIn(services.KINO_CHECK_SOURCE, providers)
        self.assertTrue(all(
            call[2] == services.HOME_SOURCE_PAGE_SIZE
            for call in calls
            if call[0] != services.YOUTUBE_SOURCE
        ))
        youtube_call = next(
            call for call in calls if call[0] == services.YOUTUBE_SOURCE
        )
        self.assertEqual(
            youtube_call[2],
            services.HOME_YOUTUBE_PAGE_SIZE,
        )
        self.assertEqual(youtube_call[4], "youtube-next-page")

    def test_later_pages_are_requested_for_every_home_category(self):
        categories = (
            "All",
            "Movies",
            *services.HOME_CATEGORY_QUERIES,
        )
        for category in categories:
            with self.subTest(category=category):
                calls, emitted = self.fetch_worker(
                    services.HOME_PAGE_SIZE,
                    label=category,
                )
                peertube_call = next(
                    call for call in calls if call[0] == "PeerTube"
                )
                providers = {call[0] for call in calls}

                self.assertEqual(
                    peertube_call[2],
                    services.HOME_SOURCE_PAGE_SIZE,
                )
                self.assertIn("Pixabay", providers)
                self.assertIn(services.YOUTUBE_SOURCE, providers)
                self.assertTrue(emitted[0][2])

    def test_youtube_service_uses_cursor_for_next_page(self):
        response = Mock()
        response.json.return_value = {
            "items": [{
                "id": "abcdefghijk",
                "title": "Video",
            }],
            "nextPageToken": "next-cursor",
        }
        with patch.object(
            services.requests,
            "get",
            return_value=response,
        ) as get:
            items, has_more, cursor = services.MediaServices.fetch_source_query_page(
                services.YOUTUBE_SOURCE,
                "trending videos",
                services.HOME_YOUTUBE_PAGE_SIZE,
                services.HOME_YOUTUBE_PAGE_SIZE,
                service_endpoint="https://worker.example/youtube/search",
                cursor="previous-cursor",
            )

        self.assertEqual(items[0]["id"], "abcdefghijk")
        self.assertTrue(has_more)
        self.assertEqual(cursor, "next-cursor")
        self.assertEqual(
            get.call_args.kwargs["params"]["pageToken"],
            "previous-cursor",
        )

    def test_pixabay_service_requests_next_page(self):
        response = Mock()
        response.json.return_value = {
            "totalHits": 9,
            "hits": [],
        }
        with patch.object(
            services,
            "PIXABAY_SEARCH_ENDPOINT",
            "https://worker.example/pixabay/videos/search",
        ), patch.object(
            services.requests,
            "get",
            return_value=response,
        ) as get:
            items, has_more = services.MediaServices.fetch_source_query_page(
                "Pixabay",
                "nature videos",
                services.HOME_SOURCE_PAGE_SIZE,
                services.HOME_SOURCE_PAGE_SIZE,
            )

        self.assertEqual(items, [])
        self.assertTrue(has_more)
        self.assertEqual(get.call_args.kwargs["params"]["page"], 2)

    def test_nasa_skips_broken_assets_without_failing_the_source_page(self):
        search_response = Mock()
        search_response.json.return_value = {
            "collection": {
                "items": [
                    {
                        "data": [{"nasa_id": "unavailable", "title": "Unavailable"}],
                        "href": "https://assets.example/unavailable/collection.json",
                    },
                    {
                        "data": [{"nasa_id": "available", "title": "Available"}],
                        "href": "https://assets.example/available/collection.json",
                    },
                ],
                "metadata": {"total_hits": 6},
            },
        }
        broken_assets = Mock()
        broken_assets.raise_for_status.side_effect = services.requests.HTTPError(
            "403 Forbidden"
        )
        available_assets = Mock()
        available_assets.json.return_value = [
            "https://assets.example/available/video~medium.mp4",
        ]

        def fake_get(url, **_kwargs):
            if url.endswith("/search"):
                return search_response
            if "unavailable" in url:
                return broken_assets
            return available_assets

        with patch.object(
            services.requests,
            "get",
            side_effect=fake_get,
        ), patch.object(services.logging, "warning") as warning:
            items, has_more = services.MediaServices.fetch_source_query_page(
                "NASA",
                "space",
                0,
                2,
            )

        self.assertEqual([item["source_id"] for item in items], ["available"])
        self.assertTrue(has_more)
        warning.assert_called_once()


class HomeFeedEmptyStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def create_window(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        return window

    def test_home_feed_is_paused_and_shows_under_construction(self):
        with patch.object(HomeWindow, "start_feed") as start_feed, \
             patch.object(HomeWindow, "refresh_video_library") as refresh_library:
            window = HomeWindow()
            self.addCleanup(window.close)
            self.qt_app.processEvents()

        start_feed.assert_not_called()
        refresh_library.assert_called_once_with()
        self.assertIs(
            window.home_feed_stack.currentWidget(),
            window.home_under_construction_page,
        )
        self.assertEqual(
            window.home_under_construction_heading.text(),
            "Home is under construction",
        )
        self.assertTrue(window.search.isHidden())
        self.assertTrue(window.category_container.isHidden())
        self.assertTrue(window.sidebar_buttons["Home"].isHidden())
        self.assertIs(
            window.content_stack.currentWidget(),
            window.video_library_page,
        )
        self.assertTrue(window.sidebar_buttons["Video Library"].isChecked())
        self.assertEqual(
            window.navigation_shortcuts[0].key().toString(),
            "Ctrl+1",
        )

    def test_clicking_home_video_opens_player_page(self):
        window = self.create_window()
        window.model.append_items([{
            "id": "abcdefghijk",
            "source": services.YOUTUBE_SOURCE,
            "title": "Test video",
        }])

        with patch.object(window, "start_youtube_playback"), patch.object(
            window,
            "update_player_cover",
        ), patch.object(window, "set_player_loading_overlay"):
            window.open_video(window.model.index(0))

        self.assertIs(
            window.content_stack.currentWidget(),
            window.player_page,
        )
        self.assertEqual(window.current_page_name, "Player")

    def test_playing_video_from_queue_opens_main_player_page(self):
        window = self.create_window()
        window.playback_items = [{
            "title": "Queued video",
            "local_path": "C:\\Videos\\queued.mp4",
        }]
        window.thread_pool.start = lambda _worker: None

        with patch.object(window, "update_player_cover"):
            window.play_queue_item(0)

        self.assertIs(
            window.content_stack.currentWidget(),
            window.player_page,
        )
        self.assertEqual(window.current_page_name, "Player")

    def test_unavailable_feed_shows_retry_and_local_library_shortcuts(self):
        window = self.create_window()
        window.feed_loaded(window.request_id, [], False, ["YouTube"])

        self.assertIs(
            window.home_feed_stack.currentWidget(),
            window.home_empty_page,
        )
        self.assertEqual(
            window.home_empty_heading.text(),
            "Can't reach the video feed",
        )
        self.assertEqual(window.status.text(), "")

        with patch.object(window, "start_feed") as retry:
            window.home_retry_button.click()
            retry.assert_called_once_with()

        with patch.object(window, "show_downloaded") as show_downloaded:
            window.home_downloaded_button.click()
            show_downloaded.assert_called_once_with()

    def test_successful_empty_feed_shows_no_results_not_offline(self):
        window = self.create_window()
        window.feed_loaded(window.request_id, [], False, [])

        self.assertIs(
            window.home_feed_stack.currentWidget(),
            window.home_empty_page,
        )
        self.assertEqual(window.home_empty_heading.text(), "No videos found")

    def test_home_feed_shows_skeleton_until_first_results_arrive(self):
        window = self.create_window()
        window.load_more = Mock()

        window.start_feed()

        self.assertIs(
            window.home_feed_stack.currentWidget(),
            window.home_feed_skeleton,
        )
        self.assertTrue(window.status.isHidden())

        window.load_visible_thumbnails = Mock()
        window.feed_loaded(
            window.request_id,
            [{
                "id": "test-item",
                "source": "Internet Archive",
                "title": "Test video",
            }],
            False,
            [],
        )

        self.assertIs(window.home_feed_stack.currentWidget(), window.view)
        self.assertEqual(window.model.rowCount(), 1)

    def test_home_feed_skeleton_paints_card_placeholders(self):
        window = self.create_window()
        skeleton = window.home_feed_skeleton
        skeleton.resize(900, 600)
        image = QImage(900, 600, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)

        skeleton.render(image)

        self.assertGreater(image.pixelColor(20, 20).alpha(), 0)
        self.assertGreater(image.pixelColor(20, 185).alpha(), 0)
        self.assertGreater(image.pixelColor(90, 190).alpha(), 0)

    def test_partial_source_errors_are_hidden_and_page_is_retried(self):
        window = self.create_window()
        window.load_visible_thumbnails = Mock()
        items = [{
            "id": "test-video",
            "source": "YouTube",
            "title": "Test video",
            "duration_seconds": 30,
        }]

        with patch("kielplay_qt.QTimer.singleShot") as schedule:
            window.feed_loaded(
                window.request_id,
                items,
                False,
                ["PeerTube"],
                {"YouTube": "next-page"},
            )

        self.assertTrue(window.status.isHidden())
        self.assertEqual(window.status.text(), "")
        self.assertTrue(window.has_more)
        self.assertEqual(window.page_retry_count, 1)
        self.assertEqual(window.offset, 0)
        self.assertEqual(window.page_cursors, {})
        schedule.assert_called_once()

        window.loading = True
        with patch("kielplay_qt.QTimer.singleShot"):
            window.feed_loaded(
                window.request_id,
                items,
                False,
                ["PeerTube"],
                {"YouTube": "next-page"},
            )

        self.assertTrue(window.status.isHidden())
        self.assertFalse(window.has_more)
        self.assertEqual(window.page_retry_count, 0)
        self.assertEqual(window.offset, services.HOME_PAGE_SIZE)
        self.assertEqual(
            window.page_cursors,
            {"YouTube": "next-page"},
        )

    def test_duplicate_only_page_stops_repeated_prefetch(self):
        window = self.create_window()
        window.load_visible_thumbnails = Mock()
        item = {
            "id": "duplicate-video",
            "source": "YouTube",
            "title": "Already loaded",
        }
        window.model.append_items([item])
        window.seen_items.add(("YouTube", "duplicate-video"))

        with patch("kielplay_qt.QTimer.singleShot") as schedule:
            window.feed_loaded(
                window.request_id,
                [item],
                True,
                [],
            )

        self.assertFalse(window.has_more)
        schedule.assert_not_called()

    def test_home_feed_loads_more_on_scroll_without_timer_prefetch(self):
        window = self.create_window()
        window.load_visible_thumbnails = Mock()

        with patch("kielplay_qt.QTimer.singleShot") as schedule:
            window.feed_loaded(
                window.request_id,
                [{
                    "id": "first-video",
                    "source": "YouTube",
                    "title": "First video",
                }],
                True,
                [],
            )

        self.assertTrue(window.has_more)
        schedule.assert_not_called()

        scrollbar = window.view.verticalScrollBar()
        scrollbar.setRange(0, 100)
        with patch.object(window, "load_more") as load_more:
            window.check_scroll(90)
        load_more.assert_called_once_with()

    def test_loading_more_appends_skeleton_cards_without_hiding_videos(self):
        window = self.create_window()
        window.model.append_items([{
            "id": "loaded-video",
            "source": "YouTube",
            "title": "Already loaded",
            "duration_seconds": 30,
        }])
        window.home_feed_stack.setCurrentWidget(window.view)
        window.show()
        self.qt_app.processEvents()
        window.has_more = True
        window.thread_pool.start = Mock()

        window.load_more()
        self.qt_app.processEvents()

        placeholder_count = window.model.loading_placeholder_count
        self.assertGreater(placeholder_count, 0)
        self.assertEqual(window.model.rowCount(), 1 + placeholder_count)
        self.assertTrue(
            window.model.index(1, 0).data(window.model.SkeletonRole)
        )
        self.assertIs(window.home_feed_stack.currentWidget(), window.view)

        window.feed_loaded(
            window.request_id,
            [{
                "id": "next-video",
                "source": "YouTube",
                "title": "Next result",
                "duration_seconds": 45,
            }],
            False,
            [],
        )

        self.assertEqual(window.model.loading_placeholder_count, 0)
        self.assertEqual(window.model.rowCount(), 2)
        self.assertIs(window.home_feed_stack.currentWidget(), window.view)

    def test_confirmation_messages_use_a_reusable_side_toast(self):
        window = self.create_window()

        window.show_confirmation_toast("Selected items removed.")
        toast = window.confirmation_toast
        self.qt_app.processEvents()

        self.assertIs(toast.parentWidget(), window.centralWidget())
        self.assertFalse(toast.isHidden())
        self.assertEqual(
            toast.message_label.text(),
            "Selected items removed.",
        )
        self.assertTrue(toast.dismiss_timer.isActive())

        window.show_confirmation_toast("Playlist order updated.")
        self.assertIs(window.confirmation_toast, toast)
        self.assertEqual(
            toast.message_label.text(),
            "Playlist order updated.",
        )

    def test_empty_state_panel_scrolls_in_short_viewports(self):
        window = self.create_window()
        panel = window.home_empty_page.findChild(QFrame, "offlineState")

        self.assertTrue(window.home_empty_page.widgetResizable())
        self.assertIsNotNone(panel)
        self.assertEqual(panel.minimumHeight(), 0)
        window.home_empty_page.setParent(None)
        self.addCleanup(window.home_empty_page.close)
        window.home_empty_page.resize(420, 220)
        window.home_empty_page.show()
        self.qt_app.processEvents()
        self.assertGreater(
            window.home_empty_page.verticalScrollBar().maximum(),
            0,
        )

    def test_populated_feed_keeps_the_video_grid_visible(self):
        window = self.create_window()
        window.load_visible_thumbnails = Mock()
        window.feed_loaded(
            window.request_id,
            [{
                "id": "test-item",
                "source": "Internet Archive",
                "title": "Test video",
            }],
            False,
            [],
        )

        self.assertIs(window.home_feed_stack.currentWidget(), window.view)
        self.assertEqual(window.model.rowCount(), 1)

    def test_sidebar_toggle_updates_state_and_persists_preference(self):
        window = self.create_window()
        window.sidebar_visible = True
        window.settings["sidebar_visible"] = True
        window.sidebar.setVisible(True)
        window.update_sidebar_toggle_button()
        self.assertEqual(window.sidebar_toggle_button.text(), "")
        self.assertFalse(window.sidebar_toggle_button.icon().isNull())
        self.assertEqual(window.sidebar_toggle_button.size(), QSize(40, 40))
        self.assertTrue(window.sidebar_visible)
        self.assertFalse(window.sidebar.isHidden())

        with patch.object(services, "save_json") as save_json:
            window.sidebar_toggle_button.click()
            self.assertFalse(window.sidebar_visible)
            self.assertTrue(window.sidebar.isHidden())
            self.assertFalse(window.settings["sidebar_visible"])

            window.sidebar_toggle_button.click()
            self.assertTrue(window.sidebar_visible)
            self.assertFalse(window.sidebar.isHidden())
            self.assertTrue(window.settings["sidebar_visible"])

        self.assertEqual(save_json.call_count, 2)

    def test_app_icon_is_renderable(self):
        icon = create_round_app_icon(64)
        window_icon = create_app_window_icon()

        self.assertFalse(icon.isNull())
        self.assertEqual((icon.width(), icon.height()), (64, 64))
        self.assertEqual(icon.toImage().pixelColor(0, 0).alpha(), 0)
        self.assertGreater(icon.toImage().pixelColor(32, 1).alpha(), 0)
        self.assertIn(QSize(16, 16), window_icon.availableSizes())
        self.assertIn(QSize(256, 256), window_icon.availableSizes())

    def test_home_sidebar_icon_is_an_outline_house(self):
        icon = create_home_icon(24)

        self.assertEqual((icon.width(), icon.height()), (24, 24))
        self.assertEqual(icon.toImage().pixelColor(0, 0).alpha(), 0)
        self.assertGreater(icon.toImage().pixelColor(12, 4).alpha(), 0)

    def test_sidebar_navigation_icons_are_custom_drawn(self):
        for kind in (
            "queue",
            "downloader",
            "downloaded",
            "playlists",
            "settings",
        ):
            with self.subTest(kind=kind):
                icon = create_navigation_icon(kind, 24)
                image = icon.toImage()
                self.assertEqual((image.width(), image.height()), (24, 24))
                self.assertGreater(
                    sum(
                        image.pixelColor(x, y).alpha() > 0
                        for x in range(image.width())
                        for y in range(image.height())
                    ),
                    0,
                )

    def test_startup_icon_overlay_is_inside_maximized_window(self):
        window = self.create_window()
        overlay = StartupOverlay(window)
        present_startup_window(window, overlay)
        self.qt_app.processEvents()

        icon = overlay.findChild(QLabel, "startupIcon")
        tagline = overlay.findChild(QLabel, "startupTagline")
        self.assertIs(overlay.parentWidget(), window)
        self.assertTrue(window.isMaximized())
        self.assertFalse(overlay.isWindow())
        self.assertTrue(overlay.isVisible())
        self.assertIsNotNone(icon)
        self.assertIsNotNone(tagline)
        self.assertEqual(
            tagline.text(),
            "Play, discover, and download media",
        )
        self.assertTrue(tagline.font().bold())
        self.assertGreaterEqual(tagline.font().pixelSize(), 18)
        self.assertFalse(icon.pixmap().isNull())
        self.assertEqual(
            (icon.pixmap().width(), icon.pixmap().height()),
            (160, 160),
        )
        self.assertEqual(icon.pixmap().toImage().pixelColor(0, 0).alpha(), 0)
        self.assertGreater(
            icon.pixmap().toImage().pixelColor(80, 1).alpha(),
            0,
        )
        self.assertTrue(window.app_toolbar.isVisible())
        self.assertTrue(window.sidebar.isVisible())
        self.assertIs(window.sidebar.parentWidget(), window.centralWidget())
        self.assertFalse(window.sidebar.isWindow())
        window.showNormal()
        window.resize(1100, 700)
        self.qt_app.processEvents()
        self.assertEqual(overlay.geometry(), window.rect())
        brand = overlay.findChild(QWidget, "startupBrandBlock")
        self.assertIsNotNone(brand)
        self.assertLessEqual(
            abs(brand.geometry().center().y() - overlay.rect().center().y()),
            2,
        )
        self.assertFalse(any(
            label.text() == "Play, discover, and download media"
            for label in window.sidebar.findChildren(QLabel)
        ))


class VideoGridScrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def wheel_scroll_amount(self, view):
        event = QWheelEvent(
            QPointF(20, 20),
            QPointF(20, 20),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        self.qt_app.sendEvent(view.viewport(), event)
        self.qt_app.processEvents()
        return view.verticalScrollBar().value()

    def test_wheel_scroll_animates_and_accumulates_input(self):
        model = HomeFeedModel()
        model.append_items([{"id": str(i), "title": str(i)} for i in range(60)])
        view = VideoGridView()
        view.setGridSize(QSize(320, 316))
        view.setModel(model)
        view.resize(700, 500)
        view.show()
        self.addCleanup(view.close)
        self.qt_app.processEvents()

        initial_value = view.verticalScrollBar().value()
        self.wheel_scroll_amount(view)
        self.wheel_scroll_amount(view)
        target_value = view.scroll_animation.endValue()

        self.assertEqual(
            view.scroll_animation.state(),
            QAbstractAnimation.State.Running,
        )
        self.assertGreaterEqual(target_value - initial_value, 60)
        QTest.qWait(view.scroll_animation.duration() + 30)
        self.assertEqual(view.verticalScrollBar().value(), target_value)

    def test_pixel_scroll_delta_uses_the_same_smooth_animation(self):
        model = HomeFeedModel()
        model.append_items([{"id": str(i), "title": str(i)} for i in range(60)])
        view = VideoGridView()
        view.setGridSize(QSize(320, 316))
        view.setModel(model)
        view.resize(700, 500)
        view.show()
        self.addCleanup(view.close)
        self.qt_app.processEvents()
        event = QWheelEvent(
            QPointF(20, 20),
            QPointF(20, 20),
            QPoint(0, -24),
            QPoint(0, 0),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )

        self.qt_app.sendEvent(view.viewport(), event)

        self.assertEqual(view.scroll_animation.endValue(), 24)
        self.assertEqual(
            view.scroll_animation.state(),
            QAbstractAnimation.State.Running,
        )

    def test_video_and_music_library_views_use_smooth_scrolling(self):
        video_list = VideoLibraryList()
        video_list.addItems([str(index) for index in range(60)])
        music_list = SmoothScrollListWidget()
        music_list.addItems([str(index) for index in range(60)])
        artist_scroll = SmoothScrollArea()
        artist_scroll.setWidgetResizable(True)
        artist_content = QWidget()
        artist_content.setMinimumSize(500, 1800)
        artist_scroll.setWidget(artist_content)
        views = [video_list, music_list, artist_scroll]

        for view in views:
            with self.subTest(view=type(view).__name__):
                view.resize(500, 400)
                view.show()
                self.addCleanup(view.close)
                self.qt_app.processEvents()
                initial_value = view.verticalScrollBar().value()

                self.wheel_scroll_amount(view)

                self.assertEqual(
                    view.scroll_animation.state(),
                    QAbstractAnimation.State.Running,
                )
                self.assertGreater(
                    view.scroll_animation.endValue(),
                    initial_value,
                )

    def test_feed_card_hover_uses_click_cursor_and_empty_space_does_not(self):
        model = HomeFeedModel()
        model.append_items([{"id": "clickable", "title": "Clickable video"}])
        view = VideoGridView()
        view.setGridSize(QSize(320, 316))
        view.setModel(model)
        view.resize(700, 500)
        view.show()
        self.addCleanup(view.close)
        self.qt_app.processEvents()

        card_position = view.visualRect(model.index(0, 0)).center()
        QTest.mouseMove(view.viewport(), card_position)
        self.assertEqual(
            view.viewport().cursor().shape(),
            Qt.CursorShape.PointingHandCursor,
        )

        empty_position = QPoint(
            view.viewport().width() - 2,
            view.viewport().height() - 2,
        )
        QTest.mouseMove(view.viewport(), empty_position)
        self.assertEqual(
            view.viewport().cursor().shape(),
            Qt.CursorShape.ArrowCursor,
        )

    def test_appending_feed_items_preserves_scroll_position(self):
        model = HomeFeedModel()
        model.append_items([{"id": str(i), "title": str(i)} for i in range(60)])
        view = VideoGridView()
        view.setGridSize(QSize(320, 316))
        view.setModel(model)
        view.resize(700, 500)
        view.show()
        self.addCleanup(view.close)
        self.qt_app.processEvents()

        scrollbar = view.verticalScrollBar()
        scrollbar.setValue(min(3000, scrollbar.maximum()))
        scroll_position = scrollbar.value()
        model.append_items([
            {"id": f"new-{i}", "title": f"new {i}"}
            for i in range(20)
        ])
        self.qt_app.processEvents()

        self.assertEqual(scrollbar.value(), scroll_position)
        self.assertGreater(scrollbar.maximum(), scroll_position)


class VlcPlaybackWorkerTests(unittest.TestCase):
    def test_frozen_app_base_dir_uses_executable_folder(self):
        executable = Path(tempfile.gettempdir()) / "KielPlay.exe"
        with patch.object(services.sys, "frozen", True, create=True), patch.object(
            services.sys, "executable", str(executable)
        ):
            self.assertEqual(
                services.application_base_dir(),
                executable.parent.resolve(),
            )

    def test_vlc_runtime_prefers_packaged_runtime(self):
        with tempfile.TemporaryDirectory() as folder:
            app_folder = Path(folder)
            vlc_folder = app_folder / "vlc"
            plugins_folder = vlc_folder / "plugins"
            plugins_folder.mkdir(parents=True)
            (vlc_folder / "libvlc.dll").touch()

            with patch.object(services, "BASE_DIR", app_folder), patch.dict(
                os.environ, {}, clear=True
            ):
                runtime = configure_vlc_runtime()

                self.assertEqual(runtime, vlc_folder)
                self.assertEqual(
                    os.environ["PYTHON_VLC_LIB_PATH"],
                    str(vlc_folder / "libvlc.dll"),
                )
                self.assertEqual(
                    os.environ["PYTHON_VLC_MODULE_PATH"],
                    str(vlc_folder),
                )
                self.assertEqual(
                    os.environ["VLC_PLUGIN_PATH"],
                    str(plugins_folder),
                )

    def test_worker_prepares_stream_without_starting_video_off_ui_thread(self):
        instance = Mock()
        player = Mock()
        media = Mock()
        instance.media_player_new.return_value = player
        instance.media_new.return_value = media
        fake_vlc = ModuleType("vlc")
        fake_vlc.Instance = Mock(return_value=instance)
        worker = VlcPlaybackWorker(
            4,
            {"source": "NASA", "stream_url": "https://example.test/video.mp4"},
        )
        ready = []
        errors = []
        worker.signals.ready.connect(lambda *args: ready.append(args))
        worker.signals.failed.connect(lambda *args: errors.append(args))

        with patch.dict(sys.modules, {"vlc": fake_vlc}), patch.dict(
            os.environ, {"VLC_PLUGIN_PATH": "test-plugins"}
        ):
            worker.run()

        self.assertEqual(errors, [])
        self.assertEqual(len(ready), 1)
        fake_vlc.Instance.assert_called_once_with("--no-osd")
        self.assertEqual(ready[0][0], 4)
        instance.media_new.assert_called_once_with(
            "https://example.test/video.mp4"
        )
        player.set_media.assert_called_once_with(media)
        player.set_hwnd.assert_not_called()
        player.play.assert_not_called()

    def test_archive_resolver_is_reusable_without_player_ui(self):
        response = MagicMock()
        response.json.return_value = {
            "metadata": {
                "licenseurl": "https://creativecommons.org/licenses/by/4.0/",
                "runtime": "00:01:23",
            },
            "files": [{"name": "film.mp4", "size": "1200", "length": "82"}],
        }
        item = {"source_id": "archive-film", "source": "Internet Archive"}
        with patch.object(services.requests, "get", return_value=response):
            media = services.MediaServices.get_archive_media_file(item)

        self.assertIn("/archive-film/film.mp4", media["url"])
        self.assertEqual(media["license"], "CC BY")
        self.assertTrue(media["download_allowed"])
        self.assertEqual(media["duration_seconds"], 83)

    def test_peertube_resolver_is_reusable_without_player_ui(self):
        media = services.MediaServices.get_peertube_media_file({
            "source_id": "video-id",
            "source": "PeerTube",
            "instance_url": "https://videos.example",
            "stream_url": "https://videos.example/files/video.mp4",
            "download_url": "https://videos.example/download/video.mp4",
        })

        self.assertEqual(media["url"], "https://videos.example/files/video.mp4")
        self.assertEqual(
            media["download_url"],
            "https://videos.example/download/video.mp4",
        )

    def test_local_download_resolves_to_a_file_uri(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "offline clip.mp4"
            path.write_bytes(b"video")

            media_url = VlcPlaybackWorker.resolve_stream_url({
                "local_path": str(path),
                "source": "Downloaded",
            })

        self.assertEqual(media_url, path.resolve().as_uri())


class DurationMetadataTests(unittest.TestCase):
    def test_archive_duration_parser_accepts_numeric_and_clock_formats(self):
        self.assertEqual(services.MediaServices.parse_duration_seconds("83.4"), 83)
        self.assertEqual(services.MediaServices.parse_duration_seconds("1:23"), 83)
        self.assertEqual(services.MediaServices.parse_duration_seconds("1:02:03"), 3723)
        self.assertIsNone(services.MediaServices.parse_duration_seconds("unknown"))

    def test_video_duration_falls_back_when_ffprobe_is_incompatible(self):
        with tempfile.TemporaryDirectory() as folder:
            ffprobe = Path(folder) / "ffprobe.exe"
            ffprobe.write_bytes(b"test executable")
            metadata = Mock()
            metadata.info.length = 83.5
            with patch.object(services, "BASE_DIR", Path(folder)), patch.object(
                services,
                "run_media_tool",
                return_value=Mock(
                    returncode=1,
                    stdout="",
                    stderr="incompatible FFmpeg libraries",
                ),
            ) as run_tool, patch.object(
                services,
                "MutagenFile",
                return_value=metadata,
            ):
                duration = services.MediaServices.read_video_duration_with_ffprobe(
                    Path(folder) / "video.mp4"
                )

        self.assertEqual(duration, 83_500)
        run_tool.assert_called_once_with(
            [str(ffprobe), "-version"],
            timeout=5,
        )

    def test_media_tool_environment_excludes_external_ffmpeg_dll_paths(self):
        with patch.dict(
            os.environ,
            {
                "PATH": (
                    r"C:\Windows\System32"
                    + os.pathsep
                    + r"C:\Users\Dell\Documents\credentials\ffmpeg\bin"
                    + os.pathsep
                    + r"C:\Tools"
                )
            },
        ):
            environment = services._media_tool_environment()

        self.assertNotIn("ffmpeg", environment["PATH"].casefold())
        self.assertIn(r"C:\Windows\System32", environment["PATH"])
        self.assertIn(r"C:\Tools", environment["PATH"])

    def test_model_updates_archive_duration_and_reports_unavailable_value(self):
        item = {
            "source": "Internet Archive",
            "source_id": "archive-film",
            "title": "Archive film",
        }
        model = HomeFeedModel()
        model.append_items([item])

        model.set_duration("archive-film", 83)
        self.assertEqual(item["duration_seconds"], 83)
        self.assertNotIn("duration_label", item)

        model.set_duration("archive-film", None)
        self.assertEqual(item["duration_label"], "Duration unavailable")


class PlayerLoadingPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def test_light_theme_icons_and_current_queue_row_have_contrast(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.appearance_mode_preference = "Light"
        window.apply_theme()

        def average_visible_lightness(icon, size):
            image = icon.pixmap(size).toImage()
            visible = [
                image.pixelColor(x, y).lightness()
                for y in range(image.height())
                for x in range(image.width())
                if image.pixelColor(x, y).alpha() > 32
            ]
            self.assertTrue(visible)
            return sum(visible) / len(visible)

        for name in (
            "Home",
            "Video Library",
            "Play Queue",
            "Downloader",
            "Downloaded",
            "Playlists",
            "Settings",
        ):
            with self.subTest(sidebar_icon=name):
                button = window.sidebar_buttons[name]
                self.assertLess(
                    average_visible_lightness(
                        button.icon(),
                        button.iconSize(),
                    ),
                    170,
                )

        for button in (
            window.volume_button,
            window.fullscreen_button,
            window.picture_in_picture_button,
            window.player_more_button,
        ):
            with self.subTest(player_icon=button.accessibleName()):
                self.assertLess(
                    average_visible_lightness(button.icon(), button.iconSize()),
                    170,
                )

        colors = window.theme_colors()
        self.assertIn(
            "QWidget#playQueueCurrentRow QLabel#muted",
            window.styleSheet(),
        )
        self.assertIn(
            f"color: {colors['accent_text']}; background: transparent;",
            window.styleSheet(),
        )

    def test_media_properties_dialog_shows_metadata_and_opens_location(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        with tempfile.TemporaryDirectory() as folder:
            media_path = Path(folder) / "film.mp4"
            media_path.write_bytes(b"media")
            window.current_video_item = {
                "title": "Film",
                "subtitle": "A subtitle",
                "artist": "An artist",
                "duration_seconds": 6095,
                "genre": "Adventure",
                "year": "1997",
                "local_path": str(media_path),
            }
            dialogs = []
            with (
                patch.object(
                    QDialog,
                    "exec",
                    lambda dialog: dialogs.append(dialog) or 0,
                ),
                patch(
                    "kielplay_qt.QDesktopServices.openUrl",
                    return_value=True,
                ) as open_url,
            ):
                window.show_media_properties()
                dialog = dialogs[0]
                self.assertEqual(dialog.windowTitle(), "Properties")
                self.assertEqual(
                    dialog.findChild(
                        QLabel,
                        "mediaPropertyValue_title",
                    ).text(),
                    "Film",
                )
                self.assertEqual(
                    dialog.findChild(
                        QLabel,
                        "mediaPropertyValue_length",
                    ).text(),
                    "1:41:35",
                )
                self.assertEqual(
                    dialog.findChild(
                        QLabel,
                        "mediaPropertyValue_item_type",
                    ).text(),
                    ".mp4",
                )
                self.assertEqual(
                    dialog.findChild(
                        QLabel,
                        "mediaPropertyValue_file_location",
                    ).text(),
                    str(media_path),
                )
                dialog.findChild(
                    QPushButton,
                    "openMediaLocation",
                ).click()
                open_url.assert_called_once()

    def test_player_bar_matches_compact_layout_and_formats_timeline(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.player_controls_row.resize(1080, 72)
        window.player_controls_row.layout().activate()

        self.assertEqual(window.player_cover.size(), QSize(128, 72))
        self.assertEqual(window.seek_slider.objectName(), "playerSeekSlider")
        self.assertEqual(window.volume_slider.minimum(), 0)
        self.assertEqual(window.volume_slider.maximum(), 100)
        self.assertEqual(window.volume_slider.singleStep(), 1)
        self.assertTrue(window.volume_slider.hasTracking())
        self.assertEqual(window.volume_slider.width(), 132)
        self.assertFalse(window.picture_in_picture_button.icon().isNull())
        self.assertEqual(
            window.picture_in_picture_button.accessibleName(),
            "Mini player",
        )
        volume_slider_position = window.volume_slider.mapTo(
            window.player_controls_row,
            QPoint(0, 0),
        )
        self.assertLessEqual(
            volume_slider_position.x() + window.volume_slider.width(),
            window.player_controls_row.width(),
        )
        self.assertEqual(window.play_button.size(), QSize(52, 52))
        play_center_x = (
            window.play_button.mapTo(
                window.player_controls_row,
                QPoint(0, 0),
            ).x()
            + window.play_button.width() / 2
        )
        self.assertAlmostEqual(
            play_center_x,
            window.player_controls_row.width() / 2,
            delta=1,
        )
        player_bar = window.player_controls_row.parentWidget()
        self.assertIs(
            player_bar.layout().itemAt(0).widget(),
            window.player_timeline_row,
        )
        self.assertIs(
            player_bar.layout().itemAt(1).widget(),
            window.player_controls_row,
        )
        self.assertEqual(window.play_button.accessibleName(), "Play")
        self.assertEqual(window.shuffle_button.accessibleName(), "Shuffle")
        self.assertEqual(window.previous_button.accessibleName(), "Previous")
        self.assertEqual(window.next_button.accessibleName(), "Next")
        self.assertEqual(window.repeat_button.accessibleName(), "Repeat off")
        self.assertTrue(window.stop_button.isHidden())
        self.assertEqual(window.elapsed_label.text(), "0:00:00")
        self.assertEqual(
            window.music_library_spinner.accent_color,
            services.ACCENT_PALETTES["KielTech Blue"][0],
        )
        self.assertEqual(window.music_library_spinner.size(), QSize(40, 40))
        self.assertEqual(HomeWindow.format_player_time(186), "0:03:06")
        self.assertEqual(HomeWindow.format_player_time(3661), "1:01:01")
        self.assertEqual(HomeWindow.format_time(186), "03:06")

    def test_clicking_seek_timeline_seeks_to_clicked_position(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"source": "Local video"}
        window.current_duration_seconds = 60
        player = Mock()
        window.vlc_player = player
        window.show()
        window.seek_slider.setEnabled(True)
        self.qt_app.processEvents()

        click_position = QPoint(
            window.seek_slider.width() * 3 // 4,
            window.seek_slider.height() // 2,
        )
        QTest.mouseClick(
            window.seek_slider,
            Qt.MouseButton.LeftButton,
            pos=click_position,
        )

        self.assertGreater(window.seek_slider.value(), 700)
        self.assertLess(window.seek_slider.value(), 800)
        player.set_time.assert_called_once_with(
            int(
                window.seek_slider.value()
                / 1000
                * window.current_duration_seconds
                * 1000
            )
        )

    def test_seek_after_vlc_end_resumes_from_clicked_position(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"source": "Local video"}
        window.current_duration_seconds = 60
        player = Mock()
        player.set_time.return_value = 0
        player.play.return_value = 0
        window.vlc_player = player
        window.show()
        window.seek_slider.setEnabled(True)
        self.qt_app.processEvents()
        window.playback_end_handled = True
        window.set_player_play_state("Replay")

        QTest.mouseClick(
            window.seek_slider,
            Qt.MouseButton.LeftButton,
            pos=QPoint(
                window.seek_slider.width() // 3,
                window.seek_slider.height() // 2,
            ),
        )

        self.assertGreater(window.seek_slider.value(), 200)
        self.assertLess(window.seek_slider.value(), 400)
        player.set_time.assert_called_once_with(
            int(
                window.seek_slider.value()
                / 1000
                * window.current_duration_seconds
                * 1000
            )
        )
        player.play.assert_called_once_with()
        self.assertFalse(window.playback_end_handled)
        self.assertEqual(window.play_button.accessibleName(), "Pause")

    def test_replay_button_restarts_ended_vlc_from_the_beginning(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"source": "Local video"}
        window.playback_end_handled = True
        window.set_player_play_state("Replay")
        player = Mock()
        player.set_time.return_value = 0
        player.play.return_value = 0
        window.vlc_player = player

        window.toggle_playback()

        player.set_time.assert_called_once_with(0)
        player.play.assert_called_once_with()
        self.assertFalse(window.playback_end_handled)
        self.assertEqual(window.play_button.accessibleName(), "Pause")

    def test_dragging_seek_timeline_still_updates_position(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"source": "Local video"}
        window.current_duration_seconds = 60
        player = Mock()
        window.vlc_player = player
        window.show()
        window.seek_slider.setEnabled(True)
        self.qt_app.processEvents()

        slider = window.seek_slider
        start = QPoint(slider.width() // 4, slider.height() // 2)
        end = QPoint(slider.width() * 3 // 4, slider.height() // 2)
        QTest.mousePress(slider, Qt.MouseButton.LeftButton, pos=start)
        move_event = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(end),
            QPointF(end),
            QPointF(slider.mapToGlobal(end)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.qt_app.sendEvent(slider, move_event)
        QTest.mouseRelease(slider, Qt.MouseButton.LeftButton, pos=end)

        self.assertGreater(slider.value(), 700)
        self.assertLess(slider.value(), 800)
        player.set_time.assert_called_once_with(
            int(
                slider.value()
                / 1000
                * window.current_duration_seconds
                * 1000
            )
        )

    def test_main_play_button_pause_glyph_is_legible(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        window.play_button.setEnabled(True)
        window.set_player_play_state("Pause")
        self.qt_app.processEvents()

        image = window.play_button.grab().toImage()
        icon_color = window.play_button.palette().color(
            QPalette.ColorRole.WindowText
        )
        icon_pixels = []
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if color == icon_color:
                    icon_pixels.append((x, y))

        self.assertTrue(icon_pixels)
        self.assertGreaterEqual(
            max(x for x, _ in icon_pixels)
            - min(x for x, _ in icon_pixels)
            + 1,
            15,
        )
        self.assertGreaterEqual(
            max(y for _, y in icon_pixels)
            - min(y for _, y in icon_pixels)
            + 1,
            19,
        )

    def test_main_play_button_replay_state_uses_the_plain_play_glyph(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        window.play_button.setEnabled(True)
        window.set_player_play_state("Play")
        self.qt_app.processEvents()
        play_image = window.play_button.grab().toImage()

        window.set_player_play_state("Replay")
        self.qt_app.processEvents()
        replay_image = window.play_button.grab().toImage()

        self.assertEqual(window.play_button.text(), "▶")
        self.assertEqual(window.play_button.accessibleName(), "Replay")
        self.assertEqual(play_image, replay_image)
        ring_colors = [
            play_image.pixelColor(x, y)
            for y in range(play_image.height())
            for x in range(play_image.width())
            if min(
                x,
                y,
                play_image.width() - 1 - x,
                play_image.height() - 1 - y,
            ) <= 5
        ]
        self.assertTrue(
            any(color.blue() > color.red() + 30 for color in ring_colors)
        )

    def test_youtube_source_is_not_repeated_in_player_subtitle(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)

        with patch.object(window, "update_player_cover"), patch.object(
            window,
            "set_player_loading_overlay",
        ), patch.object(window, "start_youtube_playback"):
            window.play_video_item({
                "title": "Sample video",
                "source": services.YOUTUBE_SOURCE,
            })

        self.assertEqual(window.player_subtitle.text(), "")

    def test_local_video_source_is_not_shown_in_player_subtitle(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.thread_pool.start = lambda _worker: None

        with patch.object(window, "update_player_cover"):
            window.play_video_item({
                "title": "Sample video",
                "source": "Local video",
                "local_path": "C:\\Videos\\sample.mp4",
            })

        self.assertEqual(window.player_subtitle.text(), "")

    def test_volume_and_fullscreen_work_without_selected_media(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()

        self.assertIsNone(window.current_video_item)
        self.assertTrue(window.volume_slider.isEnabled())
        self.assertTrue(window.fullscreen_button.isEnabled())
        window.volume_slider.setValue(43)
        self.assertEqual(window.volume_slider.value(), 43)
        window.stop_playback()
        self.assertTrue(window.volume_slider.isEnabled())
        self.assertTrue(window.fullscreen_button.isEnabled())

        window.fullscreen_button.click()
        self.qt_app.processEvents()
        self.assertTrue(window.isFullScreen())
        window.fullscreen_button.click()
        self.qt_app.processEvents()
        self.assertFalse(window.isFullScreen())

    def test_mini_player_toggle_restores_window_and_page(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample video"}
        window.show_player_page()
        window.show()
        self.qt_app.processEvents()
        original_geometry = window.geometry()
        original_page = window.content_stack.currentWidget()
        original_page_name = window.current_page_name
        original_sidebar_visible = not window.sidebar.isHidden()
        original_volume_slider_width = window.volume_slider.width()
        original_title_size_policy = window.player_title.sizePolicy()
        original_controls_visibility = {
            "cover": not window.player_cover.isHidden(),
            "shuffle": not window.shuffle_button.isHidden(),
            "previous": not window.previous_button.isHidden(),
            "next": not window.next_button.isHidden(),
            "repeat": not window.repeat_button.isHidden(),
        }

        window.picture_in_picture_button.click()
        self.qt_app.processEvents()
        self.assertTrue(window.mini_player_active)
        self.assertEqual(window.size(), QSize(520, 360))
        self.assertIs(window.content_stack.currentWidget(), window.player_page)
        self.assertTrue(window.sidebar.isHidden())
        self.assertTrue(window.player_cover.isHidden())
        self.assertTrue(window.shuffle_button.isHidden())
        self.assertTrue(window.previous_button.isHidden())
        self.assertTrue(window.next_button.isHidden())
        self.assertTrue(window.repeat_button.isHidden())
        self.assertEqual(window.volume_slider.width(), 80)
        compact_controls = (
            window.player_title,
            window.play_button,
            window.volume_button,
            window.volume_slider,
            window.fullscreen_button,
            window.picture_in_picture_button,
            window.player_more_button,
        )
        control_bounds = [
            (
                control.mapTo(window.player_controls_row, QPoint(0, 0)).x(),
                control.width(),
            )
            for control in compact_controls
        ]
        for (left, width), (next_left, _) in zip(
            control_bounds,
            control_bounds[1:],
        ):
            self.assertLessEqual(left + width, next_left)
        self.assertLessEqual(
            control_bounds[-1][0] + control_bounds[-1][1],
            window.player_controls_row.width(),
        )
        self.assertTrue(
            window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        )
        self.assertEqual(
            window.picture_in_picture_button.accessibleName(),
            "Exit mini player",
        )

        window.picture_in_picture_button.click()
        self.qt_app.processEvents()
        self.assertFalse(window.mini_player_active)
        self.assertIs(window.content_stack.currentWidget(), original_page)
        self.assertEqual(window.current_page_name, original_page_name)
        self.assertEqual(window.geometry(), original_geometry)
        self.assertEqual(
            not window.sidebar.isHidden(),
            original_sidebar_visible,
        )
        self.assertEqual(
            not window.player_cover.isHidden(),
            original_controls_visibility["cover"],
        )
        self.assertEqual(
            not window.shuffle_button.isHidden(),
            original_controls_visibility["shuffle"],
        )
        self.assertEqual(
            not window.previous_button.isHidden(),
            original_controls_visibility["previous"],
        )
        self.assertEqual(
            not window.next_button.isHidden(),
            original_controls_visibility["next"],
        )
        self.assertEqual(
            not window.repeat_button.isHidden(),
            original_controls_visibility["repeat"],
        )
        self.assertEqual(window.volume_slider.width(), original_volume_slider_width)
        self.assertEqual(
            window.player_title.sizePolicy(),
            original_title_size_policy,
        )
        self.assertFalse(
            window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
        )

    def test_mini_player_accepts_music_waiting_to_resume(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.playback_items = [{"local_path": "C:\\Music\\sample.mp3"}]
        window.playback_index = 0
        window.restored_music_pending = True
        window.show()
        self.qt_app.processEvents()

        self.assertTrue(window.toggle_mini_player())
        self.assertTrue(window.mini_player_active)
        self.assertIs(
            window.content_stack.currentWidget(),
            window.player_page,
        )
        self.assertTrue(window.exit_mini_player())

    def test_offline_empty_state_keeps_guidance_without_redundant_app_message(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)

        window.show_home_empty_state(True)

        self.assertEqual(
            window.home_empty_message.text(),
            "Check your internet connection, then try again.",
        )
        self.assertNotIn(
            "KielPlay couldn't connect to any video sources",
            window.home_empty_message.text(),
        )

    def test_downloader_note_explains_permission_with_public_links(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)

        note = next(
            label
            for label in window.downloader_page.findChildren(QLabel)
            if "public link alone" in label.text()
        )

        self.assertIn("own", note.text())
        self.assertIn("license", note.text())
        self.assertIn("creator or platform", note.text())

    def test_volume_button_mutes_and_restores_previous_level(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.volume_slider.setValue(42)
        self.assertEqual(window.volume_button.text(), "")
        self.assertFalse(window.volume_button.icon().isNull())

        window.volume_button.click()
        self.assertEqual(window.volume_slider.value(), 0)
        self.assertEqual(window.volume_button.accessibleName(), "Unmute")

        window.volume_button.click()
        self.assertEqual(window.volume_slider.value(), 42)
        self.assertEqual(window.volume_button.accessibleName(), "Mute")

    def test_volume_slider_coalesces_backend_updates(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        player = Mock()
        window.vlc_player = player

        window.volume_slider.setValue(32)
        window.volume_slider.setValue(61)

        player.audio_set_volume.assert_not_called()
        window.apply_pending_volume()
        player.audio_set_volume.assert_called_once_with(61)
        player.audio_set_mute.assert_called_once_with(False)

        window.volume_slider.setValue(0)
        window.apply_pending_volume()
        player.audio_set_mute.assert_called_with(True)

    def test_volume_slider_updates_during_continuous_drag(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        player = Mock()
        window.vlc_player = player

        for value in (20, 30, 40, 50, 60):
            window.volume_slider.setValue(value)
            QTest.qWait(12)

        self.assertGreaterEqual(player.audio_set_volume.call_count, 1)
        self.assertLess(
            player.audio_set_volume.call_count,
            5,
        )
        window.apply_pending_volume()
        self.assertEqual(
            player.audio_set_volume.call_args.args[0],
            60,
        )

    def test_youtube_volume_slider_sends_selected_value(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {
            "source": services.YOUTUBE_SOURCE,
            "title": "Sample video",
        }
        window.playback_request_id = 7
        window.add_history = Mock()
        window.send_youtube_command = Mock(return_value=True)

        window.handle_youtube_message({"type": "ready"}, 7)

        self.assertTrue(window.volume_slider.isEnabled())
        window.send_youtube_command.assert_called_once_with(
            "volume",
            value=70,
        )
        window.volume_slider.setValue(37)
        window.apply_pending_volume()
        window.send_youtube_command.assert_called_with(
            "volume",
            value=37,
        )

    def test_volume_icon_uses_outline_speaker_and_waves(self):
        image = create_volume_icon(70).toImage()

        self.assertEqual(image.pixelColor(10, 16).alpha(), 0)
        self.assertGreater(image.pixelColor(21, 7).alpha(), 0)
        self.assertGreater(image.pixelColor(25, 10).alpha(), 0)

        loud_image = create_volume_icon(100).toImage()
        self.assertGreater(loud_image.pixelColor(30, 14).alpha(), 0)
        self.assertEqual(loud_image.pixelColor(31, 14).alpha(), 0)

    def test_spacebar_toggles_playback_outside_text_and_button_controls(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()
        window.setFocus()

        with patch.object(window, "toggle_playback") as toggle:
            QTest.keyClick(window, Qt.Key.Key_Space)
            toggle.assert_called_once_with()

        window.search.setFocus()
        with patch.object(window, "toggle_playback") as toggle:
            QTest.keyClick(window.search, Qt.Key.Key_Space)
            toggle.assert_not_called()

        window.content_stack.setCurrentWidget(window.video_library_page)
        window.video_library_list.setFocus()
        with patch.object(window, "toggle_playback") as toggle:
            QTest.keyClick(window.video_library_list, Qt.Key.Key_Space)
            toggle.assert_not_called()

    def test_sidebar_click_after_fullscreen_does_not_toggle_playback(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample video"}
        window.show()
        self.qt_app.processEvents()

        window.enter_immersive_player()
        self.qt_app.processEvents()
        window.exit_immersive_player()
        self.qt_app.processEvents()

        with patch.object(window, "toggle_playback") as toggle:
            QTest.mouseClick(
                window.sidebar_buttons["Video Library"],
                Qt.MouseButton.LeftButton,
            )
            toggle.assert_not_called()

    def test_immersive_player_overlay_hides_and_returns_on_activity(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.sidebar_visible = True
        window.settings["sidebar_visible"] = True
        window.sidebar.setVisible(True)
        window.update_sidebar_toggle_button()
        window.current_video_item = {"title": "Hercules"}
        window.show()
        self.qt_app.processEvents()
        surface_id = int(window.player_surface.winId())
        normal_fullscreen_icon = (
            window.fullscreen_button.icon().pixmap(QSize(32, 32)).toImage()
        )
        self.assertTrue(window.player_page_header.isHidden())
        self.assertTrue(window.player_page_title.text() == "")

        window.enter_immersive_player()
        QTest.qWait(120)

        self.assertTrue(window.immersive_player_active)
        self.assertTrue(window.isFullScreen())
        self.assertTrue(window.seek_slider.property("immersive"))
        self.assertEqual(
            window.fullscreen_button.toolTip(),
            "Exit fullscreen",
        )
        self.assertNotEqual(
            window.fullscreen_button.icon().pixmap(QSize(32, 32)).toImage(),
            normal_fullscreen_icon,
        )
        self.assertTrue(window.zoom_to_fill)
        self.assertTrue(window.sidebar.isHidden())
        self.assertTrue(window.player_surface.isVisible())
        self.assertTrue(hasattr(window, "player_loading_overlay"))
        self.assertIs(
            window.player_loading_overlay.parentWidget(),
            window.player_surface,
        )
        self.assertEqual(int(window.player_surface.winId()), surface_id)
        self.assertEqual(
            window.player_overlay_host.y(),
            window.player_container.height() - window.player_bar.height(),
        )
        self.assertEqual(
            window.player_overlay_host.height(),
            window.player_bar.height(),
        )
        self.assertEqual(
            window.player_bar.y() + window.player_bar.height(),
            window.player_overlay_host.height(),
        )
        self.assertIs(
            window.player_bar.parentWidget(),
            window.player_overlay_host,
        )
        self.assertEqual(window.player_controls_timer.interval(), 3000)
        self.assertTrue(window.player_pointer_watch_timer.isActive())
        self.assertFalse(hasattr(window, "immersive_top_overlay"))

        window.hide_player_controls()
        self.assertTrue(window.player_controls_hidden)
        self.assertEqual(
            window.player_controls_animation.endValue().y(),
            window.player_overlay_host.height(),
        )
        window.eventFilter(
            window.player_surface,
            QEvent(QEvent.Type.MouseMove),
        )
        self.assertFalse(window.player_controls_hidden)
        self.assertTrue(window.player_controls_timer.isActive())

        window.exit_immersive_player()
        self.assertFalse(window.immersive_player_active)
        self.assertFalse(window.isFullScreen())
        self.assertFalse(window.seek_slider.property("immersive"))
        self.assertEqual(window.fullscreen_button.toolTip(), "Fullscreen")
        self.assertEqual(
            window.fullscreen_button.icon().pixmap(QSize(32, 32)).toImage(),
            normal_fullscreen_icon,
        )
        self.assertFalse(window.sidebar.isHidden())
        self.assertIsNot(window.player_bar.parentWidget(), window.player_overlay_host)

    def test_fullscreen_player_controls_hide_after_three_seconds_idle(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Hercules"}
        window.show()
        self.qt_app.processEvents()

        window.enter_immersive_player()
        self.assertEqual(window.player_controls_timer.interval(), 3000)
        QTest.qWait(3100)

        self.assertTrue(window.player_controls_hidden)
        QTest.qWait(260)
        self.assertTrue(window.player_overlay_host.isHidden())

    def test_fullscreen_player_overlay_resize_finishes_hidden_controls(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        self.addCleanup(window.exit_immersive_player)
        window.current_video_item = {"title": "Fullscreen video"}
        window.show()
        self.qt_app.processEvents()
        window.enter_immersive_player()
        self.qt_app.processEvents()

        window.hide_player_controls()
        window.player_overlay_host.resize(
            window.player_overlay_host.width() + 1,
            window.player_overlay_host.height() + 1,
        )

        self.assertTrue(window.player_controls_hidden)
        self.assertTrue(window.player_overlay_host.isHidden())

    def test_fullscreen_buttons_keep_their_own_actions(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Fullscreen video"}
        window.shuffle_button.setEnabled(True)
        window.show()
        self.qt_app.processEvents()
        window.enter_immersive_player()
        self.addCleanup(window.exit_immersive_player)

        with patch.object(window, "toggle_playback") as toggle_playback:
            QTest.mouseClick(
                window.shuffle_button,
                Qt.MouseButton.LeftButton,
            )
            self.assertTrue(window.shuffle_enabled)
            QTest.mouseClick(
                window.fullscreen_button,
                Qt.MouseButton.LeftButton,
            )

        toggle_playback.assert_not_called()
        self.assertFalse(window.immersive_player_active)

    def test_mouse_activity_does_not_raise_fullscreen_overlay_repeatedly(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()
        window.immersive_player_active = True
        window.player_overlay_host.show()
        window.player_controls_hidden = False

        with patch.object(window.player_overlay_host, "raise_") as raise_overlay, \
             patch.object(window, "animate_player_bar_overlay") as animate:
            window.show_player_controls()
            window.show_player_controls()
            raise_overlay.assert_not_called()
            animate.assert_not_called()
            self.assertTrue(window.player_controls_timer.isActive())

            window.player_controls_hidden = True
            window.show_player_controls()

        raise_overlay.assert_not_called()
        animate.assert_called_once_with(True)
        self.assertFalse(window.player_controls_hidden)

    def test_pointer_poll_reveals_controls_over_native_fullscreen_video(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.immersive_player_active = True
        window.player_pointer_last_position = QPoint(10, 10)

        with patch.object(window, "frameGeometry", return_value=QRect(0, 0, 100, 100)), \
             patch("kielplay_qt.QCursor.pos", return_value=QPoint(20, 20)), \
             patch.object(window, "show_player_controls") as show_controls:
            window.check_player_pointer_activity()

        show_controls.assert_called_once_with()
        self.assertEqual(window.player_pointer_last_position, QPoint(20, 20))

        with patch("kielplay_qt.QCursor.pos", return_value=QPoint(20, 20)), \
             patch.object(window, "show_player_controls") as show_controls:
            window.check_player_pointer_activity()
        show_controls.assert_not_called()

    def test_player_surface_single_click_toggles_and_shows_temporary_indicator(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample video"}
        window.show()
        window.show_player_page()
        self.qt_app.processEvents()
        window.set_player_play_state("Pause")

        with patch.object(window, "toggle_playback") as toggle:
            QTest.mouseClick(window.player_surface, Qt.MouseButton.LeftButton)
            self.assertTrue(window.player_surface_click_timer.isActive())
            QTest.qWait(QApplication.doubleClickInterval() + 100)
            toggle.assert_called_once_with()

        self.assertEqual(window.player_gesture_overlay.text(), "▶")
        self.assertFalse(window.player_gesture_overlay.isHidden())
        self.assertTrue(window.player_gesture_overlay_timer.isActive())
        QTest.qWait(900)
        self.assertTrue(window.player_gesture_overlay.isHidden())

    def test_player_surface_double_click_cancels_pending_single_click(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample video"}
        window.show()
        window.show_player_page()
        self.qt_app.processEvents()
        surface_point = window.player_surface.rect().center()
        global_point = window.player_surface.mapToGlobal(surface_point)

        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(surface_point),
            QPointF(global_point),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        double_click = QMouseEvent(
            QEvent.Type.MouseButtonDblClick,
            QPointF(surface_point),
            QPointF(global_point),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        window.eventFilter(window.player_surface, release)
        self.assertTrue(window.player_surface_click_timer.isActive())
        with patch.object(window, "toggle_fullscreen") as toggle_fullscreen, \
             patch.object(window, "show_player_controls"):
            window.eventFilter(window.player_surface, double_click)
            toggle_fullscreen.assert_called_once_with()
        self.assertFalse(window.player_surface_click_timer.isActive())
        self.assertTrue(window.player_surface_click_release_suppressed)

        window.eventFilter(window.player_surface, release)
        self.assertFalse(window.player_surface_click_release_suppressed)
        self.assertFalse(window.player_surface_click_timer.isActive())

    def test_player_overlay_double_click_routes_fullscreen_toggle(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample video"}
        window.show()
        window.enter_immersive_player()
        self.qt_app.processEvents()
        overlay = window.player_overlay_host
        point = overlay.rect().center()
        global_point = overlay.mapToGlobal(point)
        double_click = QMouseEvent(
            QEvent.Type.MouseButtonDblClick,
            QPointF(point),
            QPointF(global_point),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        with patch.object(window, "toggle_fullscreen") as toggle_fullscreen, \
             patch.object(window, "show_player_controls"):
            self.assertTrue(window.eventFilter(overlay, double_click))

        toggle_fullscreen.assert_called_once_with()

    def test_player_more_button_preserves_menu_action_and_cancels_pending_click(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample video"}
        window.show()
        self.qt_app.processEvents()
        window.enter_immersive_player()
        self.qt_app.processEvents()
        menu = Mock()
        window.player_surface_click_timer.start()
        window.player_surface_click_release_suppressed = True

        with patch.object(window, "toggle_playback") as toggle_playback, \
             patch.object(window, "build_player_menu", return_value=menu), \
             patch.object(window, "player_menu_popup_position", return_value=QPoint(0, 0)):
            QTest.mouseClick(
                window.player_more_button,
                Qt.MouseButton.LeftButton,
            )

        menu.exec.assert_called_once_with(QPoint(0, 0))
        toggle_playback.assert_not_called()
        self.assertFalse(window.player_surface_click_timer.isActive())
        self.assertFalse(window.player_surface_click_release_suppressed)

    def test_local_vlc_video_keeps_surface_composited_for_player_controls(self):
        with (
            patch.object(HomeWindow, "start_feed", lambda _window: None),
            patch.object(
                HomeWindow,
                "show_video_library",
                lambda _window: None,
            ),
            patch.object(
                HomeWindow,
                "refresh_downloaded_media",
                lambda _window: None,
            ),
            patch.object(
                HomeWindow,
                "restore_last_music_playback",
                lambda _window: None,
            ),
        ):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()
        window.thread_pool.start = lambda _worker: None

        with patch.object(window, "update_player_cover"):
            window.play_home_item({
                "title": "Sample video",
                "local_path": "C:\\Videos\\sample.mp4",
            })
        self.qt_app.processEvents()

        self.assertFalse(
            window.player_surface.testAttribute(
                Qt.WidgetAttribute.WA_NativeWindow
            )
        )
        self.assertIs(
            window.content_stack.currentWidget(),
            window.player_page,
        )
        self.assertTrue(window.player_surface.isVisible())

    def test_youtube_surface_gestures_update_fullscreen_and_indicator(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        request_id = window.playback_request_id

        with patch.object(window, "toggle_fullscreen") as toggle_fullscreen, \
             patch.object(window, "show_player_controls"):
            window.handle_youtube_message(
                {"type": "gesture", "action": "fullscreen"},
                request_id,
            )
            toggle_fullscreen.assert_called_once_with()

        window.handle_youtube_message(
            {
                "type": "gesture",
                "action": "playback",
                "playing": True,
            },
            request_id,
        )
        self.assertEqual(window.player_gesture_overlay.text(), "Ⅱ")
        self.assertTrue(window.player_gesture_overlay_timer.isActive())

    def test_player_transport_button_click_is_not_a_surface_gesture(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        event = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(5, 5),
            QPointF(window.play_button.mapToGlobal(QPoint(5, 5))),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )

        self.assertFalse(window.eventFilter(window.play_button, event))
        self.assertFalse(window.player_surface_click_timer.isActive())

    def test_hidden_fullscreen_video_controls_leave_video_surface_uncovered(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {
            "title": "Video",
            "stream_url": "https://example.test/video.mp4",
        }
        window.show()
        self.qt_app.processEvents()

        window.enter_immersive_player()
        QTest.qWait(300)

        self.assertEqual(
            window.player_overlay_host.height(),
            window.player_bar.height(),
        )
        window.hide_player_controls()
        QTest.qWait(300)
        self.assertTrue(window.player_overlay_host.isHidden())

        window.eventFilter(
            window.player_surface,
            QEvent(QEvent.Type.MouseMove),
        )
        self.assertFalse(window.player_overlay_host.isHidden())
        self.assertFalse(window.player_controls_hidden)

        window.exit_immersive_player()

    def test_immersive_audio_shows_artwork_tile_but_video_does_not(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.player_overlay_host.resize(1000, 700)
        window.current_video_item = {
            "local_path": "C:\\Music\\sample.mp3",
            "title": "Sample",
        }
        window.immersive_player_active = True
        image = QImage(80, 40, QImage.Format.Format_RGB32)
        image.fill(QColor("#dd6633"))
        window.set_player_artwork_image(image)

        artwork = window.immersive_audio_artwork
        self.assertFalse(artwork.isHidden())
        self.assertEqual(artwork.width(), 240)
        self.assertEqual(artwork.height(), 240)
        self.assertEqual(
            window.immersive_audio_artwork_image.pixmap().size(),
            QSize(238, 238),
        )

        window.current_video_item = {"title": "Video"}
        window.position_immersive_audio_artwork()
        self.assertTrue(artwork.isHidden())

    def test_vlc_frame_bridge_delivers_latest_frame_without_backlog(self):
        bridge = VlcVideoFrameBridge()
        delivered = []
        bridge.frame_ready.connect(delivered.append)
        first = QImage(4, 4, QImage.Format.Format_RGB32)
        latest = QImage(4, 4, QImage.Format.Format_RGB32)

        bridge.publish(first)
        bridge.publish(latest)
        self.qt_app.processEvents()

        self.assertEqual(delivered, [latest])

    def test_vlc_decoded_frame_is_shared_with_player_bar_preview(self):
        fake_vlc = SimpleNamespace(
            CallbackDecorators=SimpleNamespace(
                VideoLockCb=lambda callback: callback,
                VideoUnlockCb=lambda callback: callback,
                VideoDisplayCb=lambda callback: callback,
            )
        )
        bridge = VlcVideoFrameBridge()
        renderer = VlcVideoFrameRenderer(fake_vlc, bridge)
        chroma = ctypes.create_string_buffer(4)
        width = (ctypes.c_uint * 1)(2)
        height = (ctypes.c_uint * 1)(2)
        pitches = (ctypes.c_uint * 1)()
        lines = (ctypes.c_uint * 1)()

        self.assertEqual(
            renderer._setup_format(
                None,
                chroma,
                width,
                height,
                pitches,
                lines,
            ),
            1,
        )
        self.assertEqual(chroma.raw, b"RV32")
        self.assertEqual((width[0], height[0]), (2, 2))
        planes = (ctypes.c_void_p * 1)()
        picture = renderer._lock_frame(None, planes)
        row = bytes([0x33, 0x22, 0x11, 0xFF] * 2) + bytes(24)
        ctypes.memmove(planes[0], row * 2, len(row) * 2)

        delivered = []
        bridge.frame_ready.connect(delivered.append)
        renderer._display_frame(None, picture)
        self.qt_app.processEvents()
        renderer.close()

        self.assertEqual(len(delivered), 1)
        self.assertEqual(
            delivered[0].pixelColor(0, 0),
            QColor("#112233"),
        )
        self.assertEqual(pitches[0], 32)
        self.assertEqual(lines[0], 2)

    def test_vlc_ready_uses_shared_frame_renderer_not_timed_snapshots(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        with tempfile.TemporaryDirectory() as folder:
            media_path = Path(folder) / "sample.mp4"
            media_path.touch()
            window.current_video_item = {
                "title": "Sample video",
                "local_path": str(media_path),
            }
            window.playback_request_id = 4
            player = Mock()
            player.play.return_value = 0

            fake_vlc = ModuleType("vlc")
            fake_vlc.CallbackDecorators = SimpleNamespace(
                VideoLockCb=lambda callback: callback,
                VideoUnlockCb=lambda callback: callback,
                VideoDisplayCb=lambda callback: callback,
            )
            with patch.dict("sys.modules", {"vlc": fake_vlc}), patch.object(
                window,
                "save_last_music_playback",
            ), patch.object(window, "add_history"):
                window.vlc_playback_ready(4, Mock(), player)

            self.assertIsNotNone(window.vlc_frame_renderer)
            self.assertFalse(window.player_video_preview_timer.isActive())
            player.video_set_callbacks.assert_called_once()
            player.video_set_format_callbacks.assert_called_once()

    def test_vlc_video_frame_updates_surface_and_player_bar_from_same_image(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        bridge = VlcVideoFrameBridge()
        window.vlc_frame_bridge = bridge
        image = QImage(16, 9, QImage.Format.Format_RGB32)
        image.fill(QColor("#dd6633"))

        window.vlc_video_frame_ready(window.playback_request_id, image, bridge)

        self.assertEqual(
            window.player_surface.video_frame.pixelColor(0, 0),
            QColor("#dd6633"),
        )
        self.assertFalse(window.player_cover.pixmap().isNull())

    def test_vlc_video_frame_ignores_frames_from_previous_playback(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        bridge = VlcVideoFrameBridge()
        window.vlc_frame_bridge = bridge
        image = QImage(16, 9, QImage.Format.Format_RGB32)
        image.fill(QColor("#dd6633"))

        window.vlc_video_frame_ready(
            window.playback_request_id - 1,
            image,
            bridge,
        )

        self.assertTrue(window.player_surface.video_frame.isNull())
        self.assertTrue(window.player_cover.pixmap().isNull())

    def test_youtube_player_bar_uses_captured_video_frames(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {
            "title": "Sample YouTube video",
            "source": services.YOUTUBE_SOURCE,
        }
        image = QImage(160, 90, QImage.Format.Format_RGB32)
        image.fill(QColor("#dd6633"))
        with tempfile.TemporaryDirectory() as folder:
            frame_path = Path(folder) / "frame.jpg"
            self.assertTrue(image.save(str(frame_path)))
            encoded = base64.b64encode(
                frame_path.read_bytes()
            ).decode("ascii")
        request_id = window.playback_request_id

        window.handle_youtube_message(
            {"type": "frame", "data": encoded},
            request_id,
        )
        self.assertFalse(window.player_cover.pixmap().isNull())

        with patch.object(window, "add_history"), patch.object(
            window,
            "apply_pending_volume",
        ):
            window.handle_youtube_message({"type": "ready"}, request_id)
        self.assertEqual(window.player_video_preview_timer.interval(), 1000)
        self.assertTrue(window.player_video_preview_timer.isActive())

        with patch.object(window, "send_youtube_command") as send_command:
            window.update_player_video_preview()
        send_command.assert_called_once_with("capture")

    def test_clicking_player_cover_toggles_immersive_player(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample"}
        window.show()
        self.qt_app.processEvents()

        with patch.object(window, "toggle_fullscreen") as toggle:
            QTest.mouseClick(
                window.player_cover,
                Qt.MouseButton.LeftButton,
            )

        toggle.assert_called_once_with()

    def test_clicking_player_metadata_toggles_immersive_player(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample"}
        window.player_title.setText("Sample")
        window.player_subtitle.setText("Music Library")
        window.show()
        self.qt_app.processEvents()

        with patch.object(window, "toggle_fullscreen") as toggle:
            QTest.mouseClick(
                window.player_title,
                Qt.MouseButton.LeftButton,
            )
            QTest.mouseClick(
                window.player_subtitle,
                Qt.MouseButton.LeftButton,
            )

        self.assertEqual(toggle.call_count, 2)

    def test_video_cover_and_metadata_toggle_native_window_mode(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {
            "title": "Sample video",
            "source": "Local video",
        }
        window.player_title.setText("Sample video")
        window.player_subtitle.setText("Local video")
        window.show()
        self.qt_app.processEvents()

        QTest.mouseClick(
            window.player_cover,
            Qt.MouseButton.LeftButton,
        )
        self.assertTrue(window.immersive_player_active)
        self.assertTrue(window.isFullScreen())

        QTest.mouseClick(
            window.player_title,
            Qt.MouseButton.LeftButton,
        )
        self.assertFalse(window.immersive_player_active)
        self.assertFalse(window.isFullScreen())

    def test_player_options_menu_is_styled_and_opens_in_available_space(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"title": "Sample video"}
        window.resize(1100, 760)
        window.show()
        self.qt_app.processEvents()

        menu = window.build_player_menu()
        position = window.player_menu_popup_position(menu)
        self.assertEqual(menu.objectName(), "playerOptionsMenu")
        self.assertEqual(
            [
                action.text()
                for action in menu.actions()
                if not action.isSeparator()
            ],
            [
                "Properties",
                "Equalizer",
                "Speed",
                "Skip back 10 seconds",
                "Skip forward 30 seconds",
                "Video settings",
                "Stop playback",
            ],
        )
        video_menu = next(
            action.menu()
            for action in menu.actions()
            if action.menu() is not None
            and action.menu().objectName() == "playerVideoSettingsMenu"
        )
        self.assertEqual(
            [action.text() for action in video_menu.actions()],
            [
                "Rotate video 90°",
                "Zoom to fill",
                "Video enhancements",
            ],
        )
        self.assertNotIn(
            "Cast to device",
            [action.text() for action in menu.actions()],
        )
        self.assertTrue(all(
            not action.icon().isNull()
            for action in menu.actions()
            if not action.isSeparator()
        ))
        screen = self.qt_app.screenAt(position)
        self.assertIsNotNone(screen)
        self.assertTrue(
            screen.availableGeometry().contains(
                QRect(position, menu.sizeHint())
            )
        )
        self.assertLess(
            position.y() + menu.sizeHint().height(),
            window.player_more_button.mapToGlobal(QPoint(0, 0)).y(),
        )
        self.assertIn("playerOptionsMenu::item", window.styleSheet())

    def test_player_more_button_uses_a_larger_three_dot_icon(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        image = window.player_more_button.icon().pixmap(
            window.player_more_button.iconSize()
        ).toImage()
        dot_runs = 0
        inside_dot = False
        for x in range(image.width()):
            pixel_is_visible = (
                image.pixelColor(x, image.height() // 2).alpha() > 0
            )
            if pixel_is_visible and not inside_dot:
                dot_runs += 1
            inside_dot = pixel_is_visible

        self.assertEqual(dot_runs, 3)
        self.assertEqual(window.player_more_button.iconSize(), QSize(30, 30))

    def test_clipchamp_menu_action_is_limited_to_local_video_and_launches_file(self):
        with tempfile.TemporaryDirectory() as folder:
            video_path = Path(folder) / "sample.mp4"
            video_path.write_bytes(b"video")
            launcher = Path(folder) / "Clipchamp.exe"
            launcher.write_bytes(b"launcher")
            with patch.object(HomeWindow, "start_feed", lambda _window: None):
                window = HomeWindow()
            self.addCleanup(window.close)
            window.current_video_item = {"local_path": str(video_path)}

            with patch.object(
                HomeWindow,
                "find_clipchamp_launcher",
                return_value=None,
            ) as find_launcher:
                unavailable_menu = window.build_player_menu()
            find_launcher.assert_called_once_with(include_store_apps=False)
            unavailable_action = next(
                action
                for action in unavailable_menu.actions()
                if action.text() == "Edit with Clipchamp"
            )
            self.assertFalse(unavailable_action.isEnabled())
            unavailable_menu.deleteLater()

            with patch.object(
                HomeWindow,
                "find_clipchamp_launcher",
                return_value=launcher,
            ):
                menu = window.build_player_menu()
            clipchamp_action = next(
                action
                for action in menu.actions()
                if action.text() == "Edit with Clipchamp"
            )
            self.assertTrue(clipchamp_action.isEnabled())
            with (
                patch.object(
                    HomeWindow,
                    "find_clipchamp_launcher",
                    return_value=launcher,
                ),
                patch("kielplay_qt.os.startfile", create=True) as startfile,
            ):
                clipchamp_action.trigger()
            startfile.assert_called_once_with(
                str(launcher),
                arguments=subprocess.list2cmdline([str(video_path)]),
            )
            menu.deleteLater()

            window.current_video_item = {
                "local_path": str(video_path.with_suffix(".mp3"))
            }
            with patch.object(
                HomeWindow,
                "find_clipchamp_launcher",
                return_value=launcher,
            ):
                audio_menu = window.build_player_menu()
            self.assertFalse(any(
                action.text() == "Edit with Clipchamp"
                for action in audio_menu.actions()
            ))
            audio_menu.deleteLater()

    def test_player_menu_clipchamp_lookup_does_not_start_powershell(self):
        with (
            patch("kielplay_qt.shutil.which", return_value=None),
            patch.dict("kielplay_qt.os.environ", {}, clear=True),
            patch("kielplay_qt.subprocess.run") as run,
        ):
            self.assertIsNone(
                HomeWindow.find_clipchamp_launcher(
                    include_store_apps=False
                )
            )

        run.assert_not_called()

    def test_clipchamp_store_app_uses_registered_windows_launcher_and_toast(self):
        app_id = "Clipchamp.Clipchamp_test!App"
        with (
            patch("kielplay_qt.shutil.which", return_value=None),
            patch.dict("kielplay_qt.os.environ", {}, clear=True),
            patch(
                "kielplay_qt.subprocess.run",
                return_value=subprocess.CompletedProcess(
                    args=[],
                    returncode=0,
                    stdout=app_id,
                    stderr="",
                ),
            ) as query_apps,
        ):
            launcher = HomeWindow.find_clipchamp_launcher()

        self.assertEqual(
            launcher,
            f"shell:AppsFolder\\{app_id}",
        )
        self.assertEqual(query_apps.call_args.args[0][0], "powershell.exe")

        with tempfile.TemporaryDirectory() as folder:
            video_path = Path(folder) / "sample.mp4"
            video_path.write_bytes(b"video")
            with patch.object(HomeWindow, "start_feed", lambda _window: None):
                window = HomeWindow()
            self.addCleanup(window.close)
            with (
                patch.object(
                    window,
                    "find_clipchamp_launcher",
                    return_value=launcher,
                ),
                patch("kielplay_qt.os.startfile", create=True) as startfile,
                patch.object(window, "show_confirmation_toast") as toast,
            ):
                self.assertTrue(
                    window.launch_video_with_clipchamp(video_path)
                )
            startfile.assert_called_once_with(launcher)
            toast.assert_called_once_with(
                "Opened Microsoft Clipchamp. Import the selected video "
                "from the app."
            )

    def test_audio_equalizer_applies_preamp_bands_and_can_be_disabled(self):
        class FakeEqualizer:
            def __init__(self):
                self.preamp = None
                self.bands = {}
                self.released = False

            def set_preamp(self, value):
                self.preamp = value
                return 0

            def set_amp_at_index(self, value, index):
                self.bands[index] = value
                return 0

            def release(self):
                self.released = True

        fake_vlc = ModuleType("vlc")
        fake_vlc.AudioEqualizer = FakeEqualizer
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        player = Mock()
        player.set_equalizer.return_value = 0
        window.vlc_player = player
        window.audio_equalizer_enabled = True
        window.audio_equalizer_preamp = 3.5
        window.audio_equalizer_bands[2] = -4.5

        with patch.dict(sys.modules, {"vlc": fake_vlc}):
            self.assertTrue(window.apply_audio_equalizer())
            equalizer = window.audio_equalizer_handle
            self.assertEqual(equalizer.preamp, 3.5)
            self.assertEqual(equalizer.bands[2], -4.5)
            self.assertIs(player.set_equalizer.call_args.args[0], equalizer)

            self.assertTrue(window.set_audio_equalizer_enabled(False))

        self.assertEqual(player.set_equalizer.call_args.args, (None,))
        self.assertTrue(equalizer.released)
        self.assertIsNone(window.audio_equalizer_handle)

    def test_audio_equalizer_dialog_loads_presets_and_updates_band_sliders(self):
        class FakePreset:
            def __init__(self, preset_index):
                self.preset_index = preset_index

            def get_preamp(self):
                return 6.0

            def get_amp_at_index(self, index):
                return float(index - 4)

            def release(self):
                pass

        fake_vlc = ModuleType("vlc")
        fake_vlc.libvlc_audio_equalizer_get_band_count = lambda: 10
        fake_vlc.libvlc_audio_equalizer_get_preset_count = lambda: 2
        fake_vlc.libvlc_audio_equalizer_get_preset_name = (
            lambda index: (b"Flat", b"Pop")[index]
        )
        fake_vlc.libvlc_audio_equalizer_get_band_frequency = (
            lambda index: 31.25 * (2 ** index)
        )
        fake_vlc.libvlc_audio_equalizer_new_from_preset = FakePreset
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        dialogs = []
        with (
            patch.dict(sys.modules, {"vlc": fake_vlc}),
            patch.object(
                QDialog,
                "exec",
                lambda dialog: dialogs.append(dialog) or 0,
            ),
        ):
            self.assertTrue(window.open_audio_equalizer())
            dialog = dialogs[0]
            self.assertEqual(len(dialog.findChildren(QSlider)), 11)
            preset_combo = dialog.findChild(QComboBox)
            self.assertIsNotNone(preset_combo)
            preset_combo.setCurrentIndex(2)
            self.assertEqual(window.audio_equalizer_preset, "Pop")
            self.assertEqual(window.audio_equalizer_preamp, 6.0)
            self.assertEqual(window.audio_equalizer_bands[3], -1.0)

            band_slider = dialog.findChildren(QSlider)[4]
            band_slider.setValue(25)
            self.assertEqual(window.audio_equalizer_bands[3], 2.5)
            self.assertEqual(window.audio_equalizer_preset, "Custom")
            with patch.object(
                window,
                "persist_settings",
                return_value=True,
            ) as persist_settings:
                dialog.accept()
            persist_settings.assert_called_once_with()

    def test_music_without_album_art_uses_music_note_icon(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {
            "local_path": "C:\\Music\\sample.mp3",
            "title": "Sample",
        }

        window.set_player_artwork_image(QImage())

        self.assertTrue(window.player_cover.pixmap())
        self.assertEqual(window.player_cover.text(), "")

    def test_normal_playback_loading_does_not_show_a_status_message(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()
        window.show_settings()
        active_page = window.content_stack.currentWidget()
        active_page_name = window.current_page_name
        window.thread_pool.start = lambda _worker: None

        with patch("kielplay_qt.VlcPlaybackWorker"):
            window.play_video_item({
                "id": "test-item",
                "source": "NASA",
                "stream_url": "https://example.test/video.mp4",
            })

        self.assertEqual(window.player_status.text(), "")
        self.assertFalse(window.player_loading_overlay.isHidden())
        self.assertIs(window.content_stack.currentWidget(), active_page)
        self.assertEqual(window.current_page_name, active_page_name)
        with patch("kielplay_qt.HOME_FEED_ENABLED", True):
            window.return_to_home()
        self.assertIs(window.content_stack.currentWidget(), window.home_page)
        self.assertIsNotNone(window.current_video_item)
        self.assertTrue(window.player_loading_overlay.isHidden())
        window.vlc_playback_failed(window.playback_request_id, "test failure")
        self.assertFalse(window.player_spinner.isVisible())
        self.assertIn("test failure", window.player_subtitle.text())

    def test_youtube_start_timeout_does_not_show_the_timeout_message(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        process = Mock()
        process.state.return_value = 1
        window.youtube_process = process
        window.playback_request_id = 42
        window.player_subtitle.setText("Video creator")

        with patch.object(
            window,
            "set_player_loading_overlay",
        ) as set_loading, patch("kielplay_qt.logging.warning") as log_warning:
            window.timeout_youtube_start(42)

        set_loading.assert_called_once_with(False)
        self.assertEqual(window.player_status.text(), "")
        self.assertEqual(window.player_subtitle.text(), "Video creator")
        log_warning.assert_called_once()

    def test_queue_track_changes_keep_the_current_page_open(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()
        window.show_settings()
        active_page = window.content_stack.currentWidget()
        window.thread_pool.start = lambda _worker: None
        window.playback_items = [
            {"title": "First track", "source": "NASA", "stream_url": "first"},
            {"title": "Next track", "source": "NASA", "stream_url": "next"},
        ]

        window.play_queue_item(0)
        self.assertIs(window.content_stack.currentWidget(), active_page)
        self.assertEqual(window.current_page_name, "Settings")

        self.assertTrue(window.play_next_queue_item())
        self.assertEqual(window.current_video_item["title"], "Next track")
        self.assertIs(window.content_stack.currentWidget(), active_page)
        self.assertEqual(window.current_page_name, "Settings")

    def test_player_loading_spinner_is_centered_on_playback_surface(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.resize(1100, 720)
        window.show()
        window.content_stack.setCurrentWidget(window.player_page)
        self.qt_app.processEvents()

        window.set_player_loading_overlay(True, "Loading video…")
        self.qt_app.processEvents()
        self.assertEqual(
            window.player_loading_overlay.geometry(),
            window.player_surface.rect(),
        )
        self.assertFalse(
            window.player_loading_overlay.testAttribute(
                Qt.WidgetAttribute.WA_NativeWindow
            )
        )

        spinner_center = window.player_surface_spinner.geometry().center()
        surface_center = window.player_loading_overlay.rect().center()
        self.assertLessEqual(
            abs(spinner_center.x() - surface_center.x()),
            1,
        )
        self.assertLessEqual(
            abs(spinner_center.y() - surface_center.y()),
            1,
        )

        surface_geometry = window.player_surface.geometry()
        window.player_surface.setGeometry(
            surface_geometry.adjusted(28, 16, -28, -16)
        )
        window.position_player_overlay_host()
        self.qt_app.processEvents()
        spinner_center = window.player_surface_spinner.geometry().center()
        surface_center = window.player_loading_overlay.rect().center()
        self.assertLessEqual(
            abs(spinner_center.x() - surface_center.x()),
            1,
        )
        self.assertLessEqual(
            abs(spinner_center.y() - surface_center.y()),
            1,
        )

        window.resize(900, 600)
        self.qt_app.processEvents()
        spinner_center = window.player_surface_spinner.geometry().center()
        surface_center = window.player_loading_overlay.rect().center()
        self.assertLessEqual(
            abs(spinner_center.x() - surface_center.x()),
            1,
        )
        self.assertLessEqual(
            abs(spinner_center.y() - surface_center.y()),
            1,
        )

    def test_player_speed_and_skip_controls_call_vlc(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        player = Mock()
        player.set_rate.return_value = 0
        player.get_time.return_value = 10_000
        player.get_length.return_value = 300_000
        player.set_time.return_value = 0
        window.current_video_item = {"source": "Local video"}
        window.vlc_player = player

        self.assertTrue(window.set_playback_speed(1.5))
        self.assertEqual(window.playback_speed, 1.5)
        player.set_rate.assert_called_once_with(1.5)
        self.assertTrue(window.seek_by(30))
        player.set_time.assert_called_once_with(40_000)

        player.set_rate.return_value = -1
        self.assertFalse(window.set_playback_speed(2.0))
        self.assertEqual(window.playback_speed, 1.5)
        self.assertIn("isn't available", window.player_status.text())

    def test_vlc_ready_keeps_speed_error_and_does_not_start_preview_capture(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        player = Mock()
        player.play.return_value = 0
        player.set_rate.return_value = -1
        window.playback_request_id = 4
        window.playback_speed = 1.5
        window.audio_equalizer_enabled = False
        window.current_video_item = {"title": "Test video"}
        with (
            patch.object(window, "save_last_music_playback"),
            patch.object(window, "add_history"),
        ):
            window.vlc_playback_ready(4, Mock(), player)

        self.assertIn("isn't available", window.player_status.text())
        self.assertFalse(window.player_video_preview_timer.isActive())

    def test_vlc_configures_music_audio_before_starting_playback(self):
        class FakeEqualizer:
            def set_preamp(self, _value):
                return 0

            def set_amp_at_index(self, _value, _index):
                return 0

        fake_vlc = ModuleType("vlc")
        fake_vlc.AudioEqualizer = FakeEqualizer
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {
            "title": "Music",
            "local_path": r"C:\media\music.mp3",
        }
        window.audio_equalizer_enabled = True
        window.playback_request_id = 4
        window.volume_slider.setValue(42)
        events = []
        player = Mock()
        player.audio_set_volume.side_effect = (
            lambda value: events.append(("volume", value))
        )
        player.audio_set_mute.side_effect = (
            lambda muted: events.append(("mute", muted))
        )
        player.set_equalizer.side_effect = (
            lambda equalizer: events.append(("equalizer", equalizer)) or 0
        )
        player.play.side_effect = lambda: events.append(("play",)) or 0

        with (
            patch.dict(sys.modules, {"vlc": fake_vlc}),
            patch.object(window, "save_last_music_playback"),
            patch.object(window, "add_history"),
        ):
            window.vlc_playback_ready(4, Mock(), player)

        event_names = [event[0] for event in events]
        self.assertLess(event_names.index("volume"), event_names.index("play"))
        self.assertLess(event_names.index("mute"), event_names.index("play"))
        self.assertLess(
            event_names.index("equalizer"),
            event_names.index("play"),
        )
        self.assertEqual(events[0], ("volume", 42))
        self.assertEqual(events[1], ("mute", False))

    def test_rotate_and_zoom_controls_preserve_player_state(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        player = Mock()
        player.video_get_size.return_value = (640, 480)
        player.get_time.return_value = 5_000
        player.is_playing.return_value = True
        window.current_video_item = {"title": "Local video"}
        window.vlc_player = player
        window.vlc_frame_renderer = Mock()

        with patch.object(window, "play_video_item") as play_video_item:
            self.assertTrue(window.rotate_video())
        self.assertEqual(window.video_rotation, 90)
        play_video_item.assert_called_once_with(
            {"title": "Local video"},
            restore=(5_000, True),
        )

        self.assertTrue(window.toggle_zoom_to_fill())
        self.assertTrue(window.zoom_to_fill)
        self.assertTrue(window.player_surface.zoom_to_fill)

    def test_queue_repeat_and_shuffle_transport_modes(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.playback_items = [
            {"title": "first"},
            {"title": "second"},
            {"title": "third"},
        ]
        window.playback_index = 1
        with patch.object(window, "play_queue_item") as play:
            window.toggle_repeat()
            window.toggle_repeat()
            self.assertEqual(window.repeat_mode, "one")
            self.assertTrue(window.play_next_queue_item())
            play.assert_called_once_with(1)
            window.toggle_repeat()
            self.assertEqual(window.repeat_mode, "off")
            window.playback_index = 2
            self.assertFalse(window.play_next_queue_item())
            window.toggle_repeat()
            self.assertEqual(window.repeat_mode, "all")
            self.assertTrue(window.play_next_queue_item())
            self.assertEqual(play.call_args.args[0], 0)

        self.assertTrue(window.toggle_shuffle())
        self.assertTrue(window.shuffle_button.isChecked())
        self.assertFalse(window.toggle_shuffle())

    def test_youtube_player_receives_native_surface_handle(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()

        with patch.object(window, "start_youtube_playback") as start_youtube:
            window.play_video_item({
                "id": "abcdefghijk",
                "source": services.YOUTUBE_SOURCE,
            })

        args = start_youtube.call_args.args
        self.assertEqual(args[2], int(window.player_surface.winId()))
        self.assertTrue(
            window.player_surface.testAttribute(
                Qt.WidgetAttribute.WA_NativeWindow
            )
        )

        window.thread_pool.start = lambda _worker: None
        with patch.object(window, "update_player_cover"):
            window.play_video_item({
                "title": "Sample video",
                "local_path": "C:\\Videos\\sample.mp4",
            })
        self.assertFalse(
            window.player_surface.testAttribute(
                Qt.WidgetAttribute.WA_NativeWindow
            )
        )
        window.stop_playback()

    def test_sidebar_library_pages_open_locally_and_player_bar_stays_visible(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()

        window.start_feed = lambda: None
        window.refresh_video_library = lambda: None
        window.refresh_music_library = lambda: None
        home_button = window.sidebar_buttons["Home"]
        self.assertEqual(window.app_toolbar.findChildren(QLabel), [])
        self.assertEqual(home_button.text(), "Home")
        self.assertFalse(home_button.icon().isNull())
        for name in ("Play Queue", "Downloader", "Downloaded", "Playlists"):
            self.assertFalse(window.sidebar_buttons[name].icon().isNull())
        self.assertFalse(
            window.sidebar_buttons["Video Library"].icon().isNull()
        )
        self.assertTrue(home_button.isHidden())
        settings_button = window.sidebar_buttons["Settings"]
        self.assertEqual(settings_button.text(), "Settings")
        self.assertFalse(settings_button.icon().isNull())
        self.assertEqual(settings_button.iconSize(), QSize(24, 24))
        self.assertTrue(settings_button.font().bold())
        self.assertNotIn("History", window.sidebar_buttons)
        music_button = window.sidebar_buttons["Music Library"]
        self.assertIn("♫", music_button.text())
        self.assertTrue(music_button.icon().isNull())
        self.assertEqual(
            home_button.cursor().shape(),
            Qt.CursorShape.PointingHandCursor,
        )
        self.assertTrue(home_button.font().bold())
        self.assertGreater(home_button.fontMetrics().height(), 13)
        self.assertEqual(
            window.playlist_sidebar_expand_button.cursor().shape(),
            Qt.CursorShape.PointingHandCursor,
        )
        self.assertEqual(
            window.playlist_sidebar_list.cursor().shape(),
            Qt.CursorShape.PointingHandCursor,
        )
        music_button.click()
        self.assertIs(
            window.content_stack.currentWidget(),
            window.music_library_page,
        )
        self.assertTrue(window.player_bar.isVisible())

        window.sidebar_buttons["Video Library"].click()
        self.assertIs(
            window.content_stack.currentWidget(),
            window.video_library_page,
        )
        window.sidebar_buttons["Home"].click()
        self.assertIs(
            window.content_stack.currentWidget(),
            window.video_library_page,
        )

    def test_downloaded_page_is_scrollable_and_renders_downloaded_media(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.refresh_downloaded_media = lambda: None

        window.sidebar_buttons["Downloaded"].click()

        self.assertIs(
            window.content_stack.currentWidget(),
            window.downloaded_page,
        )
        self.assertTrue(window.sidebar_buttons["Downloaded"].isEnabled())
        self.assertEqual(
            window.downloaded_media_list.verticalScrollMode(),
            QListWidget.ScrollMode.ScrollPerPixel,
        )
        self.assertIsNone(
            window.downloaded_page.findChild(QFrame, "downloadedEmptyState")
        )

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Offline film.mp4"
            path.write_bytes(b"video")
            stat = path.stat()
            window.downloaded_media_loaded(
                window.downloaded_scan_id,
                [{
                    "path": path,
                    "title": path.stem,
                    "extension": "MP4",
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }],
                0,
            )

        self.assertEqual(window.downloaded_media_list.count(), 1)
        self.assertEqual(window.downloaded_count_label.text(), "1 item")
        self.assertFalse(window.downloaded_media_list.isHidden())
        self.assertTrue(window.downloaded_status_label.isHidden())
        row = window.downloaded_media_list.itemWidget(
            window.downloaded_media_list.item(0)
        )
        playlist_button = next(
            button for button in row.findChildren(QPushButton)
            if button.text() == "Add to playlist"
        )
        with patch.object(window, "save_playlist_item") as add_to_playlist:
            playlist_button.click()
            add_to_playlist.assert_called_once()
            self.assertEqual(
                add_to_playlist.call_args.args[0]["local_path"],
                str(path),
            )

    def test_downloaded_empty_list_stays_scrollable_without_empty_card(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.refresh_downloaded_media = lambda: None
        window.sidebar_buttons["Downloaded"].click()
        window.downloaded_media_loaded(
            window.downloaded_scan_id,
            [],
            0,
        )

        self.assertFalse(window.downloaded_media_list.isHidden())
        self.assertEqual(window.downloaded_media_list.count(), 0)
        self.assertEqual(window.downloaded_count_label.text(), "0 items")
        self.assertTrue(window.downloaded_status_label.isHidden())

    def test_downloaded_audio_can_be_added_to_a_playlist(self):
        with tempfile.TemporaryDirectory() as folder:
            audio_path = Path(folder) / "downloaded-track.mp3"
            audio_path.write_bytes(b"audio")
            stat = audio_path.stat()
            with patch.object(HomeWindow, "start_feed", lambda _window: None):
                window = HomeWindow()
            self.addCleanup(window.close)
            window.downloaded_media_loaded(
                window.downloaded_scan_id,
                [{
                    "path": audio_path,
                    "title": audio_path.stem,
                    "extension": "MP3",
                    "size": stat.st_size,
                    "modified": stat.st_mtime,
                }],
                0,
            )
            row = window.downloaded_media_list.itemWidget(
                window.downloaded_media_list.item(0)
            )
            labels = row.findChildren(QLabel)
            self.assertTrue(any("Audio · MP3" in label.text() for label in labels))
            playlist_button = next(
                button for button in row.findChildren(QPushButton)
                if button.text() == "Add to playlist"
            )
            with patch.object(window, "save_playlist_item") as add_to_playlist:
                playlist_button.click()
                add_to_playlist.assert_called_once()
                self.assertEqual(
                    add_to_playlist.call_args.args[0]["local_path"],
                    str(audio_path),
                )

    def test_play_queue_adds_unique_items_and_supports_play_remove_clear(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.sidebar_buttons["Play Queue"].click()
        self.assertIs(
            window.content_stack.currentWidget(),
            window.play_queue_page,
        )
        self.assertFalse(window.play_queue_empty_state.isHidden())
        self.assertEqual(window.play_queue_list.objectName(), "playQueueList")
        item = {
            "id": "queue-video",
            "source": "NASA",
            "title": "Queue video",
        }

        window.enqueue_home_item(item)
        window.enqueue_home_item(dict(item))
        self.assertTrue(window.play_queue_empty_state.isHidden())
        self.assertEqual(len(window.playback_items), 1)
        self.assertEqual(window.play_queue_count_label.text(), "1 item")
        self.assertIn("already in the queue", window.play_queue_status_label.text())
        queue_row = window.play_queue_list.itemWidget(
            window.play_queue_list.item(0)
        )
        title = queue_row.findChild(QLabel, "playQueueItemTitle")
        self.assertIsNotNone(title)
        self.assertEqual(title.text(), "Queue video")
        self.assertGreaterEqual(
            window.play_queue_list.item(0).sizeHint().height(),
            72,
        )
        title_style = window.styleSheet().split(
            "QLabel#playQueueItemTitle {",
            1,
        )[1].split("}", 1)[0]
        self.assertIn("background: transparent;", title_style)
        play_button = queue_row.findChild(
            QPushButton,
            "playQueueItemPlayButton",
        )
        self.assertIsNotNone(play_button)
        self.assertEqual(play_button.text(), "▶")
        with patch.object(window, "play_queue_item") as play_queued:
            play_button.click()
        play_queued.assert_called_once_with(0)

        with patch.object(window, "play_video_item") as play:
            window.play_queue_item(0)
        play.assert_called_once_with(item)
        self.assertEqual(window.playback_index, 0)

        window.remove_from_play_queue(0)
        self.assertEqual(window.playback_items, [])
        self.assertEqual(window.playback_index, -1)
        window.enqueue_home_item(item)
        window.clear_play_queue()
        self.assertEqual(window.playback_items, [])
        self.assertEqual(window.play_queue_count_label.text(), "0 items")
        self.assertFalse(window.play_queue_empty_state.isHidden())

    def test_play_queue_empty_action_opens_downloaded_media(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.refresh_downloaded_media = Mock()
        button = window.play_queue_empty_state.findChild(
            QPushButton,
            "queueOpenDownloadsButton",
        )

        self.assertIsNotNone(button)
        button.click()

        self.assertIs(
            window.content_stack.currentWidget(),
            window.downloaded_page,
        )
        window.refresh_downloaded_media.assert_called_once_with()

    def test_youtube_end_advances_to_the_next_queue_item_once(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.playback_request_id = 4
        window.playback_end_handled = False

        with patch.object(window, "play_next_queue_item", return_value=True) as advance:
            window.handle_youtube_message(
                {"type": "state", "state": 0},
                4,
            )

        advance.assert_called_once_with()
        self.assertTrue(window.playback_end_handled)

    def test_youtube_end_does_not_show_playback_finished_status(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.playback_request_id = 4
        window.playback_end_handled = False
        window.player_status.setText("Playback finished.")

        with patch.object(window, "play_next_queue_item", return_value=False):
            window.handle_youtube_message(
                {"type": "state", "state": 0},
                4,
            )

        self.assertEqual(window.player_status.text(), "")

    def test_seek_after_youtube_end_seeks_then_resumes(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {"source": services.YOUTUBE_SOURCE}
        window.current_duration_seconds = 100
        window.playback_end_handled = True
        window.set_player_play_state("Replay")
        window.seek_slider.setValue(350)

        with patch.object(
            window,
            "send_youtube_command",
            return_value=True,
        ) as send_command:
            window.seek_current_media()

        self.assertEqual(
            send_command.call_args_list,
            [
                call("seek", seconds=35.0),
                call("play"),
            ],
        )
        self.assertFalse(window.playback_end_handled)
        self.assertEqual(window.play_button.accessibleName(), "Pause")

    def test_removing_current_queue_item_preserves_the_next_item(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        previous = {"id": "previous", "source": "NASA", "title": "Previous"}
        current = {"id": "current", "source": "NASA", "title": "Current"}
        following = {"id": "following", "source": "NASA", "title": "Following"}
        window.playback_items = [previous, current, following]
        window.playback_index = 1
        window.current_video_item = dict(current)

        window.remove_from_play_queue(1)

        self.assertEqual(window.playback_index, 0)
        self.assertEqual(window.playback_items, [previous, following])
        with patch.object(window, "play_queue_item") as play:
            self.assertTrue(window.play_next_queue_item())
        play.assert_called_once_with(1)

    def test_vlc_end_advances_to_the_next_queue_item_once(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)

        class FakeVlcState:
            Error = 0
            Ended = 1

        player = Mock()
        player.get_state.return_value = FakeVlcState.Ended
        player.get_time.return_value = 0
        player.get_length.return_value = 0
        window.vlc_player = player
        window.playback_end_handled = False
        fake_vlc = ModuleType("vlc")
        fake_vlc.State = FakeVlcState

        with patch.dict(sys.modules, {"vlc": fake_vlc}), patch.object(
            window, "play_next_queue_item", return_value=True
        ) as advance:
            window.update_playback_progress()

        advance.assert_called_once_with()
        self.assertTrue(window.playback_end_handled)

    def test_vlc_end_does_not_show_playback_finished_status(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)

        class FakeVlcState:
            Error = 0
            Ended = 1

        player = Mock()
        player.get_state.return_value = FakeVlcState.Ended
        player.get_time.return_value = 0
        player.get_length.return_value = 0
        window.vlc_player = player
        window.playback_end_handled = False
        window.player_status.setText("Playback finished.")
        fake_vlc = ModuleType("vlc")
        fake_vlc.State = FakeVlcState

        with patch.dict(sys.modules, {"vlc": fake_vlc}), patch.object(
            window,
            "play_next_queue_item",
            return_value=False,
        ):
            window.update_playback_progress()

        self.assertEqual(window.player_status.text(), "")

    def test_replay_reinitializes_ended_vlc_media(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_video_item = {
            "source": "Local video",
            "local_path": r"C:\media\movie.mp4",
        }
        media = object()
        player = Mock()
        player.get_media.return_value = media
        player.stop.return_value = None
        player.set_media.return_value = None
        player.set_time.return_value = 0
        player.play.return_value = 0
        window.vlc_player = player
        window.playback_end_handled = True

        self.assertTrue(window.resume_ended_playback(0))

        player.get_media.assert_called_once_with()
        player.stop.assert_called_once_with()
        player.set_media.assert_called_once_with(media)
        player.set_time.assert_called_once_with(0)
        player.play.assert_called_once_with()
        self.assertFalse(window.playback_end_handled)
        self.assertEqual(window.play_button.accessibleName(), "Pause")

    def test_hide_fullscreen_controls_also_hides_cursor(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.immersive_player_active = True
        window.player_controls_hidden = False

        window.hide_player_controls()

        self.assertTrue(window.player_controls_hidden)
        self.assertEqual(
            window.cursor().shape(),
            Qt.CursorShape.BlankCursor,
        )
        self.assertEqual(
            window.player_surface.cursor().shape(),
            Qt.CursorShape.BlankCursor,
        )

    def test_playlist_context_menu_offers_open_rename_and_delete(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.playlists = {"fav": []}
        list_widget = QListWidget()
        item = QListWidgetItem("fav")
        item.setData(Qt.ItemDataRole.UserRole, "fav")
        list_widget.addItem(item)

        open_action = object()
        rename_action = object()
        delete_action = object()
        menu = Mock()
        menu.addAction.side_effect = [
            open_action,
            rename_action,
            delete_action,
        ]
        menu.exec.return_value = rename_action

        with patch.object(qt_module, "QMenu", return_value=menu), patch.object(
            window,
            "rename_playlist",
        ) as rename_playlist:
            window.show_playlist_context_menu(
                list_widget,
                list_widget.visualItemRect(item).center(),
            )

        self.assertEqual(
            [call.args[0] for call in menu.addAction.call_args_list],
            ["Open", "Rename", "Delete"],
        )
        rename_playlist.assert_called_once_with("fav")

    def test_downloader_page_validates_urls_and_queues_selected_format(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.show()
        self.qt_app.processEvents()
        window.sidebar_buttons["Downloader"].click()

        self.assertIs(
            window.content_stack.currentWidget(),
            window.downloader_page,
        )
        self.assertTrue(window.player_bar.isVisible())
        self.assertNotIn(
            "Download a verified Home item",
            [
                label.text()
                for label in window.downloader_page.findChildren(QLabel)
            ],
        )
        self.assertFalse(hasattr(window, "source_download_combo"))
        self.assertIsNotNone(
            window.downloader_page.findChild(
                QFrame,
                "downloadDestinationPanel",
            )
        )
        self.assertEqual(
            window.download_queue_count.objectName(),
            "downloadQueueCount",
        )
        self.assertEqual(
            window.add_download_button.objectName(),
            "primaryButton",
        )
        self.assertEqual(window.add_download_button.text(), "Download")
        clipboard = QApplication.clipboard()
        previous_clipboard_text = clipboard.text()
        try:
            clipboard.setText("https://example.test/video")
            with patch.object(window, "fetch_download_formats") as inspect_link:
                window.paste_download_link()
            self.assertEqual(
                window.download_url_input.text(),
                "https://example.test/video",
            )
            inspect_link.assert_called_once_with()
        finally:
            clipboard.setText(previous_clipboard_text)

        window.download_url_input.setText("file:///C:/video.mp4")
        window.fetch_download_formats()
        self.assertIn("HTTP or HTTPS", window.download_status_label.text())

        request_id = window.download_fetch_request_id
        window.download_url_input.setText(
            "https://music.youtube.com/watch?v=example"
        )
        window.fetch_download_formats()
        self.assertIn(
            "YouTube downloads are disabled",
            window.download_status_label.text(),
        )
        self.assertEqual(window.download_fetch_request_id, request_id)

        url = "https://example.test/video"
        window.download_url_input.setText(url)
        window.current_download_url = url
        window.current_download_title = "Sample"
        window.download_format_combo.addItem(
            "720p · MP4",
            {
                "format": "22/best",
                "label": "720p · MP4",
                "is_playlist": False,
            },
        )
        window.download_format_combo.setEnabled(True)
        window.add_download_button.setEnabled(True)
        window.start_next_download = lambda: None
        window.queue_selected_download()

        self.assertEqual(window.download_queue_list.count(), 1)
        self.assertEqual(window.download_queue_count.text(), "1 queued")

    def test_downloader_failure_remains_visible_in_queue(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.resize(900, 600)
        window.sidebar_buttons["Downloader"].click()
        job = {
            "id": 5,
            "title": "Sample",
            "format_label": "720p · MP4",
        }
        queue_item = QListWidgetItem("Sample — Downloading")
        window.download_queue_list.addItem(queue_item)
        window.download_job_items[job["id"]] = queue_item
        window.active_download_job = job

        failure = (
            "You have requested merging of multiple formats but ffmpeg is not "
            "installed. Aborting due to --abort-on-error. " * 4
        )
        window.download_failed(job["id"], failure)

        self.assertIn("Failed:", queue_item.text())
        self.assertIn(failure.strip(), queue_item.text())
        self.assertEqual(
            queue_item.toolTip(),
            failure,
        )
        self.assertIn(
            failure,
            window.download_status_label.text(),
        )
        self.assertTrue(window.download_queue_list.wordWrap())
        window.show()
        self.qt_app.processEvents()
        self.assertGreater(
            window.download_queue_list.visualItemRect(queue_item).height(),
            36,
        )

    def test_downloader_active_job_can_pause_resume_and_delete(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.download_pool.start = lambda _worker: None
        job = {
            "title": "Sample video",
            "format_label": "720p · MP4",
        }

        window.enqueue_download_job(job)
        job_id = window.active_download_job["id"]
        pause_button = window.download_job_pause_buttons[job_id]
        self.assertTrue(pause_button.isEnabled())
        self.assertEqual(pause_button.text(), "Pause")

        pause_button.click()
        self.assertTrue(window.active_download_job["paused"])
        self.assertEqual(pause_button.text(), "Resume")
        pause_button.click()
        self.assertFalse(window.active_download_job["paused"])
        self.assertEqual(pause_button.text(), "Pause")

        queued_job = {
            "title": "Queued video",
            "format_label": "1080p · MP4",
        }
        window.enqueue_download_job(queued_job)
        queued_id = window.download_jobs_queue[0]["id"]
        window.download_job_delete_buttons[queued_id].click()
        self.assertNotIn(
            queued_id,
            window.download_job_items,
        )

        active_worker = window.active_download_worker
        window.download_job_delete_buttons[job_id].click()
        self.assertTrue(active_worker._cancel_event.is_set())
        self.assertEqual(window.download_queue_list.count(), 0)
        window.download_cancelled(job_id)
        self.assertIsNone(window.active_download_job)
        self.assertEqual(window.download_queue_count.text(), "Queue empty")

    def test_downloader_403_explains_source_refusal(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.download_pool.start = lambda _worker: None
        window.enqueue_download_job({
            "title": "Sample",
            "format_label": "144p · WEBM",
        })
        job_id = window.active_download_job["id"]
        item = window.download_job_items[job_id]

        window.download_failed(job_id, "HTTP Error 403: Forbidden")

        self.assertIn("HTTP Error 403", item.text())
        self.assertIn("Reload the formats", item.text())
        self.assertIn(
            "Reload the formats",
            window.download_job_labels[job_id].text(),
        )
        self.assertIn("HTTP Error 403", item.toolTip())

class PlaylistMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def create_window(self, playlist_path):
        patcher = patch.object(services, "PLAYLIST_FILE", playlist_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        return window

    def test_playlist_entry_icon_matches_filmstrip_music_reference(self):
        icon = create_playlist_entry_icon(24).toImage()

        self.assertGreater(icon.pixelColor(2, 8).alpha(), 0)
        self.assertGreater(icon.pixelColor(18, 16).alpha(), 0)

    def test_playlists_button_toggles_submenu_while_staying_on_page(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.create_window(Path(folder) / "playlists.json")
            button = window.sidebar_buttons["Playlists"]

            button.click()
            self.assertIs(
                window.content_stack.currentWidget(),
                window.playlists_page,
            )
            self.assertTrue(window.playlist_sidebar_expanded)
            self.assertFalse(window.playlist_sidebar_list.isHidden())

            button.click()
            self.assertTrue(button.isChecked())
            self.assertFalse(window.playlist_sidebar_expanded)
            self.assertTrue(window.playlist_sidebar_list.isHidden())
            self.assertIs(
                window.content_stack.currentWidget(),
                window.playlists_page,
            )

            button.click()
            self.assertTrue(window.playlist_sidebar_expanded)

    def test_sidebar_highlights_only_the_playlist_whose_detail_is_open(self):
        with tempfile.TemporaryDirectory() as folder:
            playlist_path = Path(folder) / "playlists.json"
            services.save_json(
                playlist_path,
                {"aabb": [], "fav": [], "fgfh": []},
            )
            window = self.create_window(playlist_path)
            window.show_playlists()

            window.open_playlist_detail("fav")
            selected = window.playlist_sidebar_list.selectedItems()
            self.assertEqual([item.text() for item in selected], ["fav"])

            window.show_playlists()
            self.assertEqual(
                window.playlist_content_stack.currentIndex(),
                0,
            )
            self.assertEqual(
                window.playlist_sidebar_list.selectedItems(),
                [],
            )

            item = next(
                window.playlist_sidebar_list.item(index)
                for index in range(window.playlist_sidebar_list.count())
                if window.playlist_sidebar_list.item(index).text() == "fgfh"
            )
            window.open_playlist_from_sidebar(item)
            self.assertEqual(window.current_playlist_name, "fgfh")
            self.assertEqual(
                [
                    selected_item.text()
                    for selected_item in
                    window.playlist_sidebar_list.selectedItems()
                ],
                ["fgfh"],
            )

    def test_loads_legacy_entries_and_plays_local_and_online_items(self):
        with tempfile.TemporaryDirectory() as folder:
            local_path = Path(folder) / "legacy-song.mp3"
            local_path.write_bytes(b"audio")
            playlist_path = Path(folder) / "playlists.json"
            services.save_json(playlist_path, {
                "Favorites": [
                    {
                        "path": str(local_path),
                        "title": "Legacy song",
                        "online": False,
                    },
                    {
                        "id": "abcdefghijk",
                        "title": "Online video",
                        "url": "https://www.youtube.com/watch?v=abcdefghijk",
                        "source": services.YOUTUBE_SOURCE,
                        "online": True,
                    },
                ],
            })
            window = self.create_window(playlist_path)
            window.sidebar_buttons["Playlists"].click()
            self.assertEqual(window.playlist_list.count(), 1)
            self.assertEqual(
                window.playlist_list.viewMode(),
                QListView.ViewMode.IconMode,
            )
            self.assertEqual(window.playlist_sidebar_list.count(), 1)
            self.assertEqual(
                window.playlist_sidebar_list.item(0).text(),
                "Favorites",
            )
            self.assertFalse(
                window.playlist_sidebar_list.item(0).icon().isNull()
            )
            self.assertEqual(
                window.playlist_sidebar_list.iconSize(),
                QSize(20, 20),
            )
            self.assertTrue(window.playlist_sidebar_list.font().bold())
            card = window.playlist_list.itemWidget(
                window.playlist_list.item(0)
            )
            self.assertIsNotNone(card)
            cover = card.findChild(QLabel, "playlistCardCover")
            self.assertIsNotNone(cover)
            self.assertFalse(cover.pixmap().isNull())
            title = card.findChild(QLabel, "playlistCardTitle")
            count = card.findChild(QLabel, "playlistCardCount")
            self.assertTrue(title.font().bold())
            self.assertGreater(
                title.fontMetrics().height(),
                count.fontMetrics().height(),
            )
            window.open_playlist_from_sidebar(
                window.playlist_sidebar_list.item(0)
            )
            self.assertEqual(window.playlist_track_list.count(), 2)
            self.assertFalse(window.playlist_detail_cover.pixmap().isNull())

            with patch.object(window, "play_video_item") as play:
                self.assertTrue(window.play_playlist("Favorites", 0))
                self.assertEqual(
                    play.call_args.args[0]["local_path"],
                    str(local_path),
                )
                self.assertTrue(window.play_playlist("Favorites", 1))
                self.assertEqual(
                    play.call_args.args[0]["source"],
                    services.YOUTUBE_SOURCE,
                )

    def test_playlist_detail_uses_track_columns_without_header(self):
        with tempfile.TemporaryDirectory() as folder:
            media_path = Path(folder) / "local-song.mp3"
            media_path.write_bytes(b"audio")
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {
                "Favorites": [{
                    "path": str(media_path),
                    "title": "Local song",
                }],
            }
            window.refresh_playlists()
            window.open_playlist_detail("Favorites")

            self.assertIsNone(
                window.playlist_content_stack.findChild(
                    QWidget,
                    "musicColumnHeader",
                )
            )
            row = window.playlist_track_list.itemWidget(
                window.playlist_track_list.item(0)
            )
            self.assertEqual(row.objectName(), "musicTrackRow")
            cells = [
                child
                for child in row.findChildren(QLabel)
                if child.objectName() in (
                    "musicTrackTitle",
                    "musicTrackCell",
                )
            ]
            self.assertEqual(
                [cell.objectName() for cell in cells],
                [
                    "musicTrackTitle",
                    "musicTrackCell",
                    "musicTrackCell",
                    "musicTrackCell",
                    "musicTrackCell",
                    "musicTrackCell",
                ],
            )

    def test_active_playlist_song_uses_the_now_playing_row_style(self):
        with tempfile.TemporaryDirectory() as folder:
            media_path = Path(folder) / "local-song.mp3"
            media_path.write_bytes(b"audio")
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {
                "Favorites": [{
                    "path": str(media_path),
                    "title": "Local song",
                }],
            }
            window.refresh_playlists()
            window.open_playlist_detail("Favorites")
            row = window.playlist_track_list.itemWidget(
                window.playlist_track_list.item(0)
            )
            indicator = row.findChild(
                QWidget,
                "musicTrackPlayingIndicator",
            )
            checkbox = row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            )
            play_button = row.findChild(
                QPushButton,
                "musicTrackPlayButton",
            )
            self.assertEqual(play_button.text(), "")
            self.assertFalse(play_button.property("activePlayGlyph"))
            self.assertEqual(play_button.size(), QSize(40, 40))
            self.assertFalse(row.property("playing"))
            self.assertTrue(indicator.isHidden())
            self.assertTrue(checkbox.isHidden())

            window.current_video_item = {"local_path": str(media_path)}
            window.set_player_play_state("Pause")

            self.assertTrue(row.property("playing"))
            self.assertFalse(indicator.isHidden())
            self.assertFalse(checkbox.isHidden())
            self.assertEqual(play_button.text(), "")
            self.assertTrue(play_button.property("activePlayGlyph"))
            self.assertEqual(play_button.size(), QSize(40, 40))
            self.assertEqual(indicator.accessibleName(), "Now playing")

    def test_missing_playlist_art_uses_music_note_placeholder(self):
        cover = create_playlist_cover("Empty", [], 120, [])
        image = cover.toImage()

        self.assertEqual(image.pixelColor(100, 60), QColor("#303640"))

    def test_music_note_placeholder_uses_filled_note_heads(self):
        icon = create_music_note_icon(48, "#d1d1d1")
        image = icon.toImage()

        self.assertEqual(image.pixelColor(4, 40).alpha(), 0)
        self.assertEqual(image.pixelColor(10, 38), QColor("#d1d1d1"))
        self.assertEqual(image.pixelColor(36, 32), QColor("#d1d1d1"))

    def test_playlist_cover_uses_first_item_artwork(self):
        first_art = QPixmap(40, 40)
        first_art.fill(QColor("#c02020"))
        later_art = QPixmap(40, 40)
        later_art.fill(QColor("#2040c0"))

        cover = create_playlist_cover(
            "Favorites",
            [{"title": "First"}, {"title": "Second"}],
            120,
            [first_art, later_art],
        )

        self.assertEqual(
            cover.toImage().pixelColor(25, 25),
            QColor("#c02020"),
        )
        self.assertEqual(
            cover.toImage().pixelColor(95, 25),
            QColor("#2040c0"),
        )

    def test_playlist_cover_uses_only_the_first_four_artworks(self):
        colors = ("#c02020", "#2040c0", "#20a040", "#d0a020", "#8020c0")
        artworks = []
        for color in colors:
            artwork = QPixmap(40, 40)
            artwork.fill(QColor(color))
            artworks.append(artwork)

        cover = create_playlist_cover(
            "Favorites",
            [],
            120,
            artworks,
        )
        image = cover.toImage()

        for point, color in zip(
            ((25, 25), (95, 25), (25, 95), (95, 95)),
            colors[:4],
        ):
            self.assertEqual(image.pixelColor(*point), QColor(color))

    def test_playlist_card_artwork_uses_four_distinct_albums(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.create_window(Path(folder) / "playlists.json")
            entries = []
            colors = ("#c02020", "#2040c0", "#20a040", "#d0a020", "#8020c0")
            albums = ("First", "First", "Second", "Third", "Fourth", "Fifth")
            for index, album in enumerate(albums):
                thumbnail = f"thumbnail-{index}"
                image = QImage(2, 2, QImage.Format.Format_RGB32)
                image.fill(QColor(colors[index if index < 5 else 4]))
                window.model.images[thumbnail] = image
                entries.append({
                    "id": f"video-{index}",
                    "source": services.YOUTUBE_SOURCE,
                    "album": album,
                    "thumbnail": thumbnail,
                })

            artworks = window.playlist_cover_artworks(entries)

            self.assertEqual(len(artworks), 4)
            self.assertEqual(
                artworks[0].toImage().pixelColor(0, 0),
                QColor(colors[0]),
            )
            self.assertEqual(
                artworks[1].toImage().pixelColor(0, 0),
                QColor(colors[2]),
            )
            self.assertEqual(
                artworks[3].toImage().pixelColor(0, 0),
                QColor(colors[4]),
            )

    def test_playlist_grid_cards_fit_two_visible_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {
                f"Playlist {index}": [] for index in range(8)
            }
            window.resize(1100, 700)
            window.show()
            window.sidebar_buttons["Playlists"].click()
            self.qt_app.processEvents()

            grid_size = window.playlist_list.gridSize()
            self.assertEqual(
                grid_size.height(),
                max(
                    188,
                    window.playlist_grid_cover_height(
                        grid_size.width(),
                        window.playlist_list.viewport().height(),
                    ) + 72,
                ),
            )
            self.assertGreaterEqual(
                window.playlist_list.viewport().height(),
                grid_size.height() * 2,
            )
            cover = window.playlist_list.itemWidget(
                window.playlist_list.item(0)
            ).findChild(QLabel, "playlistCardCover")
            self.assertEqual(
                cover.height(),
                window.playlist_grid_cover_height(
                    grid_size.width(),
                    window.playlist_list.viewport().height(),
                ),
            )

    def test_playlist_detail_art_resizes_with_the_window(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {"Favorites": []}
            window.refresh_playlists()
            window.resize(900, 600)
            window.show()
            window.open_playlist_detail("Favorites")
            self.qt_app.processEvents()
            self.assertIn(
                "background: transparent",
                window.playlist_detail_title.styleSheet(),
            )
            initial_size = window.playlist_detail_cover.width()

            window.resize(1500, 900)
            self.qt_app.processEvents()

            self.assertGreater(
                window.playlist_detail_cover.width(),
                initial_size,
            )
            self.assertEqual(
                window.playlist_detail_cover.pixmap().size(),
                window.playlist_detail_cover.size(),
            )

    def test_playlist_header_actions_stay_grouped_at_intrinsic_width(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {"Favorites": []}
            window.open_playlist_detail("Favorites")
            window.resize(1400, 900)
            window.show()
            self.qt_app.processEvents()

            buttons = (
                window.playlist_play_all_button,
                window.playlist_add_audio_button,
                window.playlist_rename_button,
                window.playlist_delete_button,
            )
            self.assertTrue(all(
                button.sizePolicy().horizontalPolicy()
                == QSizePolicy.Policy.Fixed
                for button in buttons
            ))
            positions = [button.x() for button in buttons]
            self.assertTrue(positions[0] < positions[1] < positions[2] < positions[3])
            self.assertEqual(
                window.playlist_play_all_button.objectName(),
                "primaryButton",
            )
            self.assertTrue(all(button.height() >= 38 for button in buttons))

    def test_playlist_selection_toolbar_selects_clears_and_copies_items(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tracks = [root / f"track-{index}.mp3" for index in range(2)]
            for path in tracks:
                path.write_bytes(b"audio")
            playlist_path = root / "playlists.json"
            services.save_json(
                playlist_path,
                {
                    "Favorites": [
                        {"path": str(path), "title": path.stem}
                        for path in tracks
                    ],
                    "Other": [],
                },
            )
            window = self.create_window(playlist_path)
            window.open_playlist_detail("Favorites")
            self.assertTrue(window.playlist_selection_toolbar.isHidden())

            first_item = window.playlist_track_list.item(0)
            self.assertIsNone(
                first_item.data(Qt.ItemDataRole.CheckStateRole)
            )
            self.assertFalse(
                first_item.flags() & Qt.ItemFlag.ItemIsUserCheckable
            )
            first_row = window.playlist_track_list.itemWidget(first_item)
            first_checkbox = first_row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            )
            self.assertTrue(first_checkbox.property("hideUntilRowHovered"))
            self.assertTrue(first_checkbox.isHidden())
            self.assertFalse(first_checkbox.isChecked())
            first_checkbox.click()
            self.assertTrue(first_checkbox.isChecked())
            self.assertFalse(window.playlist_selection_toolbar.isHidden())
            self.assertTrue(
                first_item.data(window.PlaylistSelectionRole)
            )
            self.assertIsNone(
                first_item.data(Qt.ItemDataRole.CheckStateRole)
            )
            window.playlist_select_all_checkbox.click()
            self.assertEqual(
                window.selected_playlist_indices(),
                {0, 1},
            )

            window.playlist_clear_selection_button.click()
            self.assertFalse(window.selected_playlist_indices())
            self.assertTrue(window.playlist_selection_toolbar.isHidden())
            self.assertFalse(
                window.playlist_play_selected_button.isEnabled()
            )
            self.assertFalse(window.playlist_select_all_checkbox.isChecked())

            first_row = window.playlist_track_list.itemWidget(
                window.playlist_track_list.item(0)
            )
            first_row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            ).click()
            with patch(
                "kielplay_qt.QInputDialog.getItem",
                return_value=("Other", True),
            ):
                window.playlist_add_to_button.click()

            self.assertEqual(len(window.playlists["Other"]), 1)
            self.assertEqual(
                window.playlists["Other"][0]["path"],
                str(tracks[0]),
            )

    def test_selected_playlist_removal_uses_side_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            playlist_path = Path(folder) / "playlists.json"
            services.save_json(
                playlist_path,
                {
                    "Favorites": [
                        {"id": "track-one", "title": "Track one"}
                    ]
                },
            )
            window = self.create_window(playlist_path)
            window.open_playlist_detail("Favorites")
            row = window.playlist_track_list.itemWidget(
                window.playlist_track_list.item(0)
            )
            row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            ).click()

            self.assertTrue(window.remove_selected_playlist_items())

            self.assertEqual(
                window.playlist_detail_status.text(),
                "Selected items removed.",
            )

    def test_dragging_playlist_row_content_starts_internal_drag(self):
        with tempfile.TemporaryDirectory() as folder:
            track = Path(folder) / "track.mp3"
            track.write_bytes(b"audio")
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {
                "Favorites": [{"path": str(track), "title": track.stem}]
            }
            window.open_playlist_detail("Favorites")
            item = window.playlist_track_list.item(0)
            row = window.playlist_track_list.itemWidget(item)
            title = row.findChild(QLabel, "musicTrackTitle")
            press = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(5, 5),
                QPointF(5, 5),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            move = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(40, 5),
                QPointF(40, 5),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            with patch.object(
                window.playlist_track_list,
                "start_internal_drag",
            ) as start_drag:
                QApplication.sendEvent(title, press)
                QApplication.sendEvent(title, move)

            start_drag.assert_called_once_with(item, QPoint(40, 5))

    def test_playlist_drag_executes_with_move_action(self):
        with tempfile.TemporaryDirectory() as folder:
            track = Path(folder) / "track.mp3"
            track.write_bytes(b"audio")
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {
                "Favorites": [{"path": str(track), "title": track.stem}]
            }
            window.open_playlist_detail("Favorites")
            item = window.playlist_track_list.item(0)

            with patch("kielplay_qt.QDrag") as drag_factory:
                window.playlist_track_list.start_internal_drag(
                    item,
                    QPoint(10, 10),
                )

            drag = drag_factory.return_value
            drag.setMimeData.assert_called_once()
            drag.setPixmap.assert_called_once()
            drag.exec.assert_called_once_with(Qt.DropAction.MoveAction)

    def test_dragging_playlist_rows_persists_the_new_order(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tracks = [root / f"track-{index}.mp3" for index in range(3)]
            for path in tracks:
                path.write_bytes(b"audio")
            playlist_path = root / "playlists.json"
            services.save_json(
                playlist_path,
                {
                    "Favorites": [
                        {"path": str(path), "title": path.stem}
                        for path in tracks
                    ]
                },
            )
            window = self.create_window(playlist_path)
            window.open_playlist_detail("Favorites")
            self.assertEqual(
                window.playlist_track_list.dragDropMode(),
                QAbstractItemView.DragDropMode.InternalMove,
            )
            for index, original_index in enumerate((1, 2, 0)):
                window.playlist_track_list.item(index).setData(
                    Qt.ItemDataRole.UserRole,
                    original_index,
                )

            self.assertTrue(window.persist_playlist_track_order())
            expected_order = ["track-1.mp3", "track-2.mp3", "track-0.mp3"]
            self.assertEqual(
                [Path(item["path"]).name for item in window.playlists["Favorites"]],
                expected_order,
            )
            saved = services.load_json(playlist_path, {})
            self.assertEqual(
                [Path(item["path"]).name for item in saved["Favorites"]],
                expected_order,
            )

    def test_sidebar_navigation_scroll_keeps_settings_accessible(self):
        with tempfile.TemporaryDirectory() as folder:
            window = self.create_window(Path(folder) / "playlists.json")
            window.playlists = {
                f"Playlist {index}": [] for index in range(30)
            }
            window.refresh_playlists()
            window.resize(900, 600)
            window.show()
            window.sidebar_buttons["Playlists"].click()
            self.qt_app.processEvents()

            self.assertGreater(
                window.playlist_sidebar_list.verticalScrollBar().maximum(),
                0,
            )
            self.assertTrue(window.sidebar_buttons["Settings"].isVisible())

    def test_new_playlist_button_opens_name_dialog_and_creates_playlist(self):
        with tempfile.TemporaryDirectory() as folder:
            playlist_path = Path(folder) / "playlists.json"
            window = self.create_window(playlist_path)
            with patch(
                "kielplay_qt.QInputDialog.getText",
                return_value=("Chill Mix", True),
            ):
                window.playlist_create_button.click()
            self.assertEqual(
                window.current_playlist_name,
                "Chill Mix",
            )
            self.assertIn("Chill Mix", window.playlists)

    def test_playlist_crud_and_add_deduplicated_local_media(self):
        with tempfile.TemporaryDirectory() as folder:
            playlist_path = Path(folder) / "playlists.json"
            media_path = Path(folder) / "song.mp3"
            media_path.write_bytes(b"audio")
            window = self.create_window(playlist_path)

            self.assertTrue(window.create_playlist("Road trip"))
            self.assertEqual(window.current_playlist_name, "Road trip")
            local_item = {
                "local_path": str(media_path),
                "source": "Downloaded",
                "title": "Song",
            }
            self.assertEqual(
                window.add_playlist_items("Road trip", [local_item]), 1
            )
            self.assertEqual(
                window.add_playlist_items("Road trip", [local_item]), 0
            )
            self.assertEqual(
                window.playlists["Road trip"][0]["path"], str(media_path)
            )
            online_item = {
                "id": "public-video",
                "source": "PeerTube",
                "title": "Public video",
                "webpage_url": "https://tube.example/videos/watch/public-video",
            }
            self.assertEqual(
                window.add_playlist_items("Road trip", [online_item]), 1
            )
            self.assertEqual(
                window.add_playlist_items("Road trip", [online_item]), 0
            )
            self.assertTrue(window.playlists["Road trip"][1]["online"])
            self.assertEqual(window.playlists["Road trip"][1]["source"], "PeerTube")

            with patch(
                "kielplay_qt.QInputDialog.getText",
                return_value=("Trip", True),
            ):
                self.assertTrue(window.rename_playlist("Road trip"))
            self.assertIn("Trip", window.playlists)
            with patch(
                "kielplay_qt.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ):
                self.assertTrue(window.delete_playlist("Trip"))
            self.assertEqual(window.playlists, {})

    def test_failed_playlist_save_rolls_back_item_addition(self):
        with tempfile.TemporaryDirectory() as folder:
            playlist_path = Path(folder) / "playlists.json"
            media_path = Path(folder) / "song.mp3"
            media_path.write_bytes(b"audio")
            window = self.create_window(playlist_path)
            window.playlists["Favorites"] = []

            with patch.object(
                services, "save_json", side_effect=OSError("disk full")
            ), patch("kielplay_qt.QMessageBox.warning"):
                added = window.add_playlist_items(
                    "Favorites",
                    [{"local_path": str(media_path), "title": "Song"}],
                )

            self.assertEqual(added, 0)
            self.assertEqual(window.playlists["Favorites"], [])

    def test_playlist_selection_supports_batch_play_queue_and_reorder(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            playlist_path = root / "playlists.json"
            tracks = [root / f"track-{index}.mp3" for index in range(3)]
            for path in tracks:
                path.write_bytes(b"audio")
            services.save_json(
                playlist_path,
                {
                    "Favorites": [
                        {"path": str(path), "title": path.stem}
                        for path in tracks
                    ]
                },
            )
            window = self.create_window(playlist_path)
            window.open_playlist_detail("Favorites")
            first_item = window.playlist_track_list.item(0)
            first_row = window.playlist_track_list.itemWidget(first_item)
            first_checkbox = first_row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            )
            self.assertIsNotNone(first_checkbox)
            self.assertFalse(
                first_item.flags() & Qt.ItemFlag.ItemIsUserCheckable
            )
            first_checkbox.click()
            self.assertTrue(
                first_item.data(window.PlaylistSelectionRole)
            )
            self.assertIsNone(
                first_item.data(Qt.ItemDataRole.CheckStateRole)
            )
            window.playlist_track_list.item(1).setSelected(True)

            self.assertFalse(window.playlist_selection_toolbar.isHidden())
            with patch.object(window, "play_queue_item") as play:
                self.assertTrue(window.play_selected_playlist_items())
            self.assertEqual(len(window.playback_items), 2)
            play.assert_called_once_with(0)

            window.playback_items.clear()
            self.assertTrue(window.queue_selected_playlist_items())
            self.assertEqual(len(window.playback_items), 2)

            self.assertTrue(window.move_selected_playlist_items(1))
            self.assertEqual(
                [Path(item["path"]).name for item in window.playlists["Favorites"]],
                ["track-2.mp3", "track-0.mp3", "track-1.mp3"],
            )


class SettingsMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def make_window(self, config_folder, stored_settings):
        settings_path = config_folder / "settings.json"
        playlist_path = config_folder / "playlists.json"
        media_cache_path = config_folder / "media_library_cache.json"
        services.save_json(settings_path, stored_settings)
        patchers = [
            patch.object(services, "SETTINGS_FILE", settings_path),
            patch.object(services, "PLAYLIST_FILE", playlist_path),
            patch.object(
                services,
                "MEDIA_LIBRARY_CACHE_FILE",
                media_cache_path,
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        return window, settings_path

    def test_theme_accent_and_download_folder_preferences_persist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings_path = root / "settings.json"
            download_path = root / "My Downloads"
            window, settings_path = self.make_window(
                root,
                {
                    "appearance_mode": "Light",
                    "accent_color": "Cobalt",
                    "download_folder": str(download_path),
                    "preserved_legacy_setting": True,
                },
            )

            window.sidebar_buttons["Settings"].click()
            self.assertIs(
                window.content_stack.currentWidget(),
                window.settings_page,
            )
            settings_content = window.settings_page.findChild(
                QWidget,
                "settingsContent",
            )
            self.assertIsNotNone(settings_content)
            self.assertEqual(
                settings_content.sizePolicy().horizontalPolicy(),
                QSizePolicy.Policy.Ignored,
            )
            self.assertEqual(
                window.settings_autosave_note.text(),
                "Changes are saved automatically.",
            )
            self.assertTrue(window.settings_status_label.isHidden())
            self.assertEqual(
                len(settings_content.findChildren(QFrame, "settingsRow")),
                10,
            )
            self.assertEqual(
                len(
                    settings_content.findChildren(
                        QWidget,
                        "settingsRowControls",
                    )
                ),
                3,
            )
            self.assertIn(
                "QLabel#settingsIcon, QLabel#settingsRowTitle, "
                "QLabel#settingsRowDescription { background: transparent; }",
                window.styleSheet(),
            )
            self.assertEqual(
                len(
                    settings_content.findChildren(
                        QLabel,
                        "settingsSectionHeading",
                    )
                ),
                4,
            )
            music_folder_panel = window.settings_folder_panels["music"]
            self.assertTrue(music_folder_panel.isHidden())
            window.settings_folder_expand_buttons["music"].click()
            self.assertFalse(music_folder_panel.isHidden())
            window.settings_folder_expand_buttons["music"].click()
            self.assertTrue(music_folder_panel.isHidden())
            self.assertTrue(window.settings_status_label.isHidden())
            self.assertEqual(window.download_folder, download_path)
            self.assertEqual(window.settings_theme_combo.currentText(), "Light")
            self.assertIn("background: #f3f5f8", window.styleSheet())
            self.assertIn(
                "color: #2563eb; border-bottom: 2px solid #2563eb;",
                window.styleSheet(),
            )
            self.assertIn(
                "stop:0 #2563eb, stop:1 #93c5fd",
                window.styleSheet(),
            )

            window.settings_theme_combo.setCurrentText("Dark")
            self.assertTrue(window.settings_status_label.isHidden())
            self.assertEqual(
                window.settings_autosave_note.text(),
                "Changes are saved automatically.",
            )
            window.settings_accent_combo.setCurrentText("Lavender")
            self.assertEqual(
                window.music_library_spinner.accent_color,
                services.ACCENT_PALETTES["Lavender"][0],
            )
            self.assertIn(
                "stop:0 #8b5cf6, stop:1 #c4b5fd",
                window.styleSheet(),
            )
            self.assertTrue(
                window.save_download_folder_preference(root / "New Downloads")
            )
            saved = services.load_json(settings_path, {})
            self.assertEqual(saved["appearance_mode"], "Dark")
            self.assertEqual(saved["accent_color"], "Lavender")
            self.assertEqual(saved["download_folder"], str(root / "New Downloads"))
            self.assertTrue(saved["preserved_legacy_setting"])
            self.assertEqual(
                window.settings_download_folder_label.text(),
                str(root / "New Downloads"),
            )

    def test_about_open_source_licenses_opens_packaged_notice(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path = self.make_window(root, {})
            app_directory = root / "KielPlay"
            app_directory.mkdir()
            notice_path = app_directory / "THIRD-PARTY-NOTICES.txt"
            notice_path.write_text("Third-party licenses", encoding="utf-8")
            button = window.settings_page.findChild(
                QPushButton,
                "openSourceLicensesButton",
            )
            self.assertIsNotNone(button)

            with patch.object(services, "BASE_DIR", app_directory), patch(
                "kielplay_qt.QDesktopServices.openUrl",
                return_value=True,
            ) as open_url:
                button.click()

            open_url.assert_called_once()
            self.assertEqual(
                Path(open_url.call_args.args[0].toLocalFile()),
                notice_path,
            )

    def test_settings_changes_roll_back_when_persistence_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path = self.make_window(
                root,
                {
                    "appearance_mode": "Dark",
                    "accent_color": "Zest",
                    "download_folder": str(root / "Downloads"),
                },
            )
            previous_folder = window.download_folder

            with patch.object(
                services, "save_json", side_effect=OSError("disk full")
            ), patch("kielplay_qt.QMessageBox.warning"):
                window.settings_theme_combo.setCurrentText("Light")
                changed_folder = window.save_download_folder_preference(
                    root / "Unavailable"
                )

            self.assertEqual(window.appearance_mode_preference, "Dark")
            self.assertEqual(window.settings_theme_combo.currentText(), "Dark")
            self.assertEqual(window.download_folder, previous_folder)
            self.assertFalse(changed_folder)
            self.assertIn("Couldn't save settings", window.settings_status_label.text())

    def test_invalid_settings_file_is_reported_in_settings_page(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings_path = root / "settings.json"
            settings_path.write_text("{invalid json", encoding="utf-8")
            patchers = [
                patch.object(services, "SETTINGS_FILE", settings_path),
                patch.object(services, "PLAYLIST_FILE", root / "playlists.json"),
            ]
            for patcher in patchers:
                patcher.start()
                self.addCleanup(patcher.stop)
            with patch.object(HomeWindow, "start_feed", lambda _window: None):
                window = HomeWindow()
            self.addCleanup(window.close)

            window.sidebar_buttons["Settings"].click()

            self.assertEqual(window.settings, {})
            self.assertIn("Couldn't read saved settings", window.settings_status_label.text())

    def test_video_library_folders_are_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "Videos"
            second = root / "More videos"
            window, settings_path = self.make_window(
                root,
                {"video_library_locations": [str(first)]},
            )

            self.assertTrue(window.add_video_library_folder(second))
            self.assertFalse(window.add_video_library_folder(first))
            self.assertTrue(window.remove_video_library_folder(str(first)))

            saved = services.load_json(settings_path, {})
            self.assertEqual(
                saved["video_library_locations"],
                [str(second)],
            )
            self.assertEqual(window.video_library_locations, [str(second)])


class DownloadedMediaWorkerTests(unittest.TestCase):
    def test_worker_lists_unique_video_files_from_download_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / "offline.mp4"
            audio = root / "audio.mp3"
            video.write_bytes(b"video")
            audio.write_bytes(b"audio")
            worker = DownloadedMediaWorker(21, [root, root])
            loaded = []
            failures = []
            worker.signals.loaded.connect(lambda *args: loaded.append(args))
            worker.signals.failed.connect(lambda *args: failures.append(args))

            worker.run()

        self.assertEqual(failures, [])
        self.assertEqual(loaded[0][0], 21)
        self.assertEqual(
            [entry["path"].name for entry in loaded[0][1]],
            ["offline.mp4"],
        )
        self.assertEqual(loaded[0][2], 0)

    def test_recursive_scan_finds_video_files_in_nested_folders(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "Season 1"
            nested.mkdir()
            (root / "film.mkv").write_bytes(b"video")
            (nested / "episode.mp4").write_bytes(b"video")
            (nested / "audio.mp3").write_bytes(b"audio")
            worker = DownloadedMediaWorker(22, [root], recursive=True)
            loaded = []
            worker.signals.loaded.connect(lambda *args: loaded.append(args))

            worker.run()

        self.assertEqual(
            {entry["path"].name for entry in loaded[0][1]},
            {"film.mkv", "episode.mp4"},
        )

    def test_supported_media_scan_includes_downloaded_audio_and_video(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "video.mp4").write_bytes(b"video")
            (root / "song.mp3").write_bytes(b"audio")
            worker = DownloadedMediaWorker(
                23,
                [root],
                extensions=services.SUPPORTED_MEDIA_EXTENSIONS,
            )
            loaded = []
            worker.signals.loaded.connect(lambda *args: loaded.append(args))

            worker.run()

        self.assertEqual(
            {entry["path"].suffix.lower() for entry in loaded[0][1]},
            {".mp4", ".mp3"},
        )


class VideoLibraryPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def test_video_library_retries_cached_entries_without_thumbnails(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        entry = {
            "path": "C:/media/local-video.mp4",
            "title": "local-video",
            "extension": ".mp4",
            "size": 20,
            "mtime_ns": 10,
        }
        key = window.queue_item_key({"local_path": entry["path"]})
        window.video_library_scan_id = 3
        window.video_library_metadata[key] = {
            "mtime_ns": entry["mtime_ns"],
            "size": entry["size"],
            "duration_ms": 1000,
            "thumbnail": None,
        }

        with patch.object(window, "request_visible_video_metadata"):
            window.video_library_loaded(3, [entry], 0)

        self.assertIn(key, window.video_metadata_pending)

    def test_video_metadata_retries_thumbnail_at_start_for_short_clips(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video_path = root / "short-video.mp4"
            video_path.write_bytes(b"video")
            frame_path = root / "frame.png"
            frame = QImage(4, 4, QImage.Format.Format_RGB32)
            frame.fill(Qt.GlobalColor.cyan)
            self.assertTrue(frame.save(str(frame_path), "PNG"))
            frame_data = frame_path.read_bytes()
            results = [
                subprocess.CompletedProcess(
                    [], 1, stdout=b"", stderr=b"No frame at seek position"
                ),
                subprocess.CompletedProcess(
                    [], 0, stdout=frame_data, stderr=b""
                ),
            ]
            worker = VideoMetadataWorker(4, video_path)
            emitted = []
            worker.signals.loaded.connect(
                lambda *args: emitted.append(args)
            )

            with patch.object(
                services.MediaServices,
                "read_video_duration_with_ffprobe",
                return_value=1000,
            ), patch.object(
                services,
                "media_tool_available",
                return_value=True,
            ), patch.object(
                services,
                "run_media_tool",
                side_effect=results,
            ) as run_media_tool:
                worker.run()

        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0][2], 1000)
        self.assertFalse(emitted[0][3].isNull())
        self.assertEqual(run_media_tool.call_count, 2)
        first_command = run_media_tool.call_args_list[0].args[0]
        second_command = run_media_tool.call_args_list[1].args[0]
        self.assertEqual(first_command[first_command.index("-ss") + 1], "0.5")
        self.assertEqual(second_command[second_command.index("-ss") + 1], "0.0")

    def test_video_metadata_loads_matching_sidecar_artwork(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video_path = root / "local-video.mp4"
            video_path.write_bytes(b"video")
            artwork_path = root / "local-video.png"
            artwork = QImage(4, 4, QImage.Format.Format_RGB32)
            artwork.fill(Qt.GlobalColor.cyan)
            self.assertTrue(artwork.save(str(artwork_path), "PNG"))

            worker = VideoMetadataWorker(5, video_path)
            emitted = []
            worker.signals.loaded.connect(
                lambda *args: emitted.append(args)
            )
            with patch.object(
                services.MediaServices,
                "read_video_duration_with_ffprobe",
                return_value=5000,
            ), patch.object(services, "run_media_tool") as run_media_tool:
                worker.run()

        self.assertEqual(len(emitted), 1)
        self.assertEqual(
            emitted[0][3].pixelColor(1, 1),
            QColor(Qt.GlobalColor.cyan),
        )
        run_media_tool.assert_not_called()

    def test_video_library_scans_nested_files_and_plays_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "Movies"
            nested.mkdir()
            video_path = nested / "Local film.mp4"
            video_path.write_bytes(b"video")
            settings_path = root / "settings.json"
            playlist_path = root / "playlists.json"
            services.save_json(settings_path, {
                "video_library_locations": [str(root)],
            })
            with patch.object(services, "SETTINGS_FILE", settings_path), patch.object(
                services, "PLAYLIST_FILE", playlist_path
            ), patch.object(HomeWindow, "start_feed", lambda _window: None):
                window = HomeWindow()
            self.addCleanup(window.close)
            window.thread_pool.start = lambda worker: worker.run()

            window.sidebar_buttons["Video Library"].click()

            self.assertIs(
                window.content_stack.currentWidget(),
                window.video_library_page,
            )
            self.assertEqual(window.video_library_list.count(), 1)
            self.assertEqual(window.video_library_count_label.text(), "1 video")
            self.assertTrue(window.video_library_play_button.isEnabled())
            self.assertEqual(
                window.video_library_list.viewMode(),
                QListView.ViewMode.IconMode,
            )
            with patch.object(window, "play_home_item") as play:
                self.assertTrue(window.play_video_library_media(video_path))
            play.assert_called_once_with({
                "local_path": str(video_path),
                "source": "Local video",
                "title": "Local film",
            })

    def test_video_library_checkbox_shows_bulk_actions(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        with tempfile.TemporaryDirectory() as folder:
            video_path = Path(folder) / "Local film.mp4"
            video_path.write_bytes(b"video")
            window.video_library_entries = [{
                "path": str(video_path),
                "title": video_path.stem,
                "extension": ".mp4",
                "size": 5,
                "mtime_ns": 1,
            }]
            window.request_visible_video_metadata = lambda: None
            window.render_video_library_items()
            window.content_stack.setCurrentWidget(window.video_library_page)
            window.resize(1100, 700)
            with patch.object(window, "refresh_video_library"):
                window.show()
                window.activateWindow()
                self.qt_app.processEvents()

            item = window.video_library_list.item(0)
            checkbox_rect = (
                window.video_library_card_delegate.selection_checkbox_rect(
                    window.video_library_list.visualItemRect(item)
                )
            )
            QTest.mouseMove(
                window.video_library_list.viewport(),
                checkbox_rect.center(),
            )
            QTest.mouseClick(
                window.video_library_list.viewport(),
                Qt.MouseButton.LeftButton,
                pos=checkbox_rect.center(),
            )

            self.assertTrue(item.isSelected())
            self.assertEqual(
                window.video_selection_count_label.text(),
                "1 video selected",
            )
            self.assertFalse(window.video_library_selection_toolbar.isHidden())
            self.assertTrue(window.video_clipchamp_button.isEnabled())
            self.assertTrue(window.video_properties_button.isEnabled())

            with patch.object(window, "play_queue_item") as play:
                window.video_play_selected_button.click()
                play.assert_called_once_with(0)
            self.assertEqual(
                window.playback_items[0]["local_path"],
                str(video_path),
            )
            with patch.object(window, "show_media_properties") as properties:
                window.video_properties_button.click()
                properties.assert_called_once_with({
                    "local_path": str(video_path),
                    "source": "Local video",
                    "title": "Local film",
                })

    def test_video_library_card_click_plays_without_selecting_item(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        with tempfile.TemporaryDirectory() as folder:
            video_path = Path(folder) / "Local film.mp4"
            video_path.write_bytes(b"video")
            window.video_library_entries = [{
                "path": str(video_path),
                "title": video_path.stem,
                "extension": ".mp4",
                "size": 5,
                "mtime_ns": 1,
            }]
            window.request_visible_video_metadata = lambda: None
            window.render_video_library_items()
            window.content_stack.setCurrentWidget(window.video_library_page)
            window.resize(1100, 700)
            window.show()
            self.qt_app.processEvents()
            item = window.video_library_list.item(0)
            item_rect = window.video_library_list.visualItemRect(item)

            with patch.object(window, "play_video_library_media") as play:
                QTest.mouseClick(
                    window.video_library_list.viewport(),
                    Qt.MouseButton.LeftButton,
                    pos=item_rect.center(),
                )

        play.assert_called_once_with(str(video_path))
        self.assertFalse(item.isSelected())

    def test_video_library_tabs_show_folders_and_play_all_filtered_items(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "First film.mp4"
            second = root / "Second film.mp4"
            first.write_bytes(b"video")
            second.write_bytes(b"video")
            settings_path = root / "settings.json"
            services.save_json(settings_path, {
                "video_library_locations": [str(root)],
            })
            with patch.object(services, "SETTINGS_FILE", settings_path), patch.object(
                HomeWindow, "start_feed", lambda _window: None
            ):
                window = HomeWindow()
            self.addCleanup(window.close)
            window.video_library_entries = [
                {
                    "path": str(first),
                    "title": first.stem,
                    "extension": ".mp4",
                    "size": 5,
                    "mtime_ns": 2,
                },
                {
                    "path": str(second),
                    "title": second.stem,
                    "extension": ".mp4",
                    "size": 5,
                    "mtime_ns": 1,
                },
            ]
            window.render_video_library_items()

            self.assertTrue(
                window.video_library_tabs["All videos"].isChecked()
            )
            self.assertEqual(window.video_library_list.count(), 2)
            with patch.object(window, "play_queue_item") as play:
                window.play_all_video_library_items()
            self.assertEqual(
                [Path(item["local_path"]).name for item in window.playback_items],
                ["First film.mp4", "Second film.mp4"],
            )
            play.assert_called_once_with(0)

            window.video_library_tabs["Video folders"].click()
            self.assertEqual(window.video_library_stack.currentIndex(), 1)
            self.assertEqual(window.video_library_folders_list.count(), 1)
            self.assertFalse(window.video_library_play_button.isEnabled())

    def test_video_folder_cards_open_an_in_app_folder_view(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first_folder = root / "new moview"
            second_folder = root / "Screen Recordings"
            first_folder.mkdir()
            second_folder.mkdir()
            first_video = first_folder / "First film.mp4"
            second_video = second_folder / "Recording.mp4"
            first_video.write_bytes(b"video")
            second_video.write_bytes(b"video")

            settings_path = root / "settings.json"
            services.save_json(settings_path, {
                "video_library_locations": [str(root)],
            })
            with patch.object(services, "SETTINGS_FILE", settings_path), patch.object(
                HomeWindow, "start_feed", lambda _window: None
            ):
                window = HomeWindow()
            self.addCleanup(window.close)
            window.content_stack.setCurrentWidget(window.video_library_page)
            window.video_library_entries = [
                {
                    "path": str(path),
                    "title": path.stem,
                    "extension": ".mp4",
                    "size": 5,
                    "mtime_ns": index,
                }
                for index, path in enumerate((first_video, second_video))
            ]
            window.refresh_video_library_folder_view()
            window.video_library_tabs["Video folders"].click()

            self.assertEqual(window.video_library_folders_list.count(), 2)
            first_item = next(
                window.video_library_folders_list.item(index)
                for index in range(
                    window.video_library_folders_list.count()
                )
                if window.video_library_folders_list.item(index).data(
                    Qt.ItemDataRole.UserRole
                ) == str(first_folder)
            )
            card = window.video_library_folders_list.itemWidget(first_item)
            with patch.object(window, "play_queue_item") as play:
                card.play_button.click()
                play.assert_called_once_with(0)
                self.assertEqual(len(window.playback_items), 1)
            self.assertEqual(window.video_library_stack.currentIndex(), 1)

            QTest.mouseClick(card, Qt.MouseButton.LeftButton)

            self.assertEqual(
                window.video_library_folder_filter,
                str(first_folder),
            )
            self.assertFalse(
                window.video_library_folder_detail_header.isHidden()
            )
            self.assertEqual(
                window.video_library_folder_title.text(),
                "new moview",
            )
            self.assertEqual(window.video_library_list.count(), 1)
            self.assertEqual(
                Path(
                    window.video_library_list.item(0).data(
                        Qt.ItemDataRole.UserRole
                    )
                ),
                first_video,
            )
            with patch.object(window, "play_queue_item") as play:
                window.video_library_play_button.click()
                play.assert_called_once_with(0)
                self.assertEqual(len(window.playback_items), 1)

            window.video_library_folder_breadcrumb.click()
            self.assertFalse(window.video_library_folder_filter)
            self.assertTrue(
                window.video_library_folder_detail_header.isHidden()
            )
            self.assertEqual(window.video_library_stack.currentIndex(), 1)

    def test_video_cards_play_from_the_hover_overlay(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video_path = root / "Film.mp4"
            video_path.write_bytes(b"video")
            with patch.object(
                HomeWindow,
                "start_feed",
                lambda _window: None,
            ):
                window = HomeWindow()
            self.addCleanup(window.close)
            window.video_library_entries = [{
                "path": str(video_path),
                "title": "Film",
                "extension": ".mp4",
                "size": 5,
                "mtime_ns": 10,
            }]
            window.content_stack.setCurrentWidget(window.video_library_page)
            window.video_library_stack.setCurrentWidget(
                window.video_library_results_stack
            )
            window.render_video_library_items()
            with patch.object(window, "refresh_video_library"):
                window.show()
                window.activateWindow()
                self.qt_app.processEvents()
            item = window.video_library_list.item(0)
            card_rect = window.video_library_list.visualItemRect(item)
            play_position = VideoLibraryCardDelegate.play_button_rect(
                card_rect
            ).center()
            QTest.mouseMove(
                window.video_library_list.viewport(),
                play_position,
            )
            self.qt_app.processEvents()

            with patch.object(
                window,
                "play_video_library_media",
            ) as play_media:
                QTest.mouseClick(
                    window.video_library_list.viewport(),
                    Qt.MouseButton.LeftButton,
                    pos=play_position,
                )
                play_media.assert_called_once_with(str(video_path))

    def test_video_library_search_and_metadata_duration_render(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        first_path = Path("C:/media/first film.mp4")
        second_path = Path("C:/media/other.mp4")
        entries = [
            {
                "path": str(first_path),
                "title": first_path.stem,
                "extension": ".mp4",
                "size": 100,
                "mtime_ns": 10,
            },
            {
                "path": str(second_path),
                "title": second_path.stem,
                "extension": ".mp4",
                "size": 100,
                "mtime_ns": 20,
            },
        ]
        window.video_library_entries = entries
        window.video_metadata_pending.update(
            window.queue_item_key({"local_path": entry["path"]})
            for entry in entries
        )
        key = window.queue_item_key({"local_path": entries[0]["path"]})
        window.video_library_metadata[key] = {
            "duration_ms": 125_000,
            "mtime_ns": 10,
            "size": 100,
            "thumbnail": None,
        }
        window.render_video_library_items()
        window.video_library_search_input.setText("first")

        self.assertEqual(window.video_library_list.count(), 1)
        self.assertIn("2 mins", window.video_library_list.item(0).text())
        self.assertEqual(window.video_library_count_label.text(), "1 of 2 videos")
        self.assertEqual(
            window.format_video_library_duration(
                2 * 60 * 60 * 1000 + 5 * 60 * 1000
            ),
            "2 hours 5 mins",
        )
        self.assertEqual(
            window.format_video_library_duration(8_000),
            "8 secs",
        )


class MusicLibraryPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def make_window(self, config_folder, stored_settings):
        settings_path = config_folder / "settings.json"
        playlist_path = config_folder / "playlists.json"
        media_cache_path = config_folder / "media_library_cache.json"
        services.save_json(settings_path, stored_settings)
        patchers = [
            patch.object(services, "SETTINGS_FILE", settings_path),
            patch.object(services, "PLAYLIST_FILE", playlist_path),
            patch.object(
                services,
                "MEDIA_LIBRARY_CACHE_FILE",
                media_cache_path,
            ),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        with patch.object(HomeWindow, "start_feed", lambda _window: None), patch.object(
            HomeWindow,
            "refresh_downloaded_media",
            lambda _window: None,
        ):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.thread_pool.start = lambda worker: worker.run()
        return window, settings_path, playlist_path

    @staticmethod
    def png_image_bytes(path):
        image = QImage(2, 2, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.cyan)
        if not image.save(str(path), "PNG"):
            raise AssertionError("Couldn't create test album artwork.")
        return path.read_bytes()

    def test_long_music_row_cells_are_elided_without_losing_tooltip_text(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            window.show()
            path = root / "long.mp3"
            path.write_bytes(b"audio")
            title = "A very long song title that should not overlap other columns"
            entry = {
                "path": str(path),
                "title": title,
            }
            window.music_library_metadata[
                window.music_entry_key(path)
            ] = {"title": title}

            row = window.build_music_library_track_row(entry)
            row.resize(620, 48)
            row.layout().activate()
            title_cell = row.findChild(QLabel, "musicTrackTitle")
            play_button = row.findChild(
                QPushButton,
                "musicTrackPlayButton",
            )

            self.assertIn("…", title_cell.text())
            self.assertEqual(title_cell.toolTip(), title)
            self.assertIsNotNone(play_button)
            with patch.object(window, "play_music_library_entry") as play:
                play_button.click()
            play.assert_called_once_with(entry)

    def test_active_music_library_track_gets_blue_now_playing_highlight(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            path = root / "playing.mp3"
            path.write_bytes(b"audio")
            entry = {
                "path": str(path),
                "title": "Playing song",
                "extension": ".mp3",
                "size": 5,
                "mtime_ns": 10,
            }
            window.music_library_entries = [entry]
            window.music_library_metadata[
                window.music_entry_key(path)
            ] = {
                "title": "Playing song",
                "artist": "Example artist",
                "album": "Example album",
            }
            window.render_music_library_items()
            window.resize(1100, 700)
            window.content_stack.setCurrentWidget(
                window.music_library_page
            )
            window.show()
            self.qt_app.processEvents()

            item = window.music_list_items[window.music_entry_key(path)]
            row = window.music_library_list.itemWidget(item)
            indicator = row.findChild(
                QWidget,
                "musicTrackPlayingIndicator",
            )
            checkbox = row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            )
            play_button = row.findChild(
                QPushButton,
                "musicTrackPlayButton",
            )
            self.assertFalse(row.property("playing"))
            self.assertTrue(indicator.isHidden())
            self.assertTrue(checkbox.isHidden())

            window.current_video_item = {"local_path": str(path)}
            window.set_player_play_state("Pause")

            self.assertTrue(row.property("playing"))
            self.assertFalse(indicator.isHidden())
            self.assertFalse(checkbox.isHidden())
            self.assertEqual(play_button.text(), "")
            self.assertTrue(play_button.property("activePlayGlyph"))
            self.assertEqual(play_button.size(), QSize(40, 40))
            button_center_y = play_button.mapTo(
                row,
                play_button.rect().center(),
            ).y()
            self.assertLessEqual(
                abs(button_center_y - row.rect().center().y()),
                1,
            )
            self.assertEqual(indicator.accessibleName(), "Now playing")
            self.assertFalse(
                indicator.findChild(
                    QLabel,
                    "musicTrackPlayingFile",
                ).pixmap().isNull()
            )
            self.assertTrue(
                row.testAttribute(
                    Qt.WidgetAttribute.WA_StyledBackground
                )
            )
            self.assertIn(
                'QWidget#musicTrackRow[playing="true"]',
                window.styleSheet(),
            )
            self.assertIn("#2B86BE", window.styleSheet())

            window.current_video_item = {"source": "YouTube", "title": "Video"}
            window.set_player_play_state("Play")
            self.assertFalse(row.property("playing"))
            self.assertEqual(play_button.text(), "")
            self.assertFalse(play_button.property("activePlayGlyph"))
            self.assertTrue(indicator.isHidden())

    def test_music_track_checkbox_drives_bulk_actions_and_survives_rerender(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            path = root / "selected.mp3"
            path.write_bytes(b"audio")
            entry = {
                "path": str(path),
                "title": "Selected song",
                "extension": ".mp3",
                "size": 5,
                "mtime_ns": 10,
            }
            second_path = root / "second.mp3"
            second_path.write_bytes(b"audio")
            second_entry = {
                "path": str(second_path),
                "title": "Second song",
                "extension": ".mp3",
                "size": 5,
                "mtime_ns": 10,
            }
            window.music_library_entries = [entry, second_entry]
            window.music_library_metadata[
                window.music_entry_key(path)
            ] = {"title": "Selected song"}
            window.music_library_metadata[
                window.music_entry_key(second_path)
            ] = {"title": "Second song"}
            window.render_music_library_items()
            self.assertTrue(window.music_selection_toolbar.isHidden())
            with patch.object(window, "refresh_video_library"):
                window.show()
                self.qt_app.processEvents()
            window.content_stack.setCurrentWidget(
                window.music_library_page
            )
            window.activateWindow()
            self.qt_app.processEvents()

            item = window.music_list_items[window.music_entry_key(path)]
            row = window.music_library_list.itemWidget(item)
            checkbox = row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            )
            self.assertIsNotNone(checkbox)
            self.assertGreaterEqual(checkbox.width(), 24)
            self.assertGreaterEqual(
                row.findChild(QPushButton, "musicTrackPlayButton").width(),
                36,
            )
            self.assertTrue(checkbox.property("hideUntilRowHovered"))
            self.assertTrue(checkbox.isHidden())
            QTest.mouseMove(row, QPoint(row.width() // 2, row.height() // 2))
            self.qt_app.processEvents()
            self.assertTrue(row.property("trackHovered"))
            self.assertFalse(checkbox.isHidden())
            QTest.mouseClick(
                checkbox,
                Qt.MouseButton.LeftButton,
                pos=QPoint(2, 2),
            )
            self.qt_app.processEvents()

            self.assertTrue(checkbox.isChecked())
            self.assertFalse(window.music_selection_toolbar.isHidden())
            self.assertEqual(window.selected_music_entries(), [entry])
            self.assertFalse(window.music_select_all_checkbox.isChecked())
            QTest.mouseMove(
                window.sidebar_buttons["Home"],
                QPoint(8, 8),
            )
            self.qt_app.processEvents()
            self.assertFalse(row.property("trackHovered"))
            self.assertTrue(checkbox.isChecked())
            window.music_select_all_checkbox.click()
            self.assertEqual(
                window.selected_music_entries(),
                [entry, second_entry],
            )
            window.render_music_library_items()
            rerendered = window.music_library_list.itemWidget(
                window.music_list_items[window.music_entry_key(path)]
            )
            self.assertTrue(
                rerendered.findChild(
                    QCheckBox,
                    "musicTrackSelectionCheckbox",
                ).isChecked()
            )
            window.music_clear_selection_button.click()
            self.assertTrue(window.music_selection_toolbar.isHidden())
            self.assertFalse(window.music_checked_paths)
            self.assertFalse(window.music_play_selected_button.isEnabled())

    def test_play_queue_selection_controls_are_visible_and_remove_selected(self):
        with (
            patch.object(HomeWindow, "start_feed", lambda _window: None),
            patch.object(
                HomeWindow,
                "restore_last_music_playback",
                return_value=False,
            ),
        ):
            window = HomeWindow()
        self.addCleanup(window.close)
        first = {"id": "first", "source": "NASA", "title": "First"}
        second = {"id": "second", "source": "NASA", "title": "Second"}
        third = {"id": "third", "source": "NASA", "title": "Third"}
        window.playback_items = [first, second, third]
        window.playback_index = 2
        window.current_video_item = dict(third)
        window.refresh_play_queue()
        window.resize(1000, 700)
        with patch.object(window, "refresh_video_library"):
            window.show()
            self.qt_app.processEvents()
        window.content_stack.setCurrentWidget(window.play_queue_page)
        window.activateWindow()
        self.qt_app.processEvents()

        self.assertTrue(window.play_queue_selection_toolbar.isHidden())
        rows = [
            window.play_queue_list.itemWidget(
                window.play_queue_list.item(index)
            )
            for index in range(3)
        ]
        checkboxes = [
            row.findChild(QCheckBox, "playQueueSelectionCheckbox")
            for row in rows
        ]
        self.assertTrue(all(checkbox is not None for checkbox in checkboxes))
        self.assertTrue(all(
            checkbox.property("hideUntilRowHovered")
            and checkbox.isHidden()
            for checkbox in checkboxes
        ))
        QTest.mouseMove(
            rows[0],
            QPoint(rows[0].width() // 2, rows[0].height() // 2),
        )
        self.qt_app.processEvents()
        self.assertTrue(rows[0].property("trackHovered"))
        self.assertFalse(checkboxes[0].isHidden())
        checkboxes[0].click()
        self.assertFalse(window.play_queue_selection_toolbar.isHidden())
        QTest.mouseMove(window.play_queue_clear_button, QPoint(10, 10))
        self.qt_app.processEvents()
        self.assertFalse(checkboxes[0].isHidden())
        self.assertTrue(checkboxes[1].isHidden())
        window.play_queue_select_all_checkbox.click()
        self.assertTrue(all(checkbox.isChecked() for checkbox in checkboxes))
        window.play_queue_clear_selection_button.click()
        self.assertFalse(any(checkbox.isChecked() for checkbox in checkboxes))
        self.assertTrue(window.play_queue_selection_toolbar.isHidden())

        QTest.mouseMove(
            rows[0],
            QPoint(rows[0].width() // 2, rows[0].height() // 2),
        )
        self.qt_app.processEvents()
        checkboxes[0].click()
        self.assertFalse(window.play_queue_selection_toolbar.isHidden())

        QTest.mouseMove(
            rows[2],
            QPoint(rows[2].width() // 2, rows[2].height() // 2),
        )
        self.qt_app.processEvents()
        checkboxes[2].click()

        window.play_queue_remove_selected_button.click()

        self.assertEqual(window.playback_items, [second])
        self.assertEqual(window.playback_index, 0)
        self.assertEqual(window.play_queue_selected_indices(), [])
        self.assertTrue(window.play_queue_selection_toolbar.isHidden())

    def test_music_library_groups_tracks_by_artist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            entries = []
            for name, artist in (("Beta", "Zeta"), ("Alpha", "Alpha")):
                path = root / f"{name}.mp3"
                path.write_bytes(b"audio")
                entry = {
                    "path": str(path),
                    "title": name,
                    "extension": ".mp3",
                    "size": 5,
                    "mtime_ns": 10,
                }
                entries.append(entry)
                window.music_library_metadata[
                    window.music_entry_key(path)
                ] = {
                    "title": name,
                    "artist": artist,
                    "album": "Record",
                    "genre": "Pop",
                    "size": 5,
                    "mtime_ns": 10,
                }
            window.music_library_entries = entries

            window.music_group_combo.setCurrentText("Artist")

            self.assertEqual(window.music_library_list.count(), 4)
            self.assertEqual(
                window.music_library_list.item(0).text(),
                "Alpha",
            )
            self.assertFalse(
                window.music_library_list.item(0).flags()
                & Qt.ItemFlag.ItemIsSelectable
            )
            self.assertEqual(
                Path(
                    window.music_library_list.item(1).data(
                        Qt.ItemDataRole.UserRole
                    )
                ).name,
                "Alpha.mp3",
            )

    def test_music_album_tab_shows_cards_and_opens_album_tracks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            window.show()
            entries = []
            for name in ("Alpha", "Beta"):
                path = root / f"{name}.mp3"
                path.write_bytes(b"audio")
                entry = {
                    "path": str(path),
                    "title": name,
                    "extension": ".mp3",
                    "size": 5,
                    "mtime_ns": 10,
                }
                entries.append(entry)
                window.music_library_metadata[
                    window.music_entry_key(path)
                ] = {
                    "title": name,
                    "artist": "Example",
                    "album": "Record",
                    "genre": "Pop",
                    "size": 5,
                    "mtime_ns": 10,
                }
            window.music_library_entries = entries

            window.set_music_library_tab("Songs")
            self.assertEqual(len(window.music_list_items), 2)
            window.set_music_library_tab("Albums")
            self.assertFalse(window.music_album_grid.isHidden())
            self.assertEqual(window.music_album_grid.count(), 1)
            album_item = window.music_album_grid.item(0)
            self.assertEqual(
                album_item.data(Qt.ItemDataRole.UserRole),
                "Record",
            )

            album_card = window.music_album_grid.itemWidget(album_item)
            QTest.mouseClick(album_card, Qt.MouseButton.LeftButton)
            self.qt_app.processEvents()

            self.assertTrue(window.music_album_grid.isHidden())
            self.assertTrue(window.music_library_list.isHidden())
            self.assertFalse(window.music_album_detail_widget.isHidden())
            self.assertTrue(
                window.music_library_header_widget.isHidden()
            )
            self.assertEqual(
                window.music_album_detail_title.text(),
                "Record",
            )
            self.assertEqual(
                window.music_album_detail_artist.text(),
                "Example",
            )
            self.assertEqual(
                window.music_album_detail_tracks.count(),
                2,
            )

            with patch.object(window, "play_queue_item") as play_item:
                window.music_album_play_button.click()
                play_item.assert_called_once_with(0)
                self.assertEqual(len(window.playback_items), 2)

            window.music_album_back_button.click()
            self.assertFalse(window.music_album_grid.isHidden())
            self.assertTrue(window.music_album_detail_widget.isHidden())
            self.assertFalse(
                window.music_library_header_widget.isHidden()
            )

            with patch.object(
                window,
                "render_music_library_items",
                wraps=window.render_music_library_items,
            ) as render_songs:
                window.set_music_library_tab("Songs")
                render_songs.assert_not_called()
            self.assertFalse(window.music_library_list.isHidden())
            self.assertEqual(len(window.music_list_items), 2)
            self.assertEqual(
                set(window.music_list_items),
                {
                    window.music_entry_key(entry["path"])
                    for entry in entries
                },
            )

    def test_opening_music_library_always_selects_songs_tab(self):
        with tempfile.TemporaryDirectory() as folder:
            window, _settings_path, _playlist_path = self.make_window(
                Path(folder),
                {},
            )

            for last_tab in ("Albums", "Artists"):
                window.set_music_library_tab(last_tab)
                with patch.object(window, "refresh_music_library"):
                    window.show_music_library()

                self.assertTrue(window.music_library_tabs["Songs"].isChecked())
                self.assertFalse(window.music_library_tabs[last_tab].isChecked())
                self.assertFalse(window.music_album_view)
                self.assertFalse(window.music_artist_view)

    def test_music_album_cards_load_embedded_art_and_align_to_grid(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            window.show()
            window.resize(1030, 618)
            window.content_stack.setCurrentWidget(window.music_library_page)
            media_path = root / "Album track.mp3"
            media_path.write_bytes(b"audio")
            entry = {
                "path": str(media_path),
                "title": "Album track",
                "extension": ".mp3",
                "size": 5,
                "mtime_ns": 10,
            }
            window.music_library_entries = [entry]
            window.music_library_metadata[
                window.music_entry_key(media_path)
            ] = {
                "title": "Album track",
                "album": "Record",
                "size": 5,
                "mtime_ns": 10,
            }
            artwork_path = root / "art.png"
            artwork = QImage(12, 12, QImage.Format.Format_RGB32)
            artwork.fill(QColor("#20a040"))
            self.assertTrue(artwork.save(str(artwork_path), "PNG"))

            with patch.object(
                services.MediaServices,
                "extract_playlist_album_artwork",
                return_value=artwork_path.read_bytes(),
            ):
                window.set_music_library_tab("Albums")
                self.qt_app.processEvents()

            self.assertEqual(window.music_album_grid.count(), 1)
            alignment = window.music_album_grid.itemAlignment()
            self.assertTrue(alignment & Qt.AlignmentFlag.AlignLeft)
            self.assertTrue(alignment & Qt.AlignmentFlag.AlignTop)
            card = window.music_album_grid.itemWidget(
                window.music_album_grid.item(0)
            )
            card_left = card.mapTo(
                window.music_library_page,
                QPoint(0, 0),
            ).x()
            self.assertLessEqual(card_left, 12)
            cover = window.music_album_cover_labels["record"][1]
            self.assertFalse(cover.pixmap().isNull())
            self.assertEqual(
                cover.pixmap().toImage().pixelColor(100, 100),
                QColor("#20a040"),
            )

    def test_music_album_grid_uses_uniform_card_columns(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            window.resize(1030, 618)
            window.show()
            window.content_stack.setCurrentWidget(window.music_library_page)
            entries = []
            for index in range(4):
                path = root / f"track-{index}.mp3"
                path.write_bytes(b"audio")
                entries.append({
                    "path": str(path),
                    "title": f"Track {index}",
                    "extension": ".mp3",
                    "size": 5,
                    "mtime_ns": index,
                })
                window.music_library_metadata[
                    window.music_entry_key(path)
                ] = {
                    "album": f"Album {index}",
                    "size": 5,
                    "mtime_ns": index,
                }
            window.music_library_entries = entries
            window.set_music_library_tab("Albums")
            self.qt_app.processEvents()

            first = window.music_album_grid.visualItemRect(
                window.music_album_grid.item(0)
            )
            second = window.music_album_grid.visualItemRect(
                window.music_album_grid.item(1)
            )
            fourth = window.music_album_grid.visualItemRect(
                window.music_album_grid.item(3)
            )
            self.assertEqual(second.x() - first.x(), 234)
            self.assertEqual(fourth.x(), first.x())
            self.assertEqual(fourth.y() - first.y(), 300)
            self.assertEqual(
                window.music_album_grid.itemWidget(
                    window.music_album_grid.item(0)
                ).size(),
                QSize(220, 286),
            )

    def test_music_filter_combo_draws_a_visible_dropdown_arrow(self):
        with tempfile.TemporaryDirectory() as folder:
            window, _settings_path, _playlist_path = self.make_window(
                Path(folder),
                {},
            )
            combo = window.music_genre_combo
            combo.resize(130, 32)
            combo.show()
            self.qt_app.processEvents()

            image = combo.grab().toImage()
            expected_color = combo.palette().color(
                QPalette.ColorRole.Text
            )
            arrow_pixel = image.pixelColor(
                combo.width() - 10,
                combo.height() // 2 + 2,
            )
            self.assertGreater(arrow_pixel.alpha(), 200)
            self.assertLessEqual(
                abs(arrow_pixel.red() - expected_color.red()),
                2,
            )
            self.assertLessEqual(
                abs(arrow_pixel.green() - expected_color.green()),
                2,
            )
            self.assertLessEqual(
                abs(arrow_pixel.blue() - expected_color.blue()),
                2,
            )

    def test_music_tabs_and_genre_filter_control_the_track_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            entries = []
            for name, artist, genre in (
                ("Jazz Song", "A Band", "Jazz"),
                ("Rock Song", "B Band", "Rock"),
            ):
                path = root / f"{name}.mp3"
                path.write_bytes(b"audio")
                entries.append({
                    "path": str(path),
                    "title": name,
                    "extension": ".mp3",
                    "size": 5,
                    "mtime_ns": 10,
                })
                window.music_library_metadata[
                    window.music_entry_key(path)
                ] = {
                    "title": name,
                    "artist": artist,
                    "album": f"{name} album",
                    "genre": genre,
                    "size": 5,
                    "mtime_ns": 10,
                }
            window.music_library_entries = entries
            window.render_music_library_items()

            self.assertTrue(window.music_library_tabs["Songs"].isChecked())
            self.assertTrue(window.music_library_header_row.isHidden())
            self.assertTrue(window.music_search_input.isHidden())
            self.assertTrue(window.music_library_count_label.isHidden())
            self.assertEqual(
                window.music_library_list.frameShape(),
                QFrame.Shape.NoFrame,
            )
            self.assertEqual(
                window.music_shuffle_button.objectName(),
                "libraryPrimaryButton",
            )
            self.assertEqual(len(window.music_list_items), 2)
            track_item = next(iter(window.music_list_items.values()))
            self.assertEqual(track_item.text(), "")
            self.assertTrue(
                track_item.data(
                    Qt.ItemDataRole.AccessibleTextRole
                ).startswith("Jazz Song")
            )
            self.assertIsNotNone(
                window.music_library_list.itemWidget(track_item)
            )
            self.assertEqual(
                {
                    window.music_genre_combo.itemText(index)
                    for index in range(window.music_genre_combo.count())
                },
                {"All genres", "Jazz", "Rock"},
            )

            window.music_genre_combo.setCurrentText("Rock")
            self.assertEqual(len(window.music_list_items), 1)
            self.assertTrue(
                next(iter(window.music_list_items.values()))
                .data(Qt.ItemDataRole.AccessibleTextRole)
                .startswith("Rock Song")
            )
            window.music_library_tabs["Artists"].click()
            self.assertEqual(
                window.music_group_combo.currentText(),
                "No grouping",
            )
            self.assertTrue(window.music_library_tabs["Artists"].isChecked())
            self.assertFalse(window.music_artist_scroll.isHidden())
            self.assertEqual(
                list(window.music_artist_cards),
                ["b band"],
            )
            window.music_artist_cards["b band"].click()
            self.assertEqual(window.music_artist_filter, "B Band")
            self.assertEqual(len(window.music_list_items), 1)

    def test_artist_tab_groups_cards_and_shows_hover_actions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            with patch.object(window, "refresh_video_library"):
                window.show()
                self.qt_app.processEvents()
            window.content_stack.setCurrentWidget(window.music_library_page)
            window.activateWindow()
            for index, artist in enumerate(
                ("@dj_odinho", "24kGolden", "Akon", "Berri-Tiga")
            ):
                path = root / f"track-{index}.mp3"
                path.write_bytes(b"audio")
                entry = {
                    "path": str(path),
                    "title": f"Track {index}",
                    "extension": ".mp3",
                    "size": 5,
                    "mtime_ns": index,
                }
                window.music_library_entries.append(entry)
                window.music_library_metadata[
                    window.music_entry_key(path)
                ] = {
                    "title": entry["title"],
                    "artist": artist,
                    "album": "Record",
                    "size": 5,
                    "mtime_ns": index,
                }

            window.set_music_library_tab("Artists")

            sections = [
                window.music_artist_content_layout.itemAt(index).widget().text()
                for index in range(
                    window.music_artist_content_layout.count()
                )
                if isinstance(
                    window.music_artist_content_layout.itemAt(index).widget(),
                    QLabel,
                )
            ]
            self.assertEqual(sections, ["&", "#", "A", "B"])
            card = window.music_artist_cards["@dj_odinho"]
            self.assertTrue(card.play_button.isHidden())
            self.assertTrue(card.more_button.isHidden())
            QTest.mouseMove(card, QPoint(card.width() // 2, card.height() // 2))
            self.qt_app.processEvents()
            self.assertFalse(card.play_button.isHidden())
            self.assertFalse(card.more_button.isHidden())
            with patch.object(window, "play_queue_item") as play:
                card.play_button.click()
                play.assert_called_once_with(0)
            self.assertEqual(
                window.playback_items[0]["title"],
                "Track 0",
            )
            self.assertEqual(window.music_sort_combo.width(), 145)
            self.assertEqual(window.music_genre_combo.width(), 130)
            QTest.mouseMove(
                window,
                QPoint(window.width() - 4, window.height() - 4),
            )

    def test_music_library_shows_blue_spinner_while_scan_is_in_progress(self):
        with tempfile.TemporaryDirectory() as folder:
            window, _settings_path, _playlist_path = self.make_window(
                Path(folder),
                {"music_library_locations": [folder]},
            )
            window.thread_pool.start = lambda _worker: None

            window.refresh_music_library()

            self.assertTrue(window.music_library_spinner.timer.isActive())
            self.assertFalse(window.music_library_loading_widget.isHidden())
            self.assertTrue(window.music_library_list.isHidden())
            self.assertIn("Scanning", window.music_library_loading_label.text())

    def test_large_music_library_renders_in_batches_without_showing_partial_list(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {},
            )
            entries = []
            for index in range(65):
                path = root / f"Song {index:03}.mp3"
                path.write_bytes(b"audio")
                entry = {
                    "path": str(path),
                    "title": path.stem,
                    "extension": ".mp3",
                    "size": 5,
                    "mtime_ns": 10,
                }
                entries.append(entry)
                window.music_library_metadata[
                    window.music_entry_key(path)
                ] = {
                    "title": path.stem,
                    "artist": "Example Artist",
                    "size": 5,
                    "mtime_ns": 10,
                }
            window.music_library_entries = entries

            window.render_music_library_items()

            self.assertEqual(len(window.music_list_items), 50)
            self.assertTrue(window.music_library_list.isHidden())
            self.assertTrue(window.music_library_spinner.timer.isActive())
            window.render_music_library_items_batch(
                window.music_library_render_generation
            )
            self.qt_app.processEvents()

            self.assertEqual(len(window.music_list_items), 65)
            self.assertFalse(window.music_library_list.isHidden())
            self.assertFalse(window.music_library_spinner.timer.isActive())

    def test_music_library_scans_nested_audio_and_reads_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            nested = root / "Albums"
            nested.mkdir()
            (root / "zeta.mp3").write_bytes(b"audio")
            (nested / "alpha.flac").write_bytes(b"audio")
            (nested / "beta.wav").write_bytes(b"audio")
            (nested / "movie.mp4").write_bytes(b"video")
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {"music_library_locations": [str(root)]},
            )

            def read_audio(path, easy):
                self.assertTrue(easy)
                return Mock(
                    tags={
                        "title": [Path(path).stem.title()],
                        "artist": ["Example Artist"],
                        "album": ["Example Album"],
                    },
                    info=Mock(length=95),
                )

            with patch.object(services, "MutagenFile", side_effect=read_audio):
                window.show_music_library()

            self.assertEqual(len(window.music_list_items), 3)
            self.assertEqual(
                sorted(
                    item.data(Qt.ItemDataRole.AccessibleTextRole).splitlines()[0]
                    for item in window.music_list_items.values()
                ),
                ["Alpha", "Beta", "Zeta"],
            )
            alpha_item = next(
                item for item in window.music_list_items.values()
                if item.data(Qt.ItemDataRole.AccessibleTextRole).startswith("Alpha")
            )
            accessible_text = alpha_item.data(
                Qt.ItemDataRole.AccessibleTextRole
            )
            self.assertIn("Example Artist", accessible_text)
            self.assertIn("1:35", accessible_text)

            window.music_search_input.setText("example artist")
            self.assertEqual(len(window.music_list_items), 3)
            window.music_search_input.setText("beta")
            self.assertEqual(len(window.music_list_items), 1)
            self.assertIn(
                "beta.wav",
                next(iter(window.music_list_items.values())).data(
                    Qt.ItemDataRole.UserRole
                ),
            )

    def test_music_library_cache_reads_metadata_only_for_new_tracks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first_track = root / "first.mp3"
            first_track.write_bytes(b"audio")
            settings = {"music_library_locations": [str(root)]}
            first_window, _settings_path, _playlist_path = self.make_window(
                root,
                settings,
            )
            first_reads = []

            def read_audio(path, easy):
                first_reads.append(Path(path).name)
                return Mock(
                    tags={"title": [Path(path).stem.title()]},
                    info=Mock(length=95),
                )

            with patch.object(
                services,
                "MutagenFile",
                side_effect=read_audio,
            ):
                first_window.show_music_library()

            self.assertEqual(first_reads, ["first.mp3"])
            self.assertTrue(
                (root / "media_library_cache.json").is_file()
            )

            second_track = root / "second.mp3"
            second_track.write_bytes(b"audio")
            second_window, _settings_path, _playlist_path = self.make_window(
                root,
                settings,
            )
            second_reads = []

            def read_new_audio(path, easy):
                second_reads.append(Path(path).name)
                return Mock(
                    tags={"title": [Path(path).stem.title()]},
                    info=Mock(length=110),
                )

            with patch.object(
                services,
                "MutagenFile",
                side_effect=read_new_audio,
            ):
                second_window.show_music_library()
                self.qt_app.processEvents()

            self.assertEqual(second_reads, ["second.mp3"])
            self.assertEqual(len(second_window.music_library_entries), 2)
            cached_titles = {
                metadata["title"]
                for metadata in second_window.music_library_metadata.values()
            }
            self.assertEqual(cached_titles, {"First", "Second"})

    def test_music_selection_queues_and_saves_metadata_to_playlist(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            media_path = root / "Favorite song.mp3"
            media_path.write_bytes(b"audio")
            window, _settings_path, playlist_path = self.make_window(
                root,
                {"music_library_locations": [str(root)]},
            )
            window.playlists["Favorites"] = []

            with patch.object(
                services,
                "MutagenFile",
                return_value=Mock(
                    tags={
                        "title": ["Favorite song"],
                        "artist": ["Example Artist"],
                    },
                    info=Mock(length=42),
                ),
            ):
                window.show_music_library()

            track = next(iter(window.music_list_items.values()))
            row = window.music_library_list.itemWidget(track)
            checkbox = row.findChild(
                QCheckBox,
                "musicTrackSelectionCheckbox",
            )
            self.assertIsNotNone(checkbox)
            checkbox.click()
            window.queue_selected_music_next()
            self.assertEqual(len(window.playback_items), 1)
            self.assertEqual(
                window.playback_items[0]["local_path"],
                str(media_path),
            )

            dialog = MagicMock()
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            dialog.textValue.return_value = "Favorites"
            with patch(
                "kielplay_qt.QInputDialog",
                return_value=dialog,
            ) as dialog_factory:
                window.add_music_selection_to_playlist()
            dialog_factory.assert_called_once_with(window)
            dialog.setMinimumSize.assert_called_once_with(QSize(400, 220))

            saved = services.load_json(playlist_path, {})
            self.assertEqual(
                saved["Favorites"][0]["artist"],
                "Example Artist",
            )
            self.assertEqual(
                saved["Favorites"][0]["path"],
                str(media_path),
            )

    def test_remember_recent_music_restores_queue_without_autoplay(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            first = root / "first.mp3"
            second = root / "second.m4a"
            first.write_bytes(b"audio")
            second.write_bytes(b"audio")
            playlist_path = root / "playlists.json"
            services.save_json(playlist_path, {
                "Favorites": [{
                    "path": str(second),
                    "title": "second",
                    "online": False,
                }],
            })
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {
                    "remember_recent_media": True,
                    "last_music_playback": {
                        "path": str(second),
                        "queue": [
                            str(first),
                            str(root / "missing.mp3"),
                            str(second),
                        ],
                        "index": 2,
                        "playlist_name": "Favorites",
                    },
                },
            )
            self.qt_app.processEvents()

            self.assertTrue(window.restored_music_pending)
            self.assertEqual(len(window.playback_items), 2)
            self.assertEqual(window.playback_index, 1)
            self.assertEqual(window.current_playlist_name, "Favorites")
            self.assertIsNone(window.current_video_item)
            self.assertEqual(window.play_button.accessibleName(), "Resume")
            self.assertTrue(window.play_button.isEnabled())
            self.assertIn("Ready to resume", window.play_queue_status_label.text())
            with patch.object(window, "play_queue_item") as resume:
                window.toggle_playback()
            resume.assert_called_once_with(1)

    def test_saves_current_music_queue_and_persists_remember_preference(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / "clip.mp4"
            first = root / "first.mp3"
            second = root / "second.mp3"
            video.write_bytes(b"video")
            first.write_bytes(b"audio")
            second.write_bytes(b"audio")
            window, settings_path, _playlist_path = self.make_window(
                root,
                {"music_library_locations": []},
            )
            window.playlists["Favorites"] = [{
                "path": str(second),
                "title": "second",
                "online": False,
            }]
            window.current_playlist_name = "Favorites"
            window.current_video_item = {
                "local_path": str(second),
                "source": "Music Library",
            }
            window.playback_items = [
                {"local_path": str(video), "source": "Local video"},
                {"local_path": str(first), "source": "Music Library"},
                {"local_path": str(second), "source": "Music Library"},
            ]
            window.playback_index = 2

            self.assertTrue(window.save_last_music_playback())
            saved = services.load_json(settings_path, {})
            self.assertEqual(
                saved["last_music_playback"],
                {
                    "path": str(second),
                    "queue": [str(first), str(second)],
                    "index": 1,
                    "playlist_name": "Favorites",
                },
            )

            window.remember_recent_media_checkbox.setChecked(False)
            saved = services.load_json(settings_path, {})
            self.assertFalse(saved["remember_recent_media"])
            self.assertFalse(window.remember_recent_media)

    def test_online_art_lookup_setting_is_opt_in_and_persisted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            window, settings_path, _playlist_path = self.make_window(root, {})

            self.assertFalse(window.lookup_missing_music_art_online)
            self.assertFalse(window.online_art_lookup_checkbox.isChecked())
            window.online_art_lookup_checkbox.setChecked(True)

            saved = services.load_json(settings_path, {})
            self.assertTrue(saved["lookup_missing_music_art_online"])
            self.assertTrue(window.lookup_missing_music_art_online)

    def test_music_artwork_worker_reads_embedded_art_and_caches_it(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            music_path = root / "Track.mp3"
            music_path.write_bytes(b"audio")
            cache_folder = root / "cache"
            cache_folder.mkdir()
            image_data = self.png_image_bytes(root / "cover.png")
            loaded = []

            with patch.object(
                services,
                "THUMBNAIL_CACHE_DIR",
                cache_folder,
            ), patch.object(
                services.MediaServices,
                "extract_playlist_album_artwork",
                return_value=image_data,
            ), patch.object(services.requests, "get") as online_lookup:
                worker = MusicArtworkWorker(4, music_path, allow_online=False)
                worker.signals.loaded.connect(
                    lambda *args: loaded.append(args)
                )
                cache_path = worker.cache_path_for(music_path)
                worker.run()

            self.assertEqual(len(loaded), 1)
            self.assertFalse(loaded[0][2].isNull())
            self.assertTrue(cache_path.is_file())
            online_lookup.assert_not_called()

    def test_local_music_playback_displays_loaded_album_art(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            music_path = root / "Track.mp3"
            music_path.write_bytes(b"audio")
            cache_folder = root / "cache"
            cache_folder.mkdir()
            image_data = self.png_image_bytes(root / "cover.png")
            window, _settings_path, _playlist_path = self.make_window(
                root,
                {"music_library_locations": []},
            )
            window.current_video_item = {
                "local_path": str(music_path),
                "source": "Music Library",
                "title": "Track",
            }

            with patch.object(
                services,
                "THUMBNAIL_CACHE_DIR",
                cache_folder,
            ), patch.object(
                services.MediaServices,
                "extract_playlist_album_artwork",
                return_value=image_data,
            ):
                window.update_player_cover(window.current_video_item)

            self.assertFalse(window.player_cover.pixmap().isNull())
            window.current_video_item = None

    def test_music_artwork_worker_uses_exact_itunes_track_match(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            music_path = root / "Track.mp3"
            music_path.write_bytes(b"audio")
            cache_folder = root / "cache"
            cache_folder.mkdir()
            image_data = self.png_image_bytes(root / "cover.png")
            search_response = Mock(
                json=Mock(return_value={
                    "results": [
                        {
                            "trackName": "Track",
                            "artistName": "Artist",
                            "artworkUrl100": (
                                "https://is1-ssl.mzstatic.com/image/100x100bb.jpg"
                            ),
                        },
                        {
                            "trackName": "Track (Live)",
                            "artistName": "Artist",
                            "artworkUrl100": "https://example.test/other.jpg",
                        },
                    ],
                }),
            )
            artwork_response = Mock(content=image_data)
            responses = [search_response, artwork_response]
            loaded = []

            with patch.object(
                services,
                "THUMBNAIL_CACHE_DIR",
                cache_folder,
            ), patch.object(
                services.MediaServices,
                "extract_playlist_album_artwork",
                return_value=None,
            ), patch.object(
                services.MediaServices,
                "find_download_thumbnail",
                return_value=None,
            ), patch.object(
                services,
                "MutagenFile",
                return_value=Mock(
                    tags={
                        "title": ["Track"],
                        "artist": ["Artist"],
                        "album": ["Album"],
                    },
                ),
            ), patch.object(
                services.requests,
                "get",
                side_effect=responses,
            ) as online_lookup:
                worker = MusicArtworkWorker(5, music_path, allow_online=True)
                worker.signals.loaded.connect(
                    lambda *args: loaded.append(args)
                )
                worker.run()

            self.assertEqual(len(loaded), 1)
            self.assertFalse(loaded[0][2].isNull())
            self.assertEqual(online_lookup.call_count, 2)
            self.assertEqual(
                online_lookup.call_args_list[1].args[0],
                "https://is1-ssl.mzstatic.com/image/600x600bb.jpg",
            )


class HistoryMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def make_window(self, config_folder, history):
        settings_path = config_folder / "settings.json"
        playlist_path = config_folder / "playlists.json"
        history_path = config_folder / "history.json"
        services.save_json(settings_path, {"remember_recent_media": True})
        services.save_json(playlist_path, {})
        services.save_json(history_path, history)
        patchers = [
            patch.object(services, "SETTINGS_FILE", settings_path),
            patch.object(services, "PLAYLIST_FILE", playlist_path),
            patch.object(services, "HISTORY_FILE", history_path),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        with patch.object(
            HomeWindow,
            "start_feed",
            lambda _window: None,
        ), patch.object(
            HomeWindow,
            "refresh_downloaded_media",
            lambda _window: None,
        ):
            window = HomeWindow()
        self.addCleanup(window.close)
        return window, history_path

    def test_history_page_reads_legacy_records_and_can_clear_them(self):
        with tempfile.TemporaryDirectory() as folder:
            entries = [
                {
                    "title": f"Track {index}",
                    "kind": "played",
                    "time": f"2026-12-09 12:{index:02d}",
                }
                for index in range(2)
            ]
            window, history_path = self.make_window(Path(folder), entries)

            self.assertNotIn("History", window.sidebar_buttons)
            self.assertEqual(
                window.history_shortcut.key().toString(),
                "Ctrl+9",
            )
            window.show_history()

            self.assertIs(
                window.content_stack.currentWidget(),
                window.history_page,
            )
            self.assertEqual(window.history_list.count(), 2)
            self.assertIn("Track 1", window.history_list.item(0).text())
            with patch(
                "kielplay_qt.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ):
                self.assertTrue(window.clear_history())
            self.assertEqual(services.load_json(history_path, None), [])
            self.assertEqual(window.history_list.count(), 0)

    def test_successful_playback_and_download_are_logged_and_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            window, history_path = self.make_window(Path(folder), [])
            window.active_download_job = {
                "id": 7,
                "title": "Downloaded clip",
                "format_label": "MP4",
            }
            window.download_job_items[7] = QListWidgetItem()
            window.refresh_downloaded_media = lambda: None
            window.start_next_download = lambda: None
            window.download_completed(7, folder)
            window.current_video_item = {"title": "Played track"}
            window.youtube_ready = False
            window.handle_youtube_message(
                {"type": "ready"},
                window.playback_request_id,
            )

            self.assertEqual(
                [item["kind"] for item in window.history],
                ["download", "played"],
            )

            window.history = [
                {
                    "title": f"Old {index}",
                    "kind": "played",
                    "time": "",
                }
                for index in range(200)
            ]
            self.assertTrue(window.add_history("Newest", "played"))
            saved = services.load_json(history_path, [])
            self.assertEqual(len(saved), 200)
            self.assertEqual(saved[0]["title"], "Old 1")
            self.assertEqual(saved[-1]["title"], "Newest")

    def test_history_is_not_written_when_recent_media_is_disabled(self):
        with tempfile.TemporaryDirectory() as folder:
            window, history_path = self.make_window(Path(folder), [])
            window.remember_recent_media_checkbox.setChecked(False)

            self.assertFalse(window.add_history("Not recorded"))
            self.assertEqual(services.load_json(history_path, []), [])


class DownloaderWorkerTests(unittest.TestCase):
    def test_youtube_download_url_and_extractor_detection(self):
        for url in (
            "https://www.youtube.com/watch?v=example",
            "https://youtu.be/example",
            "https://music.youtube.com/watch?v=example",
            "https://r1.googlevideo.com/videoplayback",
        ):
            with self.subTest(url=url):
                self.assertTrue(is_youtube_download_url(url))

        self.assertFalse(
            is_youtube_download_url("https://youtube.com.example.test/video")
        )
        self.assertFalse(
            is_youtube_download_url("https://example.test/video")
        )
        self.assertTrue(is_youtube_download_info({
            "extractor_key": "YoutubeTab",
            "webpage_url": "https://example.test/redirect",
        }))

    def test_format_worker_blocks_youtube_urls_before_extraction(self):
        worker = DownloadFormatWorker(
            11,
            "https://youtu.be/example",
        )
        failures = []
        worker.signals.failed.connect(lambda *args: failures.append(args))

        worker.run()

        self.assertEqual(failures[0][0], 11)
        self.assertIn("YouTube downloads are disabled", failures[0][1])

    def test_format_worker_blocks_youtube_extractor_results(self):
        class FakeYtDlp:
            def __init__(self, _options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, _url, download=False):
                return {
                    "title": "Sample",
                    "extractor_key": "Youtube",
                    "formats": [],
                }

        fake_module = ModuleType("yt_dlp")
        fake_module.YoutubeDL = FakeYtDlp
        worker = DownloadFormatWorker(
            12,
            "https://example.test/redirect",
        )
        loaded = []
        failures = []
        worker.signals.loaded.connect(lambda *args: loaded.append(args))
        worker.signals.failed.connect(lambda *args: failures.append(args))

        with patch.dict(sys.modules, {"yt_dlp": fake_module}), patch(
            "kielplay_qt.download_runtime_options",
            return_value={},
        ):
            worker.run()

        self.assertEqual(loaded, [])
        self.assertEqual(failures[0][0], 12)
        self.assertIn("YouTube downloads are disabled", failures[0][1])

    @classmethod
    def setUpClass(cls):
        cls.qt_app = QApplication.instance() or QApplication([])

    def test_format_choices_include_video_audio_and_playlist_options(self):
        choices = build_download_format_choices({
            "formats": [
                {
                    "format_id": "137",
                    "height": 1080,
                    "ext": "mp4",
                    "vcodec": "h264",
                    "acodec": "none",
                    "filesize": 2_000_000,
                },
                {
                    "format_id": "22",
                    "height": 720,
                    "ext": "mp4",
                    "vcodec": "h264",
                    "acodec": "aac",
                },
                {
                    "format_id": "140",
                    "ext": "m4a",
                    "vcodec": "none",
                    "acodec": "aac",
                    "abr": 128,
                },
            ],
        })

        self.assertEqual(len(choices), 3)
        self.assertEqual(choices[0]["format"], "137+bestaudio/best")
        self.assertEqual(choices[0]["estimated_size"], 2_000_000)
        self.assertEqual(choices[1]["format"], "22/best")
        self.assertIsNone(choices[1]["estimated_size"])
        self.assertTrue(choices[2]["label"].startswith("Audio · M4A"))
        self.assertIsNone(choices[2]["estimated_size"])

        playlist = build_download_format_choices({
            "_type": "playlist",
            "playlist_count": 8,
            "entries": [1] * 8,
        })
        self.assertEqual(playlist[0]["label"], "Playlist · 8 videos")
        self.assertTrue(playlist[0]["is_playlist"])

    def test_cloudflare_403_error_does_not_recommend_impersonation(self):
        error = (
            'ERROR: Got HTTP Error 403 caused by Cloudflare anti-bot '
            'challenge; try --extractor-args "generic:impersonate".'
        )

        message = download_error_message(error)

        self.assertIn("HTTP 403", message)
        self.assertIn("official download option", message)
        self.assertNotIn("impersonate", message.casefold())

    def test_other_download_errors_remain_visible(self):
        error = "HTTP Error 500: Internal Server Error"

        self.assertEqual(download_error_message(error), error)

    def test_format_choices_avoid_merging_when_ffmpeg_is_unavailable(self):
        info = {
            "formats": [
                {
                    "format_id": "137",
                    "height": 1080,
                    "ext": "mp4",
                    "vcodec": "h264",
                    "acodec": "none",
                },
                {
                    "format_id": "140",
                    "ext": "m4a",
                    "vcodec": "none",
                    "acodec": "aac",
                },
            ],
        }
        choices = build_download_format_choices(
            info,
            ffmpeg_available=False,
        )

        self.assertEqual(choices[0]["format"], "best")
        self.assertIn("single file", choices[0]["label"])
        self.assertFalse(any("+" in choice["format"] for choice in choices))

        playlist = build_download_format_choices(
            {
                "_type": "playlist",
                "entries": [1],
            },
            ffmpeg_available=False,
        )
        self.assertEqual(playlist[0]["format"], "best")

    def test_download_runtime_prefers_usable_ffmpeg_outside_app_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app_folder = root / "app"
            system_folder = root / "system-ffmpeg"
            app_folder.mkdir()
            system_folder.mkdir()
            (app_folder / "ffmpeg.exe").touch()
            system_ffmpeg = system_folder / "ffmpeg.exe"
            system_ffmpeg.touch()

            find_usable_ffmpeg.cache_clear()
            self.addCleanup(find_usable_ffmpeg.cache_clear)

            def which(name, path=None):
                return str(system_ffmpeg) if name == "ffmpeg" else None

            with patch.object(services, "BASE_DIR", app_folder), patch.dict(
                os.environ,
                {"PATH": os.pathsep.join((str(app_folder), str(system_folder)))},
            ), patch("kielplay_qt.shutil.which", side_effect=which), patch(
                "kielplay_services.run_media_tool",
                return_value=MagicMock(
                    returncode=0,
                    stdout="ffmpeg version test",
                    stderr="",
                ),
            ) as run:
                options = download_runtime_options()

            self.assertEqual(
                options["ffmpeg_location"],
                str(system_ffmpeg.resolve()),
            )
            run.assert_called_once_with(
                [str(system_ffmpeg.resolve()), "-bsfs"],
                timeout=5,
            )

    def test_download_runtime_prefers_packaged_node(self):
        with tempfile.TemporaryDirectory() as folder:
            app_folder = Path(folder)
            packaged_node = app_folder / "node.exe"
            packaged_node.touch()

            with patch.object(services, "BASE_DIR", app_folder), patch(
                "kielplay_qt.shutil.which",
                return_value="system-node.exe",
            ), patch(
                "kielplay_qt.find_usable_ffmpeg",
                return_value=None,
            ):
                options = download_runtime_options()

            self.assertEqual(
                options["js_runtimes"],
                {"node": {"path": str(packaged_node)}},
            )

    def test_large_download_requires_confirmation_before_queueing(self):
        with patch.object(HomeWindow, "start_feed", lambda _window: None):
            window = HomeWindow()
        self.addCleanup(window.close)
        window.current_download_url = "https://example.test/video"
        window.current_download_title = "Large video"
        window.download_format_combo.addItem(
            "1080p · MP4 · 150.0 MB",
            {
                "format": "137+bestaudio/best",
                "label": "1080p · MP4 · 150.0 MB",
                "estimated_size": 150 * 1024 * 1024,
                "is_playlist": False,
            },
        )
        window.start_next_download = lambda: None

        with patch(
            "kielplay_qt.QMessageBox.question",
            return_value=QMessageBox.StandardButton.No,
        ) as confirm:
            window.queue_selected_download()

        self.assertEqual(window.download_queue_list.count(), 0)
        self.assertEqual(window.download_status_label.text(), "Download canceled.")
        prompt = confirm.call_args.args[2]
        self.assertIn("over 100 MB", prompt)
        self.assertEqual(
            confirm.call_args.args[4],
            QMessageBox.StandardButton.No,
        )

        with patch(
            "kielplay_qt.QMessageBox.question",
            return_value=QMessageBox.StandardButton.Yes,
        ):
            window.queue_selected_download()

        self.assertEqual(window.download_queue_list.count(), 1)
        self.assertEqual(window.download_jobs_queue[0]["title"], "Large video")

    def test_format_worker_returns_choices_without_blocking_ui(self):
        result = {
            "title": "Sample",
            "formats": [{
                "format_id": "best",
                "height": 720,
                "ext": "mp4",
                "vcodec": "h264",
                "acodec": "aac",
            }],
        }

        class FakeYtDlp:
            def __init__(self, _options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, url, download=False):
                self.url = url
                self.download = download
                return result

        fake_module = ModuleType("yt_dlp")
        fake_module.YoutubeDL = FakeYtDlp
        worker = DownloadFormatWorker(9, "https://example.test/video")
        loaded = []
        failures = []
        worker.signals.loaded.connect(lambda *args: loaded.append(args))
        worker.signals.failed.connect(lambda *args: failures.append(args))

        with patch.dict(sys.modules, {"yt_dlp": fake_module}):
            worker.run()

        self.assertEqual(failures, [])
        self.assertEqual(loaded[0][0:3], (
            9,
            "https://example.test/video",
            "Sample",
        ))
        self.assertEqual(loaded[0][3][0]["format"], "best/best")

    def test_format_worker_sanitizes_cloudflare_403_error(self):
        error = (
            'ERROR: Got HTTP Error 403 caused by Cloudflare anti-bot '
            'challenge; try --extractor-args "generic:impersonate".'
        )

        class FakeYtDlp:
            def __init__(self, _options):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, _url, download=False):
                raise RuntimeError(error)

        fake_module = ModuleType("yt_dlp")
        fake_module.YoutubeDL = FakeYtDlp
        worker = DownloadFormatWorker(
            10,
            "https://example.test/video",
        )
        failures = []
        worker.signals.failed.connect(lambda *args: failures.append(args))

        with patch.dict(sys.modules, {"yt_dlp": fake_module}), patch(
            "kielplay_qt.download_runtime_options",
            return_value={},
        ):
            worker.run()

        self.assertEqual(failures[0][0], 10)
        self.assertIn("HTTP 403", failures[0][1])
        self.assertNotIn("impersonate", failures[0][1].casefold())

    def test_download_worker_reports_progress_and_completion(self):
        seen = {}

        class FakeYtDlp:
            def __init__(self, options):
                seen["options"] = options

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def download(self, urls):
                seen["urls"] = urls
                hooks = seen["options"]["progress_hooks"]
                hooks[0]({
                    "status": "downloading",
                    "downloaded_bytes": 50,
                    "total_bytes": 100,
                })
                hooks[0]({"status": "finished"})

        fake_module = ModuleType("yt_dlp")
        fake_module.YoutubeDL = FakeYtDlp
        job = {
            "id": 4,
            "url": "https://example.test/video",
            "format": "22/best",
            "is_playlist": False,
        }
        with tempfile.TemporaryDirectory() as output_dir:
            worker = DownloadWorker(job, output_dir)
            progress = []
            completed = []
            failures = []
            worker.signals.progress.connect(lambda *args: progress.append(args))
            worker.signals.completed.connect(lambda *args: completed.append(args))
            worker.signals.failed.connect(lambda *args: failures.append(args))

            with patch.dict(sys.modules, {"yt_dlp": fake_module}):
                worker.run()

        self.assertEqual(failures, [])
        self.assertEqual(seen["urls"], [job["url"]])
        self.assertEqual(seen["options"]["format"], job["format"])
        self.assertTrue(seen["options"]["noplaylist"])
        self.assertEqual(progress[0][0:2], (4, 50))
        self.assertEqual(progress[1][0:2], (4, 100))
        self.assertEqual(len(completed), 1)

    def test_download_worker_rejects_youtube_extractor_results(self):
        seen = {}

        class FakeYtDlp:
            def __init__(self, options):
                seen["options"] = options

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def download(self, _urls):
                seen["reason"] = seen["options"]["match_filter"]({
                    "extractor_key": "Youtube",
                    "webpage_url": "https://www.youtube.com/watch?v=example",
                })

        fake_module = ModuleType("yt_dlp")
        fake_module.YoutubeDL = FakeYtDlp
        job = {
            "id": 13,
            "url": "https://example.test/redirect",
            "format": "best",
            "is_playlist": False,
        }
        with tempfile.TemporaryDirectory() as output_dir:
            worker = DownloadWorker(job, output_dir)
            completed = []
            failures = []
            worker.signals.completed.connect(lambda *args: completed.append(args))
            worker.signals.failed.connect(lambda *args: failures.append(args))

            with patch.dict(sys.modules, {"yt_dlp": fake_module}), patch(
                "kielplay_qt.download_runtime_options",
                return_value={},
            ):
                worker.run()

        self.assertEqual(completed, [])
        self.assertEqual(failures[0][0], 13)
        self.assertIn("YouTube downloads are disabled", failures[0][1])
        self.assertTrue(seen["reason"])

    def test_download_worker_pauses_progress_until_resumed(self):
        worker = DownloadWorker({"id": 21}, ".")
        worker.pause()
        report_finished = threading.Event()

        def report():
            worker.report_progress({
                "status": "downloading",
                "downloaded_bytes": 25,
                "total_bytes": 100,
            })
            report_finished.set()

        report_thread = threading.Thread(
            target=report,
        )
        report_thread.start()

        self.assertFalse(report_finished.wait(0.05))
        worker.resume()
        self.assertTrue(report_finished.wait(1))
        report_thread.join(timeout=1)
        self.assertFalse(report_thread.is_alive())

    def test_download_worker_cancel_unblocks_paused_progress(self):
        worker = DownloadWorker({"id": 22}, ".")
        worker.pause()
        cancellation_caught = threading.Event()

        def report():
            try:
                worker.report_progress({
                    "status": "downloading",
                    "downloaded_bytes": 25,
                    "total_bytes": 100,
                })
            except DownloadCancelled:
                cancellation_caught.set()

        report_thread = threading.Thread(target=report)
        report_thread.start()
        worker.cancel()

        self.assertTrue(cancellation_caught.wait(1))
        report_thread.join(timeout=1)
        self.assertFalse(report_thread.is_alive())

    def test_download_worker_cancel_removes_partial_output(self):
        with tempfile.TemporaryDirectory() as folder:
            output_dir = Path(folder) / "downloads"
            output_dir.mkdir()
            partial_path = output_dir / "sample.webm.part"
            partial_path.write_bytes(b"partial")
            unrelated_path = Path(folder) / "unrelated.part"
            unrelated_path.write_bytes(b"keep")
            worker = DownloadWorker({"id": 23}, output_dir)
            worker.track_partial_file(partial_path)
            worker.track_partial_file(unrelated_path)
            cancelled = []
            worker.signals.cancelled.connect(
                lambda job_id: cancelled.append(job_id)
            )
            worker.cancel()

            worker.run()

            self.assertFalse(partial_path.exists())
            self.assertTrue(unrelated_path.exists())
            self.assertEqual(cancelled, [23])

    def test_source_prepare_resolves_archive_and_requires_open_license(self):
        item = {
            "id": "archive-film",
            "source": "Internet Archive",
            "title": "Archive film",
            "webpage_url": "https://archive.org/details/archive-film",
        }
        media = {
            "download_url": "https://archive.org/download/archive-film/film.mp4",
            "extension": ".mp4",
            "license": "CC BY",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "download_allowed": True,
        }
        worker = SourceDownloadPrepareWorker(12, item)
        prepared = []
        failures = []
        worker.signals.ready.connect(lambda *args: prepared.append(args))
        worker.signals.failed.connect(lambda *args: failures.append(args))

        with patch.object(
            services.MediaServices,
            "get_archive_media_file",
            return_value=media,
        ) as resolve:
            worker.run()

        self.assertEqual(failures, [])
        resolve.assert_called_once_with(item)
        self.assertEqual(prepared[0][0], 12)
        self.assertEqual(prepared[0][1]["download_url"], media["download_url"])
        self.assertTrue(prepared[0][1]["source_download"])
        self.assertTrue(prepared[0][1]["download_allowed"])

    def test_source_prepare_rejects_unlicensed_items(self):
        worker = SourceDownloadPrepareWorker(13, {
            "id": "peertube-video",
            "source": "PeerTube",
            "download_allowed": False,
        })
        prepared = []
        failures = []
        worker.signals.ready.connect(lambda *args: prepared.append(args))
        worker.signals.failed.connect(lambda *args: failures.append(args))

        with patch.object(services.MediaServices, "get_peertube_media_file") as resolve:
            worker.run()

        self.assertEqual(prepared, [])
        self.assertIn("verified open-download license", failures[0][1])
        resolve.assert_not_called()

    def test_source_prepare_uses_peertube_direct_download_url(self):
        worker = SourceDownloadPrepareWorker(15, {
            "id": "peertube-video",
            "source": "PeerTube",
            "instance_url": "https://videos.example",
            "webpage_url": "https://videos.example/videos/watch/peertube-video",
            "stream_url": "https://videos.example/files/video.mp4",
            "download_url": "https://videos.example/download/video.mp4",
            "license": "CC BY",
            "download_allowed": True,
            "title": "PeerTube video",
        })
        prepared = []
        failures = []
        worker.signals.ready.connect(lambda *args: prepared.append(args))
        worker.signals.failed.connect(lambda *args: failures.append(args))

        worker.run()

        self.assertEqual(failures, [])
        self.assertEqual(
            prepared[0][1]["download_url"],
            "https://videos.example/download/video.mp4",
        )
        self.assertEqual(prepared[0][1]["license"], "CC BY")

    def test_licensed_direct_download_streams_to_a_media_file(self):
        url = "https://archive.org/download/archive-film/film.mp4"
        response = MagicMock()
        response.__enter__.return_value = response
        response.url = url
        response.headers = {
            "Content-Type": "video/mp4",
            "Content-Length": "4",
        }
        response.iter_content.return_value = iter([b"data"])
        job = {
            "id": 14,
            "url": "https://archive.org/details/archive-film",
            "title": "Archive film",
            "format": "best",
            "format_label": "Original · CC BY",
            "download_url": url,
            "extension": ".mp4",
            "source": "Internet Archive",
            "license": "CC BY",
            "license_url": "https://creativecommons.org/licenses/by/4.0/",
            "download_allowed": True,
            "source_download": True,
        }

        with tempfile.TemporaryDirectory() as output_dir:
            worker = DownloadWorker(job, output_dir)
            completed = []
            failures = []
            worker.signals.completed.connect(lambda *args: completed.append(args))
            worker.signals.failed.connect(lambda *args: failures.append(args))

            with patch.object(services.requests, "get", return_value=response):
                worker.run()

            saved_file = os.path.join(output_dir, "Archive film.mp4")
            with open(saved_file, "rb") as media_file:
                contents = media_file.read()

        self.assertEqual(failures, [])
        self.assertEqual(contents, b"data")
        self.assertEqual(completed[0][0], 14)


if __name__ == "__main__":
    unittest.main()

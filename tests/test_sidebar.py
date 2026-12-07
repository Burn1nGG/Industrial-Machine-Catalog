import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


class SidebarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_sidebar_collapse_and_theme_switch(self):
        db_manager = MagicMock()
        db_manager.config = {"storage": {}}
        db_manager.test_connection.return_value = (True, "OK")
        db_manager.get_workshops.return_value = []
        db_manager.search_equipment.return_value = []
        db_manager.auth_manager.user_changed = MagicMock()
        folder_router = MagicMock()
        folder_router.get_base_archive_path.return_value = ("", "")
        settings = MagicMock()
        settings.value.side_effect = lambda key, default=None, **kwargs: default

        with patch("ui.main_window.DatabaseManager", return_value=db_manager), \
             patch("ui.main_window.FolderRouter", return_value=folder_router), \
             patch("ui.main_window.QSettings", return_value=settings), \
             patch("ui.main_window.QTimer.singleShot"):
            window = MainWindow()

        self.assertEqual(window.sidebar.width(), 236)
        window.btn_sidebar_toggle.click()
        self.assertEqual(window.sidebar.width(), 68)
        self.assertEqual(window.btn_nav_catalog.text(), "▦")
        self.assertEqual(window.btn_nav_catalog.toolTip(), "Каталог")
        self.assertIn("text-align: center", window.btn_theme.styleSheet())

        window.toggle_theme()
        self.assertEqual(window._theme, "light")
        self.assertIn("background-color: #F8FAFC", window.styleSheet())
        self.assertIn("text-align: center", window.btn_theme.styleSheet())
        window.btn_sidebar_toggle.click()
        self.assertEqual(window.sidebar.width(), 236)
        self.assertEqual(window.btn_theme.styleSheet(), "")
        saved_values = [call.args for call in settings.setValue.call_args_list]
        self.assertIn(("sidebar_collapsed", True), saved_values)
        self.assertIn(("theme", "light"), saved_values)

    def test_maintenance_history_is_embedded_and_uses_light_theme(self):
        db_manager = MagicMock()
        db_manager.config = {"storage": {}}
        db_manager.test_connection.return_value = (True, "OK")
        db_manager.get_workshops.return_value = []
        db_manager.search_equipment.return_value = []
        db_manager.get_all_maintenance.return_value = []
        db_manager.auth_manager.user_changed = MagicMock()
        folder_router = MagicMock()
        folder_router.get_base_archive_path.return_value = ("", "")
        settings = MagicMock()
        settings.value.side_effect = lambda key, default=None, **kwargs: (
            "light" if key == "theme" else default
        )

        with patch("ui.main_window.DatabaseManager", return_value=db_manager), \
             patch("ui.main_window.FolderRouter", return_value=folder_router), \
             patch("ui.main_window.QSettings", return_value=settings), \
             patch("ui.main_window.QTimer.singleShot"):
            window = MainWindow()

        window.btn_nav_maintenance.click()
        page = window.maintenance_page

        self.assertIs(window.content_stack.currentWidget(), page)
        self.assertFalse(page.isWindow())
        self.assertEqual(page.table.styleSheet(), "")
        self.assertIn("QTableWidget#MaintCompactTable", window.styleSheet())
        self.assertIn("#0F172A", window.styleSheet())

        page.btn_close_top.click()
        self.assertIs(window.content_stack.currentWidget(), window.catalog_page)

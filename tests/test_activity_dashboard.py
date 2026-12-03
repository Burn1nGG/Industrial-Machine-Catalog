import datetime
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QApplication

from db_manager import DatabaseManager
from ui.activity_dashboard import ActivityDashboard
from ui.main_window import MainWindow
from ui.styles import get_stylesheet


class ActivityDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dashboard_shows_history_statistics_and_changes(self):
        db_manager = MagicMock()
        db_manager.auth_manager.is_admin.return_value = True
        db_manager.get_audit_users.return_value = [
            {"username": "tech", "display_name": "Инженер"}
        ]
        db_manager.get_workshops.return_value = [{"id": 3, "name": "Цех 03"}]
        db_manager.get_audit_history.return_value = [
            {
                "occurred_at": "2026-11-30 10:00:00",
                "display_name": "Инженер",
                "username": "tech",
                "event_type": "equipment_update",
                "object_name": "Станок",
                "description": "Изменена ОЗУ",
                "result": "success",
                "computer_name": "WS-01",
                "workshop_name": "Цех 03",
                "inventory_number": "101",
                "old_values": {"ram": "4 GB"},
                "new_values": {"ram": "8 GB"},
            }
        ]
        db_manager.get_audit_statistics.return_value = {
            "summary": {
                "operations": 1,
                "logins": 0,
                "equipment_added": 0,
                "equipment_changed": 1,
                "maintenance_added": 0,
                "failures": 0,
            },
            "by_user": [
                {"username": "tech", "display_name": "Инженер", "operations": 3}
            ],
            "by_event": [
                {"event_type": "equipment_update", "result": "success", "operations": 2},
                {"event_type": "login", "result": "success", "operations": 1},
            ],
            "by_day": [
                {"period": datetime.date(2026, 11, 29), "operations": 2},
                {"period": datetime.date(2026, 11, 30), "operations": 1},
            ],
            "by_month": [],
        }
        db_manager.get_audit_changes.return_value = [
            {
                "occurred_at": "2026-11-30 10:00:00",
                "display_name": "Инженер",
                "username": "tech",
                "event_type": "equipment_update",
                "inventory_number": "101",
                "object_name": "Станок",
                "old_values": {"ram": "4 GB"},
                "new_values": {"ram": "8 GB"},
                "result": "success",
            }
        ]

        dashboard = ActivityDashboard(db_manager)

        self.assertEqual(dashboard.tabs.count(), 3)
        self.assertEqual(dashboard.history_table.rowCount(), 1)
        self.assertEqual(dashboard.changes_table.rowCount(), 1)
        self.assertEqual(dashboard.metric_labels["operations"].text(), "1")
        self.assertEqual(dashboard.history_workshop.itemText(1), "Цех 03")
        self.assertEqual(dashboard.daily_chart_view.chart().series()[0].barSets()[0].count(), 2)
        self.assertEqual(dashboard.event_chart_view.chart().series()[0].count(), 2)
        self.assertEqual(dashboard.user_chart_view.chart().series()[0].barSets()[0].count(), 1)
        db_manager.get_audit_history.assert_called()

    def test_event_pie_scrolls_all_labels_and_shows_slice_tooltip(self):
        db_manager = MagicMock()
        db_manager.auth_manager.is_admin.return_value = True
        db_manager.get_audit_users.return_value = []
        db_manager.get_workshops.return_value = []
        db_manager.get_audit_history.return_value = []
        db_manager.get_audit_changes.return_value = []
        event_types = [
            "login",
            "logout",
            "equipment_create",
            "equipment_update",
            "maintenance_create",
            "maintenance_update",
            "maintenance_delete",
            "excel_import",
        ]
        db_manager.get_audit_statistics.return_value = {
            "summary": {},
            "by_user": [],
            "by_event": [
                {"event_type": event_type, "operations": index + 1}
                for index, event_type in enumerate(event_types)
            ],
            "by_day": [],
            "by_month": [],
        }

        dashboard = ActivityDashboard(db_manager)
        pie = dashboard.event_chart_view.chart().series()[0]
        self.assertEqual(pie.count(), len(event_types))
        self.assertEqual(dashboard.event_legend_layout.count(), len(event_types) + 1)
        self.assertTrue(dashboard.event_legend_scroll.widgetResizable())

        pie_slice = pie.slices()[0]
        with patch("ui.activity_dashboard.QToolTip.showText") as show_tooltip, \
             patch("ui.activity_dashboard.QToolTip.hideText") as hide_tooltip:
            dashboard._on_event_slice_hover(pie_slice, True, "Вход", 1, 36)
            self.assertTrue(pie_slice.isExploded())
            self.assertIn("Вход", show_tooltip.call_args.args[1])
            self.assertIn("2.8%", show_tooltip.call_args.args[1])

            dashboard._on_event_slice_hover(pie_slice, False, "Вход", 1, 36)
            self.assertFalse(pie_slice.isExploded())
            hide_tooltip.assert_called_once()

    def test_dark_tables_use_dark_alternating_rows_and_light_theme_remains_light(self):
        self.assertIn("alternate-background-color: #1E293B;", get_stylesheet("dark"))
        self.assertIn("alternate-background-color: #FFFFFF;", get_stylesheet("light"))

    def test_dashboard_rejects_non_admin(self):
        db_manager = MagicMock()
        db_manager.auth_manager.is_admin.return_value = False

        with self.assertRaises(PermissionError):
            ActivityDashboard(db_manager)

    def test_activity_menu_visibility_tracks_admin_role(self):
        db_manager = MagicMock()
        db_manager.config = {"storage": {}}
        db_manager.test_connection.return_value = (True, "OK")
        db_manager.get_workshops.return_value = []
        db_manager.search_equipment.return_value = []
        db_manager.auth_manager.is_admin.return_value = False
        db_manager.auth_manager.get_display_name.return_value = "Администратор"
        folder_router = MagicMock()
        folder_router.get_base_archive_path.return_value = ("", "")
        settings = MagicMock()
        settings.value.side_effect = lambda key, default=None, **kwargs: default

        with patch("ui.main_window.DatabaseManager", return_value=db_manager), \
             patch("ui.main_window.FolderRouter", return_value=folder_router), \
             patch("ui.main_window.QSettings", return_value=settings), \
             patch("ui.main_window.QTimer.singleShot"):
            window = MainWindow()

        window.on_user_changed({"role": "editor"})
        self.assertTrue(window.btn_nav_audit.isHidden())

        db_manager.auth_manager.is_admin.return_value = True
        window.on_user_changed({"role": "admin"})
        self.assertFalse(window.btn_nav_audit.isHidden())

    def test_audit_history_queries_are_admin_only_and_parameterized(self):
        db_manager = DatabaseManager()
        db_manager.auth_manager.current_user = {"id": 1, "role": "admin"}
        conn = MagicMock()
        cur = MagicMock()
        cur.fetchall.return_value = [{"id": 1, "event_type": "login"}]
        conn.cursor.return_value = cur

        with patch.object(db_manager, "get_connection", return_value=conn):
            rows = db_manager.get_audit_history(
                username="tech",
                event_type="equipment_update",
                workshop_id=3,
                inventory_number="10%",
                date_from="2026-11-01",
                date_to="2026-11-30",
            )

        query, params = cur.execute.call_args.args
        self.assertEqual(rows[0]["id"], 1)
        self.assertIn("username = %s", query)
        self.assertIn("inventory_number ILIKE %s", query)
        self.assertEqual(
            params,
            ["tech", "equipment_update", 3, "%10%%", "2026-11-01", "2026-11-30"],
        )

        db_manager.auth_manager.current_user = {"id": 2, "role": "editor"}
        with patch.object(db_manager, "get_connection") as get_connection:
            with self.assertRaises(PermissionError):
                db_manager.get_audit_history()
        get_connection.assert_not_called()

    def test_log_activity_persists_actor_and_event_details(self):
        db_manager = DatabaseManager()
        db_manager.auth_manager.current_user = {
            "id": 8,
            "username": "tech",
            "full_name": "Инженер",
            "role": "editor",
        }
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value = cur

        with patch.object(db_manager, "get_connection", return_value=conn):
            saved, message = db_manager.log_activity(
                "equipment_update",
                "Изменена ОЗУ",
                object_type="equipment",
                object_id=101,
                inventory_number=101,
                object_name="Станок",
                old_values={"ram": "4 GB"},
                new_values={"ram": "8 GB"},
            )

        query, params = cur.execute.call_args.args
        self.assertTrue(saved, message)
        self.assertIn("INSERT INTO equipment.audit_log", query)
        self.assertEqual(params[0:4], (8, "tech", "Инженер", "equipment_update"))
        self.assertEqual(params[11].adapted, {"ram": "4 GB"})
        self.assertEqual(params[12].adapted, {"ram": "8 GB"})
        conn.commit.assert_called_once()


import datetime
import unittest
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication, QWidget

from db_manager import DatabaseManager
from ui.equipment_analytics_dialog import EquipmentAnalyticsPage
from ui.main_window import MainWindow


class EquipmentAnalyticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_analytics_query_is_available_to_editors_and_uses_period_filters(self):
        db_manager = DatabaseManager()
        db_manager.auth_manager.current_user = {"id": 4, "role": "editor"}
        conn = MagicMock()
        cur = MagicMock()
        cur.fetchone.return_value = {
            "total_equipment": 12,
            "current_repairs": 2,
            "maintenance_count": 8,
            "fault_count": 5,
            "total_downtime_days": 14.5,
            "avg_downtime_days": 2.9,
        }
        cur.fetchall.side_effect = [
            [{"period": datetime.date(2026, 11, 1), "maintenance_count": 3, "fault_count": 2}],
            [{"id": 1, "machine_name": "Станок", "fault_count": 3, "downtime_days": 8.0}],
            [{"issue_key": "привод", "issue_task": "Привод", "fault_count": 2}],
            [{"workshop_name": "Цех 1", "equipment_count": 5, "fault_count": 4}],
        ]
        conn.cursor.return_value = cur

        with patch.object(db_manager, "get_connection", return_value=conn):
            analytics = db_manager.get_equipment_analytics("2026-11-01", "2026-11-30")

        self.assertEqual(analytics["summary"]["fault_count"], 5)
        self.assertEqual(analytics["problem_machines"][0]["machine_name"], "Станок")
        self.assertEqual(cur.execute.call_count, 5)
        queries = [call.args[0] for call in cur.execute.call_args_list]
        self.assertEqual(
            cur.execute.call_args_list[0].args[1],
            ["%ремонт%", "%обслуживан%", "2026-11-01", "2026-11-30"],
        )
        for call in cur.execute.call_args_list[1:]:
            self.assertEqual(call.args[1], ["2026-11-01", "2026-11-30"])
        self.assertIn("open_mm.end_date IS NULL", queries[0])
        self.assertIn("EXTRACT(EPOCH FROM", queries[0])
        self.assertIn("ROW_NUMBER()", queries[3])
        conn.close.assert_called_once()

        db_manager.auth_manager.current_user = {"id": 9, "role": "viewer"}
        with patch.object(db_manager, "get_connection") as get_connection:
            with self.assertRaises(PermissionError):
                db_manager.get_equipment_analytics()
        get_connection.assert_not_called()

    def test_analytics_dialog_shows_kpis_tables_and_charts(self):
        db_manager = MagicMock()
        db_manager.auth_manager.can_edit.return_value = True
        db_manager.get_equipment_analytics.return_value = {
            "summary": {
                "total_equipment": 12,
                "current_repairs": 1,
                "maintenance_count": 8,
                "fault_count": 5,
                "total_downtime_days": 14.5,
                "avg_downtime_days": 2.9,
            },
            "by_period": [
                {
                    "period": datetime.date(2026, 11, 1),
                    "maintenance_count": 3,
                    "fault_count": 2,
                }
            ],
            "problem_machines": [
                {
                    "inventory_number": 101,
                    "machine_name": "Станок A",
                    "workshop_name": "Цех 1",
                    "fault_count": 3,
                    "downtime_days": 8.0,
                }
            ],
            "frequent_issues": [
                {"issue_task": "Поломка привода", "fault_count": 2}
            ],
            "by_workshop": [
                {
                    "workshop_name": "Цех 1",
                    "equipment_count": 5,
                    "fault_count": 4,
                    "faults_per_machine": 0.8,
                    "downtime_days": 10.0,
                }
            ],
        }

        parent = QWidget()
        dialog = EquipmentAnalyticsPage(db_manager, parent)

        self.assertEqual(dialog.metric_labels["total_equipment"].text(), "12")
        self.assertEqual(dialog.metric_labels["total_downtime_days"].text(), "14.5 дн.")
        self.assertFalse(dialog.isWindow())
        dialog.date_from.setDate(QDate(2026, 11, 1))
        dialog.date_to.setDate(QDate(2026, 11, 30))
        dialog._render_charts(dialog._data)
        self.assertEqual(dialog._current_period_granularity(), "week")
        self.assertEqual(
            dialog.period_chart_view.chart().axes()[0].categories(),
            ["Нед. 26.10", "Нед. 02.11", "Нед. 09.11", "Нед. 16.11", "Нед. 23.11", "Нед. 30.11"],
        )
        self.assertEqual(dialog.machine_table.rowCount(), 1)
        self.assertEqual(dialog.workshop_table.rowCount(), 1)
        self.assertEqual(dialog.period_chart_view.chart().series()[0].barSets()[0].count(), 6)
        self.assertEqual(dialog.issue_chart_view.chart().series()[0].count(), 1)
        self.assertEqual(
            dialog.issue_chart_view.chart().series()[0].slices()[0].label(),
            "Поломка привода: 2",
        )
        self.assertEqual(
            dialog._short_label("Неисправность узла редуктора", 18),
            "Неисправность узл…",
        )
        dialog.date_from.setDate(dialog.date_to.date().addDays(-10))
        self.assertEqual(dialog._current_period_granularity(), "day")
        dialog.set_theme("light")
        self.assertEqual(dialog.period_chart_view.chart().backgroundBrush().color().name(), "#ffffff")
        dialog.close()

        db_manager.auth_manager.can_edit.return_value = False
        with self.assertRaises(PermissionError):
            EquipmentAnalyticsPage(db_manager)

    def test_analytics_menu_is_visible_to_editors_only_when_authorized(self):
        db_manager = MagicMock()
        db_manager.config = {"storage": {}}
        db_manager.test_connection.return_value = (True, "OK")
        db_manager.get_workshops.return_value = []
        db_manager.search_equipment.return_value = []
        db_manager.auth_manager.is_admin.return_value = False
        db_manager.auth_manager.can_edit.return_value = False
        folder_router = MagicMock()
        folder_router.get_base_archive_path.return_value = ("", "")
        settings = MagicMock()
        settings.value.side_effect = lambda key, default=None, **kwargs: default

        with patch("ui.main_window.DatabaseManager", return_value=db_manager), \
             patch("ui.main_window.FolderRouter", return_value=folder_router), \
             patch("ui.main_window.QSettings", return_value=settings), \
             patch("ui.main_window.QTimer.singleShot"):
            window = MainWindow()

        self.assertTrue(window.btn_nav_analytics.isHidden())
        db_manager.auth_manager.can_edit.return_value = True
        window.on_user_changed({"role": "editor"})
        self.assertFalse(window.btn_nav_analytics.isHidden())
        self.assertTrue(window.btn_nav_audit.isHidden())

    def test_editor_opens_and_closes_analytics_inside_main_window(self):
        db_manager = MagicMock()
        db_manager.config = {"storage": {}}
        db_manager.test_connection.return_value = (True, "OK")
        db_manager.get_workshops.return_value = []
        db_manager.search_equipment.return_value = []
        db_manager.auth_manager.is_admin.return_value = False
        db_manager.auth_manager.can_edit.return_value = True
        db_manager.get_equipment_analytics.return_value = {
            "summary": {
                "total_equipment": 0,
                "current_repairs": 0,
                "maintenance_count": 0,
                "fault_count": 0,
                "total_downtime_days": 0,
                "avg_downtime_days": 0,
            },
            "by_period": [],
            "problem_machines": [],
            "frequent_issues": [],
            "by_workshop": [],
        }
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
        window.btn_nav_analytics.click()
        self.assertIsInstance(window.analytics_page, EquipmentAnalyticsPage)
        self.assertFalse(window.analytics_page.isWindow())
        self.assertIs(window.content_stack.currentWidget(), window.analytics_page)
        window.analytics_page.btn_back.click()
        self.assertIs(window.content_stack.currentWidget(), window.catalog_page)

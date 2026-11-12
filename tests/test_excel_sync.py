"""Tests for one-way maintenance replication from PostgreSQL to Excel."""
import datetime
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import openpyxl

from excel_sync_manager import (
    EXCEL_HEADERS,
    import_manual_maintenance_from_excel,
    sync_maintenance_to_excel,
)


class ExcelSyncTests(unittest.TestCase):
    def _mock_db(self, records):
        db = MagicMock()
        select_conn = MagicMock()
        select_cursor = MagicMock()
        select_conn.cursor.return_value = select_cursor
        select_cursor.fetchall.return_value = records

        update_conn = MagicMock()
        update_cursor = MagicMock()
        update_conn.cursor.return_value = update_cursor
        db.get_connection.side_effect = [select_conn, update_conn]
        return db, select_cursor, update_cursor, update_conn

    def test_reconciles_excel_from_database_and_removes_deleted_or_stale_rows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "maintenance.xlsx")
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "BPE"
            ws.append(EXCEL_HEADERS)
            ws.append([1, "old", "", "old shop", "1", "old machine", "old issue", "old work", "old note"])
            ws.append([2, "", "", "", "", "", "", "", ""])
            ws.append([99, "", "", "", "", "keep", "", "", ""])
            for row_idx in range(5, 31):
                ws.cell(row=row_idx, column=1).number_format = "@"
            wb.save(path)
            wb.close()

            stamp = datetime.datetime(2026, 11, 12, 9, 0, tzinfo=datetime.timezone.utc)
            records = [
                {
                    "id": 1, "updated_at": stamp, "start_date": datetime.date(2026, 11, 1),
                    "end_date": None, "workshop_name": "Цех 1", "inventory_number": 101,
                    "machine_name": "Станок A", "issue_task": "ТО", "work_performed": "Проверка",
                    "notes": "Обновлено", "is_deleted": False,
                },
                {
                    "id": 2, "updated_at": stamp, "start_date": None, "end_date": None,
                    "workshop_name": None, "inventory_number": None, "machine_name": None,
                    "issue_task": None, "work_performed": None, "notes": None, "is_deleted": True,
                },
                {
                    "id": 3, "updated_at": stamp, "start_date": datetime.date(2026, 11, 2),
                    "end_date": datetime.date(2026, 11, 3), "workshop_name": "Цех 2",
                    "inventory_number": None, "machine_name": "Станок B", "issue_task": "Ремонт",
                    "work_performed": "Замена узла", "notes": "", "is_deleted": False,
                },
            ]
            db, select_cursor, update_cursor, update_conn = self._mock_db(records)

            result = sync_maintenance_to_excel(db, excel_path=path)

            self.assertTrue(result[0])
            self.assertEqual(result[2], "synced")
            exported = openpyxl.load_workbook(path, data_only=True)
            rows = list(exported["BPE"].iter_rows(min_row=2, values_only=True))
            exported.close()
            self.assertEqual([row[0] for row in rows if row[0] is not None], [1, 3])
            self.assertEqual(rows[0], (1, datetime.datetime(2026, 11, 1), None, "Цех 1", 101, "Станок A", "ТО", "Проверка", "Обновлено"))
            self.assertEqual(rows[1], (3, datetime.datetime(2026, 11, 2), datetime.datetime(2026, 11, 3), "Цех 2", "N_A", "Станок B", "Ремонт", "Замена узла", None))
            self.assertEqual(exported["BPE"].cell(row=2, column=2).number_format, "dd.mm.yyyy")
            self.assertEqual(exported["BPE"].cell(row=2, column=5).number_format, "0")
            self.assertIn("LEFT JOIN equipment.machines", select_cursor.execute.call_args.args[0])
            self.assertEqual(update_cursor.execute.call_count, 3)
            update_conn.commit.assert_called_once()

    def test_permission_error_keeps_database_rows_pending(self):
        records = [{"id": 7, "updated_at": None}]
        db, _, _, _ = self._mock_db(records)
        with patch("excel_sync_manager.os.path.exists", return_value=True), \
             patch("excel_sync_manager.openpyxl.load_workbook", side_effect=PermissionError("open by Excel")):
            result = sync_maintenance_to_excel(db, excel_path="locked.xlsx")

        self.assertFalse(result[0])
        self.assertEqual(result[2], "locked")
        self.assertIn("Запись сохранена в БД", result[3])
        self.assertEqual(db.get_connection.call_count, 1)

    def test_imports_blank_id_rows_by_inventory_and_normalizes_excel(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "maintenance.xlsx")
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "BPE"
            ws.append(EXCEL_HEADERS)
            ws.append([None, datetime.datetime(2026, 11, 12), None, "Wrong shop", 904481,
                       "Wrong machine", "Issue", "Work", "Notes"])
            ws.append([None, datetime.datetime(2026, 11, 13), None, "", "N_A",
                       "Machine typed manually", "Cannot identify", "", ""])
            wb.save(path)
            wb.close()

            db = MagicMock()
            db.auth_manager.get_current_user_id.return_value = 7
            conn = MagicMock()
            cur = MagicMock()
            conn.cursor.return_value = cur
            cur.fetchall.return_value = [(42, 904481, "Canonical machine", "Цех 06")]
            cur.fetchone.return_value = (701, datetime.datetime(2026, 11, 12, 0, 0))
            db.get_connection.return_value = conn

            result = import_manual_maintenance_from_excel(db, excel_path=path)

            self.assertTrue(result[0])
            self.assertEqual(result[1], 1)
            self.assertTrue(any("Строка 3" in warning for warning in result[2]))
            insert_query = cur.execute.call_args_list[1].args[0]
            insert_params = cur.execute.call_args_list[1].args[1]
            self.assertIn("issue_task", insert_query)
            self.assertEqual(insert_params[0], 42)
            self.assertEqual(insert_params[-2:], (7, 7))
            conn.commit.assert_called_once()

            exported = openpyxl.load_workbook(path, data_only=True)
            sheet = exported["BPE"]
            self.assertEqual(sheet.cell(2, 1).value, 701)
            self.assertEqual(sheet.cell(2, 4).value, "Цех 06")
            self.assertEqual(sheet.cell(2, 5).value, 904481)
            self.assertEqual(sheet.cell(2, 6).value, "Canonical machine")
            self.assertEqual(sheet.cell(3, 1).value, "N_A")
            exported.close()

    def test_import_falls_back_to_exact_machine_name_without_inventory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "maintenance.xlsx")
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "BPE"
            ws.append(EXCEL_HEADERS)
            ws.append([None, datetime.datetime(2026, 11, 12), None, "Wrong workshop", "N_A",
                       "No-inventory machine", "Issue", "Work", "Notes"])
            wb.save(path)
            wb.close()

            db = MagicMock()
            db.auth_manager.get_current_user_id.return_value = 7
            conn = MagicMock()
            cur = MagicMock()
            conn.cursor.return_value = cur
            cur.fetchall.return_value = [(143, None, "No-inventory machine", "Exact workshop")]
            cur.fetchone.return_value = (702, datetime.datetime(2026, 11, 12, 0, 0))
            db.get_connection.return_value = conn

            result = import_manual_maintenance_from_excel(db, excel_path=path)

            self.assertTrue(result[0])
            self.assertEqual(result[1], 1)
            self.assertEqual(cur.execute.call_args_list[1].args[1][0], 143)
            exported = openpyxl.load_workbook(path, data_only=True)
            sheet = exported["BPE"]
            self.assertEqual(sheet.cell(2, 1).value, 702)
            self.assertEqual(sheet.cell(2, 4).value, "Exact workshop")
            self.assertEqual(sheet.cell(2, 5).value, "N_A")
            self.assertEqual(sheet.cell(2, 6).value, "No-inventory machine")
            exported.close()

    def test_unmatched_manual_row_gets_na_not_database_id_and_survives_export(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = os.path.join(temp_dir, "maintenance.xlsx")
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "BPE"
            ws.append(EXCEL_HEADERS)
            ws.append([None, datetime.datetime(2026, 11, 12), None, "Unknown shop", "N_A",
                       "Unregistered machine", "Issue", "Work", "Notes"])
            wb.save(path)
            wb.close()

            db = MagicMock()
            conn = MagicMock()
            cur = MagicMock()
            conn.cursor.return_value = cur
            cur.fetchall.return_value = []
            db.get_connection.return_value = conn

            result = import_manual_maintenance_from_excel(db, excel_path=path)

            self.assertTrue(result[0])
            self.assertEqual(result[1], 0)
            self.assertIn("Строка 2", result[2][0])
            exported = openpyxl.load_workbook(path, data_only=True)
            self.assertEqual(exported["BPE"].cell(2, 1).value, "N_A")
            exported.close()

            db2, _, _, _ = self._mock_db([])
            sync_result = sync_maintenance_to_excel(db2, excel_path=path)
            self.assertTrue(sync_result[0])
            exported = openpyxl.load_workbook(path, data_only=True)
            self.assertEqual(exported["BPE"].cell(2, 1).value, "N_A")
            self.assertEqual(exported["BPE"].cell(2, 6).value, "Unregistered machine")
            exported.close()


if __name__ == "__main__":
    unittest.main()

"""
Tests for equipment photo resolution and DetailCardDialog layout.
"""
import unittest
import os
import tempfile
import shutil
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QPushButton
from unittest.mock import patch
from folder_router import FolderRouter
from auth_manager import AuthManager
from ui.detail_card_dialog import DetailCardDialog, ImageViewerDialog


class TopLevelButtonShowTracker(QObject):
    def __init__(self):
        super().__init__()
        self.shown_buttons = []

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.Show
            and isinstance(watched, QPushButton)
            and watched.isWindow()
        ):
            self.shown_buttons.append(watched)
        return False


class MockDbManager:
    def __init__(self):
        self.config = {"storage": {}, "db": {}}
        self.documents = []
        self.backups = []
        self.saved_equipment = None

    def get_workshops(self):
        return [
            {"id": 1, "name": "Цех 01", "description": ""},
            {"id": 2, "name": "Цех 02 (ЗСКА)", "description": ""}
        ]

    def get_equipment_docs(self, eq_id):
        return list(self.documents)

    def add_equipment_doc(self, equipment_id, title, doc_type, file_path):
        doc_id = len(self.documents) + 1
        self.documents.append({
            "id": doc_id,
            "title": title,
            "doc_type": doc_type,
            "file_path_or_url": file_path,
        })
        return True, "Документ добавлен.", doc_id

    def delete_equipment_doc(self, equipment_id, doc_id):
        self.documents = [doc for doc in self.documents if doc["id"] != int(doc_id)]
        return True, "Ссылка удалена."

    def get_equipment_backups(self, equipment_id):
        return list(self.backups)

    def save_equipment_backup(self, data):
        self.backups.append(dict(data))
        return True, "Данные резервной копии сохранены.", data.get("id") or 1

    def delete_equipment_backup(self, equipment_id, backup_id):
        return True, "Запись удалена."

    def get_machine_maintenance(self, machine_id):
        return []

    def save_equipment(self, data):
        self.saved_equipment = dict(data)
        return True, "Успешно"

    def save_machine_maintenance(self, data):
        return True, "Успешно", 1

    def delete_machine_maintenance(self, maint_id):
        return True, "Удалено"


class TestPhotoAndDetailCard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db = MockDbManager()
        self.router = FolderRouter({
            "unc_path": self.temp_dir,
            "network_drive_path": self.temp_dir,
            "fallback_local_path": self.temp_dir,
            "path_mode": 1
        })

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_photo_not_found(self):
        eq = {
            "inventory_number": "9999",
            "name": "Тестовый станок",
            "workshop_name": "Цех 01",
            "sub_folder": "Цех 01/9999_Тестовый станок"
        }
        found, photo_path, folder, msg = self.router.resolve_equipment_photo(eq)
        self.assertFalse(found)
        self.assertIn("main.jpg", photo_path)

    def test_photo_found_when_main_jpg_exists(self):
        # Create machine folder and Фото/main.jpg
        machine_folder = os.path.join(self.temp_dir, "Цех 01", "1234_Фрезерный станок")
        photo_dir = os.path.join(machine_folder, "Фото")
        os.makedirs(photo_dir, exist_ok=True)
        main_jpg = os.path.join(photo_dir, "main.jpg")
        with open(main_jpg, "wb") as f:
            f.write(b"\xFF\xD8\xFF\xE0" + b"\x00" * 20)  # fake jpeg header

        eq = {
            "inventory_number": "1234",
            "name": "Фрезерный станок",
            "workshop_name": "Цех 01",
            "sub_folder": "Цех 01/1234_Фрезерный станок"
        }
        found, photo_path, actual_folder, msg = self.router.resolve_equipment_photo(eq)
        self.assertTrue(found)
        self.assertEqual(os.path.normpath(photo_path), os.path.normpath(main_jpg))
        self.assertEqual(os.path.normpath(actual_folder), os.path.normpath(photo_dir))

    def test_detail_card_dialog_layout(self):
        eq = {
            "id": 10,
            "inventory_number": "1895",
            "name": "Электроэрозионный станок",
            "workshop_id": 2,
            "workshop_name": "Цех 02 (ЗСКА)",
            "controller": "Fanuc 18i",
            "status": "В работе",
            "sub_folder": "Цех 02/1895_Электроэрозионный станок"
        }
        dlg = DetailCardDialog(eq, self.db, self.router)
        # Check that tabs are present
        self.assertEqual(dlg.tabs.count(), 4)
        maintenance_headers = [
            dlg.maint_table.horizontalHeaderItem(i).text()
            for i in range(dlg.maint_table.columnCount())
        ]
        self.assertEqual(
            maintenance_headers,
            [
                "ID",
                "Начало работ",
                "Окончание работ",
                "Неисправность / Задача",
                "Выполненные работы / Результат",
                "Примечание",
            ],
        )
        self.assertTrue(dlg.maint_table.horizontalHeader().stretchLastSection())
        # Tab 1 must contain photo widgets
        self.assertTrue(hasattr(dlg, 'photo_stack'))
        self.assertTrue(hasattr(dlg, 'photo_img_lbl'))
        self.assertTrue(hasattr(dlg, 'page_placeholder'))
        # Top banner in tab 1
        self.assertEqual(dlg.tab1_name_lbl.text(), "Электроэрозионный станок")
        self.assertEqual(dlg.tab1_status_lbl.text(), "В работе")
        # Ensure status change updates badge
        dlg.status_combo.setCurrentText("На обслуживании")
        self.assertEqual(dlg.tab1_status_lbl.text(), "На обслуживании")
        # Ensure viewer dialog can be instantiated
        viewer = ImageViewerDialog("test.jpg", "Станок", "1895", self.router, dlg)
        self.assertIsNotNone(viewer)

    def test_pc_accounts_field_loads_and_saves_multiline_text(self):
        self.db.auth_manager = AuthManager(self.db)
        self.db.auth_manager.current_user = {"role": "editor"}
        eq = {
            "id": 10,
            "inventory_number": "1895",
            "name": "Электроэрозионный станок",
            "accounts": "operator / password1\nadmin / password2",
        }
        dlg = DetailCardDialog(eq, self.db, self.router)
        try:
            self.assertEqual(dlg.accounts_input.toPlainText(), eq["accounts"])
            self.assertEqual(dlg.accounts_input.height(), 96)

            dlg.accounts_input.setPlainText("user / new-password")
            with patch("ui.detail_card_dialog.QMessageBox.information"):
                dlg.on_save()

            self.assertEqual(
                self.db.saved_equipment["accounts"],
                "user / new-password",
            )
        finally:
            dlg.close()
            if dlg._photo_thread:
                dlg._photo_thread.wait()

    def test_pc_accounts_field_is_hidden_from_viewers(self):
        self.db.auth_manager = AuthManager(self.db)
        eq = {
            "id": 10,
            "inventory_number": "1895",
            "name": "Электроэрозионный станок",
            "accounts": "operator / password",
        }

        dlg = None
        try:
            for role, can_manage_accounts in (
                ("viewer", False),
                ("editor", True),
                ("admin", True),
            ):
                self.db.auth_manager.current_user = {"role": role}
                dlg = DetailCardDialog(eq, self.db, self.router)
                self.assertEqual(
                    dlg.accounts_input.isHidden(),
                    not can_manage_accounts,
                )
                self.assertEqual(
                    dlg.accounts_label.isHidden(),
                    not can_manage_accounts,
                )
                self.assertEqual(
                    dlg.accounts_input.isReadOnly(),
                    not can_manage_accounts,
                )
                if not can_manage_accounts:
                    self.assertEqual(dlg.accounts_input.toPlainText(), "")
                dlg.close()
                if dlg._photo_thread:
                    dlg._photo_thread.wait()
                dlg = None
        finally:
            if dlg:
                dlg.close()
                if dlg._photo_thread:
                    dlg._photo_thread.wait()

    def test_document_browse_file_is_copied_into_shared_machine_folder(self):
        eq = {
            "id": 10,
            "inventory_number": "1234",
            "name": "Фрезерный станок",
            "workshop_name": "Цех 01",
            "sub_folder": "Цех 01/1234_Фрезерный станок",
        }
        source_path = os.path.join(self.temp_dir, "manual.pdf")
        with open(source_path, "wb") as file_obj:
            file_obj.write(b"manual")

        dlg = DetailCardDialog(eq, self.db, self.router)
        try:
            dlg.doc_category_combo.setCurrentIndex(1)
            dlg.doc_title_input.setText("Руководство")
            dlg.doc_path_input.setText(source_path)
            with patch("ui.detail_card_dialog.QMessageBox.information"):
                dlg.on_add_document()

            self.assertEqual(len(self.db.documents), 1)
            stored_path = self.db.documents[0]["file_path_or_url"]
            self.assertTrue(os.path.isfile(stored_path))
            self.assertEqual(
                os.path.basename(os.path.dirname(stored_path)),
                "operation_manuals",
            )
            with open(stored_path, "rb") as file_obj:
                self.assertEqual(file_obj.read(), b"manual")
        finally:
            dlg.close()
            if dlg._photo_thread:
                dlg._photo_thread.wait()

    def test_existing_machine_folder_document_is_registered_without_copy(self):
        relative_folder = "Цех 01/1234_Фрезерный станок"
        machine_folder = os.path.join(self.temp_dir, *relative_folder.split("/"))
        os.makedirs(machine_folder, exist_ok=True)
        source_path = os.path.join(machine_folder, "manual.pdf")
        with open(source_path, "wb") as file_obj:
            file_obj.write(b"server manual")
        eq = {
            "id": 10,
            "inventory_number": "1234",
            "name": "Фрезерный станок",
            "workshop_name": "Цех 01",
            "sub_folder": relative_folder,
        }

        dlg = DetailCardDialog(eq, self.db, self.router)
        try:
            dlg.doc_path_input.setText(source_path)
            with patch("ui.detail_card_dialog.QMessageBox.information"):
                dlg.on_add_document()

            self.assertEqual(self.db.documents[0]["file_path_or_url"], os.path.normpath(source_path))
            self.assertFalse(os.path.isdir(os.path.join(machine_folder, "Документация")))
        finally:
            dlg.close()
            if dlg._photo_thread:
                dlg._photo_thread.wait()

    def test_document_browser_starts_in_machine_folder(self):
        relative_folder = "Цех 01/1234_Фрезерный станок"
        machine_folder = os.path.join(self.temp_dir, *relative_folder.split("/"))
        os.makedirs(machine_folder, exist_ok=True)
        selected_path = os.path.join(machine_folder, "manual.pdf")
        eq = {
            "id": 10,
            "inventory_number": "1234",
            "name": "Фрезерный станок",
            "workshop_name": "Цех 01",
            "sub_folder": relative_folder,
        }

        dlg = DetailCardDialog(eq, self.db, self.router)
        try:
            with patch(
                "ui.detail_card_dialog.QFileDialog.getOpenFileName",
                return_value=(selected_path, "Все файлы (*.*)"),
            ) as file_dialog:
                dlg.on_browse_document()

            self.assertEqual(
                os.path.normcase(os.path.normpath(file_dialog.call_args.args[2])),
                os.path.normcase(os.path.normpath(machine_folder)),
            )
            self.assertEqual(dlg.doc_path_input.text(), selected_path)
        finally:
            dlg.close()
            if dlg._photo_thread:
                dlg._photo_thread.wait()

    def test_document_copy_rejects_equipment_path_outside_archive(self):
        outside = tempfile.mkdtemp()
        try:
            eq = {
                "id": 10,
                "inventory_number": "1234",
                "name": "Фрезерный станок",
                "workshop_name": "Цех 01",
                "sub_folder": outside,
            }
            dlg = DetailCardDialog(eq, self.db, self.router)
            try:
                with self.assertRaises(OSError):
                    dlg._get_shared_equipment_folder()
            finally:
                dlg.close()
                if dlg._photo_thread:
                    dlg._photo_thread.wait()
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_backup_record_form_saves_selected_fields(self):
        eq = {
            "id": 10,
            "inventory_number": "1234",
            "name": "Фрезерный станок",
            "workshop_name": "Цех 01",
            "sub_folder": "Цех 01/1234_Фрезерный станок",
        }
        dlg = DetailCardDialog(eq, self.db, self.router)
        try:
            dlg.backup_type_input.setText("Полный образ диска")
            dlg.backup_software_input.setText("Clonezilla")
            dlg.backup_path_input.setText(self.temp_dir)
            dlg.backup_verified_check.setChecked(True)
            dlg.backup_state_combo.setCurrentText("Проверен")
            with patch("ui.detail_card_dialog.QMessageBox.information"):
                dlg.on_save_backup()
            self.assertEqual(len(self.db.backups), 1)
            self.assertEqual(self.db.backups[0]["image_type"], "Полный образ диска")
            self.assertEqual(self.db.backups[0]["software_name"], "Clonezilla")
            self.assertEqual(self.db.backups[0]["storage_path"], self.temp_dir)
            self.assertEqual(self.db.backups[0]["state"], "Проверен")
            self.assertIsNotNone(self.db.backups[0]["last_verified_at"])
        finally:
            dlg.close()
            if dlg._photo_thread:
                dlg._photo_thread.wait()

    def test_existing_equipment_buttons_are_not_shown_as_top_level_windows(self):
        eq = {
            "id": 10,
            "inventory_number": "1895",
            "name": "Электроэрозионный станок",
            "workshop_id": 2,
            "workshop_name": "Цех 02 (ЗСКА)",
            "sub_folder": "Цех 02/1895_Электроэрозионный станок"
        }
        tracker = TopLevelButtonShowTracker()
        self.app.processEvents()
        self.app.installEventFilter(tracker)
        dlg = None
        try:
            dlg = DetailCardDialog(eq, self.db, self.router)
            self.assertEqual(tracker.shown_buttons, [])
        finally:
            self.app.removeEventFilter(tracker)
            if dlg:
                dlg.close()
                if dlg._photo_thread:
                    dlg._photo_thread.wait()
                dlg.deleteLater()
                self.app.processEvents()

    def test_direct_synology_path_construction(self):
        router = FolderRouter({
            "unc_path": "\\\\Synology_DS423\\Share_folder",
            "path_mode": 1
        })
        eq = {
            "inventory_number": "1895",
            "name": "Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP",
            "folder_path": "New Archive\\Цех 02 (ЗСКА)\\1895_Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP"
        }
        found, resolved, msg = router.resolve_equipment_folder(eq, check_exists=False)
        self.assertTrue(found)
        expected = "\\\\Synology_DS423\\Share_folder\\New Archive\\Цех 02 (ЗСКА)\\1895_Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP"
        self.assertEqual(resolved, expected)


if __name__ == "__main__":
    unittest.main()

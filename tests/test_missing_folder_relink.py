"""
Tests for missing equipment folder recovery, path relativization, and PostgreSQL update permissions.
"""
import unittest
import os
import tempfile
import shutil
from folder_router import FolderRouter


class TestMissingFolderRelink(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()
        self.router = FolderRouter({
            "unc_path": self.temp_dir,
            "network_drive_path": "S:\\New Archive",
            "path_mode": 1
        })

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_convert_to_relative_unc_path(self):
        full_unc = r"\\Synology_DS423\Share_folder\New Archive\Цех 06\41266_Лазерная резка"
        rel = self.router.convert_to_relative_folder_path(full_unc)
        self.assertEqual(rel, r"New Archive\Цех 06\41266_Лазерная резка")

    def test_convert_to_relative_ip_path(self):
        full_ip = r"\\100.76.39.21\Share_folder\New Archive\Цех 02 (ЗСКА)\1895_Станок"
        rel = self.router.convert_to_relative_folder_path(full_ip)
        self.assertEqual(rel, r"New Archive\Цех 02 (ЗСКА)\1895_Станок")

    def test_convert_to_relative_mapped_drive_with_new_archive(self):
        full_drive = r"S:\New Archive\Цех 04\1234_Токарный"
        rel = self.router.convert_to_relative_folder_path(full_drive)
        self.assertEqual(rel, r"New Archive\Цех 04\1234_Токарный")

    def test_convert_to_relative_mapped_drive_direct_workshop(self):
        full_drive = r"S:\Цех 06\41266_Лазерная резка"
        rel = self.router.convert_to_relative_folder_path(full_drive)
        self.assertEqual(rel, r"New Archive\Цех 06\41266_Лазерная резка")

    def test_get_base_network_archive_dir(self):
        # Create New Archive structure inside temp_dir
        archive_dir = os.path.join(self.temp_dir, "New Archive")
        ws_dir = os.path.join(archive_dir, "Цех 06")
        os.makedirs(ws_dir, exist_ok=True)

        # Without ws_name
        base_dir = self.router.get_base_network_archive_dir()
        self.assertEqual(os.path.normpath(base_dir), os.path.normpath(archive_dir))

        # With ws_name
        target_ws_dir = self.router.get_base_network_archive_dir(ws_name="Цех 06")
        self.assertEqual(os.path.normpath(target_ws_dir), os.path.normpath(ws_dir))

    def test_update_machine_folder_path_permissions(self):
        from db_manager import DatabaseManager
        db = DatabaseManager()

        # By default unauthenticated user has role 'viewer'
        success, msg = db.update_machine_folder_path(1, r"New Archive\Цех 01\Test")
        self.assertFalse(success)
        self.assertIn("права", msg.lower())

        # Editor should be allowed (mocking role)
        db.auth_manager.current_user = {"username": "test_editor", "role": "editor"}
        self.assertTrue(db.auth_manager.can_edit())

        # Admin should be allowed
        db.auth_manager.current_user = {"username": "test_admin", "role": "admin"}
        self.assertTrue(db.auth_manager.can_edit())


if __name__ == '__main__':
    unittest.main()


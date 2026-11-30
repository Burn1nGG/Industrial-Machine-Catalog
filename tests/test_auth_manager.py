import unittest
from unittest.mock import MagicMock, patch
from db_manager import DatabaseManager
from auth_manager import AuthManager, hash_password


class AuthManagerTests(unittest.TestCase):
    def test_default_viewer_role(self):
        db = DatabaseManager()
        auth = db.auth_manager

        self.assertFalse(auth.is_authenticated())
        self.assertEqual(auth.role, AuthManager.ROLE_VIEWER)
        self.assertFalse(auth.can_edit())
        self.assertFalse(auth.can_delete())
        self.assertFalse(auth.is_admin())
        self.assertIn("Только чтение", auth.get_display_name())

    def test_hash_password_consistency(self):
        # Known SHA-256 for 'admin': 8c6976e5b5410415bde908bd4dee15dfb167a9c873fc4bb8a81f6f2ab448a918
        expected = "8c6976e5b5410415bde908bd4dee15dfb167a9c873fc4bb8a81f6f2ab448a918"
        self.assertEqual(hash_password("admin"), expected)

    def test_editor_permissions(self):
        db = DatabaseManager()
        auth = db.auth_manager

        auth.current_user = {
            'id': 10,
            'username': 'technician',
            'full_name': 'Инженер Иванов',
            'role': AuthManager.ROLE_EDITOR
        }

        self.assertTrue(auth.is_authenticated())
        self.assertTrue(auth.can_edit())
        self.assertTrue(auth.can_delete())
        self.assertFalse(auth.is_admin())
        self.assertIn("Редактор", auth.get_display_name())

    def test_admin_permissions(self):
        db = DatabaseManager()
        auth = db.auth_manager

        auth.current_user = {
            'id': 1,
            'username': 'admin',
            'full_name': 'Главный администратор',
            'role': AuthManager.ROLE_ADMIN
        }

        self.assertTrue(auth.is_authenticated())
        self.assertTrue(auth.can_edit())
        self.assertTrue(auth.can_delete())
        self.assertTrue(auth.is_admin())
        self.assertIn("Администратор", auth.get_display_name())

    def test_logout(self):
        db = DatabaseManager()
        auth = db.auth_manager

        auth.current_user = {'id': 1, 'username': 'admin', 'role': 'admin'}
        self.assertTrue(auth.is_authenticated())

        auth.logout()
        self.assertFalse(auth.is_authenticated())
        self.assertEqual(auth.role, AuthManager.ROLE_VIEWER)
        self.assertFalse(auth.can_edit())

    def test_login_and_logout_are_written_to_audit(self):
        db = DatabaseManager()
        login_conn, login_audit_conn, logout_audit_conn = (MagicMock() for _ in range(3))
        login_cur = MagicMock()
        login_cur.fetchone.return_value = (10, "alice", "Alice", "admin")
        login_conn.cursor.return_value = login_cur
        login_audit_cur = MagicMock()
        login_audit_conn.cursor.return_value = login_audit_cur
        logout_audit_cur = MagicMock()
        logout_audit_conn.cursor.return_value = logout_audit_cur

        with patch.object(
            db,
            "get_connection",
            side_effect=[login_conn, login_audit_conn, logout_audit_conn],
        ):
            success, _ = db.auth_manager.login("alice", "password")
            self.assertTrue(success)
            self.assertTrue(db.auth_manager.is_authenticated())
            self.assertEqual(login_audit_cur.execute.call_args.args[1][3], "login")

            audit_ok, _ = db.auth_manager.logout()
            self.assertTrue(audit_ok)
            self.assertFalse(db.auth_manager.is_authenticated())
            self.assertEqual(logout_audit_cur.execute.call_args.args[1][3], "logout")

    def test_db_operations_permission_denied_for_viewer(self):
        db = DatabaseManager()
        db.auth_manager.logout()  # Viewer mode

        ok, msg = db.save_equipment({'id': 1, 'name': 'New Machine'})
        self.assertFalse(ok)
        self.assertIn("Отказано в доступе", msg)

        ok, msg, saved_id = db.save_machine_maintenance({'machine_id': 1, 'work_type': 'Test'})
        self.assertFalse(ok)
        self.assertIsNone(saved_id)
        self.assertIn("Отказано в доступе", msg)

        ok, msg = db.delete_machine_maintenance(1)
        self.assertFalse(ok)
        self.assertIn("Отказано в доступе", msg)


if __name__ == '__main__':
    unittest.main()


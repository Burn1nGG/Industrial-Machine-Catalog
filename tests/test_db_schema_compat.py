import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from db_manager import DatabaseManager
from folder_router import FolderRouter


class SchemaCompatibilityTests(unittest.TestCase):
    def test_schema_compatibility_mapping(self):
        db = DatabaseManager()
        db.config['db']['host'] = 'localhost'
        db.config['db']['port'] = 5432
        db.config['db']['user'] = 'postgres'
        db.config['db']['password'] = 'superuser'
        db.config['db']['dbname'] = 'postgres'

        self.assertEqual(db.get_schema_mapping()['machines'], 'equipment.machines')
        self.assertEqual(db.get_schema_mapping()['workshops'], 'equipment.workshops')
        self.assertEqual(db.get_schema_mapping()['computer_specs'], 'equipment.computer_specs')
        self.assertEqual(db.get_schema_mapping()['machine_maintenance'], 'equipment.machine_maintenance')

    def test_normalize_equipment_row_maps_computer_specs(self):
        db = DatabaseManager()
        db.auth_manager.current_user = {'role': 'editor'}
        row = {
            'id': 1,
            'inventory_number': 111,
            'machine_name': 'Станок',
            'controller': 'PLC',
            'folder_path': 'C:/archive',
            'screen': '24"',
            'processor': 'i7',
            'ram': '16 GB',
            'rom': '512 GB',
            'operating_system': 'Windows 11',
            'antivirus': 'Kaspersky',
            'accounts': 'operator / password',
        }

        normalized = db._normalize_equipment_row(row)
        self.assertEqual(normalized['name'], 'Станок')
        self.assertEqual(normalized['screen'], '24"')
        self.assertEqual(normalized['processor'], 'i7')
        self.assertEqual(normalized['ram'], '16 GB')
        self.assertEqual(normalized['rom'], '512 GB')
        self.assertEqual(normalized['operating_system'], 'Windows 11')
        self.assertEqual(normalized['antivirus'], 'Kaspersky')
        self.assertEqual(normalized['accounts'], 'operator / password')
        db.auth_manager.current_user = {'role': 'viewer'}
        self.assertEqual(db._normalize_equipment_row(row)['accounts'], '')

    def test_folder_router_handles_numeric_inventory_and_normalizes_archives(self):
        router = FolderRouter({
            'network_drive_path': 'S:\\New Archive',
            'unc_path': '\\\\100.76.39.21\\Share_folder',
            'unc_path_alt': '\\\\192.168.1.68\\Share_folder',
            'fallback_local_path': '',
            'path_mode': 1,
        })

        full_path = router._build_full_folder_path('\\\\100.76.39.21\\Share_folder', 'New Archive\\Цех 02 (ЗСКА)\\1895_Станок')
        self.assertEqual(full_path, '\\\\100.76.39.21\\Share_folder\\New Archive\\Цех 02 (ЗСКА)\\1895_Станок')

        normalized = router._normalize_folder_path_value('New Archive\\Цех 02 (ЗСКА)\\1895_Станок')
        self.assertEqual(normalized, 'New Archive\\Цех 02 (ЗСКА)\\1895_Станок')

    def test_resolve_equipment_folder_uses_database_folder_path(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base_path = os.path.join(tmpdir, 'archive')
            os.makedirs(os.path.join(base_path, 'New Archive', 'Цех 02 (ЗСКА)'))
            target_path = os.path.join(base_path, 'New Archive', 'Цех 02 (ЗСКА)', '1895_Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP')
            os.makedirs(target_path)

            router = FolderRouter({
                'unc_path': base_path,
                'unc_path_alt': '',
                'network_drive_path': base_path,
                'fallback_local_path': '',
                'path_mode': 1,
            })

            equipment = {
                'inventory_number': 1895,
                'name': 'Станок',
                'sub_folder': 'New Archive\\Цех 02 (ЗСКА)\\1895_Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP',
                'workshop_name': 'Цех 02 (ЗСКА)',
                'workshop_code': '02',
            }

            found, resolved_path, message = router.resolve_equipment_folder(equipment)
            self.assertTrue(found)
            self.assertEqual(resolved_path, target_path)
            self.assertIn('Папка найдена', message)

    def test_resolve_equipment_folder_handles_new_archive_overlap(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base_archive_path = os.path.join(tmpdir, 'New Archive')
            os.makedirs(os.path.join(base_archive_path, 'Цех 04'))
            target_path = os.path.join(base_archive_path, 'Цех 04', '2673_Резьбонакатной станок PEE-WEE UPW 24SPS')
            os.makedirs(target_path)

            router = FolderRouter({
                'unc_path': base_archive_path,
                'unc_path_alt': '',
                'network_drive_path': base_archive_path,
                'fallback_local_path': '',
                'path_mode': 1,
            })

            equipment = {
                'inventory_number': 2673,
                'name': 'Резьбонакатной станок PEE-WEE UPW 24SPS',
                'folder_path': 'New Archive\\Цех 04\\2673_Резьбонакатной станок PEE-WEE UPW 24SPS',
                'workshop_name': 'Цех 04',
            }

            found, resolved_path, message = router.resolve_equipment_folder(equipment)
            self.assertTrue(found)
            self.assertEqual(resolved_path, target_path)
            self.assertIn('Папка найдена', message)

    def test_resolve_equipment_folder_missing_folder_preserves_full_subfolder_structure(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            base_share_path = os.path.join(tmpdir, 'Share_folder')
            os.makedirs(base_share_path)

            router = FolderRouter({
                'unc_path': base_share_path,
                'unc_path_alt': '',
                'network_drive_path': base_share_path,
                'fallback_local_path': '',
                'path_mode': 1,
            })

            equipment = {
                'inventory_number': 1895,
                'name': 'Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP',
                'folder_path': 'New Archive\\Цех 02 (ЗСКА)\\1895_Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP',
                'workshop_name': 'Цех 02 (ЗСКА)',
            }

            found, resolved_path, message = router.resolve_equipment_folder(equipment)
            self.assertFalse(found)
            expected = os.path.join(base_share_path, 'New Archive', 'Цех 02 (ЗСКА)', '1895_Электроэрозионный проволочно-вырезной станок GF AgieCharmilles ROBОFIL 240 SLP')
            self.assertEqual(resolved_path, expected)
            self.assertIn('еще не создана', message)

    def test_maintenance_datetime_formatting(self):
        from ui.detail_card_dialog import DetailCardDialog
        self.assertEqual(DetailCardDialog._format_date(None), "—")
        self.assertEqual(DetailCardDialog._format_date(""), "—")
        self.assertEqual(
            DetailCardDialog._format_date("2026-08-17 09:15:36.673941+03"),
            "2026-08-17"
        )
        self.assertEqual(
            DetailCardDialog._format_date("2011-07-11 00:00:00"),
            "2011-07-11"
        )

    def test_get_machine_maintenance_handles_none_id(self):
        db = DatabaseManager()
        self.assertEqual(db.get_machine_maintenance(None), [])
        self.assertEqual(db.get_machine_maintenance(0), [])

    def test_save_machine_maintenance_handles_empty_machine_id(self):
        db = DatabaseManager()
        ok, msg, saved_id = db.save_machine_maintenance({'machine_id': None, 'work_type': 'Test'})
        self.assertFalse(ok)
        self.assertIsNone(saved_id)

    def test_delete_machine_maintenance_handles_empty_id(self):
        db = DatabaseManager()
        ok, msg = db.delete_machine_maintenance(None)
        self.assertFalse(ok)

    def test_save_maintenance_uses_current_schema_and_queues_excel_sync(self):
        db = DatabaseManager()
        db.auth_manager.current_user = {'id': 42, 'role': 'editor'}
        conn = MagicMock()
        cur = MagicMock()
        cur.fetchone.return_value = (17,)
        conn.cursor.return_value = cur

        with patch.object(db, 'get_connection', return_value=conn):
            ok, _, saved_id = db.save_machine_maintenance({
                'id': 17,
                'machine_id': 3,
                'work_type': 'Ремонт',
                'start_date': '2026-11-12',
                'work_performed': 'Замена узла',
            })

        query, params = next(
            call.args for call in cur.execute.call_args_list
            if 'UPDATE equipment.machine_maintenance SET' in call.args[0]
        )
        self.assertTrue(ok)
        self.assertEqual(saved_id, 17)
        self.assertIn('issue_task = %s', query)
        self.assertNotIn('work_type =', query)
        self.assertIn('updated_by_user_id = %s', query)
        self.assertIn('synced_with_excel = false', query)
        self.assertEqual(params[0], 'Ремонт')
        self.assertEqual(params[-2:], (42, 17))
        audit_call = next(
            call for call in cur.execute.call_args_list
            if 'INSERT INTO equipment.audit_log' in call.args[0]
        )
        self.assertEqual(audit_call.args[1][3], 'maintenance_update')
        conn.commit.assert_called_once()

    def test_delete_maintenance_is_soft_and_queues_excel_sync(self):
        db = DatabaseManager()
        db.auth_manager.current_user = {'id': 42, 'role': 'editor'}
        conn = MagicMock()
        cur = MagicMock()
        cur.rowcount = 1
        conn.cursor.return_value = cur

        with patch.object(db, 'get_connection', return_value=conn):
            ok, _ = db.delete_machine_maintenance(17)

        query, params = next(
            call.args for call in cur.execute.call_args_list
            if 'UPDATE equipment.machine_maintenance' in call.args[0]
        )
        self.assertTrue(ok)
        self.assertIn('SET is_deleted = true', query)
        self.assertIn('synced_with_excel = false', query)
        self.assertNotIn('DELETE FROM', query)
        self.assertEqual(params, (42, 17))
        audit_call = next(
            call for call in cur.execute.call_args_list
            if 'INSERT INTO equipment.audit_log' in call.args[0]
        )
        self.assertEqual(audit_call.args[1][3], 'maintenance_delete')
        conn.commit.assert_called_once()

    def test_save_equipment_records_current_user_for_machine_audit(self):
        db = DatabaseManager()
        db.auth_manager.current_user = {'id': 42, 'role': 'editor'}
        conn = MagicMock()
        cur = MagicMock()
        conn.cursor.return_value = cur

        with patch.object(db, 'get_connection', return_value=conn):
            ok, _ = db.save_equipment({
                'id': 17,
                'workshop_id': 3,
                'inventory_number': 123,
                'name': 'Тестовый станок',
                'sub_folder': 'Цех/станок',
                'controller': 'PLC',
                'status': 'В работе',
                'year_built': 2020,
                'accounts': 'admin / secret-password',
            })

        machine_query, machine_params = next(
            call.args for call in cur.execute.call_args_list
            if 'UPDATE equipment.machines SET' in call.args[0]
        )
        self.assertTrue(ok)
        self.assertIn('updated_by_user_id = %s', machine_query)
        self.assertEqual(machine_params[-2:], (42, 17))
        specs_query, specs_params = next(
            call.args for call in cur.execute.call_args_list
            if 'INSERT INTO equipment.computer_specs' in call.args[0]
        )
        self.assertIn('accounts = EXCLUDED.accounts', specs_query)
        self.assertEqual(specs_params[-1], 'admin / secret-password')
        audit_call = next(
            call for call in cur.execute.call_args_list
            if 'INSERT INTO equipment.audit_log' in call.args[0]
        )
        self.assertNotIn('secret-password', repr(audit_call.args[1]))
        self.assertEqual(audit_call.args[1][3], 'equipment_update')
        conn.commit.assert_called_once()

    def test_equipment_audit_keeps_only_changed_field_values(self):
        db = DatabaseManager()
        db.auth_manager.current_user = {'id': 42, 'username': 'tech', 'role': 'editor'}
        conn = MagicMock()
        cur = MagicMock()
        old_snapshot = (
            123, 'Станок', 3, 'Цех 03', 'folder', 'PLC', 'В работе', 2020,
            '00:11:22:33:44:55', '192.168.1.10', 'Monitor', 'CPU', '4 GB',
            'SSD', 'Windows 10', 'Antivirus',
        )
        new_snapshot = old_snapshot[:12] + ('8 GB',) + old_snapshot[13:]
        cur.fetchone.side_effect = [old_snapshot, new_snapshot]
        conn.cursor.return_value = cur

        with patch.object(db, 'get_connection', return_value=conn):
            ok, _ = db.save_equipment({
                'id': 17,
                'workshop_id': 3,
                'inventory_number': 123,
                'name': 'Станок',
                'sub_folder': 'folder',
                'controller': 'PLC',
                'status': 'В работе',
                'year_built': 2020,
                'mac_address': '00:11:22:33:44:55',
                'ip_address': '192.168.1.10',
                'screen': 'Monitor',
                'processor': 'CPU',
                'ram': '8 GB',
                'rom': 'SSD',
                'operating_system': 'Windows 10',
                'antivirus': 'Antivirus',
            })

        audit_call = next(
            call for call in cur.execute.call_args_list
            if 'INSERT INTO equipment.audit_log' in call.args[0]
        )
        self.assertTrue(ok)
        self.assertEqual(audit_call.args[1][11].adapted, {'ram': '4 GB'})
        self.assertEqual(audit_call.args[1][12].adapted, {'ram': '8 GB'})

    def test_only_admin_can_create_equipment(self):
        db = DatabaseManager()
        db.auth_manager.current_user = {'id': 42, 'role': 'editor'}

        with patch.object(db, 'get_connection') as get_connection:
            ok, msg = db.save_equipment({'name': 'Новый станок'})

        self.assertFalse(ok)
        self.assertIn('только администратор', msg.lower())
        get_connection.assert_not_called()

    def test_admin_can_create_equipment(self):
        db = DatabaseManager()
        db.auth_manager.current_user = {'id': 1, 'role': 'admin'}
        conn = MagicMock()
        cur = MagicMock()
        cur.fetchone.return_value = (18,)
        conn.cursor.return_value = cur

        with patch.object(db, 'get_connection', return_value=conn):
            ok, _ = db.save_equipment({
                'workshop_id': 3,
                'inventory_number': 123,
                'name': 'Новый станок',
                'status': 'В работе',
            })

        machine_query, machine_params = cur.execute.call_args_list[0].args
        self.assertTrue(ok)
        self.assertIn('INSERT INTO equipment.machines', machine_query)
        self.assertIn('updated_by_user_id', machine_query)
        self.assertEqual(machine_params[-1], 1)
        conn.commit.assert_called_once()


if __name__ == '__main__':
    unittest.main()


import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db_manager import DatabaseManager, get_config_path


class ConfigPersistenceTests(unittest.TestCase):
    def test_get_config_path_default(self):
        path = get_config_path()
        self.assertTrue(path.endswith('config.json'))

    def test_config_save_and_reload(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_file = os.path.join(tmp_dir, 'config.json')
            db = DatabaseManager(config_file=cfg_file)

            custom_data = {
                "db": {
                    "host": "192.168.1.200",
                    "port": 5432,
                    "dbname": "enterprise_db",
                    "user": "operator",
                    "password": "secret"
                },
                "storage": {
                    "unc_path": "\\\\synology\\share",
                    "path_mode": 2
                }
            }

            saved = db.save_config(custom_data)
            self.assertTrue(saved)
            self.assertTrue(os.path.exists(cfg_file))

            # Password should NOT be in the JSON file
            import json
            with open(cfg_file, 'r', encoding='utf-8') as f:
                raw_json = json.load(f)
            self.assertNotIn("password", raw_json["db"])

            # New instance reading same config
            db2 = DatabaseManager(config_file=cfg_file)
            self.assertEqual(db2.config["db"]["host"], "192.168.1.200")
            self.assertEqual(db2.config["db"]["dbname"], "enterprise_db")
            self.assertEqual(db2.config["storage"]["path_mode"], 2)
            self.assertEqual(db2.get_db_password(), "secret")

    def test_legacy_config_password_migration(self):
        import json
        with tempfile.TemporaryDirectory() as tmp_dir:
            cfg_file = os.path.join(tmp_dir, 'config.json')
            legacy_data = {
                "db": {
                    "host": "10.0.0.5",
                    "port": 5432,
                    "dbname": "legacy_db",
                    "user": "legacy_user",
                    "password": "legacy_secret_password"
                }
            }
            with open(cfg_file, 'w', encoding='utf-8') as f:
                json.dump(legacy_data, f)

            # DatabaseManager loads and should migrate password out of JSON
            db = DatabaseManager(config_file=cfg_file)
            self.assertEqual(db.get_db_password(), "legacy_secret_password")

            # Verify JSON file has been sanitized
            with open(cfg_file, 'r', encoding='utf-8') as f:
                sanitized_json = json.load(f)
            self.assertNotIn("password", sanitized_json["db"])


if __name__ == '__main__':
    unittest.main()


"""
Database Manager module for Industrial Equipment Catalog.
Handles PostgreSQL connection, query execution, and the new equipment.* schema.
"""
import os
import sys
import json
import copy
import socket
import psycopg2
from psycopg2.extras import Json, RealDictCursor
from auth_manager import AuthManager
import credential_manager


def safe_str_err(e):
    try:
        return str(e)
    except Exception:
        try:
            return getattr(e, 'pgerror', str(e)).encode('latin1', errors='ignore').decode('cp1251', errors='ignore')
        except Exception:
            return f"Database exception ({type(e).__name__})"


def get_config_path(filename='config.json'):
    """
    Returns the persistent path to config.json.
    - If running inside a PyInstaller bundle (sys.frozen is True):
      1. Uses config.json in the executable directory (portable mode) if it exists or if directory is writable.
      2. If exe directory is read-only (e.g. Program Files), uses %APPDATA%\\EquipmentCatalog\\config.json.
    - If running from source (development):
      Uses config.json in the project root directory.
    """
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidate = os.path.join(exe_dir, filename)
        # Check if we can write to exe_dir
        can_write = False
        try:
            if os.path.exists(candidate):
                with open(candidate, 'a'):
                    pass
                can_write = True
            else:
                test_file = os.path.join(exe_dir, f".test_{os.getpid()}.tmp")
                with open(test_file, 'w') as f:
                    f.write('')
                os.remove(test_file)
                can_write = True
        except (OSError, IOError, PermissionError):
            can_write = False

        if can_write:
            return candidate

        appdata = os.getenv('APPDATA') or os.path.expanduser('~')
        appdata_dir = os.path.join(appdata, 'EquipmentCatalog')
        os.makedirs(appdata_dir, exist_ok=True)
        return os.path.join(appdata_dir, filename)

    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)


class DatabaseManager:
    def __init__(self, config_file=None):
        if config_file is None:
            config_file = get_config_path()
        self.config_file = config_file
        self.config = self.load_config()
        self.use_demo_mode = False
        self.connection_failed_before = False
        self.auth_manager = AuthManager(self)

    def get_db_password(self, host=None, port=None, dbname=None, user=None, default=""):
        """Retrieves DB password from Windows Credential Manager or fallback."""
        db_cfg = self.config.get("db", {}) if hasattr(self, "config") and self.config else {}
        h = host or db_cfg.get("host", "localhost")
        p = port or db_cfg.get("port", 5432)
        d = dbname or db_cfg.get("dbname", "postgres")
        u = user or db_cfg.get("user", "postgres")
        return credential_manager.get_db_password(host=h, port=p, dbname=d, user=u, default=default)

    def set_db_password(self, password, host=None, port=None, dbname=None, user=None):
        """Saves DB password securely into Windows Credential Manager."""
        db_cfg = self.config.get("db", {}) if hasattr(self, "config") and self.config else {}
        h = host or db_cfg.get("host", "localhost")
        p = port or db_cfg.get("port", 5432)
        d = dbname or db_cfg.get("dbname", "postgres")
        u = user or db_cfg.get("user", "postgres")
        return credential_manager.set_db_password(password, host=h, port=p, dbname=d, user=u)

    def load_config(self):
        cfg = None
        # 1. If self.config_file exists, load it
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
            except Exception as e:
                print(f"Error loading config from {self.config_file}: {e}")

        # 2. If running frozen and self.config_file does not exist yet,
        # read the bundled template from sys._MEIPASS
        if cfg is None and getattr(sys, 'frozen', False):
            meipass = getattr(sys, '_MEIPASS', '')
            bundled = os.path.join(meipass, 'config.json')
            if os.path.exists(bundled):
                try:
                    with open(bundled, 'r', encoding='utf-8') as f:
                        cfg = json.load(f)
                except Exception:
                    pass

        # 3. Default configuration if still None
        if cfg is None:
            cfg = {
                "db": {
                    "host": "localhost",
                    "port": 5432,
                    "dbname": "postgres",
                    "user": "postgres"
                },
                "storage": {
                    "network_drive_path": "S:\\New Archive",
                    "unc_path": "\\\\Synology_DS423\\Share_folder",
                    "unc_path_alt": "\\\\100.76.39.21\\Share_folder",
                    "unc_path_ip": "\\\\192.168.1.68\\Share_folder",
                    "fallback_local_path": "",
                    "path_mode": 1
                }
            }

        # 4. Seamless migration: If config contains plain-text password, migrate it to Windows Vault
        # and sanitize the json file so the password is no longer stored in plain text.
        db_sec = cfg.get("db", {})
        if "password" in db_sec:
            raw_pwd = db_sec.pop("password", None)
            if raw_pwd:
                self.set_db_password(
                    raw_pwd,
                    host=db_sec.get("host"),
                    port=db_sec.get("port"),
                    dbname=db_sec.get("dbname"),
                    user=db_sec.get("user")
                )
            try:
                os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
                with open(self.config_file, 'w', encoding='utf-8') as f:
                    json.dump(cfg, f, indent=2, ensure_ascii=False)
            except Exception as e:
                print(f"Error sanitizing config file: {e}")

        return cfg

    def save_config(self, new_config, password=None):
        cfg_to_save = copy.deepcopy(new_config)
        db_sec = cfg_to_save.get("db", {})

        # Extract password either from explicit parameter or from new_config["db"]["password"]
        pwd = password
        if pwd is None and "password" in db_sec:
            pwd = db_sec["password"]

        if pwd is not None:
            self.set_db_password(
                pwd,
                host=db_sec.get("host"),
                port=db_sec.get("port"),
                dbname=db_sec.get("dbname"),
                user=db_sec.get("user")
            )

        # Ensure plaintext password is never written to JSON
        if "password" in db_sec:
            del db_sec["password"]

        self.config = cfg_to_save
        self.connection_failed_before = False
        try:
            os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, indent=2, ensure_ascii=False)
            return True
        except Exception as e:
            print(f"Error saving config: {e}")
            return False

    def get_connection(self):
        db_cfg = self.config.get("db", {})
        host = db_cfg.get('host', 'localhost')
        port = db_cfg.get('port', 5432)
        dbname = db_cfg.get('dbname', 'postgres')
        user = db_cfg.get('user', 'postgres')
        password = self.get_db_password(host=host, port=port, dbname=dbname, user=user)

        return psycopg2.connect(
            host=host,
            port=port,
            dbname=dbname,
            user=user,
            password=password,
            connect_timeout=2
        )

    def get_schema_mapping(self):
        return {
            "machines": "equipment.machines",
            "workshops": "equipment.workshops",
            "computer_specs": "equipment.computer_specs",
            "machine_maintenance": "equipment.machine_maintenance"
        }

    def _audit_actor(self):
        auth = getattr(self, "auth_manager", None)
        user = getattr(auth, "current_user", None) if auth else None
        if not isinstance(user, dict):
            return {"user_id": None, "username": "guest", "display_name": "Гость"}
        return {
            "user_id": user.get("id"),
            "username": user.get("username") or "unknown",
            "display_name": user.get("full_name") or user.get("username") or "Пользователь",
        }

    def _write_audit_entry(
        self,
        cursor,
        event_type,
        description,
        object_type=None,
        object_id=None,
        inventory_number=None,
        object_name=None,
        workshop_id=None,
        workshop_name=None,
        old_values=None,
        new_values=None,
        result="success",
        actor=None,
    ):
        actor = actor or self._audit_actor()
        json_dumps = lambda value: json.dumps(value, ensure_ascii=False, default=str)
        cursor.execute(
            """
            INSERT INTO equipment.audit_log (
                user_id, username, display_name, event_type, object_type, object_id,
                inventory_number, object_name, workshop_id, workshop_name, description,
                old_values, new_values, result, computer_name
            ) VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s,
                %s, %s, %s, %s
            );
            """,
            (
                actor.get("user_id"),
                actor.get("username") or "unknown",
                actor.get("display_name") or actor.get("username") or "Пользователь",
                event_type,
                object_type,
                str(object_id) if object_id is not None else None,
                str(inventory_number) if inventory_number is not None else None,
                object_name,
                workshop_id,
                workshop_name,
                description,
                Json(old_values, dumps=json_dumps) if old_values is not None else None,
                Json(new_values, dumps=json_dumps) if new_values is not None else None,
                result,
                socket.gethostname(),
            ),
        )

    def log_activity(
        self,
        event_type,
        description,
        object_type=None,
        object_id=None,
        inventory_number=None,
        object_name=None,
        workshop_id=None,
        workshop_name=None,
        old_values=None,
        new_values=None,
        result="success",
        actor=None,
    ):
        """Persist a standalone audit event and return an explicit status."""
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            self._write_audit_entry(
                cur,
                event_type,
                description,
                object_type=object_type,
                object_id=object_id,
                inventory_number=inventory_number,
                object_name=object_name,
                workshop_id=workshop_id,
                workshop_name=workshop_name,
                old_values=old_values,
                new_values=new_values,
                result=result,
                actor=actor,
            )
            conn.commit()
            return True, ""
        except psycopg2.Error as exc:
            if conn:
                conn.rollback()
            return False, f"Не удалось записать событие аудита: {safe_str_err(exc)}"
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def _log_failed_activity(self, event_type, description, **object_data):
        logged, message = self.log_activity(
            event_type,
            description,
            result="failure",
            **object_data,
        )
        return "" if logged else f"\nНе удалось записать результат в аудит: {message}"

    def _require_audit_admin(self):
        auth = getattr(self, "auth_manager", None)
        if not auth or not auth.is_admin():
            raise PermissionError("Просмотр журнала аудита доступен только администратору.")

    def _require_equipment_analytics_access(self):
        auth = getattr(self, "auth_manager", None)
        if not auth or not auth.can_edit():
            raise PermissionError("Аналитика оборудования доступна редакторам и администраторам.")

    def get_equipment_analytics(self, date_from=None, date_to=None, period_granularity="week"):
        """Return equipment and maintenance analytics for an editable user."""
        self._require_equipment_analytics_access()
        period_trunc = {
            "day": "day",
            "week": "week",
            "month": "month",
            "year": "year",
        }.get(period_granularity)
        if period_trunc is None:
            raise ValueError("Недопустимый шаг группировки аналитики.")
        conditions = ["mm.is_deleted = FALSE"]
        params = []
        if date_from:
            conditions.append("mm.start_date >= %s::date")
            params.append(date_from)
        if date_to:
            conditions.append("mm.start_date < (%s::date + INTERVAL '1 day')")
            params.append(date_to)
        maintenance_filter = " AND ".join(conditions)
        issue_filter = "NULLIF(BTRIM(mm.issue_task), '') IS NOT NULL"
        downtime = (
            "GREATEST(EXTRACT(EPOCH FROM "
            "(COALESCE(mm.end_date, CURRENT_TIMESTAMP) - mm.start_date)) / 86400.0, 0)"
        )
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                f"""
                SELECT
                    (SELECT COUNT(*) FROM equipment.machines) AS total_equipment,
                    (SELECT COUNT(DISTINCT m.id)
                     FROM equipment.machines m
                    WHERE COALESCE(m.status, '') ILIKE %s
                      OR COALESCE(m.status, '') ILIKE %s
                        OR EXISTS (
                            SELECT 1
                            FROM equipment.machine_maintenance open_mm
                            WHERE open_mm.machine_id = m.id
                              AND open_mm.is_deleted = FALSE
                              AND open_mm.end_date IS NULL
                        )) AS current_repairs,
                    COUNT(*) AS maintenance_count,
                    COUNT(*) FILTER (WHERE {issue_filter}) AS fault_count,
                    COALESCE(SUM({downtime}) FILTER (WHERE {issue_filter}), 0)
                        AS total_downtime_days,
                    COALESCE(AVG({downtime}) FILTER (WHERE {issue_filter}), 0)
                        AS avg_downtime_days
                FROM equipment.machine_maintenance mm
                WHERE {maintenance_filter};
                """,
                ["%ремонт%", "%обслуживан%", *params],
            )
            summary = dict(cur.fetchone())

            cur.execute(
                f"""
                SELECT date_trunc('{period_trunc}', mm.start_date)::date AS period,
                       COUNT(*) AS maintenance_count,
                       COUNT(*) FILTER (WHERE {issue_filter}) AS fault_count
                FROM equipment.machine_maintenance mm
                WHERE {maintenance_filter}
                GROUP BY period
                ORDER BY period
                LIMIT 36;
                """,
                params,
            )
            by_period = [dict(row) for row in cur.fetchall()]

            cur.execute(
                f"""
                SELECT m.id, m.inventory_number, m.machine_name,
                       COALESCE(w.name, 'Без цеха') AS workshop_name,
                       COUNT(mm.id) AS fault_count,
                       COALESCE(SUM({downtime}), 0) AS downtime_days
                FROM equipment.machine_maintenance mm
                JOIN equipment.machines m ON m.id = mm.machine_id
                LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
                WHERE {maintenance_filter} AND {issue_filter}
                GROUP BY m.id, m.inventory_number, m.machine_name, w.name
                ORDER BY fault_count DESC, downtime_days DESC, m.machine_name
                LIMIT 20;
                """,
                params,
            )
            problem_machines = [dict(row) for row in cur.fetchall()]

            cur.execute(
                f"""
                WITH issue_counts AS (
                    SELECT LOWER(BTRIM(mm.issue_task)) AS issue_key,
                           MAX(BTRIM(mm.issue_task)) AS issue_task,
                           COUNT(*) AS fault_count
                    FROM equipment.machine_maintenance mm
                    WHERE {maintenance_filter} AND {issue_filter}
                    GROUP BY LOWER(BTRIM(mm.issue_task))
                ),
                ranked_issues AS (
                    SELECT issue_task, fault_count,
                           ROW_NUMBER() OVER (ORDER BY fault_count DESC, issue_task) AS row_num
                    FROM issue_counts
                )
                SELECT issue_task, fault_count
                FROM ranked_issues
                WHERE row_num <= 5
                UNION ALL
                SELECT 'Другие' AS issue_task, SUM(fault_count) AS fault_count
                FROM ranked_issues
                WHERE row_num > 5
                HAVING SUM(fault_count) > 0
                ORDER BY fault_count DESC;
                """,
                params,
            )
            frequent_issues = [dict(row) for row in cur.fetchall()]

            workshop_conditions = ["mm.is_deleted = FALSE", issue_filter]
            workshop_params = []
            if date_from:
                workshop_conditions.append("mm.start_date >= %s::date")
                workshop_params.append(date_from)
            if date_to:
                workshop_conditions.append("mm.start_date < (%s::date + INTERVAL '1 day')")
                workshop_params.append(date_to)
            workshop_filter = " AND ".join(workshop_conditions)
            cur.execute(
                f"""
                SELECT COALESCE(w.name, 'Без цеха') AS workshop_name,
                       COUNT(DISTINCT m.id) AS equipment_count,
                       COUNT(mm.id) AS fault_count,
                       ROUND(COUNT(mm.id)::numeric / NULLIF(COUNT(DISTINCT m.id), 0), 2)
                           AS faults_per_machine,
                       COALESCE(SUM({downtime}), 0) AS downtime_days
                FROM equipment.machines m
                LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
                LEFT JOIN equipment.machine_maintenance mm
                    ON mm.machine_id = m.id AND {workshop_filter}
                GROUP BY w.id, w.name
                ORDER BY fault_count DESC, workshop_name;
                """,
                workshop_params,
            )
            by_workshop = [dict(row) for row in cur.fetchall()]
            return {
                "summary": summary,
                "by_period": by_period,
                "problem_machines": problem_machines,
                "frequent_issues": frequent_issues,
                "by_workshop": by_workshop,
            }
        except psycopg2.Error as exc:
            raise RuntimeError(f"Ошибка загрузки аналитики оборудования: {safe_str_err(exc)}") from exc
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    @staticmethod
    def _audit_filters(filters):
        conditions = []
        params = []
        for key, column in (("username", "username"), ("event_type", "event_type")):
            value = filters.get(key)
            if value:
                conditions.append(f"{column} = %s")
                params.append(value)
        workshop_id = filters.get("workshop_id")
        if workshop_id:
            conditions.append("workshop_id = %s")
            params.append(int(workshop_id))
        inventory = str(filters.get("inventory_number") or "").strip()
        if inventory:
            conditions.append("inventory_number ILIKE %s")
            params.append(f"%{inventory}%")
        date_from = filters.get("date_from")
        if date_from:
            conditions.append("occurred_at >= %s::date")
            params.append(date_from)
        date_to = filters.get("date_to")
        if date_to:
            conditions.append("occurred_at < (%s::date + INTERVAL '1 day')")
            params.append(date_to)
        return (" AND ".join(conditions) if conditions else "TRUE"), params

    def _fetch_audit_rows(self, query, params=()):
        self._require_audit_admin()
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(query, params)
            return [dict(row) for row in cur.fetchall()]
        except psycopg2.Error as exc:
            raise RuntimeError(f"Ошибка чтения журнала аудита: {safe_str_err(exc)}") from exc
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def get_audit_users(self):
        return self._fetch_audit_rows(
            """
            SELECT username, MAX(display_name) AS display_name
            FROM equipment.audit_log
            GROUP BY username
            ORDER BY display_name, username;
            """
        )

    def get_audit_history(self, **filters):
        where_sql, params = self._audit_filters(filters)
        return self._fetch_audit_rows(
            f"""
            SELECT id, occurred_at, user_id, username, display_name, event_type,
                   object_type, object_id, inventory_number, object_name,
                   workshop_id, workshop_name, description, old_values, new_values,
                   result, computer_name
            FROM equipment.audit_log
            WHERE {where_sql}
            ORDER BY occurred_at DESC, id DESC
            LIMIT 5000;
            """,
            params,
        )

    def get_audit_changes(self, **filters):
        where_sql, params = self._audit_filters(filters)
        return self._fetch_audit_rows(
            f"""
            SELECT id, occurred_at, username, display_name, event_type,
                   inventory_number, object_name, description,
                   old_values, new_values, result
            FROM equipment.audit_log
            WHERE ({where_sql})
              AND (old_values IS NOT NULL OR new_values IS NOT NULL)
              AND event_type IN (
                  'equipment_create', 'equipment_update',
                  'maintenance_create', 'maintenance_update', 'maintenance_delete'
              )
            ORDER BY occurred_at DESC, id DESC
            LIMIT 5000;
            """,
            params,
        )

    def get_audit_statistics(self, date_from=None, date_to=None):
        self._require_audit_admin()
        filters = {"date_from": date_from, "date_to": date_to}
        where_sql, params = self._audit_filters(filters)
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                f"""
                SELECT COUNT(*) AS operations,
                       COUNT(*) FILTER (WHERE event_type = 'login' AND result = 'success') AS logins,
                       COUNT(*) FILTER (WHERE event_type = 'equipment_create') AS equipment_added,
                       COUNT(*) FILTER (WHERE event_type = 'equipment_update') AS equipment_changed,
                       COUNT(*) FILTER (WHERE event_type = 'maintenance_create') AS maintenance_added,
                       COUNT(*) FILTER (WHERE result = 'failure') AS failures
                FROM equipment.audit_log
                WHERE {where_sql};
                """,
                params,
            )
            summary = dict(cur.fetchone())

            cur.execute(
                f"""
                SELECT username, MAX(display_name) AS display_name,
                       COUNT(*) AS operations,
                       COUNT(*) FILTER (WHERE event_type = 'login' AND result = 'success') AS logins,
                       COUNT(*) FILTER (WHERE event_type = 'equipment_create') AS equipment_added,
                       COUNT(*) FILTER (WHERE event_type = 'equipment_update') AS equipment_changed,
                       COUNT(*) FILTER (WHERE event_type = 'maintenance_create') AS maintenance_added
                FROM equipment.audit_log
                WHERE {where_sql}
                GROUP BY username
                ORDER BY operations DESC, display_name
                LIMIT 100;
                """,
                params,
            )
            by_user = [dict(row) for row in cur.fetchall()]

            cur.execute(
                f"""
                SELECT event_type, result, COUNT(*) AS operations
                FROM equipment.audit_log
                WHERE {where_sql}
                GROUP BY event_type, result
                ORDER BY operations DESC, event_type;
                """,
                params,
            )
            by_event = [dict(row) for row in cur.fetchall()]

            cur.execute(
                f"""
                SELECT date_trunc('day', occurred_at)::date AS period, COUNT(*) AS operations
                FROM equipment.audit_log
                WHERE {where_sql}
                GROUP BY period
                ORDER BY period DESC
                LIMIT 90;
                """,
                params,
            )
            by_day = [dict(row) for row in cur.fetchall()]

            cur.execute(
                f"""
                SELECT date_trunc('month', occurred_at)::date AS period, COUNT(*) AS operations
                FROM equipment.audit_log
                WHERE {where_sql}
                GROUP BY period
                ORDER BY period DESC
                LIMIT 36;
                """,
                params,
            )
            by_month = [dict(row) for row in cur.fetchall()]
            return {
                "summary": summary,
                "by_user": by_user,
                "by_event": by_event,
                "by_day": by_day,
                "by_month": by_month,
            }
        except psycopg2.Error as exc:
            raise RuntimeError(f"Ошибка загрузки статистики аудита: {safe_str_err(exc)}") from exc
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    @staticmethod
    def _equipment_audit_snapshot(cursor, machine_id):
        fields = (
            "inventory_number", "machine_name", "workshop_id", "workshop_name",
            "folder_path", "controller", "status", "commissioning_year",
            "mac_address", "ip_address", "screen", "processor", "ram", "rom",
            "operating_system", "antivirus",
        )
        cursor.execute(
            """
            SELECT m.inventory_number, m.machine_name, m.workshop_id, w.name,
                   m.folder_path, m.controller, m.status, m.commissioning_year,
                   cs.mac_address, cs.ip_address, cs.screen, cs.processor, cs.ram,
                   cs.rom, cs.operating_system, cs.antivirus
            FROM equipment.machines m
            LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
            LEFT JOIN equipment.computer_specs cs ON cs.machine_id = m.id
            WHERE m.id = %s
            FOR UPDATE OF m;
            """,
            (machine_id,),
        )
        row = cursor.fetchone()
        if not isinstance(row, (tuple, list)):
            return None
        return dict(zip(fields, row))

    @staticmethod
    def _maintenance_audit_snapshot(cursor, record_id):
        fields = (
            "id", "machine_id", "issue_task", "start_date", "end_date",
            "work_performed", "notes", "is_deleted", "inventory_number",
            "machine_name", "workshop_id", "workshop_name",
        )
        cursor.execute(
            """
            SELECT mm.id, mm.machine_id, mm.issue_task,
                   mm.start_date::text, mm.end_date::text,
                   mm.work_performed, mm.notes, mm.is_deleted,
                   m.inventory_number, m.machine_name, m.workshop_id, w.name
            FROM equipment.machine_maintenance mm
            LEFT JOIN equipment.machines m ON m.id = mm.machine_id
            LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
            WHERE mm.id = %s
            FOR UPDATE OF mm;
            """,
            (record_id,),
        )
        row = cursor.fetchone()
        if not isinstance(row, (tuple, list)):
            return None
        return dict(zip(fields, row))

    def test_connection(self, db_cfg=None):
        if db_cfg is None:
            db_cfg = self.config.get("db", {})
        host = db_cfg.get('host', 'localhost')
        port = db_cfg.get('port', 5432)
        dbname = db_cfg.get('dbname', 'postgres')
        user = db_cfg.get('user', 'postgres')

        # If explicitly passed in db_cfg (e.g. from settings dialog test), use it;
        # otherwise retrieve from Windows Credential Manager.
        if 'password' in db_cfg and db_cfg['password'] is not None:
            password = db_cfg['password']
        else:
            password = self.get_db_password(host=host, port=port, dbname=dbname, user=user)

        try:
            conn = psycopg2.connect(
                host=host,
                port=port,
                dbname=dbname,
                user=user,
                password=password,
                connect_timeout=2
            )
            conn.close()
            self.use_demo_mode = False
            self.connection_failed_before = False
            return True, "Успешное подключение к PostgreSQL!"
        except Exception as e:
            self.use_demo_mode = False
            self.connection_failed_before = False
            return False, f"Ошибка подключения к БД: {safe_str_err(e)}"

    def _normalize_equipment_row(self, row):
        if row is None:
            return {}
        item = dict(row)
        item['inventory_number'] = item.get('inventory_number')
        item['name'] = item.get('name') or item.get('machine_name') or ''
        item['machine_name'] = item.get('machine_name') or item.get('name') or ''
        item['model'] = item.get('model') or item.get('controller') or ''
        item['workshop_name'] = item.get('workshop_name') or ''
        item['workshop_code'] = item.get('workshop_code') or ''
        item['sub_folder'] = item.get('sub_folder') or item.get('folder_path') or ''
        item['folder_path'] = item.get('folder_path') or item.get('sub_folder') or ''
        item['status'] = item.get('status') or 'В работе'
        item['year_built'] = item.get('year_built') or item.get('commissioning_year')
        item['commissioning_year'] = item.get('commissioning_year') or item.get('year_built')
        item['cnc_controller'] = item.get('cnc_controller') or item.get('controller') or ''
        item['controller'] = item.get('controller') or item.get('cnc_controller') or ''
        item['ip_address'] = item.get('ip_address') or ''
        item['mac_address'] = item.get('mac_address') or ''
        item['screen'] = item.get('screen') or ''
        item['processor'] = item.get('processor') or ''
        item['ram'] = item.get('ram') or ''
        item['rom'] = item.get('rom') or ''
        item['operating_system'] = item.get('operating_system') or ''
        item['antivirus'] = item.get('antivirus') or ''
        auth = getattr(self, 'auth_manager', None)
        item['accounts'] = (
            (item.get('accounts') or '')
            if auth and auth.can_edit()
            else ''
        )
        item['software_info'] = item.get('software_info') or ''
        item['tech_specs'] = item.get('tech_specs') or ''
        item['notes'] = item.get('notes') or ''
        return item

    def get_workshops(self):
        """Возвращает список всех цехов из схемы equipment.workshops."""
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT id, name, description FROM equipment.workshops ORDER BY id ASC;")
            rows = cur.fetchall()
            cur.close()
            conn.close()
            self.use_demo_mode = False
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"DB Error get_workshops: {safe_str_err(e)}")
            self.use_demo_mode = False
            self.connection_failed_before = False
            return []

    def search_equipment(self, workshop_id=None, machine_number="", machine_name=""):
        """Поиск оборудования с использованием представления equipment.v_machines_full и GIN-индексов."""
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)

            query = """
                SELECT
                    id,
                    inventory_number,
                    machine_name AS name,
                    machine_name,
                    workshop_id,
                    workshop_name,
                    workshop_description,
                    folder_path AS sub_folder,
                    folder_path,
                    controller,
                    status,
                    commissioning_year AS year_built,
                    commissioning_year,
                    ip_address,
                    mac_address,
                    screen,
                    processor,
                    ram,
                    rom,
                    operating_system,
                    antivirus,
                    accounts,
                    created_at
                FROM equipment.v_machines_full
                WHERE 1=1
            """
            params = []

            if workshop_id is not None and str(workshop_id).strip() != "" and str(workshop_id) != "0":
                query += " AND workshop_id = %s"
                params.append(int(workshop_id))

            if machine_number and machine_number.strip():
                pattern = f"%{machine_number.strip()}%"
                query += " AND (inventory_number::text ILIKE %s OR machine_name ILIKE %s)"
                params.extend([pattern, pattern])

            if machine_name and machine_name.strip():
                pattern = f"%{machine_name.strip()}%"
                query += " AND (machine_name ILIKE %s OR controller ILIKE %s)"
                params.extend([pattern, pattern])

            query += " ORDER BY id ASC;"

            try:
                cur.execute(query, params)
                rows = cur.fetchall()
            except Exception:
                # Резервный запрос в случае, если VIEW еще не создан в БД
                conn.rollback()
                fallback_query = """
                    SELECT
                        m.id,
                        m.inventory_number,
                        m.machine_name AS name,
                        m.machine_name,
                        m.workshop_id,
                        w.name AS workshop_name,
                        w.description AS workshop_description,
                        m.folder_path AS sub_folder,
                        m.folder_path,
                        m.controller,
                        m.status,
                        m.commissioning_year AS year_built,
                        m.commissioning_year,
                        cs.ip_address,
                        cs.mac_address,
                        cs.screen,
                        cs.processor,
                        cs.ram,
                        cs.rom,
                        cs.operating_system,
                        cs.antivirus,
                        cs.accounts,
                        m.created_at
                    FROM equipment.machines m
                    LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
                    LEFT JOIN equipment.computer_specs cs ON cs.machine_id = m.id
                    WHERE 1=1
                """
                fb_params = []
                if workshop_id is not None and str(workshop_id).strip() != "" and str(workshop_id) != "0":
                    fallback_query += " AND m.workshop_id = %s"
                    fb_params.append(int(workshop_id))
                if machine_number and machine_number.strip():
                    pattern = f"%{machine_number.strip()}%"
                    fallback_query += " AND (m.inventory_number::text ILIKE %s OR m.machine_name ILIKE %s)"
                    fb_params.extend([pattern, pattern])
                if machine_name and machine_name.strip():
                    pattern = f"%{machine_name.strip()}%"
                    fallback_query += " AND (m.machine_name ILIKE %s OR m.controller ILIKE %s)"
                    fb_params.extend([pattern, pattern])
                fallback_query += " ORDER BY m.id ASC;"
                cur.execute(fallback_query, fb_params)
                rows = cur.fetchall()

            cur.close()
            conn.close()
            self.use_demo_mode = False
            return [self._normalize_equipment_row(dict(r)) for r in rows]
        except Exception as e:
            print(f"DB Error search_equipment: {safe_str_err(e)}")
            self.use_demo_mode = False
            self.connection_failed_before = False
            return []

    def _require_equipment_editor(self):
        auth = getattr(self, "auth_manager", None)
        if not auth or not auth.can_edit():
            raise PermissionError("Изменение документации доступно редакторам и администраторам.")

    @staticmethod
    def _equipment_subrecord_context(cursor, equipment_id):
        cursor.execute(
            """
            SELECT m.inventory_number, m.machine_name, m.workshop_id, w.name AS workshop_name
            FROM equipment.machines m
            LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
            WHERE m.id = %s;
            """,
            (equipment_id,),
        )
        return cursor.fetchone()

    @staticmethod
    def _context_value(context, index, key):
        return context.get(key) if hasattr(context, "get") else context[index]

    def get_equipment_docs(self, equipment_id):
        """Return documentation rows for one machine."""
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                """
                SELECT id, title, doc_type, file_path_or_url
                FROM equipment.equipment_docs
                WHERE equipment_id = %s
                ORDER BY doc_type, title, id;
                """,
                (int(equipment_id),),
            )
            return [dict(row) for row in cur.fetchall()]
        except psycopg2.Error as exc:
            raise RuntimeError(f"Ошибка загрузки документации станка: {safe_str_err(exc)}") from exc
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def add_equipment_doc(self, equipment_id, title, doc_type, file_path):
        self._require_equipment_editor()
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            context = self._equipment_subrecord_context(cur, int(equipment_id))
            if not context:
                raise ValueError("Станок не найден.")
            cur.execute(
                """
                INSERT INTO equipment.equipment_docs (
                    equipment_id, title, doc_type, file_path_or_url
                ) VALUES (%s, %s, %s, %s)
                RETURNING id;
                """,
                (int(equipment_id), title.strip(), doc_type, file_path),
            )
            doc_id = cur.fetchone()[0]
            self._write_audit_entry(
                cur,
                "document_add",
                f"Добавлен документ «{title.strip()}»",
                object_type="document",
                object_id=doc_id,
                inventory_number=context[0],
                object_name=context[1],
                workshop_id=context[2],
                workshop_name=context[3],
                new_values={"doc_type": doc_type, "file_path": file_path},
            )
            conn.commit()
            return True, "Документ добавлен.", doc_id
        except (psycopg2.Error, ValueError, TypeError) as exc:
            if conn:
                conn.rollback()
            return False, f"Не удалось сохранить документ: {safe_str_err(exc)}", None
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def delete_equipment_doc(self, equipment_id, doc_id):
        self._require_equipment_editor()
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                """
                SELECT id, title, doc_type, file_path_or_url
                FROM equipment.equipment_docs
                WHERE id = %s AND equipment_id = %s
                FOR UPDATE;
                """,
                (int(doc_id), int(equipment_id)),
            )
            document = cur.fetchone()
            if not document:
                conn.rollback()
                return False, "Документ не найден."
            context = self._equipment_subrecord_context(cur, int(equipment_id))
            cur.execute(
                "DELETE FROM equipment.equipment_docs WHERE id = %s AND equipment_id = %s;",
                (int(doc_id), int(equipment_id)),
            )
            self._write_audit_entry(
                cur,
                "document_delete",
                f"Удалена ссылка на документ «{document['title']}»",
                object_type="document",
                object_id=doc_id,
                inventory_number=self._context_value(context, 0, "inventory_number") if context else None,
                object_name=self._context_value(context, 1, "machine_name") if context else None,
                workshop_id=self._context_value(context, 2, "workshop_id") if context else None,
                workshop_name=self._context_value(context, 3, "workshop_name") if context else None,
                old_values={
                    "title": document["title"],
                    "doc_type": document["doc_type"],
                    "file_path": document["file_path_or_url"],
                },
            )
            conn.commit()
            return True, "Ссылка удалена. Файл в сетевой папке сохранён."
        except (psycopg2.Error, ValueError, TypeError) as exc:
            if conn:
                conn.rollback()
            return False, f"Не удалось удалить документ: {safe_str_err(exc)}"
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def get_equipment_backups(self, equipment_id):
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                """
                SELECT id, equipment_id, image_available, backup_date, image_type,
                       software_name, storage_path, last_verified_at, state, notes
                FROM equipment.machine_backups
                WHERE equipment_id = %s
                ORDER BY backup_date DESC, id DESC;
                """,
                (int(equipment_id),),
            )
            return [dict(row) for row in cur.fetchall()]
        except psycopg2.Error as exc:
            raise RuntimeError(f"Ошибка загрузки данных резервного копирования: {safe_str_err(exc)}") from exc
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def save_equipment_backup(self, backup_data):
        self._require_equipment_editor()
        conn = None
        cur = None
        try:
            equipment_id = int(backup_data["equipment_id"])
            backup_id = backup_data.get("id")
            values = (
                bool(backup_data.get("image_available", True)),
                backup_data["backup_date"],
                backup_data.get("image_type") or "",
                backup_data.get("software_name") or "",
                backup_data.get("storage_path") or "",
                backup_data.get("last_verified_at"),
                backup_data.get("state") or "Не проверен",
                backup_data.get("notes") or "",
                self.auth_manager.get_current_user_id(),
            )
            conn = self.get_connection()
            cur = conn.cursor()
            context = self._equipment_subrecord_context(cur, equipment_id)
            if not context:
                raise ValueError("Станок не найден.")
            old_values = None
            if backup_id:
                cur.execute(
                    """
                    SELECT image_available, backup_date, image_type, software_name,
                           storage_path, last_verified_at, state, notes
                    FROM equipment.machine_backups
                    WHERE id = %s AND equipment_id = %s
                    FOR UPDATE;
                    """,
                    (int(backup_id), equipment_id),
                )
                previous = cur.fetchone()
                if not previous:
                    raise ValueError("Запись резервного копирования не найдена.")
                old_values = dict(zip(
                    (
                        "image_available", "backup_date", "image_type", "software_name",
                        "storage_path", "last_verified_at", "state", "notes",
                    ),
                    previous,
                ))
                cur.execute(
                    """
                    UPDATE equipment.machine_backups
                    SET image_available = %s, backup_date = %s, image_type = %s,
                        software_name = %s, storage_path = %s, last_verified_at = %s,
                        state = %s, notes = %s, updated_by_user_id = %s,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = %s AND equipment_id = %s
                    RETURNING id;
                    """,
                    (*values, int(backup_id), equipment_id),
                )
                row = cur.fetchone()
                if not row:
                    raise ValueError("Запись резервного копирования не найдена.")
                saved_id = row[0]
                event_type = "backup_update"
                description = "Обновлены данные резервной копии"
            else:
                cur.execute(
                    """
                    INSERT INTO equipment.machine_backups (
                        equipment_id, image_available, backup_date, image_type,
                        software_name, storage_path, last_verified_at, state, notes,
                        updated_by_user_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id;
                    """,
                    (equipment_id, *values),
                )
                saved_id = cur.fetchone()[0]
                event_type = "backup_add"
                description = "Добавлена запись резервного копирования"
            new_values = dict(zip(
                (
                    "image_available", "backup_date", "image_type", "software_name",
                    "storage_path", "last_verified_at", "state", "notes",
                ),
                values[:-1],
            ))
            self._write_audit_entry(
                cur,
                event_type,
                description,
                object_type="backup",
                object_id=saved_id,
                inventory_number=context[0],
                object_name=context[1],
                workshop_id=context[2],
                workshop_name=context[3],
                old_values=old_values,
                new_values=new_values,
            )
            conn.commit()
            return True, "Данные резервной копии сохранены.", saved_id
        except (psycopg2.Error, ValueError, TypeError, KeyError) as exc:
            if conn:
                conn.rollback()
            return False, f"Не удалось сохранить данные резервной копии: {safe_str_err(exc)}", None
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def delete_equipment_backup(self, equipment_id, backup_id):
        self._require_equipment_editor()
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                """
                SELECT id, backup_date, image_type, software_name, storage_path, state
                FROM equipment.machine_backups
                WHERE id = %s AND equipment_id = %s
                FOR UPDATE;
                """,
                (int(backup_id), int(equipment_id)),
            )
            backup = cur.fetchone()
            if not backup:
                conn.rollback()
                return False, "Запись резервного копирования не найдена."
            context = self._equipment_subrecord_context(cur, int(equipment_id))
            cur.execute(
                "DELETE FROM equipment.machine_backups WHERE id = %s AND equipment_id = %s;",
                (int(backup_id), int(equipment_id)),
            )
            self._write_audit_entry(
                cur,
                "backup_delete",
                "Удалена запись резервного копирования",
                object_type="backup",
                object_id=backup_id,
                inventory_number=self._context_value(context, 0, "inventory_number") if context else None,
                object_name=self._context_value(context, 1, "machine_name") if context else None,
                workshop_id=self._context_value(context, 2, "workshop_id") if context else None,
                workshop_name=self._context_value(context, 3, "workshop_name") if context else None,
                old_values=dict(backup),
            )
            conn.commit()
            return True, "Запись резервного копирования удалена."
        except (psycopg2.Error, ValueError, TypeError) as exc:
            if conn:
                conn.rollback()
            return False, f"Не удалось удалить запись резервного копирования: {safe_str_err(exc)}"
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def get_machine_maintenance(self, machine_id):
        """Возвращает историю обслуживания и неисправностей оборудования (только не удаленные записи)."""
        if not machine_id:
            return []
        try:
            m_id = int(machine_id)
        except (ValueError, TypeError):
            return []

        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT to_regclass('equipment.machine_maintenance') AS tbl")
            res = cur.fetchone()
            if not res or not res.get('tbl'):
                cur.close()
                conn.close()
                return []
            cur.execute(
                """
                SELECT
                    id,
                    machine_id,
                    issue_task,
                    issue_task AS work_type,
                    created_at,
                    start_date,
                    end_date,
                    work_performed,
                    notes,
                    synced_with_excel,
                    updated_by_user_id,
                    is_deleted
                FROM equipment.machine_maintenance
                WHERE machine_id = %s AND is_deleted = false
                ORDER BY start_date DESC NULLS LAST, id DESC;
                """,
                (m_id,)
            )
            rows = cur.fetchall()
            cur.close()
            conn.close()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"DB Error get_machine_maintenance: {safe_str_err(e)}")
            return []

    def get_all_maintenance(self, inventory_number=None, machine_name=None, workshop_id=None, search_text=None):
        """Возвращает историю обслуживания и неисправностей всего оборудования с фильтрацией (is_deleted = false)."""
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute("SELECT to_regclass('equipment.machine_maintenance') AS tbl")
            res = cur.fetchone()
            if not res or not res.get('tbl'):
                cur.close()
                conn.close()
                return []

            query = """
                SELECT
                    mm.id,
                    mm.machine_id,
                    mm.issue_task,
                    mm.issue_task AS work_type,
                    mm.created_at,
                    mm.start_date,
                    mm.end_date,
                    mm.work_performed,
                    mm.notes,
                    mm.synced_with_excel,
                    mm.updated_by_user_id,
                    mm.is_deleted,
                    m.inventory_number,
                    m.machine_name,
                    m.machine_name AS name,
                    m.workshop_id,
                    w.name AS workshop_name,
                    m.folder_path,
                    m.folder_path AS sub_folder,
                    m.controller,
                    m.status AS machine_status
                FROM equipment.machine_maintenance mm
                JOIN equipment.machines m ON m.id = mm.machine_id
                LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
                WHERE mm.is_deleted = false
            """
            params = []

            if workshop_id is not None and str(workshop_id).strip() not in ("", "0"):
                query += " AND m.workshop_id = %s"
                params.append(int(workshop_id))

            if inventory_number and str(inventory_number).strip():
                pattern = f"%{str(inventory_number).strip()}%"
                query += " AND (m.inventory_number::text ILIKE %s OR m.machine_name ILIKE %s)"
                params.extend([pattern, pattern])

            if machine_name and machine_name.strip():
                pattern = f"%{machine_name.strip()}%"
                query += " AND (m.machine_name ILIKE %s OR m.controller ILIKE %s)"
                params.extend([pattern, pattern])

            if search_text and search_text.strip():
                pattern = f"%{search_text.strip()}%"
                query += " AND (mm.work_performed ILIKE %s OR mm.notes ILIKE %s OR mm.issue_task ILIKE %s)"
                params.extend([pattern, pattern, pattern])

            query += " ORDER BY mm.start_date DESC NULLS LAST, mm.id DESC;"

            cur.execute(query, params)
            rows = cur.fetchall()
            cur.close()
            conn.close()
            return [dict(r) for r in rows]
        except Exception as e:
            print(f"DB Error get_all_maintenance: {safe_str_err(e)}")
            return []

    def get_machine_by_id(self, machine_id):
        """Возвращает полную нормализованную карточку станка по его ID."""
        if not machine_id:
            return None
        try:
            conn = self.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            query = """
                SELECT
                    id, inventory_number, machine_name AS name, machine_name,
                    workshop_id, workshop_name, workshop_description,
                    folder_path AS sub_folder, folder_path, controller, status,
                    commissioning_year AS year_built, commissioning_year,
                    ip_address, mac_address, screen, processor, ram, rom,
                    operating_system, antivirus, accounts, created_at
                FROM equipment.v_machines_full
                WHERE id = %s
            """
            try:
                cur.execute(query, (int(machine_id),))
                row = cur.fetchone()
            except Exception:
                conn.rollback()
                fallback_query = """
                    SELECT
                        m.id, m.inventory_number, m.machine_name AS name, m.machine_name,
                        m.workshop_id, w.name AS workshop_name, w.description AS workshop_description,
                        m.folder_path AS sub_folder, m.folder_path, m.controller, m.status,
                        m.commissioning_year AS year_built, m.commissioning_year,
                        cs.ip_address, cs.mac_address, cs.screen, cs.processor, cs.ram, cs.rom,
                        cs.operating_system, cs.antivirus, cs.accounts, m.created_at
                    FROM equipment.machines m
                    LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
                    LEFT JOIN equipment.computer_specs cs ON cs.machine_id = m.id
                    WHERE m.id = %s
                """
                cur.execute(fallback_query, (int(machine_id),))
                row = cur.fetchone()

            cur.close()
            conn.close()
            return self._normalize_equipment_row(dict(row)) if row else None
        except Exception as e:
            print(f"DB Error get_machine_by_id: {safe_str_err(e)}")
            return None

    def save_machine_maintenance(self, maint_data):
        """Сохраняет или создает запись в equipment.machine_maintenance."""
        if not self.auth_manager.can_edit():
            return False, "Отказано в доступе: требуются права редактора или администратора.", None
        conn = None
        cur = None
        record_id = maint_data.get('id')
        machine_id = maint_data.get('machine_id')
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            issue_task = maint_data.get('issue_task', maint_data.get('work_type')) or ''
            start_date = maint_data.get('start_date') or None
            end_date = maint_data.get('end_date') or None
            work_performed = maint_data.get('work_performed') or ''
            notes = maint_data.get('notes') or ''
            user_id = self.auth_manager.get_current_user_id()

            # If empty date string, convert to None
            if isinstance(start_date, str) and (not start_date.strip() or start_date.strip() == '—'):
                start_date = None
            if isinstance(end_date, str) and (not end_date.strip() or end_date.strip() == '—'):
                end_date = None

            if record_id:
                old_snapshot = self._maintenance_audit_snapshot(cur, int(record_id))
                cur.execute(
                    """
                    UPDATE equipment.machine_maintenance SET
                        issue_task = %s,
                        start_date = COALESCE(%s, start_date),
                        end_date = %s,
                        work_performed = %s,
                        notes = %s,
                        updated_by_user_id = %s,
                        synced_with_excel = false
                    WHERE id = %s
                    RETURNING id;
                    """,
                    (issue_task, start_date, end_date, work_performed, notes, user_id, int(record_id))
                )
                result = cur.fetchone()
                if not result:
                    conn.rollback()
                    audit_error = self._log_failed_activity(
                        "maintenance_update",
                        f"Не найдена запись обслуживания #{record_id}",
                        object_type="maintenance",
                        object_id=record_id,
                    )
                    return False, f"Запись обслуживания не найдена.{audit_error}", None
                saved_id = result[0]
            else:
                if not machine_id:
                    conn.rollback()
                    audit_error = self._log_failed_activity(
                        "maintenance_create",
                        "Не удалось создать запись обслуживания: не указан станок",
                        object_type="maintenance",
                    )
                    return False, f"Не указан станок (machine_id).{audit_error}", None

                cur.execute(
                    """
                    INSERT INTO equipment.machine_maintenance (
                        machine_id, issue_task, start_date, end_date, work_performed, notes,
                        updated_by_user_id, created_by_user_id, synced_with_excel, is_deleted
                    ) VALUES (%s, %s, COALESCE(%s, CURRENT_TIMESTAMP), %s, %s, %s, %s, %s, false, false)
                    RETURNING id;
                    """,
                    (int(machine_id), issue_task, start_date, end_date, work_performed, notes, user_id, user_id)
                )
                saved_id = cur.fetchone()[0]

            new_snapshot = self._maintenance_audit_snapshot(cur, int(saved_id))
            if new_snapshot is None:
                new_snapshot = {
                    "id": saved_id,
                    "machine_id": machine_id,
                    "issue_task": issue_task,
                    "start_date": start_date,
                    "end_date": end_date,
                    "work_performed": work_performed,
                    "notes": notes,
                }
            if record_id:
                changed_fields = {
                    key for key in new_snapshot
                    if old_snapshot and old_snapshot.get(key) != new_snapshot.get(key)
                }
                old_values = {key: old_snapshot[key] for key in changed_fields}
                new_values = {key: new_snapshot[key] for key in changed_fields}
            else:
                old_values = None
                new_values = new_snapshot
            self._write_audit_entry(
                cur,
                "maintenance_update" if record_id else "maintenance_create",
                f"{'Изменена' if record_id else 'Создана'} запись обслуживания #{saved_id}",
                object_type="maintenance",
                object_id=saved_id,
                inventory_number=new_snapshot.get("inventory_number"),
                object_name=new_snapshot.get("machine_name"),
                workshop_id=new_snapshot.get("workshop_id"),
                workshop_name=new_snapshot.get("workshop_name"),
                old_values=old_values,
                new_values=new_values,
            )
            conn.commit()
            return True, "Запись обслуживания успешно сохранена в PostgreSQL!", saved_id
        except Exception as e:
            if conn:
                conn.rollback()
            print(f"DB Error save_machine_maintenance: {safe_str_err(e)}")
            audit_error = self._log_failed_activity(
                "maintenance_update" if record_id else "maintenance_create",
                f"Не удалось сохранить запись обслуживания: {safe_str_err(e)}",
                object_type="maintenance",
                object_id=record_id,
            )
            return False, f"Ошибка сохранения записи ТО: {safe_str_err(e)}{audit_error}", None
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def delete_machine_maintenance(self, record_id):
        """Мягко удаляет запись и ставит ее в очередь на синхронизацию с Excel."""
        if not self.auth_manager.can_delete():
            return False, "Отказано в доступе: требуются права на удаление записей."
        if not record_id:
            return False, "Не указан ID записи"
        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            old_snapshot = self._maintenance_audit_snapshot(cur, int(record_id))
            cur.execute(
                """
                UPDATE equipment.machine_maintenance
                SET is_deleted = true,
                    synced_with_excel = false,
                    updated_by_user_id = %s
                WHERE id = %s AND is_deleted = false;
                """,
                (self.auth_manager.get_current_user_id(), int(record_id)),
            )
            if cur.rowcount == 0:
                conn.rollback()
                audit_error = self._log_failed_activity(
                    "maintenance_delete",
                    f"Не найдена или уже удалена запись обслуживания #{record_id}",
                    object_type="maintenance",
                    object_id=record_id,
                )
                return False, f"Запись не найдена или уже удалена.{audit_error}"
            self._write_audit_entry(
                cur,
                "maintenance_delete",
                f"Удалена запись обслуживания #{record_id}",
                object_type="maintenance",
                object_id=record_id,
                inventory_number=old_snapshot.get("inventory_number") if old_snapshot else None,
                object_name=old_snapshot.get("machine_name") if old_snapshot else None,
                workshop_id=old_snapshot.get("workshop_id") if old_snapshot else None,
                workshop_name=old_snapshot.get("workshop_name") if old_snapshot else None,
                old_values={"is_deleted": False},
                new_values={"is_deleted": True},
            )
            conn.commit()
            return True, "Запись успешно удалена из PostgreSQL!"
        except Exception as e:
            if conn:
                conn.rollback()
            print(f"DB Error delete_machine_maintenance: {safe_str_err(e)}")
            audit_error = self._log_failed_activity(
                "maintenance_delete",
                f"Не удалось удалить запись обслуживания: {safe_str_err(e)}",
                object_type="maintenance",
                object_id=record_id,
            )
            return False, f"Ошибка удаления записи ТО: {safe_str_err(e)}{audit_error}"
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def save_equipment(self, eq_data):
        """Сохраняет изменения в machines и computer_specs без блокировки интерфейса."""
        auth = getattr(self, "auth_manager", None)
        if not auth or not auth.can_edit():
            return False, "Отказано в доступе: требуются права редактора или администратора."
        if not eq_data.get('id') and not auth.is_admin():
            return False, "Добавлять новые станки может только администратор."
        conn = None
        cur = None
        is_new = not eq_data.get('id')
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            machine_id = eq_data.get('id')
            old_snapshot = (
                self._equipment_audit_snapshot(cur, machine_id)
                if machine_id else None
            )

            inventory_value = None
            raw_inventory = eq_data.get('inventory_number')
            if raw_inventory not in (None, ''):
                try:
                    inventory_value = int(raw_inventory)
                except (ValueError, TypeError):
                    inventory_value = None

            machine_name = eq_data.get('name') or eq_data.get('machine_name') or ''
            folder_path = eq_data.get('sub_folder') or eq_data.get('folder_path') or ''
            controller = eq_data.get('cnc_controller') or eq_data.get('controller') or ''
            status = eq_data.get('status') or 'В работе'
            commissioning_year = eq_data.get('year_built') or eq_data.get('commissioning_year')
            workshop_id = eq_data.get('workshop_id')
            user_id = auth.get_current_user_id()

            if machine_id:
                cur.execute(
                    """
                    UPDATE equipment.machines SET
                        workshop_id = %s,
                        inventory_number = %s,
                        machine_name = %s,
                        folder_path = %s,
                        controller = %s,
                        status = %s,
                        commissioning_year = %s,
                        updated_at = CURRENT_TIMESTAMP,
                        updated_by_user_id = %s
                    WHERE id = %s
                    """,
                    (
                        workshop_id, inventory_value, machine_name, folder_path, controller,
                        status, commissioning_year, user_id, machine_id
                    )
                )
            else:
                cur.execute(
                    """
                    INSERT INTO equipment.machines (
                        workshop_id, inventory_number, machine_name, folder_path, controller, status,
                        commissioning_year, updated_by_user_id
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                    """,
                    (
                        workshop_id, inventory_value, machine_name, folder_path, controller,
                        status, commissioning_year, user_id
                    )
                )
                machine_id = cur.fetchone()[0]

            cur.execute(
                """
                INSERT INTO equipment.computer_specs (
                    machine_id, mac_address, ip_address, screen, processor, ram, rom, operating_system, antivirus, accounts
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (machine_id) DO UPDATE SET
                    mac_address = EXCLUDED.mac_address,
                    ip_address = EXCLUDED.ip_address,
                    screen = EXCLUDED.screen,
                    processor = EXCLUDED.processor,
                    ram = EXCLUDED.ram,
                    rom = EXCLUDED.rom,
                    operating_system = EXCLUDED.operating_system,
                    antivirus = EXCLUDED.antivirus,
                    accounts = EXCLUDED.accounts
                """,
                (
                    machine_id,
                    eq_data.get('mac_address') or '',
                    eq_data.get('ip_address') or '',
                    eq_data.get('screen') or '',
                    eq_data.get('processor') or '',
                    eq_data.get('ram') or '',
                    eq_data.get('rom') or '',
                    eq_data.get('operating_system') or '',
                    eq_data.get('antivirus') or '',
                    eq_data.get('accounts') or ''
                )
            )

            new_snapshot = self._equipment_audit_snapshot(cur, machine_id)
            if new_snapshot is None:
                new_snapshot = {
                    "inventory_number": inventory_value,
                    "machine_name": machine_name,
                    "workshop_id": workshop_id,
                    "folder_path": folder_path,
                    "controller": controller,
                    "status": status,
                    "commissioning_year": commissioning_year,
                    "mac_address": eq_data.get('mac_address') or '',
                    "ip_address": eq_data.get('ip_address') or '',
                    "screen": eq_data.get('screen') or '',
                    "processor": eq_data.get('processor') or '',
                    "ram": eq_data.get('ram') or '',
                    "rom": eq_data.get('rom') or '',
                    "operating_system": eq_data.get('operating_system') or '',
                    "antivirus": eq_data.get('antivirus') or '',
                }
            if old_snapshot:
                changed_fields = {
                    key for key in new_snapshot
                    if old_snapshot.get(key) != new_snapshot.get(key)
                }
                old_values = {key: old_snapshot.get(key) for key in changed_fields}
                new_values = {key: new_snapshot.get(key) for key in changed_fields}
            else:
                old_values = None
                new_values = new_snapshot
            self._write_audit_entry(
                cur,
                "equipment_create" if is_new else "equipment_update",
                f"{'Добавлено' if is_new else 'Изменено'} оборудование: "
                f"{new_snapshot.get('machine_name') or machine_name}",
                object_type="equipment",
                object_id=machine_id,
                inventory_number=new_snapshot.get("inventory_number"),
                object_name=new_snapshot.get("machine_name") or machine_name,
                workshop_id=new_snapshot.get("workshop_id"),
                workshop_name=new_snapshot.get("workshop_name"),
                old_values=old_values,
                new_values=new_values,
            )
            conn.commit()
            return True, "Данные сохранены в PostgreSQL!"
        except Exception as e:
            if conn:
                conn.rollback()
            print(f"DB Error save_equipment: {safe_str_err(e)}")
            self.use_demo_mode = False
            self.connection_failed_before = False
            audit_error = self._log_failed_activity(
                "equipment_create" if is_new else "equipment_update",
                f"Не удалось сохранить оборудование: {safe_str_err(e)}",
                object_type="equipment",
                object_id=eq_data.get("id"),
                inventory_number=eq_data.get("inventory_number"),
                object_name=eq_data.get("name") or eq_data.get("machine_name"),
            )
            return False, f"Не удалось сохранить данные в PostgreSQL: {safe_str_err(e)}{audit_error}"
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    def update_machine_folder_path(self, machine_id, new_folder_path):
        """
        Обновляет путь к папке станка (folder_path) в таблице equipment.machines.
        Разрешено только пользователям с правами редактора (editor) или администратора (admin).
        """
        if not machine_id:
            return False, "ID станка не указан."

        auth = getattr(self, 'auth_manager', None)
        if auth and not auth.can_edit():
            return False, "Недостаточно прав для изменения пути к папке (требуются права редактора или администратора)."

        conn = None
        cur = None
        try:
            conn = self.get_connection()
            cur = conn.cursor()
            old_snapshot = self._equipment_audit_snapshot(cur, int(machine_id))
            cur.execute(
                """
                UPDATE equipment.machines
                SET folder_path = %s,
                    updated_at = CURRENT_TIMESTAMP,
                    updated_by_user_id = %s
                WHERE id = %s
                """,
                (new_folder_path, auth.get_current_user_id() if auth else 1, machine_id)
            )
            new_snapshot = self._equipment_audit_snapshot(cur, int(machine_id))
            old_values = {"folder_path": old_snapshot.get("folder_path")} if old_snapshot else None
            new_values = {"folder_path": new_snapshot.get("folder_path")} if new_snapshot else {
                "folder_path": new_folder_path
            }
            self._write_audit_entry(
                cur,
                "equipment_update",
                f"Изменен путь к папке оборудования #{machine_id}",
                object_type="equipment",
                object_id=machine_id,
                inventory_number=(new_snapshot or old_snapshot or {}).get("inventory_number"),
                object_name=(new_snapshot or old_snapshot or {}).get("machine_name"),
                workshop_id=(new_snapshot or old_snapshot or {}).get("workshop_id"),
                workshop_name=(new_snapshot or old_snapshot or {}).get("workshop_name"),
                old_values=old_values,
                new_values=new_values,
            )
            conn.commit()
            return True, "Путь к папке оборудования успешно обновлен в базе данных."
        except Exception as e:
            if conn:
                conn.rollback()
            err = safe_str_err(e)
            print(f"DB Error update_machine_folder_path: {err}")
            audit_error = self._log_failed_activity(
                "equipment_update",
                f"Не удалось изменить путь к папке оборудования: {err}",
                object_type="equipment",
                object_id=machine_id,
                new_values={"folder_path": new_folder_path},
            )
            return False, f"Ошибка обновления пути к папке в БД: {err}{audit_error}"
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

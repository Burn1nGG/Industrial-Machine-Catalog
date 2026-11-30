"""
Excel Synchronization Manager for Industrial Equipment Catalog.
One-way replication: PostgreSQL (Source of Truth) -> Network Excel File (Read-Only).
Upsert algorithm:
- Column A: machine_maintenance.id (Primary Key)
- PostgreSQL is fully reconciled to the workbook, even when sync flags are already true.
- Active records are written contiguously from row 2; deleted/stale Excel rows are removed.
- On file lock (PermissionError / OSError): gracefully notifies user without crashing.
- On success: synced_with_excel flag is set to true in PostgreSQL.
"""
import os
import datetime
import threading
import openpyxl
from psycopg2.extras import RealDictCursor


DEFAULT_EXCEL_PATH = r"\\Synology_DS423\Share_folder\New Archive\Журнал работ для программы.xlsx"
EXCEL_SHEET_NAME = "BPE"
EXCEL_HEADERS = [
    "id",
    "Дата начала работ",
    "Дата оконч. работ",
    "Подразделение",
    "Инв. №",
    "Наименование оборудования",
    "Неисправность / Задача",
    "Выполненные работы / Результат",
    "Примечание"
]
_SYNC_LOCK = threading.Lock()


def format_excel_date(dt_val) -> str:
    """Приводит дату к формату DD.MM.YYYY, возвращает пустую строку при отсутствии."""
    if not dt_val:
        return ""
    if isinstance(dt_val, (datetime.datetime, datetime.date)):
        return dt_val.strftime("%d.%m.%Y")

    s = str(dt_val).strip()
    if not s or s == "—":
        return ""

    # Парсинг стандартных форматов дат
    cleaned = s.split("T")[0].split(" ")[0].strip()
    parts = cleaned.split("-")
    if len(parts) == 3 and len(parts[0]) == 4:
        return f"{parts[2]}.{parts[1]}.{parts[0]}"

    return cleaned


def excel_date_value(dt_val):
    """Возвращает нативное значение даты для Excel, чтобы сортировка была хронологической."""
    if not dt_val:
        return None
    if isinstance(dt_val, datetime.datetime):
        return dt_val.date()
    if isinstance(dt_val, datetime.date):
        return dt_val

    value = str(dt_val).strip()
    if not value or value == "—":
        return None
    cleaned = value.split("T")[0].split(" ")[0]
    for date_format in ("%Y-%m-%d", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.datetime.strptime(cleaned, date_format).date()
        except ValueError:
            continue
    return None


def excel_inventory_value(value):
    """Записывает инвентарный номер числом; N_A оставляет только для NULL/нечислового значения."""
    if value in (None, "", "None"):
        return "N_A"
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def _normalize_inventory_number(value):
    """Нормализует введенный в Excel инвентарный номер к integer либо None."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else None
    text = str(value).strip().replace(" ", "")
    if not text or text.casefold() in {"n_a", "na", "н/а", "нет"}:
        return None
    try:
        number = float(text.replace(",", "."))
        return int(number) if number.is_integer() else None
    except ValueError:
        return None


def _is_pending_manual_id(value):
    """True for a blank ID or the N_A marker used for an unresolved manual row."""
    return value is None or not str(value).strip() or str(value).strip().casefold() == "n_a"


def _get_maintenance_worksheet(workbook):
    """Поддерживает латинское BPE и визуально похожее кириллическое ВРЕ."""
    for candidate in (EXCEL_SHEET_NAME, "ВРЕ"):
        if candidate in workbook.sheetnames:
            return workbook[candidate]
    return None


def import_manual_maintenance_from_excel(db_manager, folder_router=None, excel_path=None, actor=None):
    """Импортирует строки без ID из Excel по инвентарному номеру (колонка E).

    Возвращает `(success, imported_count, warnings, message)`. Строки с пустым или
    неизвестным инвентарным номером остаются в книге и перечисляются в warnings.
    """
    with _SYNC_LOCK:
        target_file = resolve_excel_path(folder_router, excel_path)
        workbook = None
        conn = None
        cur = None
        changed_rows = []
        inserted_ids = []
        warnings = []
        workbook_changed = False
        try:
            workbook = openpyxl.load_workbook(target_file)
            ws = _get_maintenance_worksheet(workbook)
            if ws is None:
                return False, 0, [], f"В книге не найден лист «{EXCEL_SHEET_NAME}» или «ВРЕ»."

            conn = db_manager.get_connection()
            cur = conn.cursor()
            cur.execute(
                """
                SELECT m.id, m.inventory_number, m.machine_name, m.workshop_id,
                       w.name AS workshop_name
                FROM equipment.machines m
                LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
                ;
                """
            )
            machine_by_inventory = {}
            machines_by_exact_name = {}
            for row in cur.fetchall():
                machine = {
                    "machine_id": int(row[0]),
                    "inventory_number": int(row[1]) if row[1] is not None else None,
                    "machine_name": row[2] or "",
                    "workshop_id": row[3] if len(row) > 4 else None,
                    "workshop_name": (row[4] if len(row) > 4 else row[3]) or "",
                }
                if machine["inventory_number"] is not None:
                    machine_by_inventory[machine["inventory_number"]] = machine
                if machine["machine_name"]:
                    machines_by_exact_name.setdefault(machine["machine_name"], []).append(machine)
            auth_manager = getattr(db_manager, "auth_manager", None)
            user_id = (
                actor.get("user_id")
                if actor and actor.get("user_id") is not None
                else auth_manager.get_current_user_id() if auth_manager else 1
            )

            for row_idx in range(2, ws.max_row + 1):
                row_id = ws.cell(row_idx, 1).value
                if not _is_pending_manual_id(row_id):
                    continue

                row_values = [ws.cell(row_idx, col).value for col in range(2, 10)]
                if not any(value is not None and str(value).strip() for value in row_values):
                    continue

                inventory_number = _normalize_inventory_number(ws.cell(row_idx, 5).value)
                machine = machine_by_inventory.get(inventory_number) if inventory_number is not None else None
                if machine is None:
                    # Inventory is preferred; only an exact, case-sensitive full-name
                    # match may be used as fallback. No fuzzy/name normalization is done.
                    entered_name = ws.cell(row_idx, 6).value
                    exact_name = entered_name if isinstance(entered_name, str) else None
                    name_matches = machines_by_exact_name.get(exact_name, []) if exact_name else []
                    if len(name_matches) == 1:
                        machine = name_matches[0]
                    elif len(name_matches) > 1:
                        warnings.append(
                            f"Строка {row_idx}: найдено несколько станков с точно таким названием "
                            f"{exact_name!r}; строка пропущена."
                        )
                        if _is_pending_manual_id(row_id) and row_id is None:
                            ws.cell(row_idx, 1, "N_A")
                            workbook_changed = True
                        continue

                if machine is None:
                    if inventory_number is None:
                        warnings.append(
                            f"Строка {row_idx}: инвентарный номер пуст или не найден, точного совпадения "
                            "названия станка в БД нет; строка не импортирована."
                        )
                    else:
                        warnings.append(
                            f"Строка {row_idx}: инвентарный номер {inventory_number} не найден, точного "
                            "совпадения названия станка в БД нет; строка не импортирована."
                        )
                    if _is_pending_manual_id(row_id) and row_id is None:
                        ws.cell(row_idx, 1, "N_A")
                        workbook_changed = True
                    continue

                start_raw = ws.cell(row_idx, 2).value
                end_raw = ws.cell(row_idx, 3).value
                start_date = excel_date_value(start_raw)
                end_date = excel_date_value(end_raw)
                if start_raw not in (None, "") and str(start_raw).strip() not in ("", "—") and start_date is None:
                    warnings.append(f"Строка {row_idx}: не распознана дата начала в колонке B; строка пропущена.")
                    continue
                if end_raw not in (None, "") and str(end_raw).strip() not in ("", "—") and end_date is None:
                    warnings.append(f"Строка {row_idx}: не распознана дата окончания в колонке C; строка пропущена.")
                    continue

                cur.execute(
                    """
                    INSERT INTO equipment.machine_maintenance (
                        machine_id, issue_task, start_date, end_date, work_performed, notes,
                        updated_by_user_id, created_by_user_id, synced_with_excel, is_deleted
                    ) VALUES (
                        %s, %s, COALESCE(%s, CURRENT_TIMESTAMP), %s, %s, %s,
                        %s, %s, false, false
                    )
                    RETURNING id, start_date;
                    """,
                    (
                        machine["machine_id"],
                        _excel_text(ws.cell(row_idx, 7).value),
                        start_date,
                        end_date,
                        _excel_text(ws.cell(row_idx, 8).value),
                        _excel_text(ws.cell(row_idx, 9).value),
                        user_id,
                        user_id,
                    ),
                )
                new_id, stored_start_date = cur.fetchone()
                inserted_ids.append(int(new_id))
                audit_writer = getattr(db_manager, "_write_audit_entry", None)
                if audit_writer:
                    audit_writer(
                        cur,
                        "maintenance_create",
                        f"Импортирована запись обслуживания из Excel #{new_id}",
                        object_type="maintenance",
                        object_id=new_id,
                        inventory_number=machine["inventory_number"],
                        object_name=machine["machine_name"],
                        workshop_id=machine["workshop_id"],
                        workshop_name=machine["workshop_name"],
                        new_values={
                            "issue_task": _excel_text(ws.cell(row_idx, 7).value),
                            "start_date": stored_start_date,
                            "end_date": end_date,
                            "work_performed": _excel_text(ws.cell(row_idx, 8).value),
                            "notes": _excel_text(ws.cell(row_idx, 9).value),
                        },
                    )

                # Save original values for rollback recovery if DB commit fails.
                changed_rows.append((row_idx, [ws.cell(row_idx, col).value for col in (1, 2, 3, 4, 5, 6)]))
                ws.cell(row_idx, 1, int(new_id))
                ws.cell(row_idx, 2, excel_date_value(stored_start_date))
                ws.cell(row_idx, 3, end_date)
                ws.cell(row_idx, 4, machine["workshop_name"])
                ws.cell(row_idx, 5, machine["inventory_number"] if machine["inventory_number"] is not None else "N_A")
                ws.cell(row_idx, 6, machine["machine_name"])
                for col_idx in (2, 3):
                    ws.cell(row_idx, col_idx).number_format = "dd.mm.yyyy"
                ws.cell(row_idx, 5).number_format = "0"
                workbook_changed = True

            if inserted_ids:
                # Workbook gets the generated keys before the transaction is committed.
                workbook.save(target_file)
                cur.execute(
                    """
                    UPDATE equipment.machine_maintenance
                    SET synced_with_excel = true
                    WHERE id = ANY(%s);
                    """,
                    (inserted_ids,),
                )
            else:
                conn.rollback()
                if workbook_changed:
                    workbook.save(target_file)

            audit_writer = getattr(db_manager, "_write_audit_entry", None)
            if audit_writer:
                audit_writer(
                    cur,
                    "excel_import",
                    f"Импорт записей из Excel: {len(inserted_ids)} записей",
                    object_type="maintenance",
                    new_values={"imported_count": len(inserted_ids)},
                    result="warning" if warnings else "success",
                    actor=actor,
                )
            conn.commit()

            return True, len(inserted_ids), warnings, (
                f"Импортировано новых записей: {len(inserted_ids)}."
                if inserted_ids else "Новых строк для импорта не найдено."
            )
        except OSError as exc:
            if conn:
                conn.rollback()
            return False, 0, warnings, _locked_message(target_file, exc)
        except Exception as exc:
            if conn:
                conn.rollback()
            # Best-effort restore of changed cells if saving succeeded but DB commit failed.
            if workbook is not None and changed_rows:
                try:
                    ws = _get_maintenance_worksheet(workbook)
                    for row_idx, values in changed_rows:
                        for col_idx, value in zip((1, 2, 3, 4, 5, 6), values):
                            ws.cell(row_idx, col_idx, value)
                    workbook.save(target_file)
                except Exception:
                    pass
            error_text = str(exc)
            if "audit_logs" in error_text and "permission denied" in error_text.casefold():
                return False, 0, warnings, (
                    "Импорт не выполнен: триггер аудита не может записать в equipment.audit_logs. "
                    "Администратору БД нужно исправить права выполнения функции equipment.log_table_changes(). "
                    "Данные Excel не изменены, транзакция БД отменена."
                )
            return False, 0, warnings, f"Ошибка импорта записей из Excel: {error_text}"
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()
            if workbook is not None:
                workbook.close()


def _excel_text(value):
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def resolve_excel_path(folder_router=None, custom_path=None) -> str:
    """Определяет актуальный сетевой путь к файлу Excel."""
    if custom_path:
        return os.path.normpath(custom_path)
    if folder_router and hasattr(folder_router, 'get_excel_journal_path'):
        try:
            return folder_router.get_excel_journal_path()
        except Exception:
            pass
    return os.path.normpath(DEFAULT_EXCEL_PATH)


def sync_maintenance_to_excel(db_manager, folder_router=None, excel_path=None):
    """
    Выполняет одностороннюю синхронизацию несинхронизированных записей из PostgreSQL в Excel.
    Возвращает кортеж: (success: bool, count: int, status_code: str, message: str)
    status_code:
      - 'synced': успешно синхронизировано
      - 'empty': нечего синхронизировать
      - 'locked': файл заблокирован другим пользователем
      - 'error': ошибка при синхронизации
    """
    # Prevent overlapping workbook writes from this application process.
    with _SYNC_LOCK:
        conn = None
        cur = None
        try:
            conn = db_manager.get_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(
                """
                SELECT mm.id, mm.updated_at, mm.start_date, mm.end_date,
                       w.name AS workshop_name, m.inventory_number, m.machine_name,
                       mm.issue_task, mm.work_performed, mm.notes, mm.is_deleted
                FROM equipment.machine_maintenance mm
                LEFT JOIN equipment.machines m ON m.id = mm.machine_id
                LEFT JOIN equipment.workshops w ON w.id = m.workshop_id
                ORDER BY mm.id ASC;
                """
            )
            unsynced_records = [dict(row) for row in cur.fetchall()]
        except Exception as e:
            err_msg = f"Ошибка обращения к PostgreSQL при синхронизации: {e}"
            print(f"[ExcelSync] {err_msg}")
            return False, 0, "error", err_msg
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

        target_file = resolve_excel_path(folder_router, excel_path)
        wb = None
        try:
            if os.path.exists(target_file):
                wb = openpyxl.load_workbook(target_file)
            else:
                wb = openpyxl.Workbook()
                if wb.active is not None:
                    wb.active.title = EXCEL_SHEET_NAME
        except OSError as e:
            return False, len(unsynced_records), "locked", _locked_message(target_file, e)
        except Exception as e:
            err_msg = f"Ошибка открытия файла Excel ({target_file}): {e}"
            print(f"[ExcelSync] {err_msg}")
            return False, len(unsynced_records), "error", err_msg

        try:
            ws = _get_maintenance_worksheet(wb)
            if ws is None:
                ws = wb.create_sheet(EXCEL_SHEET_NAME)
            for col_idx, header in enumerate(EXCEL_HEADERS, start=1):
                ws.cell(row=1, column=col_idx, value=header)

            pending_manual_rows = []
            for existing_row in range(2, ws.max_row + 1):
                row_id = ws.cell(existing_row, 1).value
                has_no_id = row_id is None or not str(row_id).strip()
                row_data = [ws.cell(existing_row, col).value for col in range(2, len(EXCEL_HEADERS) + 1)]
                if _is_pending_manual_id(row_id) and any(
                    value is not None and str(value).strip() for value in row_data
                ):
                    pending_manual_rows.append((row_id, row_data))

            processed_records = []
            active_records = []
            for rec in sorted(unsynced_records, key=lambda row: int(row["id"])):
                processed_records.append((int(rec["id"]), rec.get("updated_at")))
                if not rec.get("is_deleted"):
                    active_records.append(rec)

            # Rewrite the replica contiguously from row 2. In workbooks with preformatted
            # empty rows, Worksheet.append() puts new data after the formatted range, far
            # below the headers, making a successful sync look like an empty report.
            for row_idx, rec in enumerate(active_records, start=2):
                rec_id = int(rec["id"])
                values = [
                    rec_id,
                    excel_date_value(rec.get("start_date")),
                    excel_date_value(rec.get("end_date")),
                    str(rec.get("workshop_name") or ""),
                    excel_inventory_value(rec.get("inventory_number")),
                    str(rec.get("machine_name") or ""),
                    str(rec.get("issue_task") or ""),
                    str(rec.get("work_performed") or ""),
                    str(rec.get("notes") or ""),
                ]
                for col_idx, value in enumerate(values, start=1):
                    cell = ws.cell(row=row_idx, column=col_idx, value=value)
                    if col_idx in (2, 3):
                        cell.number_format = "dd.mm.yyyy"
                    elif col_idx == 5 and isinstance(value, int):
                        cell.number_format = "0"

            pending_start_row = len(active_records) + 2
            for row_idx, (manual_id, values) in enumerate(pending_manual_rows, start=pending_start_row):
                ws.cell(row_idx, 1, manual_id)
                for col_idx, value in enumerate(values, start=2):
                    ws.cell(row_idx, col_idx, value)

            first_unused_row = pending_start_row + len(pending_manual_rows)
            for row_idx in range(first_unused_row, ws.max_row + 1):
                for col_idx in range(1, len(EXCEL_HEADERS) + 1):
                    ws.cell(row=row_idx, column=col_idx).value = None

            try:
                wb.save(target_file)
            except OSError as e:
                return False, len(unsynced_records), "locked", _locked_message(target_file, e)
        except OSError as e:
            return False, len(unsynced_records), "locked", _locked_message(target_file, e)
        except Exception as e:
            err_msg = f"Ошибка обработки или сохранения Excel: {e}"
            print(f"[ExcelSync] {err_msg}")
            return False, len(unsynced_records), "error", err_msg
        finally:
            if wb is not None:
                wb.close()

        # Do not mark a newer concurrent database edit as exported.
        conn = None
        cur = None
        try:
            conn = db_manager.get_connection()
            cur = conn.cursor()
            for rec_id, updated_at in processed_records:
                cur.execute(
                    """
                    UPDATE equipment.machine_maintenance
                    SET synced_with_excel = true
                    WHERE id = %s AND synced_with_excel = false
                      AND updated_at IS NOT DISTINCT FROM %s;
                    """,
                    (rec_id, updated_at),
                )
            conn.commit()
        except Exception as e:
            if conn:
                conn.rollback()
            print(f"[ExcelSync] Предупреждение: Excel сохранен, но флаги синхронизации не обновлены: {e}")
            return True, len(processed_records), "synced", (
                f"Excel обновлен ({len(processed_records)} записей), но флаг синхронизации не обновился. "
                "Изменения будут проверены при следующей синхронизации."
            )
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

        return True, len(processed_records), "synced", f"Сверено с PostgreSQL и выгружено {len(processed_records)} записей в Excel!"


def _locked_message(target_file, error):
    message = "Запись сохранена в БД. Выгрузка в Excel выполнится автоматически, когда файл освободится."
    print(f"[ExcelSync] Файл недоступен ({error}): {target_file}")
    return message


def retry_failed_sync(db_manager, folder_router=None, excel_path=None):
    """
    Проверяет наличие несинхронизированных записей в PostgreSQL и накатывает их в Excel,
    если сетевой файл свободен. Вызывается автоматически при запуске приложения.
    """
    try:
        conn = db_manager.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT id FROM equipment.machine_maintenance WHERE synced_with_excel = false LIMIT 1;")
        row = cur.fetchone()
        cur.close()
        conn.close()

        if not row:
            # Reconcile the workbook anyway: prior versions may have marked rows synced
            # while writing to a different file/path or while the workbook was incomplete.
            print("[ExcelSync] Pending queue is empty; checking full PostgreSQL/Excel consistency.")
    except Exception as e:
        print(f"[ExcelSync] Проверка несинхронизированных записей пропущена: {e}")
        return False, 0, "error", str(e)

    # Есть несинхронизированные записи — запускаем выгрузку
    return sync_maintenance_to_excel(db_manager, folder_router=folder_router, excel_path=excel_path)


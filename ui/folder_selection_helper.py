"""
Helper for selecting and relinking missing equipment folders in Industrial Equipment Catalog.
Allows editor and admin users to select an actual renamed folder via QFileDialog
and automatically update equipment.machines.folder_path in PostgreSQL.
"""
import os
from PySide6.QtWidgets import QFileDialog, QMessageBox


def handle_missing_equipment_folder(parent, eq_data, db_manager, folder_router, on_updated_callback=None) -> bool:
    """
    Called when an equipment folder is not found by the path in DB.
    1. Checks if current user has editor/admin permissions; if not, prompts to log in.
    2. Opens standard QFileDialog starting directly at the base network folder (New Archive).
    3. If user selects a folder:
       - Converts selected path to relative DB format (e.g. New Archive\\Цех 06\\...).
       - Updates folder_path in PostgreSQL equipment.machines table.
       - Updates in-memory eq_data dict.
       - Calls on_updated_callback(new_rel_path, selected_dir) if provided.
       - Opens the newly selected folder in Windows Explorer.
    """
    if not eq_data:
        return False

    auth = getattr(db_manager, 'auth_manager', None)

    # 1. Проверка прав: только editor и admin могут привязывать новые папки
    if auth and not auth.can_edit():
        inv_str = f"Инв. № {eq_data.get('inventory_number', '')}"
        name_str = eq_data.get('name') or eq_data.get('machine_name') or 'Оборудование'
        old_path = eq_data.get('folder_path') or eq_data.get('sub_folder') or 'не указан'

        reply = QMessageBox.question(
            parent,
            "Папка оборудования не найдена",
            f"Папка для станка «{name_str}» ({inv_str}) не найдена по пути из базы данных:\n"
            f"{old_path}\n\n"
            f"Возможно, имя папки было изменено в проводнике.\n"
            f"Для выбора актуальной папки и сохранения нового пути в базе данных требуются права Редактора или Администратора.\n\n"
            f"Вы хотите войти в систему сейчас?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            from ui.login_dialog import LoginDialog
            dlg = LoginDialog(auth, parent)
            if dlg.exec() != LoginDialog.DialogCode.Accepted or not auth.can_edit():
                return False
        else:
            return False

    # 2. Стартовая директория: базовая сетевая папка New Archive (или подпапка цеха)
    ws_name = eq_data.get('workshop_name') or eq_data.get('workshop_code')
    start_dir = folder_router.get_base_network_archive_dir(ws_name=ws_name)

    inv_display = eq_data.get('inventory_number', '')
    name_display = eq_data.get('name') or eq_data.get('machine_name') or ''
    caption = f"Выберите папку для станка: {inv_display} — {name_display}"

    # 3. Открываем стандартное диалоговое окно выбора папки
    selected_dir = QFileDialog.getExistingDirectory(
        parent,
        caption,
        start_dir,
        QFileDialog.Option.ShowDirsOnly
    )

    if not selected_dir:
        return False

    # 4. Преобразуем путь к относительному формату базы данных (New Archive\\Цех XX\\...)
    new_rel_path = folder_router.convert_to_relative_folder_path(selected_dir)

    # 5. Сохраняем новый путь в PostgreSQL
    machine_id = eq_data.get('id')
    if machine_id:
        success, msg = db_manager.update_machine_folder_path(machine_id, new_rel_path)
        if not success:
            QMessageBox.critical(
                parent,
                "Ошибка обновления пути",
                f"Не удалось обновить путь к папке в базе данных:\n{msg}"
            )
            return False

    # 6. Обновляем словарь оборудования в памяти
    eq_data['folder_path'] = new_rel_path
    eq_data['sub_folder'] = new_rel_path

    # 7. Вызываем обратный вызов для обновления UI
    if on_updated_callback:
        try:
            on_updated_callback(new_rel_path, selected_dir)
        except Exception as e:
            print(f"Error in on_updated_callback: {e}")

    # 8. Открываем выбранную актуальную папку в Windows Explorer
    folder_router.open_folder_in_explorer(selected_dir)

    QMessageBox.information(
        parent,
        "Папка привязана",
        f"Актуальная папка станка успешно сохранена в базе данных:\n{new_rel_path}\n\nПапка открыта в проводнике."
    )
    return True


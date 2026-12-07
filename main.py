"""
Main entry point for Industrial Equipment Catalog Windows Desktop App.
"""
import sys
import os
import ctypes

# Ensure current project directory is in python import path
project_dir = os.path.dirname(os.path.abspath(__file__))
if project_dir not in sys.path:
    sys.path.insert(0, project_dir)

from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QIcon
from PySide6.QtCore import Qt
from ui.main_window import MainWindow
from updater import AutoUpdateController


def get_app_icon():
    """Возвращает QIcon приложения из папки src/new_icon.ico."""
    if getattr(sys, 'frozen', False):
        base_dir = getattr(sys, '_MEIPASS', os.path.dirname(sys.executable))
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))

    icon_path = os.path.join(base_dir, 'src', 'new_icon.ico')
    if os.path.exists(icon_path):
        return QIcon(icon_path)
    return QIcon()


def main():
    # Задаём уникальный AppUserModelID для корректного отображения иконки на панели задач Windows
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "industrialsystems.equipmentcatalog.1.0"
        )
    except Exception:
        pass

    # Enable High DPI scaling for modern Windows displays
    os.environ["QT_AUTO_SCREEN_SCALE_FACTOR"] = "1"
    
    app = QApplication(sys.argv)
    app.setApplicationName("Industrial Equipment Catalog")
    app.setOrganizationName("Industrial Systems")

    app_icon = get_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    window = MainWindow()
    if not app_icon.isNull():
        window.setWindowIcon(app_icon)
    window.showMaximized()

    if getattr(sys, "frozen", False):
        update_controller = AutoUpdateController(window)
        update_controller.start()

    sys.exit(app.exec())

if __name__ == "__main__":
    main()

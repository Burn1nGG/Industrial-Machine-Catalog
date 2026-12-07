"""
Main Application Window for Industrial Equipment Catalog.
"""
import re
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QLineEdit, QComboBox, QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QFrame, QMessageBox, QStatusBar, QButtonGroup, QStackedWidget
)
from PySide6.QtCore import Qt, QSize, QTimer, QRunnable, QThreadPool, QObject, Signal, QSettings
from PySide6.QtGui import QFont

from db_manager import DatabaseManager
from folder_router import FolderRouter
from ui.db_settings_dialog import DBSettingsDialog
from ui.detail_card_dialog import DetailCardDialog
from ui.all_maintenance_dialog import AllMaintenanceDialog
from ui.activity_dashboard import ActivityDashboard
from ui.equipment_analytics_dialog import EquipmentAnalyticsPage
from ui.login_dialog import LoginDialog
from ui.dialog_utils import ask_yes_cancel
from ui.styles import get_stylesheet
from excel_sync_manager import (
    import_manual_maintenance_from_excel,
    retry_failed_sync,
    sync_maintenance_to_excel,
)


class _ExcelSyncSignals(QObject):
    finished = Signal(object, bool, object)


class _ExcelSyncTask(QRunnable):
    def __init__(self, db_manager, folder_router, retry, notify_user, import_manual=False):
        super().__init__()
        self.setAutoDelete(False)
        self.db_manager = db_manager
        self.folder_router = folder_router
        self.retry = retry
        self.notify_user = notify_user
        self.import_manual = import_manual
        self.import_count = 0
        self.import_succeeded = False
        self.import_warning_count = 0
        self.audit_actor = (
            db_manager._audit_actor()
            if hasattr(db_manager, "_audit_actor")
            else None
        )
        self.signals = _ExcelSyncSignals()

    def run(self):
        try:
            import_count = 0
            import_warnings = []
            if self.import_manual:
                imported, import_count, import_warnings, import_message = import_manual_maintenance_from_excel(
                    self.db_manager,
                    folder_router=self.folder_router,
                    actor=self.audit_actor,
                )
                self.import_count = import_count
                self.import_succeeded = imported
                self.import_warning_count = len(import_warnings)
                if not imported:
                    status = "locked" if "заблокирован" in import_message.casefold() or "недоступен" in import_message.casefold() else "error"
                    if import_warnings:
                        import_message += "\n\nНе импортировано:\n" + "\n".join(import_warnings)
                    self.signals.finished.emit((False, 0, status, import_message), self.notify_user, self)
                    return

            sync_func = retry_failed_sync if self.retry else sync_maintenance_to_excel
            result = sync_func(self.db_manager, folder_router=self.folder_router)
            if self.import_manual:
                success, count, status, message = result
                message = f"Импортировано новых записей: {import_count}. {message}"
                if import_warnings:
                    message += "\n\nНе импортировано:\n" + "\n".join(import_warnings)
                    if success:
                        status = "warning"
                result = (success, count, status, message)
        except Exception as exc:
            result = (False, 0, "error", f"Ошибка фоновой синхронизации с Excel: {exc}")
        self.signals.finished.emit(result, self.notify_user, self)

TABLE_COLUMNS = [
    {"title": "Инв. №", "width": 80, "sortable": True},
    {"title": "Наименование станка", "width": 460, "sortable": True},
    {"title": "Цех", "width": 85, "sortable": True},
    {"title": "ЧПУ / Контроллер", "width": 150, "sortable": True},
    {"title": "IP-адрес", "width": 115, "sortable": True},
    {"title": "Статус", "width": 105, "sortable": True},
    {"title": "Действия", "width": 135, "sortable": False},
]

# Исходная сортировка: сначала по цехам (возр.), затем по инвентарному номеру (возр.)
DEFAULT_SORT_COLUMNS = [
    (2, Qt.SortOrder.AscendingOrder),  # Столбец 2: Цех
    (0, Qt.SortOrder.AscendingOrder),  # Столбец 0: Инв. №
]

SUPERSCRIPTS = {1: "¹", 2: "²", 3: "³", 4: "⁴", 5: "⁵", 6: "⁶"}

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Справочник промышленного оборудования — Поиск и Картотека станков")
        self.resize(1150, 720)
        self.setWindowState(Qt.WindowState.WindowMaximized)

        # Core Modules
        self.db_manager = DatabaseManager()
        self.folder_router = FolderRouter(self.db_manager.config.get("storage"))
        self._excel_sync_pool = QThreadPool(self)
        self._excel_sync_pool.setMaxThreadCount(1)
        self._excel_sync_tasks = []
        self._opening_equipment_card = False
        self._settings = QSettings("Industrial Systems", "Industrial Equipment Catalog")
        self._theme = self._settings.value("theme", "dark")
        self._sidebar_collapsed = self._settings.value("sidebar_collapsed", False, type=bool)
        self.maintenance_page = None
        self.audit_page = None
        self.analytics_page = None

        self.equipment_list = []
        self._sort_columns = list(DEFAULT_SORT_COLUMNS)
        self._sync_legacy_sort_attrs()
        
        # Apply Modern QSS Styling
        self.setStyleSheet(get_stylesheet(self._theme))
        
        self.init_ui()
        self.load_workshops()
        self.on_search() # Начальный поиск при запуске
        QTimer.singleShot(0, self.retry_excel_sync)

    def init_ui(self):
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        root_layout = QHBoxLayout(central_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("SidebarFrame")
        self.sidebar_layout = QVBoxLayout(self.sidebar)
        self.sidebar_layout.setContentsMargins(10, 12, 10, 12)
        self.sidebar_layout.setSpacing(8)

        brand_layout = QHBoxLayout()
        brand_layout.setSpacing(8)
        self.btn_sidebar_toggle = QPushButton("☰")
        self.btn_sidebar_toggle.setObjectName("SidebarToggle")
        self.btn_sidebar_toggle.setFixedSize(40, 40)
        self.btn_sidebar_toggle.setToolTip("Свернуть или развернуть меню")
        self.btn_sidebar_toggle.clicked.connect(self.toggle_sidebar)
        self.logo_label = QLabel("⚙")
        self.logo_label.setObjectName("SidebarLogo")
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_label.setFixedSize(36, 36)
        self.brand_label = QLabel("Каталог оборудования")
        self.brand_label.setObjectName("SidebarBrand")
        self.brand_label.setWordWrap(True)
        brand_layout.addWidget(self.btn_sidebar_toggle)
        brand_layout.addWidget(self.logo_label)
        brand_layout.addWidget(self.brand_label, 1)
        self.sidebar_layout.addLayout(brand_layout)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.btn_nav_catalog = self._create_nav_button("▦", "Каталог")
        self.btn_nav_catalog.setChecked(True)
        self.btn_nav_catalog.clicked.connect(self._navigate_to_catalog)
        self.btn_nav_maintenance = self._create_nav_button("🛠", "История обслуживания")
        self.btn_all_maint = self.btn_nav_maintenance
        self.btn_nav_maintenance.clicked.connect(self._navigate_to_maintenance)
        self.sidebar_layout.addWidget(self.btn_nav_catalog)
        self.sidebar_layout.addWidget(self.btn_nav_maintenance)
        self.btn_nav_analytics = self._create_nav_button("▥", "Аналитика оборудования")
        self.btn_nav_analytics.setVisible(False)
        self.btn_nav_analytics.clicked.connect(self.open_equipment_analytics)
        self.sidebar_layout.addWidget(self.btn_nav_analytics)
        self.btn_nav_audit = self._create_nav_button("▤", "Активность пользователей")
        self.btn_nav_audit.setVisible(False)
        self.btn_nav_audit.clicked.connect(self._navigate_to_audit)
        self.sidebar_layout.addWidget(self.btn_nav_audit)
        self.sidebar_layout.addStretch()

        self.btn_nav_settings = self._create_nav_button("⚙", "Настройки")
        self.btn_nav_settings.clicked.connect(self._navigate_to_settings)
        self.sidebar_layout.addWidget(self.btn_nav_settings)
        self.btn_theme = QPushButton()
        self.btn_theme.setObjectName("ThemeButton")
        self.btn_theme.clicked.connect(self.toggle_theme)
        self.sidebar_layout.addWidget(self.btn_theme)
        root_layout.addWidget(self.sidebar)

        content_widget = QWidget()
        root_layout.addWidget(content_widget, 1)
        main_layout = QVBoxLayout(content_widget)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(6)

        # ---------------- 1. COMPACT HEADER BAR ----------------
        header_frame = QFrame()
        header_frame.setObjectName("HeaderFrame")
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(10, 4, 10, 4)
        header_layout.setSpacing(8)

        header_layout.addStretch()

        # Database connection status pill
        self.db_status_pill = QLabel("Подключение: PostgreSQL")
        self.db_status_pill.setObjectName("StatusPillWork")
        self.db_status_pill.setFixedHeight(26)
        header_layout.addWidget(self.db_status_pill)

        self.btn_excel_sync = QPushButton("🔄 Синхронизация")
        self.btn_excel_sync.setObjectName("CardButton")
        self.btn_excel_sync.setFixedHeight(28)
        self.btn_excel_sync.setStyleSheet("font-size: 12px; padding: 4px 12px;")
        self.btn_excel_sync.setToolTip("Выгрузить несинхронизированные записи из PostgreSQL в Excel")
        self.btn_excel_sync.clicked.connect(self.on_excel_sync_clicked)
        header_layout.addWidget(self.btn_excel_sync)

        self.btn_add_machine = QPushButton("➕ Добавить станок")
        self.btn_add_machine.setObjectName("SearchButton")
        self.btn_add_machine.setFixedHeight(28)
        self.btn_add_machine.setStyleSheet("font-size: 12px; padding: 4px 12px;")
        self.btn_add_machine.setToolTip("Создать карточку нового станка (только для администратора)")
        self.btn_add_machine.clicked.connect(self.add_new_equipment)
        self.btn_add_machine.setVisible(False)
        header_layout.addWidget(self.btn_add_machine)

        # Role & User Status Pill
        self.auth_status_pill = QLabel("👁 Только чтение")
        self.auth_status_pill.setObjectName("StatusPillViewer")
        self.auth_status_pill.setFixedHeight(26)
        header_layout.addWidget(self.auth_status_pill)

        # Login / Logout Button
        self.btn_auth = QPushButton("🔑 Войти")
        self.btn_auth.setObjectName("AuthButton")
        self.btn_auth.setFixedHeight(28)
        self.btn_auth.setStyleSheet("font-size: 12px; padding: 4px 12px;")
        self.btn_auth.setToolTip("Войти как редактор или администратор для изменения базы данных")
        self.btn_auth.clicked.connect(self.on_auth_clicked)
        header_layout.addWidget(self.btn_auth)

        # Connect user state change
        self.db_manager.auth_manager.user_changed.connect(self.on_user_changed)

        main_layout.addWidget(header_frame)

        # ---------------- 2. COMPACT SEARCH FILTERS ROW ----------------
        self.content_stack = QStackedWidget()
        self.catalog_page = QWidget()
        catalog_layout = QVBoxLayout(self.catalog_page)
        catalog_layout.setContentsMargins(0, 0, 0, 0)
        catalog_layout.setSpacing(6)

        filter_frame = QFrame()
        filter_frame.setObjectName("FilterFrame")
        filter_layout = QHBoxLayout(filter_frame)
        filter_layout.setContentsMargins(6, 4, 6, 4)
        filter_layout.setSpacing(6)

        # Workshop Dropdown (Цех)
        ws_lbl = QLabel("Цех:")
        ws_lbl.setStyleSheet("font-size: 12px; font-weight: 600; color: #94A3B8;")
        self.ws_combo = QComboBox()
        self.ws_combo.addItem("— Все цеха —", 0)
        self.ws_combo.setFixedHeight(32)
        self.ws_combo.setMinimumWidth(120)
        filter_layout.addWidget(ws_lbl)
        filter_layout.addWidget(self.ws_combo, 2)

        # Machine Number / Inventory Number
        self.num_input = QLineEdit()
        self.num_input.setPlaceholderText("Инвентарный номер")
        self.num_input.setFixedHeight(32)
        self.num_input.setMinimumWidth(130)
        self.num_input.returnPressed.connect(self.on_search)
        filter_layout.addWidget(self.num_input, 2)

        # Machine Name / Model
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Название / Модель станка / ЧПУ / IP")
        self.name_input.setFixedHeight(32)
        self.name_input.setMinimumWidth(180)
        self.name_input.returnPressed.connect(self.on_search)
        filter_layout.addWidget(self.name_input, 3)

        # Action Buttons
        self.btn_search = QPushButton("🔍 Найти")
        self.btn_search.setObjectName("SearchButton")
        self.btn_search.setFixedHeight(32)
        self.btn_search.setStyleSheet("font-size: 12px; padding: 4px 14px;")
        self.btn_search.clicked.connect(self.on_search)
        filter_layout.addWidget(self.btn_search)

        self.btn_reset = QPushButton("🔄 Сброс")
        self.btn_reset.setObjectName("ResetButton")
        self.btn_reset.setFixedHeight(32)
        self.btn_reset.setStyleSheet("font-size: 12px; padding: 4px 12px;")
        self.btn_reset.clicked.connect(self.on_reset)
        filter_layout.addWidget(self.btn_reset)

        catalog_layout.addWidget(filter_frame)

        # ---------------- 3. HIGH-DENSITY RESULTS TABLE ----------------
        results_frame = QFrame()
        results_frame.setObjectName("ResultsFrame")
        results_layout = QVBoxLayout(results_frame)
        results_layout.setContentsMargins(6, 4, 6, 4)
        results_layout.setSpacing(4)

        # Summary Bar
        summary_layout = QHBoxLayout()
        summary_layout.setContentsMargins(4, 0, 4, 0)
        self.results_count_lbl = QLabel("Найдено оборудования: 0 шт.")
        self.results_count_lbl.setStyleSheet("font-size: 12px; font-weight: bold; color: #F8FAFC;")
        
        summary_hint = QLabel("💡 Двойной клик открывает карточку станка")
        summary_hint.setStyleSheet("font-size: 11px; color: #94A3B8; font-style: italic;")

        summary_layout.addWidget(self.results_count_lbl)
        summary_layout.addStretch()
        summary_layout.addWidget(summary_hint)
        results_layout.addLayout(summary_layout)

        # Table Widget
        self.table = QTableWidget()
        self.table.setObjectName("EquipmentTable")
        self.table.setColumnCount(len(TABLE_COLUMNS))

        tbl_font = QFont()
        tbl_font.setPointSize(9)
        self.table.setFont(tbl_font)

        self._update_header_labels()

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(50)
        header.setStretchLastSection(False)
        header.setHighlightSections(True)
        header.setDefaultSectionSize(100)

        for idx, col_info in enumerate(TABLE_COLUMNS):
            self.table.setColumnWidth(idx, col_info["width"])
            if not col_info["sortable"]:
                header.setSectionResizeMode(idx, QHeaderView.ResizeMode.Fixed)

        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        # High-density rows (26px) allows viewing 20-30 rows at once
        self.table.verticalHeader().setDefaultSectionSize(26)
        self.table.verticalHeader().setVisible(False)
        self.table.cellDoubleClicked.connect(self.on_table_double_clicked)
        header.sectionClicked.connect(self.on_header_clicked)
        header.setSortIndicatorShown(False)

        results_layout.addWidget(self.table)
        catalog_layout.addWidget(results_frame, 1)
        self.content_stack.addWidget(self.catalog_page)
        main_layout.addWidget(self.content_stack, 1)

        # ---------------- 4. STATUS BAR ----------------
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.update_status_bar("Готово к работе.")
        self._apply_sidebar_state()
        self._update_theme_button()

    def _create_nav_button(self, icon, label):
        button = QPushButton(f"{icon} {label}")
        button.setObjectName("SidebarNavButton")
        button.setCheckable(True)
        button.setMinimumHeight(42)
        button.setToolTip(label)
        self.nav_group.addButton(button)
        return button

    def _navigate_to_catalog(self):
        self.content_stack.setCurrentWidget(self.catalog_page)
        self.btn_nav_catalog.setChecked(True)

    def _navigate_to_maintenance(self):
        self.open_all_maintenance_dialog()

    def _navigate_to_audit(self):
        auth = getattr(self.db_manager, "auth_manager", None)
        if not auth or not auth.is_admin():
            return
        if self.audit_page is None:
            self.audit_page = ActivityDashboard(
                self.db_manager,
                self.content_stack,
                theme=self._theme,
            )
            self.audit_page.close_requested.connect(self._navigate_to_catalog)
            self.content_stack.addWidget(self.audit_page)
        else:
            self.audit_page.refresh_all()
        self.content_stack.setCurrentWidget(self.audit_page)
        self.btn_nav_audit.setChecked(True)

    def open_equipment_analytics(self):
        auth = getattr(self.db_manager, "auth_manager", None)
        if not auth or not auth.can_edit():
            return
        if self.analytics_page is None:
            self.analytics_page = EquipmentAnalyticsPage(
                self.db_manager,
                self.content_stack,
                theme=self._theme,
            )
            self.analytics_page.close_requested.connect(self._navigate_to_catalog)
            self.content_stack.addWidget(self.analytics_page)
        else:
            self.analytics_page.refresh_data()
        self.content_stack.setCurrentWidget(self.analytics_page)
        self.btn_nav_analytics.setChecked(True)

    def _navigate_to_settings(self):
        self.open_settings_dialog()
        self._navigate_to_catalog()

    def toggle_sidebar(self):
        self._sidebar_collapsed = not self._sidebar_collapsed
        self._settings.setValue("sidebar_collapsed", self._sidebar_collapsed)
        self._apply_sidebar_state()

    def _apply_sidebar_state(self):
        collapsed = self._sidebar_collapsed
        self.sidebar.setFixedWidth(68 if collapsed else 236)
        self.sidebar_layout.setContentsMargins(4 if collapsed else 10, 12, 4 if collapsed else 10, 12)
        self.btn_sidebar_toggle.setFixedSize(28 if collapsed else 40, 40)
        self.logo_label.setFixedSize(24 if collapsed else 36, 24 if collapsed else 36)
        self.brand_label.setVisible(not collapsed)
        for button, icon, label in (
            (self.btn_nav_catalog, "▦", "Каталог"),
            (self.btn_nav_maintenance, "🛠", "История обслуживания"),
            (self.btn_nav_analytics, "▥", "Аналитика оборудования"),
            (self.btn_nav_audit, "▤", "Активность пользователей"),
            (self.btn_nav_settings, "⚙", "Настройки"),
        ):
            button.setText(icon if collapsed else f"{icon} {label}")
            button.setToolTip(label if collapsed else "")
            button.setStyleSheet("text-align: center; padding: 8px 0;" if collapsed else "")
        self.btn_theme.setText(
            ("☀" if self._theme == "dark" else "☾")
            if collapsed
            else ("☀  Светлая тема" if self._theme == "dark" else "☾  Тёмная тема")
        )
        self.btn_theme.setStyleSheet(
            "text-align: center; padding: 8px 0;" if collapsed else ""
        )
        self.btn_theme.setToolTip(
            "Переключить на светлую тему" if self._theme == "dark" else "Переключить на тёмную тему"
        )

    def toggle_theme(self):
        self._theme = "light" if self._theme == "dark" else "dark"
        self._settings.setValue("theme", self._theme)
        self.setStyleSheet(get_stylesheet(self._theme))
        if self.audit_page is not None:
            self.audit_page.set_theme(self._theme)
        if self.analytics_page is not None:
            self.analytics_page.set_theme(self._theme)
        self._apply_sidebar_state()

    def _update_theme_button(self):
        self._apply_sidebar_state()

    def load_workshops(self):
        """Загрузка списка цехов из базы данных в ComboBox."""
        self.ws_combo.blockSignals(True)
        self.ws_combo.clear()
        self.ws_combo.addItem("— Все цеха —", 0)
        workshops = self.db_manager.get_workshops()
        for ws in workshops:
            self.ws_combo.addItem(f"{ws['name']}", ws['id'])
        self.ws_combo.blockSignals(False)

        status_ok, status_msg = self.db_manager.test_connection()
        if status_ok:
            self.db_status_pill.setText("Режим: PostgreSQL Online")
            self.db_status_pill.setObjectName("StatusPillWork")
        else:
            self.db_status_pill.setText("Режим: PostgreSQL (нет соединения)")
            self.db_status_pill.setObjectName("StatusPillMaint")
        self.db_status_pill.style().unpolish(self.db_status_pill)
        self.db_status_pill.style().polish(self.db_status_pill)

    def _sync_legacy_sort_attrs(self):
        if hasattr(self, '_sort_columns') and self._sort_columns:
            self._active_sort_column = self._sort_columns[0][0]
            self._active_sort_order = self._sort_columns[0][1]
        else:
            self._active_sort_column = None
            self._active_sort_order = Qt.SortOrder.AscendingOrder

    def _get_sort_description(self, verbose=False):
        sort_cols = getattr(self, '_sort_columns', DEFAULT_SORT_COLUMNS)
        if not sort_cols:
            return ""
        parts = []
        is_multi = len(sort_cols) > 1
        for rank, (col, order) in enumerate(sort_cols, 1):
            if col < len(TABLE_COLUMNS):
                title = TABLE_COLUMNS[col]["title"]
                arrow = "▲" if order == Qt.SortOrder.AscendingOrder else "▼"
                sup = SUPERSCRIPTS.get(rank, str(rank)) if is_multi else ""
                if verbose:
                    ord_name = "по возрастанию" if order == Qt.SortOrder.AscendingOrder else "по убыванию"
                    parts.append(f"«{title}» ({ord_name} {arrow}{sup})")
                else:
                    parts.append(f"«{title}» {arrow}{sup}")
        return " → ".join(parts)

    def on_search(self):
        ws_id = self.ws_combo.currentData()
        num_val = self.num_input.text().strip()
        name_val = self.name_input.text().strip()

        status_ok, status_msg = self.db_manager.test_connection()
        if not status_ok:
            self.equipment_list = []
            self.display_equipment([])
            self.update_status_bar(f"Нет соединения с PostgreSQL: {status_msg}")
            return

        self.equipment_list = self.db_manager.search_equipment(
            workshop_id=ws_id,
            machine_number=num_val,
            machine_name=name_val
        )

        self.display_equipment(self.equipment_list)
        
        # Обновление текста состояния
        search_desc = []
        if ws_id and ws_id != 0:
            search_desc.append(f"Цех: {self.ws_combo.currentText()}")
        if num_val:
            search_desc.append(f"№: '{num_val}'")
        if name_val:
            search_desc.append(f"Название: '{name_val}'")

        filt_str = ", ".join(search_desc) if search_desc else "Все записи"
        sort_desc = self._get_sort_description(verbose=True)
        sort_str = f" | Сортировка: {sort_desc}" if sort_desc else ""

        self.update_status_bar(f"Поиск завершен [{filt_str}]. Найдено: {len(self.equipment_list)} шт.{sort_str}")

    def _natural_sort_key(self, value):
        """Естественная сортировка для чисел, строк, IP-адресов и пустых значений."""
        if value is None:
            return (2, ())
        text = str(value).strip()
        if not text:
            return (2, ())
        chunks = []
        for part in re.split(r'(\d+)', text):
            if part.isdigit():
                chunks.append((0, int(part)))
            elif part:
                chunks.append((1, part.lower()))
        return (0, tuple(chunks))

    def _get_sort_value(self, eq, column):
        if column == 0:
            return self._natural_sort_key(eq.get('inventory_number'))
        if column == 1:
            return self._natural_sort_key(eq.get('name'))
        if column == 2:
            return self._natural_sort_key(eq.get('workshop_name') or eq.get('workshop_code'))
        if column == 3:
            return self._natural_sort_key(eq.get('controller') or eq.get('cnc_controller'))
        if column == 4:
            return self._natural_sort_key(eq.get('ip_address'))
        if column == 5:
            return self._natural_sort_key(eq.get('status'))
        return self._natural_sort_key("")

    def _sort_equipment_items(self, equipment_items, column=None):
        if column is None:
            sort_cols = getattr(self, '_sort_columns', DEFAULT_SORT_COLUMNS)
        elif isinstance(column, int):
            sort_cols = [(column, getattr(self, '_active_sort_order', Qt.SortOrder.AscendingOrder))]
        elif isinstance(column, (list, tuple)):
            sort_cols = column
        else:
            sort_cols = getattr(self, '_sort_columns', DEFAULT_SORT_COLUMNS)

        result = list(equipment_items)
        if not sort_cols:
            return result

        # Применяем стабильную сортировку в обратном порядке приоритета столбцов
        for col, order in reversed(sort_cols):
            if col < len(TABLE_COLUMNS) and TABLE_COLUMNS[col]["sortable"]:
                reverse = (order == Qt.SortOrder.DescendingOrder)
                result.sort(key=lambda eq: self._get_sort_value(eq, col), reverse=reverse)

        return result

    def _update_header_labels(self):
        """Обновляет заголовки таблицы с визуальными индикаторами направления сортировки."""
        sort_cols = getattr(self, '_sort_columns', DEFAULT_SORT_COLUMNS)
        col_rank_order = {}
        for rank, (col_idx, order) in enumerate(sort_cols, 1):
            col_rank_order[col_idx] = (rank, order)

        is_multi = len(sort_cols) > 1

        for idx, col_info in enumerate(TABLE_COLUMNS):
            base_title = col_info["title"]
            if col_info["sortable"]:
                if idx in col_rank_order:
                    rank, order = col_rank_order[idx]
                    arrow = "▲" if order == Qt.SortOrder.AscendingOrder else "▼"
                    sup = SUPERSCRIPTS.get(rank, str(rank)) if is_multi else ""
                    header_text = f"{base_title} {arrow}{sup}"
                    ord_text = 'по возрастанию' if order == Qt.SortOrder.AscendingOrder else 'по убыванию'
                    rank_text = f" (уровень {rank})" if is_multi else ""
                    tooltip = (
                        f"Столбец: «{base_title}»{rank_text}\n"
                        f"Активна сортировка {ord_text} {arrow}.\n"
                        f"Клик: сменить направление или сбросить к стандарту.\n"
                        f"Shift + клик: добавить/переключить в составной сортировке."
                    )
                else:
                    header_text = base_title
                    tooltip = (
                        f"Столбец: «{base_title}»\n"
                        f"Клик: сортировать по этому столбцу.\n"
                        f"Shift + клик: добавить к текущей сортировке."
                    )
            else:
                header_text = base_title
                tooltip = base_title

            item = self.table.horizontalHeaderItem(idx)
            if not item:
                item = QTableWidgetItem(header_text)
                self.table.setHorizontalHeaderItem(idx, item)
            else:
                item.setText(header_text)
            item.setToolTip(tooltip)

    def display_equipment(self, equipment_items):
        items_to_display = self._sort_equipment_items(equipment_items)
        self.table.setRowCount(0)

        sort_desc = self._get_sort_description(verbose=False)
        sort_info = f"  •  Сортировка: {sort_desc}" if sort_desc else ""

        self.results_count_lbl.setText(f"Найдено оборудования: {len(equipment_items)} шт.{sort_info}")

        self.results_count_lbl.setText(f"Найдено оборудования: {len(equipment_items)} шт.{sort_info}")

        for row_idx, eq in enumerate(items_to_display):
            self.table.insertRow(row_idx)

            # Columns
            inv_item = QTableWidgetItem(str(eq.get('inventory_number', '')))
            inv_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            inv_item.setData(Qt.ItemDataRole.UserRole, eq)

            name_item = QTableWidgetItem(str(eq.get('name', '')))
            ws_item = QTableWidgetItem(str(eq.get('workshop_name', eq.get('workshop_code', '-'))))
            ws_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            cnc_item = QTableWidgetItem(str(eq.get('cnc_controller', '-')))
            ip_item = QTableWidgetItem(str(eq.get('ip_address', '-')))
            ip_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            status = eq.get('status', 'В работе')
            status_item = QTableWidgetItem(status)
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            self.table.setItem(row_idx, 0, inv_item)
            self.table.setItem(row_idx, 1, name_item)
            self.table.setItem(row_idx, 2, ws_item)
            self.table.setItem(row_idx, 3, cnc_item)
            self.table.setItem(row_idx, 4, ip_item)
            self.table.setItem(row_idx, 5, status_item)

            # Action cell: 2 compact buttons (Folder, Card)
            action_widget = QWidget()
            action_layout = QHBoxLayout(action_widget)
            action_layout.setContentsMargins(2, 1, 2, 1)
            action_layout.setSpacing(4)

            btn_folder = QPushButton("📁")
            btn_folder.setObjectName("FolderButton")
            btn_folder.setToolTip("Открыть папку станка в Windows Explorer")
            btn_folder.setFixedSize(26, 20)
            btn_folder.setStyleSheet("font-size: 11px; padding: 0px;")
            btn_folder.clicked.connect(lambda checked=False, eq_data=eq: self.open_equipment_folder(eq_data))

            btn_card = QPushButton("🛈 Карточка")
            btn_card.setObjectName("CardButton")
            btn_card.setToolTip("Просмотреть подробную техническую карточку станка")
            btn_card.setFixedHeight(20)
            btn_card.setStyleSheet("font-size: 11px; padding: 1px 6px;")
            btn_card.clicked.connect(lambda checked=False, eq_data=eq: self.open_equipment_card(eq_data))

            action_layout.addWidget(btn_folder)
            action_layout.addWidget(btn_card)

            self.table.setCellWidget(row_idx, 6, action_widget)

    def _update_header_sort_state(self):
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(False)
        self._update_header_labels()

    def on_header_clicked(self, column):
        if column >= len(TABLE_COLUMNS) or not TABLE_COLUMNS[column]["sortable"]:
            return

        modifiers = QApplication.keyboardModifiers()
        is_multi = bool(modifiers & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier))

        if is_multi:
            # Мульти-сортировка с зажатым Shift или Ctrl
            existing_idx = None
            for i, (col, order) in enumerate(self._sort_columns):
                if col == column:
                    existing_idx = i
                    break

            if existing_idx is not None:
                cur_col, cur_order = self._sort_columns[existing_idx]
                if cur_order == Qt.SortOrder.AscendingOrder:
                    self._sort_columns[existing_idx] = (cur_col, Qt.SortOrder.DescendingOrder)
                else:
                    self._sort_columns.pop(existing_idx)
                    if not self._sort_columns:
                        self._sort_columns = list(DEFAULT_SORT_COLUMNS)
            else:
                self._sort_columns.append((column, Qt.SortOrder.AscendingOrder))
        else:
            # Одиночный клик без модификаторов
            if self._sort_columns and self._sort_columns[0][0] == column:
                cur_order = self._sort_columns[0][1]
                if cur_order == Qt.SortOrder.AscendingOrder:
                    self._sort_columns[0] = (column, Qt.SortOrder.DescendingOrder)
                else:
                    self._sort_columns = list(DEFAULT_SORT_COLUMNS)
            else:
                if column != 0:
                    self._sort_columns = [(column, Qt.SortOrder.AscendingOrder), (0, Qt.SortOrder.AscendingOrder)]
                else:
                    self._sort_columns = [(0, Qt.SortOrder.AscendingOrder)]

        self._sync_legacy_sort_attrs()
        self._update_header_sort_state()
        self.display_equipment(self.equipment_list)

    def on_reset(self):
        self.ws_combo.setCurrentIndex(0)
        self.num_input.clear()
        self.name_input.clear()
        self._sort_columns = list(DEFAULT_SORT_COLUMNS)
        self._sync_legacy_sort_attrs()
        self._update_header_sort_state()
        self.on_search()


    def on_table_double_clicked(self, row, column):
        if column == len(TABLE_COLUMNS) - 1:
            return

        item = self.table.item(row, 0)
        if item:
            eq_data = item.data(Qt.ItemDataRole.UserRole)
            if eq_data:
                self.open_equipment_card(eq_data)

    def open_equipment_folder(self, eq_data):
        found, path, msg = self.folder_router.resolve_equipment_folder(eq_data)
        if found:
            self.folder_router.open_folder_in_explorer(path)
            self.update_status_bar(f"Папка открыта в проводнике: {path}")
        else:
            from ui.folder_selection_helper import handle_missing_equipment_folder

            def on_updated(new_rel_path, selected_full_path):
                self.update_status_bar(f"Путь к папке станка обновлен в БД: {new_rel_path}")
                for item in self.equipment_list:
                    if item.get('id') == eq_data.get('id'):
                        item['folder_path'] = new_rel_path
                        item['sub_folder'] = new_rel_path
                        break

            handle_missing_equipment_folder(
                parent=self,
                eq_data=eq_data,
                db_manager=self.db_manager,
                folder_router=self.folder_router,
                on_updated_callback=on_updated
            )

    def open_equipment_card(self, eq_data):
        if self._opening_equipment_card:
            return

        self._opening_equipment_card = True
        try:
            dialog = DetailCardDialog(eq_data, self.db_manager, self.folder_router, self)
            if dialog.exec() == DetailCardDialog.DialogCode.Accepted:
                # Обновить результаты таблицы в случае изменений
                self.on_search()
        finally:
            self._opening_equipment_card = False

    def add_new_equipment(self):
        auth = getattr(self.db_manager, "auth_manager", None)
        if not auth or not auth.is_admin():
            QMessageBox.warning(
                self,
                "Доступ ограничен",
                "Добавлять новый станок может только пользователь с ролью администратора.",
            )
            return

        dialog = DetailCardDialog({}, self.db_manager, self.folder_router, self)
        if dialog.exec() == DetailCardDialog.DialogCode.Accepted:
            self.on_search()

    def open_settings_dialog(self):
        dialog = DBSettingsDialog(self.db_manager, self.folder_router, self)
        if dialog.exec() == DBSettingsDialog.DialogCode.Accepted:
            self.load_workshops()
            self.on_search()

    def on_auth_clicked(self):
        if self.db_manager.auth_manager.is_authenticated():
            if ask_yes_cancel(
                self,
                "Выход из системы",
                "Вы уверены, что хотите выйти из учётной записи и перейти в режим только для чтения?"
            ):
                audit_ok, audit_message = self.db_manager.auth_manager.logout()
                self.update_status_bar("Выполнен выход. Включен режим только для чтения.")
                if not audit_ok:
                    QMessageBox.warning(self, "Ошибка аудита", audit_message)
        else:
            dlg = LoginDialog(self.db_manager.auth_manager, self)
            if dlg.exec() == LoginDialog.DialogCode.Accepted:
                self.update_status_bar(f"Авторизован: {self.db_manager.auth_manager.get_display_name()}")

    def on_user_changed(self, user):
        auth = getattr(self.db_manager, "auth_manager", None)
        is_admin = bool(auth and auth.is_admin())
        can_edit = bool(auth and auth.can_edit())
        self.btn_add_machine.setVisible(is_admin)
        self.btn_nav_analytics.setVisible(can_edit)
        self.btn_nav_audit.setVisible(is_admin)
        if (
            not can_edit
            and self.analytics_page is not None
            and self.content_stack.currentWidget() is self.analytics_page
        ):
            self._navigate_to_catalog()
        if not is_admin and self.audit_page is not None and self.content_stack.currentWidget() is self.audit_page:
            self._navigate_to_catalog()

        if user:
            self.auth_status_pill.setText(f"👤 {self.db_manager.auth_manager.get_display_name()}")
            self.auth_status_pill.setObjectName("StatusPillUser")
            self.btn_auth.setText("🚪 Выйти")
            self.btn_auth.setObjectName("LogoutButton")
            self.btn_auth.setToolTip("Выйти из учётной записи (перейти в режим только для чтения)")
        else:
            self.auth_status_pill.setText("👁 Только чтение")
            self.auth_status_pill.setObjectName("StatusPillViewer")
            self.btn_auth.setText("🔑 Войти")
            self.btn_auth.setObjectName("AuthButton")
            self.btn_auth.setToolTip("Войти как редактор или администратор для изменения базы данных")

        self.auth_status_pill.style().unpolish(self.auth_status_pill)
        self.auth_status_pill.style().polish(self.auth_status_pill)
        self.btn_auth.style().unpolish(self.btn_auth)
        self.btn_auth.style().polish(self.btn_auth)

    def open_all_maintenance_dialog(self):
        if self.maintenance_page is None:
            self.maintenance_page = AllMaintenanceDialog(
                self.db_manager,
                self.folder_router,
                self.content_stack,
                embedded=True,
            )
            self.maintenance_page.close_requested.connect(self._navigate_to_catalog)
            self.content_stack.addWidget(self.maintenance_page)
        else:
            self.maintenance_page.on_search()

        self.content_stack.setCurrentWidget(self.maintenance_page)
        self.btn_nav_maintenance.setChecked(True)

    def on_excel_sync_clicked(self):
        auth = getattr(self.db_manager, "auth_manager", None)
        can_import = bool(auth and auth.can_edit())
        if not can_import:
            QMessageBox.warning(
                self,
                "Импорт из Excel",
                "Импорт новых строк доступен только пользователям с правами редактора или администратора. "
                "Выполняется только выгрузка из PostgreSQL.",
            )
        self.start_excel_sync(retry=True, notify_user=True, import_manual=can_import)

    def retry_excel_sync(self):
        """Автоматически повторяет выгрузку незавершенных изменений при запуске."""
        self.start_excel_sync(retry=True, notify_user=False)

    def start_excel_sync(self, retry=False, notify_user=False, import_manual=False):
        task = _ExcelSyncTask(self.db_manager, self.folder_router, retry, notify_user, import_manual)
        task.signals.finished.connect(self._on_excel_sync_finished)
        self._excel_sync_tasks.append(task)
        self._excel_sync_pool.start(task)

    def _on_excel_sync_finished(self, result, notify_user, task):
        if task in self._excel_sync_tasks:
            self._excel_sync_tasks.remove(task)

        success, count, status_code, message = result
        self.status_bar.showMessage(message, 15000)
        audit_errors = []
        if notify_user:
            if task.import_manual and not task.import_succeeded:
                imported, audit_message = self.db_manager.log_activity(
                    "excel_import",
                    f"Импорт из Excel: {task.import_count} записей",
                    object_type="maintenance",
                    new_values={"imported_count": task.import_count},
                    result="failure",
                    actor=task.audit_actor,
                )
                if not imported:
                    audit_errors.append(audit_message)
            export_result = "success" if success and status_code != "warning" else (
                "warning" if success else "failure"
            )
            exported, audit_message = self.db_manager.log_activity(
                "excel_export",
                f"Синхронизация с Excel: {count} записей. {message}",
                object_type="maintenance",
                new_values={"record_count": count},
                result=export_result,
                actor=task.audit_actor,
            )
            if not exported:
                audit_errors.append(audit_message)
        if audit_errors:
            error_message = "\n".join(audit_errors)
            self.status_bar.showMessage(f"{message} | {error_message}", 15000)
            if notify_user:
                QMessageBox.warning(self, "Ошибка аудита", error_message)
        if notify_user and status_code == "locked":
            QMessageBox.information(self, "Синхронизация Excel", message)
        elif notify_user and status_code == "warning":
            QMessageBox.warning(self, "Импорт из Excel завершен с предупреждениями", message)
        elif notify_user and not success:
            QMessageBox.warning(self, "Ошибка синхронизации Excel", message)

    def update_status_bar(self, message):
        base_path, storage_desc = self.folder_router.get_base_archive_path()
        self.status_bar.showMessage(f"{message}  |  Сетевой архив: {storage_desc} ({base_path})")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._adjust_name_column_width()

    def showEvent(self, event):
        super().showEvent(event)
        self._adjust_name_column_width()

    def _adjust_name_column_width(self):
        """Оптимизирует ширину столбца 'Наименование станка', занимая свободное пространство экрана."""
        if not hasattr(self, 'table'):
            return
        total_width = self.table.viewport().width()
        if total_width <= 0:
            return
        other_widths = sum(
            self.table.columnWidth(i)
            for i in range(self.table.columnCount())
            if i != 1
        )
        remaining = total_width - other_widths
        if remaining > TABLE_COLUMNS[1]["width"]:
            self.table.setColumnWidth(1, remaining)


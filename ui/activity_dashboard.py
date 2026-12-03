"""Administrator-only audit history, user statistics, and change review."""
import json

from PySide6.QtCharts import (
    QBarCategoryAxis,
    QBarSeries,
    QBarSet,
    QChart,
    QChartView,
    QHorizontalBarSeries,
    QPieSeries,
    QValueAxis,
)
from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QToolTip,
    QVBoxLayout,
    QWidget,
)


EVENT_LABELS = {
    "login": "Вход",
    "logout": "Выход",
    "equipment_create": "Добавление оборудования",
    "equipment_update": "Изменение оборудования",
    "maintenance_create": "Обслуживание",
    "maintenance_update": "Изменение обслуживания",
    "maintenance_delete": "Удаление обслуживания",
    "excel_import": "Импорт Excel",
    "excel_export": "Экспорт Excel",
    "document_add": "Добавление документа",
    "document_delete": "Удаление ссылки на документ",
    "backup_add": "Добавление резервной копии",
    "backup_update": "Изменение данных резервной копии",
    "backup_delete": "Удаление записи резервной копии",
}

RESULT_LABELS = {
    "success": "Успешно",
    "failure": "Ошибка",
    "warning": "С предупреждением",
}

FIELD_LABELS = {
    "inventory_number": "Инвентарный номер",
    "machine_name": "Название станка",
    "workshop_id": "ID цеха",
    "workshop_name": "Цех",
    "folder_path": "Путь к папке",
    "controller": "ЧПУ / контроллер",
    "status": "Статус",
    "commissioning_year": "Год ввода",
    "mac_address": "MAC-адрес",
    "ip_address": "IP-адрес",
    "screen": "Монитор",
    "processor": "Процессор",
    "ram": "ОЗУ",
    "rom": "Накопитель",
    "operating_system": "Операционная система",
    "antivirus": "Антивирус",
    "issue_task": "Неисправность / задача",
    "start_date": "Дата начала",
    "end_date": "Дата окончания",
    "work_performed": "Выполненные работы",
    "notes": "Примечание",
    "is_deleted": "Удалено",
}


class ActivityDashboard(QWidget):
    close_requested = Signal()

    def __init__(self, db_manager, parent=None, theme="dark"):
        super().__init__(parent)
        self.db_manager = db_manager
        self.theme = theme
        self._last_statistics = {}
        auth = getattr(db_manager, "auth_manager", None)
        if not auth or not auth.is_admin():
            raise PermissionError("Журнал активности доступен только администратору.")

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        title_row = QHBoxLayout()
        title = QLabel("Активность пользователей")
        title.setObjectName("AppTitle")
        self.btn_back = QPushButton("← Каталог")
        self.btn_back.setObjectName("ResetButton")
        self.btn_back.clicked.connect(self.close_requested.emit)
        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(self.btn_back)
        root.addLayout(title_row)

        self.status_label = QLabel("")
        self.status_label.setObjectName("AuditStatus")
        self.status_label.setWordWrap(True)
        root.addWidget(self.status_label)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_history_tab()
        self._build_statistics_tab()
        self._build_changes_tab()
        self._load_filter_options()
        self.refresh_all()

    @staticmethod
    def _new_date_edit():
        edit = QDateEdit()
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd.MM.yyyy")
        edit.setDate(QDate.currentDate())
        return edit

    @staticmethod
    def _date_value(edit):
        return edit.date().toString(Qt.DateFormat.ISODate)

    @staticmethod
    def _new_table(headers):
        table = QTableWidget()
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setStretchLastSection(True)
        return table

    @staticmethod
    def _add_filter_combo(layout, label, combo, row=None, column=None):
        label_widget = QLabel(label)
        if row is None:
            layout.addWidget(label_widget)
            layout.addWidget(combo)
            return
        layout.addWidget(label_widget, row, column * 2)
        layout.addWidget(combo, row, column * 2 + 1)

    @staticmethod
    def _add_date_filter(layout, label, edit, row=None, column=None):
        label_widget = QLabel(label)
        if row is None:
            layout.addWidget(label_widget)
            layout.addWidget(edit)
            return
        layout.addWidget(label_widget, row, column * 2)
        layout.addWidget(edit, row, column * 2 + 1)

    def _build_history_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        filters = QGridLayout()

        self.history_user = QComboBox()
        self.history_event = QComboBox()
        self.history_event.addItem("Все события", "")
        for event_type, label in EVENT_LABELS.items():
            self.history_event.addItem(label, event_type)
        self.history_workshop = QComboBox()
        self.history_inventory = QLineEdit()
        self.history_inventory.setPlaceholderText("Инвентарный номер")
        self.history_from = self._new_date_edit()
        self.history_from.setDate(QDate.currentDate().addDays(-30))
        self.history_to = self._new_date_edit()
        self.btn_history_search = QPushButton("Показать")
        self.btn_history_search.setObjectName("SearchButton")
        self.btn_history_search.clicked.connect(self.refresh_history)

        self._add_filter_combo(filters, "Пользователь", self.history_user, 0, 0)
        self._add_filter_combo(filters, "Событие", self.history_event, 0, 1)
        self._add_date_filter(filters, "С", self.history_from, 0, 2)
        self._add_date_filter(filters, "По", self.history_to, 0, 3)
        self._add_filter_combo(filters, "Цех", self.history_workshop, 1, 0)
        filters.addWidget(QLabel("Инв. №"), 1, 2)
        filters.addWidget(self.history_inventory, 1, 3, 1, 2)
        filters.addWidget(self.btn_history_search, 1, 5, 1, 2)
        layout.addLayout(filters)

        self.history_table = self._new_table(
            ["Дата и время", "Пользователь", "Событие", "Станок", "Описание", "Результат", "Компьютер", "Цех"]
        )
        self.history_table.itemSelectionChanged.connect(self._show_history_details)
        layout.addWidget(self.history_table, 3)

        self.history_details = QTextEdit()
        self.history_details.setReadOnly(True)
        self.history_details.setPlaceholderText("Выберите событие, чтобы посмотреть данные до и после изменения.")
        self.history_details.setMaximumHeight(150)
        layout.addWidget(self.history_details, 1)
        self.tabs.addTab(page, "История действий")

    def _build_statistics_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        filters = QHBoxLayout()
        self.stats_from = self._new_date_edit()
        self.stats_from.setDate(QDate.currentDate().addDays(-30))
        self.stats_to = self._new_date_edit()
        self.btn_stats_refresh = QPushButton("Обновить")
        self.btn_stats_refresh.setObjectName("SearchButton")
        self.btn_stats_refresh.clicked.connect(self.refresh_statistics)
        self._add_date_filter(filters, "С", self.stats_from)
        self._add_date_filter(filters, "По", self.stats_to)
        filters.addStretch()
        filters.addWidget(self.btn_stats_refresh)
        layout.addLayout(filters)

        metrics_frame = QFrame()
        metrics_layout = QGridLayout(metrics_frame)
        self.metric_labels = {}
        metric_titles = (
            ("operations", "Операций"),
            ("logins", "Успешных входов"),
            ("equipment_added", "Добавлено станков"),
            ("equipment_changed", "Изменено станков"),
            ("maintenance_added", "Записей обслуживания"),
            ("failures", "Ошибок операций"),
        )
        for index, (key, caption) in enumerate(metric_titles):
            metric = QLabel("0")
            metric.setObjectName("AppTitle")
            self.metric_labels[key] = metric
            metrics_layout.addWidget(QLabel(caption), 0, index)
            metrics_layout.addWidget(metric, 1, index)
        layout.addWidget(metrics_frame)

        self.statistics_tabs = QTabWidget()
        graphs_page = QWidget()
        graphs_layout = QGridLayout(graphs_page)
        self.daily_chart_view = self._new_chart_view()
        self.event_chart_view = self._new_chart_view()
        self.event_chart_container = QWidget()
        event_chart_layout = QHBoxLayout(self.event_chart_container)
        event_chart_layout.setContentsMargins(0, 0, 0, 0)
        event_chart_layout.setSpacing(6)
        event_chart_layout.addWidget(self.event_chart_view, 3)

        self.event_legend_scroll = QScrollArea()
        self.event_legend_scroll.setWidgetResizable(True)
        self.event_legend_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.event_legend_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.event_legend_scroll.setMinimumWidth(175)
        self.event_legend_scroll.setMaximumWidth(250)
        self.event_legend_list = QWidget()
        self.event_legend_layout = QVBoxLayout(self.event_legend_list)
        self.event_legend_layout.setContentsMargins(4, 4, 4, 4)
        self.event_legend_layout.setSpacing(6)
        self.event_legend_scroll.setWidget(self.event_legend_list)
        event_chart_layout.addWidget(self.event_legend_scroll, 2)

        self.user_chart_view = self._new_chart_view()
        graphs_layout.addWidget(self.daily_chart_view, 0, 0)
        graphs_layout.addWidget(self.event_chart_container, 0, 1)
        graphs_layout.addWidget(self.user_chart_view, 1, 0, 1, 2)
        graphs_layout.setColumnStretch(0, 1)
        graphs_layout.setColumnStretch(1, 1)
        graphs_layout.setRowStretch(0, 1)
        graphs_layout.setRowStretch(1, 1)
        self.statistics_tabs.addTab(graphs_page, "Графики")

        self.user_stats_table = self._new_table(
            ["Пользователь", "Операций", "Входов", "Добавлено", "Изменено", "Обслуживание"]
        )
        self.event_stats_table = self._new_table(["Событие", "Результат", "Количество"])
        self.day_stats_table = self._new_table(["День", "Операций"])
        self.month_stats_table = self._new_table(["Месяц", "Операций"])
        self.statistics_tabs.addTab(self.user_stats_table, "Пользователи")
        self.statistics_tabs.addTab(self.event_stats_table, "Типы событий")
        self.statistics_tabs.addTab(self.day_stats_table, "По дням")
        self.statistics_tabs.addTab(self.month_stats_table, "По месяцам")
        layout.addWidget(self.statistics_tabs, 1)
        self.tabs.addTab(page, "Статистика пользователей")

    @staticmethod
    def _new_chart_view():
        view = QChartView(QChart())
        view.setRenderHint(QPainter.RenderHint.Antialiasing)
        view.setMinimumHeight(190)
        view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        view.setStyleSheet("background: transparent; border: none;")
        return view

    def set_theme(self, theme):
        if theme not in ("dark", "light") or self.theme == theme:
            return
        self.theme = theme
        self._render_statistics_charts(self._last_statistics)

    def _set_event_legend(self, entries, accents):
        while self.event_legend_layout.count():
            item = self.event_legend_layout.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        for index, (label, count) in enumerate(entries):
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(6)

            swatch = QLabel()
            swatch.setFixedSize(12, 12)
            swatch.setStyleSheet(
                f"background-color: {accents[index % len(accents)]}; border-radius: 2px;"
            )
            description = QLabel(f"{label}: {count}")
            description.setWordWrap(True)
            description.setToolTip(f"{label}: {count}")
            row_layout.addWidget(swatch, 0, Qt.AlignmentFlag.AlignTop)
            row_layout.addWidget(description, 1)
            self.event_legend_layout.addWidget(row)

        self.event_legend_layout.addStretch(1)
        self.event_legend_scroll.setVisible(bool(entries))

    def _on_event_slice_hover(self, pie_slice, hovered, label, count, total):
        pie_slice.setExploded(hovered)
        if hovered:
            percentage = count * 100 / total if total else 0
            QToolTip.showText(
                QCursor.pos(),
                f"{label}\nОпераций: {count} ({percentage:.1f}%)",
                self.event_chart_view,
            )
        else:
            QToolTip.hideText()

    def _new_chart(self, title, show_legend=False):
        if self.theme == "light":
            background, text, grid = "#FFFFFF", "#334155", "#CBD5E1"
            accents = ("#0284C7", "#059669", "#D97706", "#DC2626", "#7C3AED", "#DB2777")
        else:
            background, text, grid = "#1E293B", "#CBD5E1", "#475569"
            accents = ("#38BDF8", "#34D399", "#FBBF24", "#F87171", "#A78BFA", "#FB7185")

        chart = QChart()
        chart.setTitle(title)
        chart.setAnimationOptions(QChart.AnimationOption.SeriesAnimations)
        chart.setBackgroundVisible(True)
        chart.setBackgroundBrush(QBrush(QColor(background)))
        chart.setPlotAreaBackgroundVisible(True)
        chart.setPlotAreaBackgroundBrush(QBrush(QColor(background)))
        chart.setTitleBrush(QBrush(QColor(text)))
        chart.legend().setVisible(show_legend)
        chart.legend().setLabelColor(QColor(text))
        return chart, text, grid, accents

    @staticmethod
    def _period_label(value):
        if hasattr(value, "strftime"):
            return value.strftime("%d.%m")
        value = str(value or "")
        if len(value) >= 10 and value[4] == "-" and value[7] == "-":
            return f"{value[8:10]}.{value[5:7]}"
        return value

    @staticmethod
    def _attach_value_axis(chart, series, alignment, maximum, text, grid):
        axis = QValueAxis()
        axis.setRange(0, max(1, maximum))
        axis.setLabelFormat("%.0f")
        axis.setLabelsColor(QColor(text))
        axis.setGridLineColor(QColor(grid))
        axis.applyNiceNumbers()
        chart.addAxis(axis, alignment)
        series.attachAxis(axis)

    def _render_statistics_charts(self, stats):
        chart, text, grid, accents = self._new_chart("Операции по дням (последние 14 дней)")
        day_rows = sorted(stats.get("by_day", []), key=lambda row: str(row.get("period", "")))[-14:]
        if day_rows:
            values = [int(row.get("operations", 0) or 0) for row in day_rows]
            bar_set = QBarSet("Операции")
            bar_set.append(values)
            bar_set.setColor(QColor(accents[0]))
            series = QBarSeries()
            series.append(bar_set)
            chart.addSeries(series)

            categories = [self._period_label(row.get("period")) for row in day_rows]
            axis_x = QBarCategoryAxis()
            axis_x.append(categories)
            axis_x.setLabelsColor(QColor(text))
            axis_x.setLabelsAngle(-45)
            chart.addAxis(axis_x, Qt.AlignmentFlag.AlignBottom)
            series.attachAxis(axis_x)
            self._attach_value_axis(
                chart,
                series,
                Qt.AlignmentFlag.AlignLeft,
                max(values),
                text,
                grid,
            )
        else:
            chart.setTitle("Операции по дням — нет данных")
        self.daily_chart_view.setChart(chart)

        chart, text, grid, accents = self._new_chart("Распределение операций по типам")
        event_counts = {}
        for row in stats.get("by_event", []):
            event_type = row.get("event_type")
            if event_type:
                event_counts[event_type] = event_counts.get(event_type, 0) + int(row.get("operations", 0) or 0)
        if event_counts:
            sorted_events = sorted(event_counts.items(), key=lambda item: item[1], reverse=True)
            pie = QPieSeries()
            pie.setHoleSize(0.48)
            total_operations = sum(count for _, count in sorted_events)
            legend_entries = []
            for index, (event_type, count) in enumerate(sorted_events):
                label = self._event_label(event_type)
                pie_slice = pie.append(label, count)
                pie_slice.setBrush(QColor(accents[index % len(accents)]))
                pie_slice.hovered.connect(
                    lambda hovered, slice_item=pie_slice, event_label=label, event_count=count:
                    self._on_event_slice_hover(
                        slice_item, hovered, event_label, event_count, total_operations
                    )
                )
                legend_entries.append((label, count))
            chart.addSeries(pie)
            self._set_event_legend(legend_entries, accents)
        else:
            chart.setTitle("Распределение операций по типам — нет данных")
            self._set_event_legend([], accents)
        self.event_chart_view.setChart(chart)

        chart, text, grid, accents = self._new_chart("Самые активные пользователи")
        user_rows = sorted(
            stats.get("by_user", []),
            key=lambda row: int(row.get("operations", 0) or 0),
            reverse=True,
        )[:8]
        if user_rows:
            values = [int(row.get("operations", 0) or 0) for row in reversed(user_rows)]
            labels = [
                str(row.get("display_name") or row.get("username") or "—")[:24]
                for row in reversed(user_rows)
            ]
            bar_set = QBarSet("Операции")
            bar_set.append(values)
            bar_set.setColor(QColor(accents[1]))
            series = QHorizontalBarSeries()
            series.setBarWidth(0.7)
            series.append(bar_set)
            chart.addSeries(series)

            axis_y = QBarCategoryAxis()
            axis_y.append(labels)
            axis_y.setLabelsColor(QColor(text))
            chart.addAxis(axis_y, Qt.AlignmentFlag.AlignLeft)
            series.attachAxis(axis_y)
            self._attach_value_axis(
                chart,
                series,
                Qt.AlignmentFlag.AlignBottom,
                max(values),
                text,
                grid,
            )
        else:
            chart.setTitle("Самые активные пользователи — нет данных")
        self.user_chart_view.setChart(chart)

    def _build_changes_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        filters = QGridLayout()
        self.changes_user = QComboBox()
        self.changes_workshop = QComboBox()
        self.changes_inventory = QLineEdit()
        self.changes_inventory.setPlaceholderText("Инвентарный номер")
        self.changes_from = self._new_date_edit()
        self.changes_from.setDate(QDate.currentDate().addDays(-30))
        self.changes_to = self._new_date_edit()
        self.btn_changes_search = QPushButton("Показать")
        self.btn_changes_search.setObjectName("SearchButton")
        self.btn_changes_search.clicked.connect(self.refresh_changes)

        self._add_filter_combo(filters, "Пользователь", self.changes_user, 0, 0)
        self._add_date_filter(filters, "С", self.changes_from, 0, 1)
        self._add_date_filter(filters, "По", self.changes_to, 0, 2)
        self._add_filter_combo(filters, "Цех", self.changes_workshop, 1, 0)
        filters.addWidget(QLabel("Инв. №"), 1, 2)
        filters.addWidget(self.changes_inventory, 1, 3, 1, 2)
        filters.addWidget(self.btn_changes_search, 1, 5, 1, 2)
        layout.addLayout(filters)
        self.changes_table = self._new_table(
            ["Дата и время", "Пользователь", "Инв. №", "Оборудование", "Параметр", "Было", "Стало", "Результат"]
        )
        layout.addWidget(self.changes_table, 1)
        self.tabs.addTab(page, "Контроль изменений")

    def _load_filter_options(self):
        for combo in (self.history_user, self.changes_user):
            combo.clear()
            combo.addItem("Все пользователи", "")
        for combo in (self.history_workshop, self.changes_workshop):
            combo.clear()
            combo.addItem("Все цеха", "")
        try:
            for user in self.db_manager.get_audit_users():
                label = user.get("display_name") or user.get("username")
                for combo in (self.history_user, self.changes_user):
                    combo.addItem(label, user.get("username"))
            for workshop in self.db_manager.get_workshops():
                for combo in (self.history_workshop, self.changes_workshop):
                    combo.addItem(workshop["name"], workshop["id"])
        except (PermissionError, RuntimeError) as exc:
            self.status_label.setText(str(exc))

    def _history_filters(self):
        return {
            "username": self.history_user.currentData(),
            "event_type": self.history_event.currentData(),
            "workshop_id": self.history_workshop.currentData(),
            "inventory_number": self.history_inventory.text().strip(),
            "date_from": self._date_value(self.history_from),
            "date_to": self._date_value(self.history_to),
        }

    def _changes_filters(self):
        return {
            "username": self.changes_user.currentData(),
            "workshop_id": self.changes_workshop.currentData(),
            "inventory_number": self.changes_inventory.text().strip(),
            "date_from": self._date_value(self.changes_from),
            "date_to": self._date_value(self.changes_to),
        }

    @staticmethod
    def _format_value(value):
        if value is None or value == "":
            return "—"
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d %H:%M:%S") if hasattr(value, "hour") else value.strftime("%Y-%m-%d")
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False, default=str)
        return str(value)

    @staticmethod
    def _event_label(event_type):
        return EVENT_LABELS.get(event_type, event_type or "—")

    @staticmethod
    def _result_label(result):
        return RESULT_LABELS.get(result, result or "—")

    @staticmethod
    def _fill_table(table, rows):
        table.setRowCount(len(rows))
        for row_index, values in enumerate(rows):
            for column_index, value in enumerate(values):
                table.setItem(row_index, column_index, QTableWidgetItem(str(value)))
        table.resizeColumnsToContents()

    def _show_error(self, message):
        self.status_label.setText(message)

    def refresh_all(self):
        self._load_filter_options()
        self.refresh_history()
        self.refresh_statistics()
        self.refresh_changes()

    def refresh_history(self):
        try:
            records = self.db_manager.get_audit_history(**self._history_filters())
        except (PermissionError, RuntimeError) as exc:
            self.history_table.setRowCount(0)
            self._show_error(str(exc))
            return

        values = []
        for record in records:
            values.append(
                (
                    self._format_value(record.get("occurred_at")),
                    record.get("display_name") or record.get("username") or "—",
                    self._event_label(record.get("event_type")),
                    record.get("object_name") or record.get("inventory_number") or "—",
                    record.get("description") or "—",
                    self._result_label(record.get("result")),
                    record.get("computer_name") or "—",
                    record.get("workshop_name") or "—",
                )
            )
        self._fill_table(self.history_table, values)
        for index, record in enumerate(records):
            first_item = self.history_table.item(index, 0)
            if first_item:
                first_item.setData(Qt.ItemDataRole.UserRole, record)
        self._show_error(f"Событий: {len(records)}")

    def _show_history_details(self):
        selected = self.history_table.selectedItems()
        if not selected:
            self.history_details.clear()
            return
        record = self.history_table.item(selected[0].row(), 0).data(Qt.ItemDataRole.UserRole)
        details = {
            "Описание": record.get("description"),
            "Объект": record.get("object_name"),
            "Инвентарный номер": record.get("inventory_number"),
            "Старые значения": record.get("old_values"),
            "Новые значения": record.get("new_values"),
        }
        self.history_details.setPlainText(json.dumps(details, ensure_ascii=False, indent=2, default=str))

    def refresh_statistics(self):
        try:
            stats = self.db_manager.get_audit_statistics(
                self._date_value(self.stats_from),
                self._date_value(self.stats_to),
            )
        except (PermissionError, RuntimeError) as exc:
            self._last_statistics = {}
            self._render_statistics_charts(self._last_statistics)
            self._show_error(str(exc))
            return

        self._last_statistics = stats
        summary = stats["summary"]
        for key, label in self.metric_labels.items():
            label.setText(str(summary.get(key, 0)))

        self._fill_table(
            self.user_stats_table,
            [
                (
                    row.get("display_name") or row.get("username"),
                    row.get("operations", 0),
                    row.get("logins", 0),
                    row.get("equipment_added", 0),
                    row.get("equipment_changed", 0),
                    row.get("maintenance_added", 0),
                )
                for row in stats["by_user"]
            ],
        )
        self._fill_table(
            self.event_stats_table,
            [
                (
                    self._event_label(row.get("event_type")),
                    self._result_label(row.get("result")),
                    row.get("operations", 0),
                )
                for row in stats["by_event"]
            ],
        )
        self._fill_table(
            self.day_stats_table,
            [(self._format_value(row.get("period")), row.get("operations", 0)) for row in stats["by_day"]],
        )
        self._fill_table(
            self.month_stats_table,
            [(self._format_value(row.get("period")), row.get("operations", 0)) for row in stats["by_month"]],
        )
        self._render_statistics_charts(stats)
        self._show_error("Статистика обновлена")

    def refresh_changes(self):
        try:
            records = self.db_manager.get_audit_changes(**self._changes_filters())
        except (PermissionError, RuntimeError) as exc:
            self.changes_table.setRowCount(0)
            self._show_error(str(exc))
            return

        rows = []
        for record in records:
            old_values = record.get("old_values") or {}
            new_values = record.get("new_values") or {}
            if not isinstance(old_values, dict):
                old_values = {}
            if not isinstance(new_values, dict):
                new_values = {}
            for field in sorted(set(old_values) | set(new_values)):
                old_value = old_values.get(field)
                new_value = new_values.get(field)
                if old_value == new_value:
                    continue
                rows.append(
                    (
                        self._format_value(record.get("occurred_at")),
                        record.get("display_name") or record.get("username") or "—",
                        record.get("inventory_number") or "—",
                        record.get("object_name") or "—",
                        FIELD_LABELS.get(field, field),
                        self._format_value(old_value),
                        self._format_value(new_value),
                        self._result_label(record.get("result")),
                    )
                )
        self._fill_table(self.changes_table, rows)
        self._show_error(f"Изменений параметров: {len(rows)}")

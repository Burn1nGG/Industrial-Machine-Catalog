"""Equipment reliability and maintenance analytics for editors and admins."""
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
from PySide6.QtGui import QBrush, QColor, QCursor, QFont, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDateEdit,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)


class EquipmentAnalyticsPage(QWidget):
    close_requested = Signal()

    def __init__(self, db_manager, parent=None, theme="dark"):
        super().__init__(parent)
        self.db_manager = db_manager
        self.theme = theme
        self._data = {}
        auth = getattr(db_manager, "auth_manager", None)
        if not auth or not auth.can_edit():
            raise PermissionError("Аналитика оборудования доступна редакторам и администраторам.")

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        title_row = QHBoxLayout()
        title = QLabel("Аналитика оборудования")
        title.setObjectName("AppTitle")
        self.status_label = QLabel("")
        self.btn_refresh = QPushButton("Обновить")
        self.btn_refresh.setObjectName("SearchButton")
        self.btn_back = QPushButton("← Каталог")
        self.btn_back.setObjectName("ResetButton")
        self.btn_refresh.clicked.connect(self.refresh_data)
        self.btn_back.clicked.connect(self.close_requested.emit)
        title_row.addWidget(title)
        title_row.addStretch()
        title_row.addWidget(self.btn_refresh)
        title_row.addWidget(self.btn_back)
        root.addLayout(title_row)

        filters = QHBoxLayout()
        self.date_from = self._new_date_edit()
        self.date_from.setDate(QDate.currentDate().addDays(-30))
        self.date_to = self._new_date_edit()
        self.date_from.setToolTip("Период применяется к записям по дате начала обслуживания.")
        self.date_to.setToolTip("Период применяется к записям по дате начала обслуживания.")
        filters.addWidget(QLabel("Период с"))
        filters.addWidget(self.date_from)
        filters.addWidget(QLabel("по"))
        filters.addWidget(self.date_to)
        filters.addStretch()
        self.status_label.setObjectName("AuditStatus")
        filters.addWidget(self.status_label)
        root.addLayout(filters)

        self.metric_labels = {}
        metrics_layout = QGridLayout()
        metric_titles = (
            ("total_equipment", "Всего оборудования"),
            ("fault_count", "Неисправности / задачи"),
            ("current_repairs", "На ремонте / обслуживании"),
            ("maintenance_count", "Обслуживания за период"),
            ("total_downtime_days", "Оценка простоя, календарные дни"),
            ("avg_downtime_days", "Средний простой, календарные дни"),
        )
        for index, (key, caption) in enumerate(metric_titles):
            card = QWidget()
            card.setObjectName("AnalyticsMetricCard")
            card_layout = QVBoxLayout(card)
            card_layout.setContentsMargins(12, 8, 12, 8)
            caption_label = QLabel(caption)
            value_label = QLabel("0")
            value_label.setObjectName("AppTitle")
            card_layout.addWidget(caption_label)
            card_layout.addWidget(value_label)
            value_label.setToolTip(
                {
                    "fault_count": "Количество записей за период с заполненным полем «Неисправность / задача».",
                    "current_repairs": (
                        "Станки со статусом «ремонт» / «обслуживание» или с незакрытой записью."
                    ),
                    "maintenance_count": "Количество всех записей обслуживания за выбранный период.",
                    "total_downtime_days": (
                        "Календарные дни по датам начала и окончания записи; незакрытая запись считается до текущего момента."
                    ),
                    "avg_downtime_days": (
                        "Средняя длительность таких записей в календарных днях, не в рабочих часах."
                    ),
                }.get(key, "")
            )
            self.metric_labels[key] = value_label
            metrics_layout.addWidget(card, index // 3, index % 3)
        root.addLayout(metrics_layout)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)
        self._build_charts_tab()
        self._build_details_tab()
        self.refresh_data()

    @staticmethod
    def _new_date_edit():
        edit = QDateEdit()
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd.MM.yyyy")
        edit.setDate(QDate.currentDate())
        return edit

    @staticmethod
    def _new_chart_view():
        view = QChartView(QChart())
        view.setRenderHint(QPainter.RenderHint.Antialiasing)
        view.setMinimumHeight(210)
        view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        view.setStyleSheet("background: transparent; border: none;")
        return view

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

    def _build_charts_tab(self):
        page = QWidget()
        layout = QGridLayout(page)
        self.period_chart_view = self._new_chart_view()
        self.machine_chart_view = self._new_chart_view()
        self.issue_chart_view = self._new_chart_view()
        self.workshop_chart_view = self._new_chart_view()
        layout.addWidget(self.period_chart_view, 0, 0)
        layout.addWidget(self.machine_chart_view, 0, 1)
        layout.addWidget(self.issue_chart_view, 1, 0)
        layout.addWidget(self.workshop_chart_view, 1, 1)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 1)
        layout.setRowStretch(0, 1)
        layout.setRowStretch(1, 1)
        self.tabs.addTab(page, "Графики")

    def _build_details_tab(self):
        page = QWidget()
        layout = QHBoxLayout(page)
        machines_panel = QVBoxLayout()
        machines_panel.addWidget(QLabel("Рейтинг проблемного оборудования"))
        self.machine_table = self._new_table(
            ["№", "Инв. №", "Станок", "Цех", "Неисправности", "Простой, дн."]
        )
        machines_panel.addWidget(self.machine_table)
        workshops_panel = QVBoxLayout()
        workshops_panel.addWidget(QLabel("Сравнение по цехам"))
        self.workshop_table = self._new_table(
            ["Цех", "Станков", "Неисправности", "На станок", "Простой, дн."]
        )
        workshops_panel.addWidget(self.workshop_table)
        layout.addLayout(machines_panel, 3)
        layout.addLayout(workshops_panel, 2)
        self.tabs.addTab(page, "Рейтинг и цеха")

    def set_theme(self, theme):
        if theme not in ("dark", "light") or self.theme == theme:
            return
        self.theme = theme
        self._render_charts(self._data)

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
    def _format_days(value):
        return f"{float(value or 0):.1f}"

    @staticmethod
    def _period_label(value, granularity):
        if hasattr(value, "strftime"):
            formats = {
                "day": "%d.%m",
                "week": "Нед. %d.%m",
                "month": "%m.%Y",
                "year": "%Y",
            }
            return value.strftime(formats[granularity])
        text = str(value or "")
        if len(text) < 10:
            return text
        if granularity == "day":
            return f"{text[8:10]}.{text[5:7]}"
        if granularity == "week":
            return f"Нед. {text[8:10]}.{text[5:7]}"
        if granularity == "year":
            return text[:4]
        return f"{text[5:7]}.{text[:4]}"

    @staticmethod
    def _period_key(value):
        if hasattr(value, "strftime"):
            return value.strftime("%Y-%m-%d")
        return str(value or "")[:10]

    def _complete_period_rows(self, rows, granularity):
        by_period = {
            self._period_key(row.get("period")): row
            for row in rows
        }
        start = self.date_from.date()
        end = self.date_to.date()
        if granularity == "week":
            start = start.addDays(1 - start.dayOfWeek())
            step = 7
        elif granularity == "month":
            start = start.addDays(1 - start.day())
            step = None
        elif granularity == "year":
            start = start.addMonths(1 - start.month()).addDays(1 - start.day())
            step = None
        else:
            step = 1

        completed = []
        current = start
        while current <= end:
            key = current.toString("yyyy-MM-dd")
            row = by_period.get(key, {})
            completed.append(
                {
                    "period": key,
                    "maintenance_count": int(row.get("maintenance_count", 0) or 0),
                    "fault_count": int(row.get("fault_count", 0) or 0),
                }
            )
            if granularity == "month":
                current = current.addMonths(1)
            elif granularity == "year":
                current = current.addYears(1)
            else:
                current = current.addDays(step)
        return completed

    @staticmethod
    def _short_label(text, max_length):
        text = str(text or "").strip()
        if len(text) <= max_length:
            return text
        return f"{text[:max_length - 1].rstrip()}…"

    @staticmethod
    def _fill_table(table, rows):
        table.setRowCount(len(rows))
        for row_idx, values in enumerate(rows):
            for col_idx, value in enumerate(values):
                table.setItem(row_idx, col_idx, QTableWidgetItem(str(value)))
        table.resizeColumnsToContents()

    def _attach_value_axis(self, chart, series, alignment, maximum, text, grid):
        axis = QValueAxis()
        axis.setRange(0, max(1, maximum))
        axis.setLabelFormat("%.0f")
        axis.setLabelsColor(QColor(text))
        axis.setLabelsFont(QFont("Segoe UI", 8))
        axis.setGridLineColor(QColor(grid))
        axis.applyNiceNumbers()
        chart.addAxis(axis, alignment)
        series.attachAxis(axis)

    @staticmethod
    def _connect_bar_tooltips(bar_set, labels, values, chart_view, value_label):
        def show_tooltip(hovered, index):
            if not hovered or index < 0 or index >= len(labels):
                QToolTip.hideText()
                return
            QToolTip.showText(
                QCursor.pos(),
                f"{labels[index]}\n{value_label}: {values[index]}",
                chart_view,
            )

        bar_set.hovered.connect(show_tooltip)

    @staticmethod
    def _connect_pie_tooltip(pie_slice, chart_view, full_text, value):
        def show_tooltip(hovered):
            if hovered:
                QToolTip.showText(QCursor.pos(), f"{full_text}: {value}", chart_view)
            else:
                QToolTip.hideText()

        pie_slice.hovered.connect(show_tooltip)

    def _render_charts(self, data):
        granularity = self._current_period_granularity()
        period_names = {
            "day": "дням",
            "week": "неделям",
            "month": "месяцам",
            "year": "годам",
        }
        chart, text, grid, accents = self._new_chart(
            f"Обслуживания и неисправности по {period_names[granularity]}"
        )
        periods = self._complete_period_rows(data.get("by_period", []), granularity)
        if periods:
            full_categories = [self._period_label(row.get("period"), granularity) for row in periods]
            categories = [self._short_label(label, 12) for label in full_categories]
            maintenance_values = [int(row.get("maintenance_count", 0) or 0) for row in periods]
            fault_values = [int(row.get("fault_count", 0) or 0) for row in periods]
            maintenance = QBarSet("Обслуживания")
            maintenance.append(maintenance_values)
            maintenance.setColor(QColor(accents[0]))
            faults = QBarSet("Неисправности")
            faults.append(fault_values)
            faults.setColor(QColor(accents[2]))
            series = QBarSeries()
            series.append(maintenance)
            series.append(faults)
            chart.addSeries(series)
            axis_x = QBarCategoryAxis()
            axis_x.append(categories)
            axis_x.setLabelsColor(QColor(text))
            axis_x.setLabelsFont(QFont("Segoe UI", 8))
            axis_x.setLabelsAngle(-45 if len(categories) > 8 else 0)
            chart.addAxis(axis_x, Qt.AlignmentFlag.AlignBottom)
            series.attachAxis(axis_x)
            self._connect_bar_tooltips(
                maintenance,
                full_categories,
                maintenance_values,
                self.period_chart_view,
                "Обслуживания",
            )
            self._connect_bar_tooltips(
                faults,
                full_categories,
                fault_values,
                self.period_chart_view,
                "Неисправности",
            )
            self._attach_value_axis(
                chart,
                series,
                Qt.AlignmentFlag.AlignLeft,
                max(max(maintenance.at(i) for i in range(maintenance.count())),
                    max(faults.at(i) for i in range(faults.count()))),
                text,
                grid,
            )
        else:
            chart.setTitle(f"Обслуживания и неисправности по {period_names[granularity]} — нет данных")
        self.period_chart_view.setChart(chart)

        chart, text, grid, accents = self._new_chart("Рейтинг проблемного оборудования")
        machines = data.get("problem_machines", [])[:10]
        if machines:
            rows = list(reversed(machines))
            values = [int(row.get("fault_count", 0) or 0) for row in rows]
            full_labels = [
                f"{row.get('inventory_number') or '—'} · {row.get('machine_name') or 'Без названия'}"
                for row in rows
            ]
            labels = [self._short_label(label, 14) for label in full_labels]
            values = [int(row.get("fault_count", 0) or 0) for row in rows]
            bar_set = QBarSet("Неисправности")
            bar_set.append(values)
            bar_set.setColor(QColor(accents[3]))
            series = QHorizontalBarSeries()
            series.append(bar_set)
            chart.addSeries(series)
            axis_y = QBarCategoryAxis()
            axis_y.append(labels)
            axis_y.setLabelsColor(QColor(text))
            axis_y.setLabelsFont(QFont("Segoe UI", 8))
            chart.addAxis(axis_y, Qt.AlignmentFlag.AlignLeft)
            series.attachAxis(axis_y)
            self._connect_bar_tooltips(
                bar_set,
                full_labels,
                values,
                self.machine_chart_view,
                "Неисправности",
            )
            self._attach_value_axis(chart, series, Qt.AlignmentFlag.AlignBottom, max(values), text, grid)
        else:
            chart.setTitle("Рейтинг проблемного оборудования — нет данных")
        self.machine_chart_view.setChart(chart)

        chart, text, grid, accents = self._new_chart("Частые неисправности / задачи", show_legend=True)
        issues = data.get("frequent_issues", [])
        if issues:
            pie = QPieSeries()
            pie.setHoleSize(0.5)
            for index, row in enumerate(issues):
                full_label = str(row.get("issue_task") or "Без описания")
                count = int(row.get("fault_count", 0) or 0)
                item = pie.append(f"{self._short_label(full_label, 18)}: {count}", count)
                item.setBrush(QColor(accents[index % len(accents)]))
                self._connect_pie_tooltip(item, self.issue_chart_view, full_label, count)
            chart.addSeries(pie)
            chart.legend().setAlignment(Qt.AlignmentFlag.AlignRight)
        else:
            chart.setTitle("Частые неисправности / задачи — нет данных")
        self.issue_chart_view.setChart(chart)

        chart, text, grid, accents = self._new_chart("Неисправности по цехам")
        workshops = sorted(
            data.get("by_workshop", []),
            key=lambda row: int(row.get("fault_count", 0) or 0),
        )[-10:]
        if workshops:
            values = [int(row.get("fault_count", 0) or 0) for row in workshops]
            full_labels = [str(row.get("workshop_name") or "Без цеха") for row in workshops]
            labels = [self._short_label(label, 14) for label in full_labels]
            bar_set = QBarSet("Неисправности")
            bar_set.append(values)
            bar_set.setColor(QColor(accents[1]))
            series = QHorizontalBarSeries()
            series.append(bar_set)
            chart.addSeries(series)
            axis_y = QBarCategoryAxis()
            axis_y.append(labels)
            axis_y.setLabelsColor(QColor(text))
            axis_y.setLabelsFont(QFont("Segoe UI", 8))
            chart.addAxis(axis_y, Qt.AlignmentFlag.AlignLeft)
            series.attachAxis(axis_y)
            self._connect_bar_tooltips(
                bar_set,
                full_labels,
                values,
                self.workshop_chart_view,
                "Неисправности",
            )
            self._attach_value_axis(chart, series, Qt.AlignmentFlag.AlignBottom, max(values), text, grid)
        else:
            chart.setTitle("Неисправности по цехам — нет данных")
        self.workshop_chart_view.setChart(chart)

    def refresh_data(self):
        date_from = self.date_from.date().toString(Qt.DateFormat.ISODate)
        date_to = self.date_to.date().toString(Qt.DateFormat.ISODate)
        if date_from > date_to:
            self.status_label.setText("Дата начала периода позже даты окончания.")
            return
        try:
            period_granularity = self._current_period_granularity()
            self._data = self.db_manager.get_equipment_analytics(
                date_from,
                date_to,
                period_granularity,
            )
        except (PermissionError, RuntimeError) as exc:
            self._data = {}
            for label in self.metric_labels.values():
                label.setText("—")
            self._fill_table(self.machine_table, [])
            self._fill_table(self.workshop_table, [])
            self._render_charts({})
            self.status_label.setText(str(exc))
            return

        summary = self._data["summary"]
        for key in ("total_equipment", "fault_count", "current_repairs", "maintenance_count"):
            self.metric_labels[key].setText(str(summary.get(key, 0)))
        self.metric_labels["total_downtime_days"].setText(
            f"{self._format_days(summary.get('total_downtime_days'))} дн."
        )
        self.metric_labels["avg_downtime_days"].setText(
            f"{self._format_days(summary.get('avg_downtime_days'))} дн."
        )

        self._fill_table(
            self.machine_table,
            [
                (
                    index,
                    row.get("inventory_number") or "—",
                    row.get("machine_name") or "Без названия",
                    row.get("workshop_name") or "Без цеха",
                    row.get("fault_count", 0),
                    self._format_days(row.get("downtime_days")),
                )
                for index, row in enumerate(self._data["problem_machines"], start=1)
            ],
        )
        self._fill_table(
            self.workshop_table,
            [
                (
                    row.get("workshop_name") or "Без цеха",
                    row.get("equipment_count", 0),
                    row.get("fault_count", 0),
                    self._format_days(row.get("faults_per_machine")),
                    self._format_days(row.get("downtime_days")),
                )
                for row in self._data["by_workshop"]
            ],
        )
        self._render_charts(self._data)
        self.status_label.setText("Показаны данные за выбранный период")

    def _current_period_granularity(self):
        days = self.date_from.date().daysTo(self.date_to.date()) + 1
        if days <= 21:
            return "day"
        if days <= 180:
            return "week"
        if days <= 1095:
            return "month"
        return "year"

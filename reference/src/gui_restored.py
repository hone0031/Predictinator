"""Restored GUI implementation copied from `src/gui_clean.py`.

This file is a safe restored version of the GUI. If this looks good, we can
move it back to `src/gui.py` or you can review before replacing.
"""

import threading
from typing import List
from PySide6.QtWidgets import (
    QApplication,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QMessageBox,
    QCheckBox,
    QFileDialog,
    QSplitter,
)
from PySide6.QtCore import Qt, QEvent

# Matplotlib embedding
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
import csv
try:
    from win10toast import ToastNotifier
except Exception:
    ToastNotifier = None

toaster = ToastNotifier() if ToastNotifier is not None else None

from .poeninja_client import PoeNinjaClient
from .predictor import predict_item, train_model
from . import db


class _UpdateTableEvent(QEvent):
    EVENT_TYPE = QEvent.Type(QEvent.registerEventType())

    def __init__(self, rows):
        super().__init__(self.EVENT_TYPE)
        self.rows = rows


class _ErrorEvent(QEvent):
    EVENT_TYPE = QEvent.Type(QEvent.registerEventType())

    def __init__(self, message: str):
        super().__init__(self.EVENT_TYPE)
        self.message = message


class _CallableEvent(QEvent):
    EVENT_TYPE = QEvent.Type(QEvent.registerEventType())

    def __init__(self, fn):
        super().__init__(self.EVENT_TYPE)
        self.fn = fn

    def call(self):
        try:
            self.fn()
        except Exception:
            pass


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Predictinator — Poe.Ninja Trend Predictor")
        self.resize(900, 600)

        self.client = PoeNinjaClient(league="Sanctum")

        self._auto_timer: threading.Timer | None = None
        self._auto_interval_seconds = 15 * 60  # default: 15 minutes

        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout()

        # top controls
        controls = QHBoxLayout()
        controls.addWidget(QLabel("League:"))
        self.league_input = QLineEdit(self.client.league)
        controls.addWidget(self.league_input)

        controls.addWidget(QLabel("Type:"))
        self.type_combo = QComboBox()
        # common types; user can change
        for t in [
            "Currency",
            "UniqueWeapon",
            "UniqueArmour",
            "UniqueAccessory",
            "UniqueJewel",
            "SkillGem",
        ]:
            self.type_combo.addItem(t)
        controls.addWidget(self.type_combo)

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.on_refresh_clicked)
        controls.addWidget(self.refresh_btn)

        self.train_btn = QPushButton("Train Model")
        self.train_btn.clicked.connect(self.on_train_clicked)
        controls.addWidget(self.train_btn)

        self.export_btn = QPushButton("Export CSV")
        self.export_btn.clicked.connect(self.on_export_clicked)
        controls.addWidget(self.export_btn)

        controls.addWidget(QLabel("Filter:"))
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filter by name...")
        self.filter_input.textChanged.connect(self.on_filter_changed)
        controls.addWidget(self.filter_input)

        self.auto_checkbox = QCheckBox("Auto-update")
        self.auto_checkbox.stateChanged.connect(self.on_auto_changed)
        controls.addWidget(self.auto_checkbox)

        layout.addLayout(controls)

        # Split: left = table, right = detail pane with chart
        splitter = QSplitter(Qt.Horizontal)

        # table
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Name", "Chaos", "Score", "%Change", "Predicted", "ModelProb"]) 
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        self.table.selectionModel().selectionChanged.connect(self.on_selection_changed)

        left_widget = QWidget()
        left_layout = QVBoxLayout()
        left_layout.addWidget(self.table)
        left_widget.setLayout(left_layout)

        # detail pane
        right_widget = QWidget()
        right_layout = QVBoxLayout()
        self.detail_label = QLabel("Select an item to see details")
        right_layout.addWidget(self.detail_label)

        self.figure = Figure(figsize=(4, 3))
        self.canvas = FigureCanvas(self.figure)
        right_layout.addWidget(self.canvas)
        right_widget.setLayout(right_layout)

        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)

        layout.addWidget(splitter)

        # status / footer
        footer = QHBoxLayout()
        self.status_label = QLabel("Ready")
        footer.addWidget(self.status_label)
        footer.addStretch()
        layout.addLayout(footer)

        self.setLayout(layout)

    def on_refresh_clicked(self):
        league = self.league_input.text().strip()
        if not league:
            QMessageBox.warning(self, "League required", "Please enter a league name.")
            return

        item_type = self.type_combo.currentText()
        # update client league
        self.client.league = league

        self.status_label.setText(f"Fetching {item_type} for {league}...")
        self.refresh_btn.setEnabled(False)

        # fetch in background thread to avoid blocking GUI
        thread = threading.Thread(target=self._fetch_and_update, args=(item_type,), daemon=True)
        thread.start()

    def _fetch_and_update(self, item_type: str):
        try:
            items = self.client.fetch_overview(item_type)
            # compute predictions
            rows = [predict_item(it) for it in items]
            # sort by absolute score descending
            rows.sort(key=lambda r: abs(r.get("score", 0.0)), reverse=True)
            # update UI on main thread
            QApplication.instance().postEvent(self, _UpdateTableEvent(rows))
        except Exception as e:
            QApplication.instance().postEvent(self, _ErrorEvent(str(e)))

    def customEvent(self, event):
        # handle our posted events
        if isinstance(event, _UpdateTableEvent):
            self._populate_table(event.rows)
            self.status_label.setText("Last refresh complete")
            self.refresh_btn.setEnabled(True)
        elif isinstance(event, _ErrorEvent):
            self.status_label.setText("Error during fetch")
            QMessageBox.critical(self, "Fetch error", event.message)
            self.refresh_btn.setEnabled(True)

    def _populate_table(self, rows: List[dict]):
        self.table.setRowCount(0)
        for r in rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            name_item = QTableWidgetItem(str(r.get("name", "")))
            name_item.setFlags(name_item.flags() ^ Qt.ItemIsEditable)
            self.table.setItem(row, 0, name_item)

            chaos = r.get("chaosValue")
            chaos_item = QTableWidgetItem(f"{chaos:.2f}" if chaos is not None else "—")
            chaos_item.setFlags(chaos_item.flags() ^ Qt.ItemIsEditable)
            self.table.setItem(row, 1, chaos_item)

            score_item = QTableWidgetItem(f"{r.get('score', 0.0):.2f}")
            score_item.setFlags(score_item.flags() ^ Qt.ItemIsEditable)
            self.table.setItem(row, 2, score_item)

            pct_item = QTableWidgetItem(f"{r.get('percent_change', 0.0):.2f}%")
            pct_item.setFlags(pct_item.flags() ^ Qt.ItemIsEditable)
            self.table.setItem(row, 3, pct_item)

            up = r.get("up", False)
            pred_item = QTableWidgetItem("▲ Up" if up else "▼ Down")
            pred_item.setFlags(pred_item.flags() ^ Qt.ItemIsEditable)
            if up:
                pred_item.setForeground(Qt.green)
            else:
                pred_item.setForeground(Qt.red)
            self.table.setItem(row, 4, pred_item)

            model_prob = r.get("model_prob")
            mp_item = QTableWidgetItem(f"{model_prob:.2f}" if model_prob is not None else "—")
            mp_item.setFlags(mp_item.flags() ^ Qt.ItemIsEditable)
            self.table.setItem(row, 5, mp_item)

    def _notify_high_confidence(self, rows: List[dict]):
        if toaster is None:
            return
        for r in rows:
            prob = r.get("model_prob")
            name = r.get("name")
            if prob is None:
                continue
            if prob >= 0.9:
                toaster.show_toast("Predictinator", f"High confidence UP: {name} ({prob:.2f})", duration=5)
            elif prob <= 0.1:
                toaster.show_toast("Predictinator", f"High confidence DOWN: {name} ({prob:.2f})", duration=5)

    def on_auto_changed(self, state: int):
        enabled = state == Qt.Checked
        if enabled:
            self._start_auto()
        else:
            self._stop_auto()

    def _start_auto(self):
        def tick():
            try:
                if not self.auto_checkbox.isChecked():
                    return
                self.refresh_btn.click()
            finally:
                self._auto_timer = threading.Timer(self._auto_interval_seconds, tick)
                self._auto_timer.daemon = True
                self._auto_timer.start()

        self._auto_timer = threading.Timer(0.1, tick)
        self._auto_timer.daemon = True
        self._auto_timer.start()

    def _stop_auto(self):
        if self._auto_timer:
            try:
                self._auto_timer.cancel()
            except Exception:
                pass
            self._auto_timer = None

    def on_selection_changed(self, selected, deselected):
        indexes = self.table.selectionModel().selectedRows()
        if not indexes:
            return
        row = indexes[0].row()
        name_item = self.table.item(row, 0)
        name = name_item.text() if name_item is not None else ""
        # for this clean copy we don't look up type; use name-only
        from . import db as _db
        hist = _db.get_history(name)
        if not hist:
            self.detail_label.setText(f"No history for {name}")
            self.detail_summary.setText("")
            self.figure.clear()
            self.canvas.draw()
            return

        times = [__import__('datetime').datetime.fromtimestamp(t) for t, v in hist]
        vals = [v for t, v in hist]

        # compute summary
        try:
            first = vals[0]
            last = vals[-1]
            mn = min(vals)
            mx = max(vals)
            pct = ((last - first) / first) * 100.0 if first not in (0, None) else 0.0
            self.detail_summary.setText(f"Count: {len(vals)}  Min: {mn:.4g}  Max: {mx:.4g}  Change: {pct:.2f}%")
        except Exception:
            self.detail_summary.setText("")

        ax = self.figure.subplots()
        ax.clear()
        dates = __import__('matplotlib.dates').dates.date2num(times)
        ax.plot_date(dates, vals, fmt='-', marker='o', linewidth=1)
        ax.set_ylabel("Chaos")
        ax.set_xlabel("Time")
        ax.xaxis.set_major_formatter(__import__('matplotlib.dates').dates.DateFormatter('%Y-%m-%d %H:%M'))
        for label in ax.get_xticklabels():
            label.set_rotation(30)
            label.set_horizontalalignment('right')
        self.figure.tight_layout()
        self.canvas.draw()

    def on_export_clicked(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "predictions.csv", "CSV Files (*.csv)")
        if not path:
            return
        with open(path, "w", newline='', encoding='utf-8') as f:
            writer = csv.writer(f)
            headers = [self.table.horizontalHeaderItem(i).text() for i in range(self.table.columnCount())]
            writer.writerow(headers)
            for r in range(self.table.rowCount()):
                rowvals = [self.table.item(r, c).text() if self.table.item(r, c) is not None else "" for c in range(self.table.columnCount())]
                writer.writerow(rowvals)
        QMessageBox.information(self, "Exported", f"Exported {self.table.rowCount()} rows to {path}")

    def on_filter_changed(self, text: str):
        txt = text.strip().lower()
        for r in range(self.table.rowCount()):
            item = self.table.item(r, 0)
            name = item.text() if item is not None else ""
            show = txt in name.lower()
            self.table.setRowHidden(r, not show)

    def on_train_clicked(self):
        # run training in background
        def job():
            report = train_model()

            def done():
                if report is None:
                    QMessageBox.information(self, "Train", "Not enough data to train the model.")
                else:
                    QMessageBox.information(self, "Train", f"Training complete:\n\n{report}")

            QApplication.instance().postEvent(self, _CallableEvent(done))

        t = threading.Thread(target=job, daemon=True)
        t.start()


def run_app():
    app = QApplication([])
    w = MainWindow()
    w.show()
    return app.exec()

"""Clean GUI implementation for smoke testing (copy of intended src.gui).

This module is used temporarily to run the GUI while the original `src/gui.py`
is being repaired.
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


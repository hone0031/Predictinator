"""GUI for Predictinator (restored and modified).

Features:
- Clean GUI restored from a stable copy.
- DEBUG flag to enable/disable diagnostic prints.
- Detail pane now appends a scrollable table row per selection. Each row
  includes a small chart thumbnail, timestamp and price. A Clear Details
  button clears the detail table.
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
    QDialog,
        QProgressBar,
    QComboBox,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QMessageBox,
    QCheckBox,
    QFileDialog,
    QSplitter,
    QToolTip,
)
from PySide6.QtCore import Qt, QEvent, QTimer, QSize, QPoint
from PySide6.QtGui import QPixmap, QIcon, QPainter, QColor, QBrush, QPen


class NumericTableItem(QTableWidgetItem):
    """Table item that stores a numeric sort key and sorts numerically.

    Use by passing display text and a numeric `sort_value` (None allowed).
    """
    def __init__(self, text: str, sort_value: float | None):
        super().__init__(text)
        self._sort_value = sort_value

    def __lt__(self, other: 'QTableWidgetItem') -> bool:  # type: ignore[override]
        try:
            a = self._sort_value
        except Exception:
            try:
                a = float(self.text())
            except Exception:
                a = None
        try:
            b = getattr(other, '_sort_value', None)
        except Exception:
            try:
                b = float(other.text())
            except Exception:
                b = None
        # None values sort to the bottom in ascending order
        if a is None and b is None:
            return False
        if a is None:
            return False
        if b is None:
            return True
        try:
            return float(a) < float(b)
        except Exception:
            try:
                return str(a) < str(b)
            except Exception:
                return False


# (Charts removed) We no longer embed Matplotlib canvases; the program
# retains full price history in the DB and displays it as a simple table
# in the detail pane.
import csv
from fractions import Fraction
import json
from urllib.parse import urlparse, parse_qs
import requests
from pathlib import Path
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
import time
# threshold below which we show only a fraction in the UI
FRACTION_THRESHOLD = 0.25
try:
    from win10toast import ToastNotifier
except Exception:
    ToastNotifier = None

# Gate noisy diagnostics
DEBUG = True

# Windows toasts can interfere with Qt's WNDPROC in some environments
# (observed TypeError: WPARAM is simple, so must be an int object (got NoneType)).
# Disable toasts by default; set USE_TOASTS = True to opt in.
USE_TOASTS = False
toaster = ToastNotifier() if (ToastNotifier is not None and USE_TOASTS) else None

from .poeninja_client import PoeNinjaClient, load_category_templates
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
        self.resize(1000, 700)
        # Force the default league to Keepers (do not use Sanctum)
        self.client = PoeNinjaClient(league="Keepers")
        # divine conversion state (updated on each refresh)
        self._divine_rate: float | None = None
        self._divine_icon_bytes: bytes | None = None
        # chaos icon bytes (fetched from Currency overview) and programmatic cache
        self._chaos_icon_bytes: bytes | None = None
        self._chaos_icon_cache: QIcon | None = None
        # icon cache: url -> bytes, and name->QIcon cache (in-memory)
        self._icon_bytes_by_url: dict[str, bytes] = {}
        self._icon_cache: dict[str, QIcon] = {}
        # persistent icon cache directory
        self._icon_cache_dir = Path.home() / "AppData" / "Local" / "Predictinator" / "icons"
        try:
            self._icon_cache_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        # name -> icon_url mapping (persisted) so saved snapshots can show icons
        self._icon_name_map_path = Path.home() / "AppData" / "Local" / "Predictinator" / "icon_name_map.json"
        self._icon_name_map: dict[str, str] = {}
        try:
            if self._icon_name_map_path.exists():
                try:
                    raw = self._icon_name_map_path.read_text(encoding='utf-8')
                    self._icon_name_map = json.loads(raw) or {}
                except Exception:
                    self._icon_name_map = {}
        except Exception:
            self._icon_name_map = {}

        self._auto_timer: threading.Timer | None = None
        self._auto_interval_seconds = 15 * 60  # default: 15 minutes
        # Auto-update enabled flag (Settings controls this now)
        self._auto_enabled: bool = False

        # UI-driven icon prefetch controls: a single-shot QTimer to debounce scroll
        self._icon_prefetch_timer = QTimer(self)
        self._icon_prefetch_timer.setSingleShot(True)
        self._icon_prefetch_timer.timeout.connect(self._download_visible_icons)
        # track urls currently being downloaded to avoid duplicates
        self._icon_downloads_in_progress: set = set()

        # limit concurrent icon downloads
        self._icon_executor = ThreadPoolExecutor(max_workers=4)
        # embedded icons bundled with the application (packager should
        # place files under src/resources/icons or adjust as needed)
        try:
            self._embedded_icons_dir = Path(__file__).parent / "resources" / "icons"
        except Exception:
            self._embedded_icons_dir = None
        # Mapping of fragment/display name -> explicit icon URL from Fragments.txt
        # This allows hover-based downloads that use the exact URL the user
        # provided in Fragments.txt rather than relying on PoE.Ninja lookups.
        self._fragments_icon_map: dict[str, str] = {}
        try:
            self._load_fragments_map()
        except Exception:
            self._fragments_icon_map = {}
        # cache pruning defaults
        # max total bytes for icon cache (default 50MB)
        self._icon_cache_max_bytes = 50 * 1024 * 1024
        # remove files older than this (days)
        self._icon_cache_max_age_days = 30
    # NOTE: do NOT prune the icon cache automatically on startup — users
    # complained existing icons were being removed when the program opened.
    # Pruning remains available via the `_prune_icon_cache` method and can
    # be invoked manually or scheduled elsewhere if desired.
    # (Previously a singleShot scheduled a background prune here; removed.)

        self._setup_ui()
        # NOTE: automatic refresh at startup removed. The Refresh button
        # can still be clicked by the user to run a manual refresh.

        # Restore last UI state (selected category) and show its most recent
        # locally-saved snapshot if available.
        try:
            self._restore_state()
        except Exception:
            pass

    def _setup_ui(self):
        layout = QVBoxLayout()

        # top controls
        controls = QHBoxLayout()
        controls.addWidget(QLabel("League:"))
        # Use a dropdown with the four supported leagues and default to Keepers
        self.league_combo = QComboBox()
        for l in ["Keepers", "Hardcore Keepers", "Standard", "Hardcore"]:
            self.league_combo.addItem(l)
        # ensure default selection is Keepers
        self.league_combo.setCurrentText("Keepers")
        controls.addWidget(self.league_combo)

        controls.addWidget(QLabel("Type:"))
        self.type_combo = QComboBox()
        # Populate the Type dropdown from the embedded category templates
        # so the program does not modify or depend on an external file.
        try:
            templates = load_category_templates()
            # Build a display -> api_type mapping and populate the combo with
            # the display name while storing the API 'type' as the userData
            keys = list(templates.items())
            # Prefer showing Currency first if present in the mapping
            keys_sorted = []
            for name, tmpl in keys:
                if name == "Currency":
                    keys_sorted.insert(0, (name, tmpl))
                else:
                    keys_sorted.append((name, tmpl))

            from urllib.parse import urlparse, parse_qs
            # Ensure Currency appears first even if not present in templates
            names = [n for n, _ in keys_sorted]
            if "Currency" not in names:
                keys_sorted.insert(0, ("Currency", ""))

            for name, tmpl in keys_sorted:
                try:
                    api_type = None
                    try:
                        up = urlparse(tmpl)
                        qs = parse_qs(up.query)
                        # If this template points at a currencyoverview endpoint
                        # and contains a `type=` parameter (e.g. Fragment) store a
                        # special token so the fetcher can call the proper
                        # currency endpoint while we keep the stored type value
                        # meaningful for DB lookups.
                        if 'type' in qs and qs['type']:
                            # currencyoverview endpoints should be requested via
                            # the CURRENCY_BASE URL. Encode that intent in the
                            # stored api_type as 'Currency::Fragment' so the
                            # client can split and call the correct endpoint.
                            if 'currencyoverview' in tmpl.lower() or 'currencyoverview' in (up.path or '').lower():
                                api_type = f"Currency::{qs['type'][0]}"
                            else:
                                api_type = qs['type'][0]
                        else:
                            # detect currencyoverview endpoint with no explicit
                            # type parameter and treat it as the generic
                            # 'Currency' overview.
                            if 'currencyoverview' in tmpl.lower() or 'currencyoverview' in (up.path or '').lower():
                                api_type = 'Currency'
                    except Exception:
                        api_type = None

                    if not api_type:
                        # fallback: sanitize the display name into an API-like token
                        api_type = ''.join(ch for ch in name if ch.isalnum())

                    # store api_type as userData so UI shows display name but code
                    # can fetch the correct API parameter
                    self.type_combo.addItem(name, api_type)
                except Exception:
                    pass
        except Exception:
            # fallback to a small safe set
            for t in ["Currency", "UniqueWeapon", "UniqueArmour"]:
                try:
                    self.type_combo.addItem(t)
                except Exception:
                    pass
        controls.addWidget(self.type_combo)
        try:
            # When the user selects a different category, load its most
            # recent local snapshot and update UI immediately.
            self.type_combo.currentIndexChanged.connect(self.on_type_changed)
        except Exception:
            pass

        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.on_refresh_clicked)
        controls.addWidget(self.refresh_btn)

        # Refresh All: iterate all types sequentially and update UI after each
        self.refresh_all_btn = QPushButton("Refresh All")
        self.refresh_all_btn.clicked.connect(self.on_refresh_all_clicked)
        controls.addWidget(self.refresh_all_btn)

        # Settings button opens a dialog with additional toggles (Auto-Update, Prune Cache)
        self.settings_btn = QPushButton("Settings")
        self.settings_btn.clicked.connect(self.on_settings_clicked)
        controls.addWidget(self.settings_btn)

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

    # Auto-update moved into Settings dialog; no top-level checkbox here.

        layout.addLayout(controls)

        # Split: top = main table, bottom = detail area (vertical splitter)
        splitter = QSplitter(Qt.Vertical)

        # main table
        self.table = QTableWidget(0, 6)
        # Friendlier column names for end users
        self.table.setHorizontalHeaderLabels([
            "Item Name",
            "Price",
            "Predicted Δ% (1d)",
            "Change (%)",
            "Prediction",
            "Confidence",
        ])
        self.table.setSortingEnabled(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        # Intercept sort changes so we can keep missing values at the bottom
        # regardless of sort direction (both ascending and descending).
        try:
            header.sortIndicatorChanged.connect(self.on_sort_changed)
        except Exception:
            pass
        # Increase displayed icon size to make icons more visible in the list.
        try:
            # Use an explicit, visible icon size. Doubling the default may be
            # ineffective if the default is (0,0) depending on style, so pick
            # a concrete pixel size (32x32) which is roughly double the common
            # 16x16 default.
            new_size = QSize(32, 32)
            self.table.setIconSize(new_size)
            if DEBUG:
                try:
                    print(f"[icons] table icon size set to: {self.table.iconSize().width()}x{self.table.iconSize().height()}")
                except Exception:
                    pass
            # Ensure rows are tall enough to show the larger icons
            try:
                self.table.verticalHeader().setDefaultSectionSize(new_size.height() + 8)
            except Exception:
                pass
        except Exception:
            pass
        self.table.selectionModel().selectionChanged.connect(self.on_selection_changed)
        # enable hover events for prefetch and hook scroll to progressive icon loading
        try:
            self.table.setMouseTracking(True)
            self.table.cellEntered.connect(self._on_cell_hovered)
            self.table.verticalScrollBar().valueChanged.connect(self._on_table_scrolled)
        except Exception:
            pass

        splitter.addWidget(self.table)

    # Details pane removed per user request. The app still retains price
    # history in the database; we simply do not render a detail widget here.

        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([450, 250])

        layout.addWidget(splitter)

        # status / footer
        footer = QHBoxLayout()
        self.status_label = QLabel("Ready")
        footer.addWidget(self.status_label)
        footer.addStretch()
        layout.addLayout(footer)

        self.setLayout(layout)

    def _format_chaos(self, val: float | None) -> str:
        """Format a chaos price for display.

        - None -> '—'
        - >= 1 -> decimal with 2 places
        - 0 < val < 1 -> show as a fraction like '1/4' using a limited denominator
        - handle negative values by preserving sign (e.g. '-1/2')
        """
        if val is None:
            return "—"
        try:
            v = float(val)
        except Exception:
            return str(val)
        if abs(v) >= 1.0:
            return f"{v:.2f}"
        if v == 0:
            return "0"
        # For values less than 1 show a decimal with up to 5 places
        sign = "-" if v < 0 else ""
        v_abs = abs(v)
        if v_abs >= FRACTION_THRESHOLD:
            # show decimal up to 5 places, trim trailing zeros
            try:
                s = f"{v_abs:.5f}".rstrip('0').rstrip('.')
                if s == "":
                    s = "0"
                return f"{sign}{s}"
            except Exception:
                pass
        # fallback: show a compact fraction for very small values
        frac = Fraction(v_abs).limit_denominator(20)
        if frac.denominator == 1:
            return f"{sign}{frac.numerator}"
        return f"{sign}{frac.numerator}/{frac.denominator}"

        def on_sort_changed(self, section: int, order: Qt.SortOrder) -> None:
            """Custom sort handler that ensures missing values always appear
            at the bottom of the table regardless of ascending/descending.

            We only intercept sorting to provide stable missing-value placement.
            For numeric columns we sort by the numeric sort key (if present)
            and for non-numeric columns we sort by case-insensitive text. To
            avoid Qt's built-in reverse behavior (which would move missing
            values to the top when descending), we always perform an
            ascending-style Python sort using a key that encodes the desired
            direction.
            """
            try:
                # Build a list of existing rows (list of QTableWidgetItem or None)
                rows = []
                row_count = self.table.rowCount()
                col_count = self.table.columnCount()
                for r in range(row_count):
                    items = [self.table.item(r, c) for c in range(col_count)]
                    rows.append(items)

                def _is_missing_text(text: str | None) -> bool:
                    if text is None:
                        return True
                    t = text.strip()
                    return t == "" or t == "—"

                def _numeric_value_from_item(it: QTableWidgetItem | None) -> float | None:
                    if it is None:
                        return None
                    # prefer explicit _sort_value if our NumericTableItem stored it
                    v = getattr(it, '_sort_value', None)
                    if v is not None:
                        try:
                            return float(v)
                        except Exception:
                            pass
                    # fallback: try to parse the displayed text (strip %)
                    try:
                        txt = it.text().replace('%', '').replace(',', '').strip()
                        return float(txt)
                    except Exception:
                        return None

                # Determine key generator depending on column and order
                def make_key(items: list[QTableWidgetItem | None]):
                    it = items[section]
                    # numeric columns: Price (1), Predicted Δ% (2), Change (%) (3)
                    if section in (1, 2, 3):
                        num = _numeric_value_from_item(it)
                        missing = num is None
                        if missing:
                            # missing rows always sort after present ones
                            return (1, 0.0)
                        # encode direction by negating for descending so we can
                        # always sort ascending using this key
                        if order == Qt.AscendingOrder:
                            return (0, float(num))
                        else:
                            return (0, -float(num))
                    # non-numeric: use case-insensitive text; for descending
                    # create a tuple of negative ordinals so ascending sort on
                    # that tuple produces descending lexical order
                    txt = it.text() if it is not None else ""
                    missing = _is_missing_text(txt)
                    if missing:
                        return (1, ())
                    s = txt.lower()
                    if order == Qt.AscendingOrder:
                        return (0, s)
                    else:
                        return (0, tuple(-ord(c) for c in s))

                # Sort rows with our key and do not ask Qt to reverse — the key
                # encodes direction so missing values are always treated as "later".
                rows.sort(key=make_key)

                # Reinsert rows in sorted order by moving the existing items
                # into new rows. Clear the table then repopulate to avoid
                # shifting issues while taking items.
                self.table.setRowCount(0)
                for new_r, items in enumerate(rows):
                    self.table.insertRow(new_r)
                    for c, it in enumerate(items):
                        if it is not None:
                            # take the item from the original table (it may be
                            # already in-place, but setItem moves it to new slot)
                            self.table.setItem(new_r, c, it)
            except Exception:
                # Fallback: if anything goes wrong, let Qt perform its default
                # sort so UI remains responsive.
                try:
                    self.table.sortItems(section, order)
                except Exception:
                    pass

        def on_type_changed(self, idx: int) -> None:
            """Handler when the user selects a different Type/category.

            Loads the most recent local snapshot for the selected category and
            persists the selection so it can be restored on next startup.
            """
            try:
                api_type = None
                try:
                    api_type = self.type_combo.itemData(idx)
                except Exception:
                    try:
                        api_type = self.type_combo.currentData()
                    except Exception:
                        api_type = None
                if not api_type:
                    # Fallback: synthesize an API-like token from the display text
                    try:
                        txt = self.type_combo.itemText(idx) or self.type_combo.currentText()
                        # sanitize to alphanumeric token similar to setup logic
                        if txt and isinstance(txt, str):
                            api_type = ''.join(ch for ch in txt if ch.isalnum())
                    except Exception:
                        api_type = None
                if not api_type:
                    return
                # Load latest snapshot for this API token and update the table
                try:
                    self._load_latest_snapshot_for_type(api_type)
                except Exception:
                    pass
                # Persist current selection
                try:
                    self._save_state()
                except Exception:
                    pass
            except Exception:
                pass
        # otherwise show decimal with two places
        return f"{v:.2f}"

    def _format_chaos_csv(self, val: float | None) -> str:
        """Return a CSV-friendly formatted chaos value.

        This always includes a precise decimal. For very small values it also
        includes a simple fraction for readability: '1/4 (0.250000)'.
        """
        if val is None:
            return ""
        try:
            v = float(val)
        except Exception:
            return str(val)
        if abs(v) < FRACTION_THRESHOLD and v != 0:
            frac = Fraction(abs(v)).limit_denominator(50)
            sign = "-" if v < 0 else ""
            if frac.denominator == 1:
                return f"{sign}{frac.numerator} ({v:.6f})"
            return f"{sign}{frac.numerator}/{frac.denominator} ({v:.6f})"
        return f"{v:.6f}"

    def _get_divine_rate(self, rows: List[dict] | None = None) -> float | None:
        """Attempt to determine the current Chaos -> Divine exchange rate.

        Strategy:
        1. If `rows` provided (current fetched overview), search for 'Divine Orb'
           and return its chaosValue.
        2. Otherwise query DB for the latest stored chaos value for 'Divine Orb'.
        Returns None if not found.
        """
        # 1) Search provided rows
        try:
            if rows:
                for r in rows:
                    name = (r.get("name") or "")
                    if isinstance(name, str) and name.lower() in ("divine orb", "divine"):
                        v = r.get("chaosValue")
                        if v is not None:
                            return float(v)
        except Exception:
            pass

        # 2) fallback to DB stored history for 'Divine Orb'
        try:
            hist = db.get_history("Divine Orb", "Currency")
            if hist:
                return float(hist[-1][1])
        except Exception:
            pass
        return None

    def _get_divine_icon(self) -> QIcon | None:
        """Return a small QIcon representing a Divine Orb (cached)."""
        if hasattr(self, "_divine_icon_cache") and self._divine_icon_cache is not None:
            return self._divine_icon_cache
        try:
            size = 16
            pix = QPixmap(size, size)
            pix.fill(QColor(0, 0, 0, 0))
            p = QPainter(pix)
            p.setRenderHint(QPainter.Antialiasing)
            # draw gold circle
            grad_color = QColor(212, 175, 55)
            p.setBrush(QBrush(grad_color))
            p.setPen(QPen(QColor(150, 100, 30)))
            p.drawEllipse(1, 1, size - 2, size - 2)
            # draw small sparkle
            p.setPen(QPen(QColor(255, 255, 255)))
            p.drawLine(size // 2, 3, size // 2, size - 4)
            p.drawLine(3, size // 2, size - 4, size // 2)
            p.end()
            icon = QIcon(pix)
            self._divine_icon_cache = icon
            return icon
        except Exception:
            return None

    def _get_chaos_icon(self) -> QIcon | None:
        """Return a small QIcon representing a Chaos Orb (cached)."""
        if hasattr(self, "_chaos_icon_cache") and self._chaos_icon_cache is not None:
            return self._chaos_icon_cache
        try:
            size = 16
            pix = QPixmap(size, size)
            pix.fill(QColor(0, 0, 0, 0))
            p = QPainter(pix)
            p.setRenderHint(QPainter.Antialiasing)
            # draw dark circle with cyan-ish center to hint chaos
            p.setBrush(QBrush(QColor(60, 70, 90)))
            p.setPen(QPen(QColor(30, 40, 60)))
            p.drawEllipse(1, 1, size - 2, size - 2)
            # inner glow
            p.setBrush(QBrush(QColor(80, 180, 200, 200)))
            p.setPen(QPen(Qt.transparent))
            p.drawEllipse(4, 4, size - 8, size - 8)
            p.end()
            icon = QIcon(pix)
            self._chaos_icon_cache = icon
            return icon
        except Exception:
            return None

    def _download_and_apply_icons(self, rows: List[dict]):
        """Background downloader: fetch item icons (if provided) and apply them to the table.

        Downloads are cached by URL in self._icon_bytes_by_url and the created
        QIcon cached in self._icon_cache. UI updates are posted to the main
        thread via _CallableEvent.
        """
        # Use the single-icon downloader which also handles disk caching.
        for r in rows:
            try:
                name = r.get("name") or ""
                icon_url = r.get("icon") or (r.get("raw") or {}).get("icon")
                # prefer embedded packaged icon by name
                try:
                    if self._embedded_icons_dir:
                        p = self._embedded_icon_path_for_name(name)
                        if p:
                            try:
                                q = QIcon(str(p))
                                QApplication.instance().postEvent(self, _CallableEvent(lambda q=q, n=name: self._apply_icon_to_table(n, q)))
                                # also cache under path key
                                try:
                                    self._icon_cache[str(p)] = q
                                except Exception:
                                    pass
                                continue
                            except Exception:
                                pass
                except Exception:
                    pass
                if not icon_url or not isinstance(icon_url, str):
                    continue
                # if already cached as QIcon, apply immediately
                if icon_url in self._icon_cache:
                    qicon = self._icon_cache[icon_url]
                    QApplication.instance().postEvent(self, _CallableEvent(lambda q=qicon, n=name: self._apply_icon_to_table(n, q)))
                    continue

                # First: synchronously check disk cache and apply if present.
                try:
                    b = self._read_icon_bytes_from_disk(icon_url)
                    if b:
                        # cache bytes and create QIcon on main thread
                        self._icon_bytes_by_url[icon_url] = b
                        # Persist name->icon mapping so future snapshot loads can attach icons
                        try:
                            if name:
                                try:
                                    self._icon_name_map[name] = icon_url
                                    # also store a simple lower-case key and a normalized key
                                    try:
                                        k = name.strip().lower()
                                        if k and k not in self._icon_name_map:
                                            self._icon_name_map[k] = icon_url
                                    except Exception:
                                        pass
                                    try:
                                        nk = self._normalize_name(name)
                                        if nk and nk not in self._icon_name_map:
                                            self._icon_name_map[nk] = icon_url
                                    except Exception:
                                        pass
                                    try:
                                        self._icon_name_map_path.parent.mkdir(parents=True, exist_ok=True)
                                        self._icon_name_map_path.write_text(json.dumps(self._icon_name_map), encoding='utf-8')
                                    except Exception:
                                        pass
                                except Exception:
                                    pass
                        except Exception:
                            pass

                        if DEBUG:
                            try:
                                print(f"[icons] disk hit (sync): {icon_url}")
                            except Exception:
                                pass

                        def _apply_from_disk():
                            try:
                                pm = QPixmap()
                                pm.loadFromData(b)
                                try:
                                    size = self.table.iconSize()
                                    if size and not size.isEmpty():
                                        pm_scaled = pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                                    else:
                                        pm_scaled = pm
                                except Exception:
                                    pm_scaled = pm
                                qicon = QIcon(pm_scaled)
                                self._icon_cache[icon_url] = qicon
                                self._apply_icon_to_table(name, qicon)
                            except Exception:
                                pass

                        QApplication.instance().postEvent(self, _CallableEvent(_apply_from_disk))
                        continue
                except Exception:
                    pass

                # avoid duplicate downloads
                if icon_url in self._icon_downloads_in_progress:
                    continue

                # mark and perform download (this runs in the background thread already)
                try:
                    self._icon_downloads_in_progress.add(icon_url)
                    self._download_icon_for_url(icon_url, name)
                finally:
                    try:
                        self._icon_downloads_in_progress.discard(icon_url)
                    except Exception:
                        pass
            except Exception:
                continue

    def _apply_icon_to_table(self, name: str, icon: QIcon):
        """Apply the given QIcon to any table row whose item name matches."""
        try:
            for r in range(self.table.rowCount()):
                it = self.table.item(r, 0)
                if it is None:
                    continue
                try:
                    if it.text() == name:
                        it.setIcon(icon)
                except Exception:
                    continue
        except Exception:
            pass
    def _visible_row_range(self) -> tuple:
        """Return (top, bottom) inclusive row indices currently visible in the table viewport."""
        try:
            if self.table.rowCount() == 0:
                return (0, -1)
            top = self.table.rowAt(0)
            if top < 0:
                top = 0
            vh = self.table.viewport().height()
            bottom = self.table.rowAt(vh - 1)
            if bottom < 0:
                bottom = self.table.rowCount() - 1
            return (top, bottom)
        except Exception:
            return (0, -1)

    def _download_visible_icons(self):
        """Start background downloads for icons corresponding to visible rows."""
        try:
            top, bottom = self._visible_row_range()
            if bottom < top:
                return
            rows = []
            rows_to_download = []
            missing_names = []
            for r in range(top, bottom + 1):
                it = self.table.item(r, 0)
                if it is None:
                    continue
                try:
                    icon_url = it.data(Qt.UserRole + 3)
                except Exception:
                    icon_url = None
                if not icon_url:
                    continue
                rows.append({"name": it.text(), "icon": icon_url})
            if not rows:
                return
            try:
                # submit to executor to limit concurrency
                self._icon_executor.submit(self._download_and_apply_icons, rows)
            except Exception:
                # fallback to raw thread if executor unavailable
                t = threading.Thread(target=self._download_and_apply_icons, args=(rows,), daemon=True)
                t.start()
        except Exception:
            pass

    def _apply_all_cached_icons(self):
        """Background worker: apply icons for all table rows that are already
        present on disk. Does NOT perform any network I/O; it only reads cache
        files and posts main-thread callables to create and apply QIcons.
        """
        try:
            row_count = self.table.rowCount()
            missing_names = []
            for r in range(row_count):
                try:
                    it = self.table.item(r, 0)
                    if it is None:
                        continue
                    # prefer embedded icons packaged with the app
                    try:
                        if self._apply_embedded_icon_to_item(it, it.text()):
                            continue
                    except Exception:
                        pass
                    try:
                        icon_url = it.data(Qt.UserRole + 3)
                    except Exception:
                        icon_url = None
                    if not icon_url or not isinstance(icon_url, str):
                        # remember names that have no known icon URL so we can
                        # attempt to resolve them via a background overview fetch
                        try:
                            missing_names.append(it.text())
                        except Exception:
                            pass
                        continue
                    # compute cached filename
                    try:
                        urlbase = icon_url.split('?')[0]
                        ext = os.path.splitext(urlbase)[1] or '.bin'
                        sha = hashlib.sha256(icon_url.encode('utf-8')).hexdigest()
                        fn = sha + ext
                        fpath = self._icon_cache_dir / fn
                        if not fpath.exists():
                            continue
                        b = fpath.read_bytes()
                    except Exception:
                        continue

                    # post creation and application of QIcon to main thread
                    def _apply(b=b, name=it.text(), icon_url=icon_url):
                        try:
                            pm = QPixmap()
                            pm.loadFromData(b)
                            try:
                                size = self.table.iconSize()
                                if size and not size.isEmpty():
                                    pm = pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                            except Exception:
                                pass
                            qicon = QIcon(pm)
                            self._icon_cache[icon_url] = qicon
                            self._apply_icon_to_table(name, qicon)
                        except Exception:
                            pass

                    QApplication.instance().postEvent(self, _CallableEvent(_apply))
                except Exception:
                    continue
        except Exception:
            pass

    def _apply_cached_icons_for_visible_rows(self, api_type: str):
        """Main-thread helper: create QPixmap/QIcon for visible rows whose
        stored API type equals `api_type`, and apply them immediately.
        """
        try:
            top, bottom = self._visible_row_range()
            if bottom < top:
                return
            rows_to_download = []
            missing_names = []
            for r in range(top, bottom + 1):
                try:
                    it = self.table.item(r, 0)
                    if it is None:
                        continue
                    # prefer embedded icons first
                    try:
                        if self._apply_embedded_icon_to_item(it, it.text()):
                            continue
                    except Exception:
                        pass
                    try:
                        row_type = it.data(Qt.UserRole)
                    except Exception:
                        row_type = None
                    if row_type != api_type:
                        continue
                    try:
                        icon_url = it.data(Qt.UserRole + 3)
                    except Exception:
                        icon_url = None
                    if not icon_url or not isinstance(icon_url, str):
                        # remember this visible row's name so we can try resolving
                        # its icon_url via the API overview for this type
                        try:
                            missing_names.append(it.text())
                        except Exception:
                            pass
                        continue
                    try:
                        # Use shared helper which normalizes and checks disk.
                        b = self._read_icon_bytes_from_disk(icon_url)
                        if not b:
                            if DEBUG:
                                try:
                                    # compute filename for debugging
                                    urlbase = icon_url.split('?')[0]
                                    ext = os.path.splitext(urlbase)[1] or '.bin'
                                    sha = hashlib.sha256(icon_url.encode('utf-8')).hexdigest()
                                    fn = sha + ext
                                    fpath = self._icon_cache_dir / fn
                                    print(f"[icons] visible row cache miss: looked for {fpath}")
                                except Exception:
                                    pass
                            # schedule a download (icon_url exists but file missing)
                            try:
                                rows_to_download.append({"name": it.text(), "icon": icon_url})
                            except Exception:
                                pass
                            continue
                        # create and apply on main thread context (we're already on main)
                        pm = QPixmap()
                        pm.loadFromData(b)
                        try:
                            size = self.table.iconSize()
                            if size and not size.isEmpty():
                                pm = pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                        except Exception:
                            pass
                        qic = QIcon(pm)
                        self._icon_cache[icon_url] = qic
                        self._apply_icon_to_table(it.text(), qic)
                        if DEBUG:
                            try:
                                print(f"[icons] applied cached icon for {it.text()} -> {icon_url}")
                            except Exception:
                                pass
                    except Exception:
                        continue
                except Exception:
                    continue
        except Exception:
            pass

        # schedule background downloads for any visible rows that had an icon_url
        try:
            if rows_to_download:
                try:
                    self._icon_executor.submit(self._download_and_apply_icons, rows_to_download)
                except Exception:
                    t = threading.Thread(target=self._download_and_apply_icons, args=(rows_to_download,), daemon=True)
                    t.start()
        except Exception:
            pass

        # For visible rows where we had no icon_url, try resolving via the API in background
        try:
            if missing_names:
                def _resolve_and_fetch():
                    try:
                        items = []
                        try:
                            items = self.client.fetch_overview(api_type)
                        except Exception:
                            items = []

                        # build name->icon map (use both simple lower and normalized keys)
                        mapping = {}
                        try:
                            for it in items:
                                try:
                                    nm = it.get('name') or ''
                                    if not nm:
                                        continue
                                    icon = it.get('icon')
                                    mapping[nm.lower().strip()] = icon
                                    try:
                                        nk = self._normalize_name(nm)
                                        if nk:
                                            mapping[nk] = icon
                                    except Exception:
                                        pass
                                except Exception:
                                    continue
                        except Exception:
                            pass

                        rows = []
                        for nm in missing_names:
                            try:
                                key = nm.lower().strip()
                                icon_url = mapping.get(key) or mapping.get(self._normalize_name(nm))
                                if icon_url:
                                    rows.append({"name": nm, "icon": icon_url})
                            except Exception:
                                continue

                        # If nothing resolved and this appears to be a logical currency
                        # type (e.g. 'Fragment'), try the currencyoverview endpoint
                        # by calling the client with the 'Currency::' token.
                        if not rows:
                            try:
                                if isinstance(api_type, str) and not api_type.startswith('Currency::'):
                                    try:
                                        items = self.client.fetch_overview(f"Currency::{api_type}")
                                    except Exception:
                                        items = []
                                    try:
                                        mapping = {}
                                        for it in items:
                                            try:
                                                nm = it.get('name') or ''
                                                if not nm:
                                                    continue
                                                icon = it.get('icon')
                                                mapping[nm.lower().strip()] = icon
                                                try:
                                                    nk = self._normalize_name(nm)
                                                    if nk:
                                                        mapping[nk] = icon
                                                except Exception:
                                                    pass
                                            except Exception:
                                                continue
                                    except Exception:
                                        pass
                                    for nm in missing_names:
                                        try:
                                            key = nm.lower().strip()
                                            icon_url = mapping.get(key) or mapping.get(self._normalize_name(nm))
                                            if icon_url:
                                                rows.append({"name": nm, "icon": icon_url})
                                        except Exception:
                                            continue
                            except Exception:
                                pass

                        if rows:
                            # download icons for resolved items
                            try:
                                self._download_and_apply_icons(rows)
                            except Exception:
                                try:
                                    for r in rows:
                                        try:
                                            self._download_icon_for_url(r.get('icon'), r.get('name'))
                                        except Exception:
                                            pass
                                except Exception:
                                    pass
                    except Exception:
                        pass

                threading.Thread(target=_resolve_and_fetch, daemon=True).start()
        except Exception:
            pass

    def _read_icon_bytes_from_disk(self, icon_url: str) -> bytes | None:
        """Return bytes for icon_url from disk cache if present, otherwise None.

        This normalizes the url (drops querystring) and uses the sha filename
        convention used elsewhere. This is a fast filesystem check and safe to
        call from either thread.
        """
        try:
            if not icon_url or not isinstance(icon_url, str):
                return None
            urlbase = icon_url.split('?')[0]
            ext = os.path.splitext(urlbase)[1] or '.bin'
            sha = hashlib.sha256(icon_url.encode('utf-8')).hexdigest()
            fn = sha + ext
            fpath = self._icon_cache_dir / fn
            if fpath.exists():
                try:
                    return fpath.read_bytes()
                except Exception:
                    return None
        except Exception:
            return None
        return None

    def _embedded_icon_path_for_name(self, name: str) -> Path | None:
        """Return a Path to an embedded icon file for `name` if present.

        Tries several candidate filenames derived from the item name:
        - original name with spaces replaced by underscores
        - lower-case trimmed
        - normalized form from _normalize_name
        - with common extensions (.png, .svg, .ico, .jpg, .webp)
        """
        try:
            if not name or not isinstance(name, str) or not self._embedded_icons_dir:
                return None
            base_dir = Path(self._embedded_icons_dir)
            if not base_dir.exists():
                return None
            candidates = []
            raw = name.strip()
            candidates.append(raw)
            candidates.append(raw.replace(' ', '_'))
            candidates.append(raw.lower())
            try:
                candidates.append(self._normalize_name(raw))
            except Exception:
                pass
            exts = ['.png', '.svg', '.ico', '.jpg', '.jpeg', '.webp']
            for c in candidates:
                if not c:
                    continue
                for e in exts:
                    p = base_dir / (c + e)
                    if p.exists():
                        return p
                # also try case-insensitive match in directory (slow fallback)
                try:
                    for p in base_dir.iterdir():
                        try:
                            if p.is_file() and p.stem.lower() == c.lower():
                                return p
                        except Exception:
                            continue
                except Exception:
                    pass
        except Exception:
            pass
        return None

    def _apply_embedded_icon_to_item(self, item: QTableWidgetItem, name: str) -> bool:
        """If an embedded icon exists for `name`, apply it to `item` and return True."""
        try:
            p = self._embedded_icon_path_for_name(name)
            if not p:
                return False

            def _load_fragments_map(self) -> None:
                """Load Fragments.txt (if present) into a name->url map.

                The file format is expected to be lines of the form:
                    Display Name: https://.../icon.png

                We populate multiple lookup keys for robustness: exact name,
                lower-stripped, and normalized (via _normalize_name).
                """
                try:
                    # Try a few likely locations for Fragments.txt
                    candidates = [
                        Path(__file__).resolve().parents[1] / 'Fragments.txt',
                        Path.cwd() / 'Fragments.txt',
                    ]
                    found = None
                    for p in candidates:
                        try:
                            if p.exists():
                                found = p
                                break
                        except Exception:
                            continue
                    if not found:
                        return
                    text = found.read_text(encoding='utf-8')
                    for ln in text.splitlines():
                        line = ln.strip()
                        if not line or line.startswith('#'):
                            continue
                        if ':' not in line:
                            continue
                        left, right = line.split(':', 1)
                        name = left.strip()
                        url = right.strip()
                        if not name or not url:
                            continue
                        # store several keys
                        try:
                            self._fragments_icon_map[name] = url
                        except Exception:
                            pass
                        try:
                            self._fragments_icon_map[name.lower().strip()] = url
                        except Exception:
                            pass
                        try:
                            nk = self._normalize_name(name)
                            if nk:
                                self._fragments_icon_map[nk] = url
                        except Exception:
                            pass
                except Exception:
                    return
            try:
                # load via QIcon from file which avoids raw bytes handling
                q = QIcon(str(p))
                item.setIcon(q)
                # also cache the icon for later (use pseudo-key by path)
                try:
                    self._icon_cache[str(p)] = q
                except Exception:
                    pass
                return True
            except Exception:
                return False
        except Exception:
            return False

    def _normalize_name(self, name: str) -> str:
        """Return a normalized form of an item name for robust matching.

        - lowercases
        - strips surrounding whitespace
        - removes parenthetical content (e.g. "(implicit)")
        - removes punctuation except spaces and alphanumerics
        - collapses multiple spaces
        """
        try:
            if not name or not isinstance(name, str):
                return ""
            s = name
            # remove parenthetical content
            import re

            s = re.sub(r"\([^)]*\)", "", s)
            # lowercase and strip
            s = s.lower().strip()
            # remove punctuation (keep alnum and space)
            s = re.sub(r"[^a-z0-9 ]+", "", s)
            # collapse spaces
            s = re.sub(r"\s+", " ", s)
            return s
        except Exception:
            try:
                return (name or "").lower().strip()
            except Exception:
                return ""

    def _find_icon_url_for_name(self, name: str) -> str | None:
        """Return an icon_url for the given item name using the persisted map.

        Tries exact match, trimmed match, and case-insensitive match to be
        tolerant of minor name variations between DB and UI.
        """
        try:
            if not name or not isinstance(name, str):
                return None
            # Try direct keys first
            try:
                v = self._icon_name_map.get(name)
                if v:
                    return v
            except Exception:
                pass
            # Try normalized key
            try:
                nk = self._normalize_name(name)
                if nk:
                    v = self._icon_name_map.get(nk)
                    if v:
                        return v
            except Exception:
                pass
            # Fallback: case-insensitive loop (slow but safe)
            try:
                lname = name.lower().strip()
                for k, v in self._icon_name_map.items():
                    try:
                        if isinstance(k, str) and k.lower().strip() == lname:
                            return v
                    except Exception:
                        continue
            except Exception:
                pass
        except Exception:
            pass
        return None

    def _on_table_scrolled(self):
        try:
            # debounce frequent scroll events
            if self._icon_prefetch_timer is not None:
                try:
                    self._icon_prefetch_timer.start(250)
                    return
                except Exception:
                    pass
            # fallback immediate
            self._download_visible_icons()
        except Exception:
            pass

    def _on_cell_hovered(self, row: int, column: int):
        try:
            if row < 0:
                return
            self._ensure_icon_for_row(row)
        except Exception:
            pass

    def _restore_state(self):
        """Restore UI state from local config and show latest saved snapshot for the selected type.

        This routine is intentionally simple and defensive: it reads the
        `config.json` if present, prefers a saved `last_type` that matches
        an existing combo entry (by itemData), falls back to Currency or the
        first entry, then loads the latest local snapshot for that type. It
        also restores the `refresh_all_types` list if present.
        """
        cfg_path = Path.home() / "AppData" / "Local" / "Predictinator" / "config.json"
        refresh_list = None
        try:
            if not cfg_path.exists():
                return
            raw = cfg_path.read_text(encoding='utf-8')
            data = json.loads(raw) if raw else {}
            last = data.get('last_type')
            refresh_list = data.get('refresh_all_types')
        except Exception:
            # can't read config: nothing to restore
            return

        # Normalize and ignore legacy BaseType names
        try:
            if last:
                try:
                    if str(last).lower().replace(' ', '') in ("basetype", "baseitem", "baseitemtype"):
                        last = None
                except Exception:
                    last = None
        except Exception:
            last = None

        # Find a matching index by itemData first
        idx = -1
        try:
            if last is not None:
                for i in range(self.type_combo.count()):
                    try:
                        if self.type_combo.itemData(i) == last:
                            idx = i
                            break
                    except Exception:
                        continue
        except Exception:
            idx = -1

        # Prefer Currency if no saved match
        if idx < 0:
            try:
                for i in range(self.type_combo.count()):
                    try:
                        if self.type_combo.itemData(i) == 'Currency' or self.type_combo.itemText(i).lower() == 'currency':
                            idx = i
                            break
                    except Exception:
                        continue
            except Exception:
                idx = -1

        # Final fallback: first entry
        if idx < 0 and self.type_combo.count() > 0:
            idx = 0

        # Apply selection and load latest snapshot
        if idx >= 0:
            try:
                self.type_combo.setCurrentIndex(idx)
            except Exception:
                pass

            # Resolve api_val defensively without additional nested try/except
            api_val = None
            try:
                api_val = self.type_combo.itemData(idx)
            except Exception:
                api_val = None

            if api_val:
                try:
                    self._load_latest_snapshot_for_type(api_val)
                except Exception:
                    pass

                # Persist a cleaned config (remove legacy tokens)
                try:
                    cfg_dir = Path.home() / "AppData" / "Local" / "Predictinator"
                    cfg_dir.mkdir(parents=True, exist_ok=True)
                    cfg_file = cfg_dir / "config.json"
                    to_write = {"last_type": api_val}
                    if isinstance(refresh_list, list) and refresh_list:
                        to_write["refresh_all_types"] = refresh_list
                    try:
                        cfg_file.write_text(json.dumps(to_write), encoding='utf-8')
                    except Exception:
                        pass
                except Exception:
                    pass

        # restore configured refresh-all list if present
        try:
            if isinstance(refresh_list, list) and refresh_list:
                self._refresh_all_types = [x for x in refresh_list if x]
            else:
                self._refresh_all_types = []
        except Exception:
            self._refresh_all_types = []

    def _save_state(self):
        """Save simple UI state (last selected type) to local config."""
        try:
            cfg_path = Path.home() / "AppData" / "Local" / "Predictinator"
            cfg_path.mkdir(parents=True, exist_ok=True)
            fp = cfg_path / "config.json"
            val = None
            try:
                val = self.type_combo.currentData()
            except Exception:
                val = None
            try:
                to_write = {"last_type": val}
                try:
                    if hasattr(self, '_refresh_all_types') and self._refresh_all_types:
                        to_write['refresh_all_types'] = self._refresh_all_types
                except Exception:
                    pass
                fp.write_text(json.dumps(to_write), encoding='utf-8')
            except Exception:
                pass
        except Exception:
            pass

    def _load_latest_snapshot_for_type(self, api_type: str):
        """Load the most recent local snapshot for api_type and populate the table."""
        try:
            if not api_type:
                return
            # support special 'Currency::Fragment' tokens by querying the
            # DB under the logical type (e.g. 'Fragment') which is how we store
            # currencyoverview snapshots in the DB.
            query_type = api_type
            try:
                if isinstance(api_type, str) and api_type.startswith("Currency::"):
                    query_type = api_type.split("::", 1)[1]
            except Exception:
                query_type = api_type

            # Try a few fallbacks: stored snapshots may exist under several
            # historical tokens (e.g. 'Fragment', 'Currency::Fragment', 'Currency').
            snaps = db.get_latest_snapshot_for_type(query_type)
            tried = [query_type]
            if not snaps:
                # If we were given 'Currency::X' try the full token too
                try:
                    if isinstance(api_type, str) and api_type not in tried:
                        snaps = db.get_latest_snapshot_for_type(api_type)
                        tried.append(api_type)
                except Exception:
                    pass
            if not snaps:
                # Try the generic 'Currency' snapshot (older runs may have used this)
                try:
                    if 'Currency' not in tried:
                        snaps = db.get_latest_snapshot_for_type('Currency')
                        tried.append('Currency')
                except Exception:
                    pass
            if not snaps:
                # Final fallback: try a sanitized display-name token matching
                # how older code synthesized API tokens from names.
                try:
                    txt = None
                    try:
                        txt = self.type_combo.itemText(self.type_combo.currentIndex())
                    except Exception:
                        txt = None
                    if txt and isinstance(txt, str):
                        san = ''.join(ch for ch in txt if ch.isalnum())
                        if san and san not in tried:
                            snaps = db.get_latest_snapshot_for_type(san)
                            tried.append(san)
                except Exception:
                    pass

            # If still no snapshot found, clear the table so the UI reflects no saved data
            if not snaps:
                try:
                    QApplication.instance().postEvent(self, _UpdateTableEvent([]))
                except Exception:
                    try:
                        self._populate_table([])
                    except Exception:
                        pass
                return
            rows = []
            for name, chaos in snaps:
                try:
                    # attempt to attach a known icon URL for this item from the persisted map
                    icon = None
                    try:
                        # use robust lookup that tries exact, normalized and
                        # case-insensitive matches
                        icon = self._find_icon_url_for_name(name)
                    except Exception:
                        icon = None
                    rows.append({"name": name, "chaosValue": chaos, "score": 0.0, "type": query_type, "raw": None, "icon": icon})
                except Exception:
                    continue
            # sort rows similar to _fetch_and_update (score used; here zeros)
            QApplication.instance().postEvent(self, _UpdateTableEvent(rows))
        except Exception:
            pass

    def closeEvent(self, event):
        try:
            self._save_state()
        except Exception:
            pass
        try:
            super().closeEvent(event)
        except Exception:
            try:
                event.accept()
            except Exception:
                pass

    def _ensure_icon_for_row(self, row: int):
        """Ensure icon for a single row is available (download if needed)."""
        try:
            it = self.table.item(row, 0)
            if it is None:
                return
            try:
                icon_url = it.data(Qt.UserRole + 3)
            except Exception:
                icon_url = None

            # If there's no icon_url set on the row, consult the
            # Fragments.txt mapping loaded at startup and use that URL.
            # This lets hover-triggered downloads use the explicit URL the
            # user provided in Fragments.txt even if the row_type wasn't set.
            if (not icon_url or not isinstance(icon_url, str)):
                try:
                    nm = it.text() or ''
                    found_url = None
                    try:
                        # exact
                        found_url = self._fragments_icon_map.get(nm)
                    except Exception:
                        found_url = None
                    if not found_url:
                        try:
                            found_url = self._fragments_icon_map.get(nm.lower().strip())
                        except Exception:
                            found_url = None
                    if not found_url:
                        try:
                            found_url = self._fragments_icon_map.get(self._normalize_name(nm))
                        except Exception:
                            found_url = None
                    if found_url:
                        try:
                            try:
                                print(f"[icons] fragment map hit: {nm} -> {found_url}")
                            except Exception:
                                pass
                            it.setData(Qt.UserRole + 3, found_url)
                            icon_url = found_url
                        except Exception:
                            pass
                except Exception:
                    pass
            if not icon_url or not isinstance(icon_url, str):
                return
            if icon_url in self._icon_cache:
                self._apply_icon_to_table(it.text(), self._icon_cache[icon_url])
                return

            # Synchronously check disk cache first and apply if present
            try:
                b = self._read_icon_bytes_from_disk(icon_url)
                if b:
                    self._icon_bytes_by_url[icon_url] = b
                    if DEBUG:
                        try:
                            print(f"[icons] disk hit (sync): {icon_url}")
                        except Exception:
                            pass

                    def _apply_from_disk():
                        try:
                            pm = QPixmap()
                            pm.loadFromData(b)
                            try:
                                size = self.table.iconSize()
                                if size and not size.isEmpty():
                                    pm = pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                            except Exception:
                                pass
                            qicon = QIcon(pm)
                            self._icon_cache[icon_url] = qicon
                            self._apply_icon_to_table(it.text(), qicon)
                        except Exception:
                            pass

                    QApplication.instance().postEvent(self, _CallableEvent(_apply_from_disk))
                    return
            except Exception:
                pass

            if icon_url in self._icon_downloads_in_progress:
                return

            # mark and spawn a download task for this single icon (use executor)
            try:
                try:
                    print(f"[icons] scheduling download for hover: {icon_url} (name={it.text()})")
                except Exception:
                    pass
                self._icon_downloads_in_progress.add(icon_url)
                try:
                    self._icon_executor.submit(self._download_icon_for_url, icon_url, it.text())
                except Exception:
                    # fallback to raw thread
                    t = threading.Thread(target=lambda: self._download_icon_for_url(icon_url, it.text()), daemon=True)
                    t.start()
            except Exception:
                try:
                    self._icon_downloads_in_progress.discard(icon_url)
                except Exception:
                    pass
        except Exception:
            pass

    def _download_icon_for_url(self, icon_url: str, name: str):
        """Download a single icon, use disk cache if available, and apply it to the table."""
        try:
            if DEBUG:
                try:
                    print(f"[icons] download start: {icon_url} for {name}")
                except Exception:
                    pass
            # try disk cache first
            try:
                urlbase = icon_url.split('?')[0]
                ext = os.path.splitext(urlbase)[1] or '.bin'
                sha = hashlib.sha256(icon_url.encode('utf-8')).hexdigest()
                fn = sha + ext
                fpath = self._icon_cache_dir / fn
                if fpath.exists():
                    b = fpath.read_bytes()
                    self._icon_bytes_by_url[icon_url] = b
                    # Create QPixmap/QIcon on the main thread to avoid Qt thread issues
                    def done_from_disk(b=b, name=name, icon_url=icon_url):
                        try:
                            pm = QPixmap()
                            pm.loadFromData(b)
                            try:
                                size = self.table.iconSize()
                                if size and not size.isEmpty():
                                    pm = pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                            except Exception:
                                pass
                            qicon = QIcon(pm)
                            self._icon_cache[icon_url] = qicon
                            self._apply_icon_to_table(name, qicon)
                        except Exception:
                            pass

                    if DEBUG:
                        try:
                            print(f"[icons] disk hit: {fpath}")
                        except Exception:
                            pass
                    # persist name->icon mapping so future snapshot loads can show icons
                    try:
                        if name:
                            try:
                                # store original, simple-lower and normalized keys to improve matching
                                self._icon_name_map[name] = icon_url
                                try:
                                    k = name.strip().lower()
                                    if k and k not in self._icon_name_map:
                                        self._icon_name_map[k] = icon_url
                                except Exception:
                                    pass
                                try:
                                    nk = self._normalize_name(name)
                                    if nk and nk not in self._icon_name_map:
                                        self._icon_name_map[nk] = icon_url
                                except Exception:
                                    pass
                                try:
                                    self._icon_name_map_path.parent.mkdir(parents=True, exist_ok=True)
                                    self._icon_name_map_path.write_text(json.dumps(self._icon_name_map), encoding='utf-8')
                                    if DEBUG:
                                        try:
                                            print(f"[icons] persisted icon_name_map entry for '{name}'")
                                        except Exception:
                                            pass
                                except Exception:
                                    pass
                            except Exception:
                                pass
                    except Exception:
                        pass
                    QApplication.instance().postEvent(self, _CallableEvent(done_from_disk))
                    return
            except Exception:
                pass

            # network fetch
            try:
                fetch_url = icon_url if icon_url.startswith("http") else ("https://web.poecdn.com" + icon_url)
                resp = requests.get(fetch_url, timeout=6)
                if resp.status_code == 200 and resp.content:
                    b = resp.content
                    self._icon_bytes_by_url[icon_url] = b
                    # attempt to persist to disk (best-effort)
                    try:
                        urlbase = icon_url.split('?')[0]
                        ext = os.path.splitext(urlbase)[1] or '.bin'
                        sha = hashlib.sha256(icon_url.encode('utf-8')).hexdigest()
                        fn = sha + ext
                        fpath = self._icon_cache_dir / fn
                        try:
                            fpath.write_bytes(b)
                            if DEBUG:
                                try:
                                    print(f"[icons] wrote {fpath}")
                                except Exception:
                                    pass
                        except Exception:
                            try:
                                if DEBUG:
                                    print(f"[icons] failed to write {fpath}")
                            except Exception:
                                pass
                            pass
                    except Exception:
                        pass
                    # persist name->icon mapping so future snapshot loads can show icons
                    try:
                        if name:
                            try:
                                self._icon_name_map[name] = icon_url
                                try:
                                    k = name.strip().lower()
                                    if k and k not in self._icon_name_map:
                                        self._icon_name_map[k] = icon_url
                                except Exception:
                                    pass
                                try:
                                    nk = self._normalize_name(name)
                                    if nk and nk not in self._icon_name_map:
                                        self._icon_name_map[nk] = icon_url
                                except Exception:
                                    pass
                                try:
                                    self._icon_name_map_path.parent.mkdir(parents=True, exist_ok=True)
                                    self._icon_name_map_path.write_text(json.dumps(self._icon_name_map), encoding='utf-8')
                                    if DEBUG:
                                        try:
                                            print(f"[icons] persisted icon_name_map entry for '{name}'")
                                        except Exception:
                                            pass
                                except Exception:
                                    pass
                            except Exception:
                                pass
                    except Exception:
                        pass

                    # create QPixmap/QIcon on the main thread
                    def done_from_net(b=b, name=name, icon_url=icon_url):
                        try:
                            pm = QPixmap()
                            pm.loadFromData(b)
                            try:
                                size = self.table.iconSize()
                                if size and not size.isEmpty():
                                    pm = pm.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                            except Exception:
                                pass
                            qicon = QIcon(pm)
                            self._icon_cache[icon_url] = qicon
                            self._apply_icon_to_table(name, qicon)
                        except Exception:
                            pass

                    if DEBUG:
                        try:
                            print(f"[icons] fetched from network: {fetch_url} (len={len(b)})")
                        except Exception:
                            pass
                    QApplication.instance().postEvent(self, _CallableEvent(done_from_net))
            except Exception:
                pass
        finally:
            try:
                self._icon_downloads_in_progress.discard(icon_url)
            except Exception:
                pass

    def _download_icon_bytes_for_test(self, icon_url: str) -> bool:
        """Test helper: synchronously download icon bytes and write to disk cache.

        This helper performs only network + disk I/O and does NOT create
        QPixmap/QIcon objects, so it is safe to call from tests without
        depending on the Qt main-thread for object creation.

        Returns True if bytes were written to disk (or already existed),
        False otherwise.
        """
        try:
            if not icon_url or not isinstance(icon_url, str):
                return False
            # Normalize relative PoE.Ninja CDN paths to web.poecdn.com
            fetch_url = icon_url if icon_url.startswith("http") else ("https://web.poecdn.com" + icon_url)
            # attempt disk path
            try:
                urlbase = icon_url.split('?')[0]
                ext = os.path.splitext(urlbase)[1] or '.bin'
                sha = hashlib.sha256(icon_url.encode('utf-8')).hexdigest()
                fn = sha + ext
                fpath = self._icon_cache_dir / fn
                if fpath.exists():
                    return True
            except Exception:
                pass

            # fetch
            try:
                resp = requests.get(fetch_url, timeout=8)
                if resp.status_code == 200 and resp.content:
                    b = resp.content
                    try:
                        fpath.write_bytes(b)
                        return True
                    except Exception:
                        # try fallback: write with .bin
                        try:
                            fpath2 = self._icon_cache_dir / (sha + '.bin')
                            fpath2.write_bytes(b)
                            return True
                        except Exception:
                            return False
                return False
            except Exception:
                return False
        except Exception:
            return False

    def _prune_icon_cache(self):
        """Prune the on-disk icon cache by age and total size.

        This runs in a background thread. It is best-effort and will not
        raise on errors.
        """
        try:
            if DEBUG:
                try:
                    print("[icons] starting prune")
                except Exception:
                    pass
            if not self._icon_cache_dir.exists():
                return
            # remove files older than max age
            try:
                cutoff = time.time() - (self._icon_cache_max_age_days * 86400)
                files = []
                total = 0
                for p in self._icon_cache_dir.iterdir():
                    try:
                        if not p.is_file():
                            continue
                        stat = p.stat()
                        mtime = stat.st_mtime
                        size = stat.st_size
                        files.append((p, mtime, size))
                        total += size
                    except Exception:
                        continue
                # age-based removal
                removed = 0
                for p, mtime, size in files:
                    try:
                        if mtime < cutoff:
                            p.unlink()
                            total -= size
                            removed += 1
                    except Exception:
                        pass
                if DEBUG:
                    try:
                        print(f"[icons] pruned {removed} old files, total now {total} bytes")
                    except Exception:
                        pass
                # if still too large, remove oldest until under limit
                if total > self._icon_cache_max_bytes:
                    files.sort(key=lambda t: t[1])
                    for p, mtime, size in files:
                        try:
                            if total <= self._icon_cache_max_bytes:
                                break
                            if p.exists():
                                p.unlink()
                                total -= size
                        except Exception:
                            pass
                    if DEBUG:
                        try:
                            print(f"[icons] size-based prune finished, total {total}")
                        except Exception:
                            pass
            except Exception:
                pass
        except Exception:
            pass

    def on_refresh_clicked(self):
        league = self.league_combo.currentText().strip()
        if not league:
            QMessageBox.warning(self, "League required", "Please enter a league name.")
            return
        # selected API type is stored as the combo's userData; prefer it
        item_type = self.type_combo.currentData()

        # update client league
        self.client.league = league

        self.status_label.setText(f"Fetching {item_type} for {league}...")
        self.refresh_btn.setEnabled(False)

        # fetch in background thread to avoid blocking GUI
        try:
            thread = threading.Thread(target=self._fetch_and_update, args=(item_type,), daemon=True)
            thread.start()
        except Exception:
            # fallback: run directly (shouldn't happen normally)
            try:
                self._fetch_and_update(item_type)
            except Exception:
                pass
    def on_refresh_all_clicked(self):
        """Sequentially refresh every type listed in the Type combo.

        This runs on a background thread and calls the existing
        _fetch_and_update method for each type in sequence. It posts a
        completion callable to the main thread when finished.
        """
        league = self.league_combo.currentText().strip()
        if not league:
            QMessageBox.warning(self, "League required", "Please enter a league name.")
            return

        # update client league
        self.client.league = league

        self.status_label.setText(f"Refreshing all types for {league}...")
        try:
            self.refresh_all_btn.setEnabled(False)
        except Exception:
            pass

        def _worker():
            try:
                # If user configured a subset of types for Refresh All, prefer that
                types = []
                try:
                    if hasattr(self, '_refresh_all_types') and self._refresh_all_types:
                        # ensure configured types still exist in the combo
                        for t in self._refresh_all_types:
                            for i in range(self.type_combo.count()):
                                try:
                                    if self.type_combo.itemData(i) == t:
                                        types.append(t)
                                        break
                                except Exception:
                                    continue
                    else:
                        types = [self.type_combo.itemData(i) for i in range(self.type_combo.count())]
                except Exception:
                    types = [self.type_combo.itemData(i) for i in range(self.type_combo.count())]
                for t in types:
                    try:
                        # call _fetch_and_update synchronously from background thread
                        if not t:
                            continue
                        self._fetch_and_update(t)
                        # small delay to avoid aggressive hammering
                        time.sleep(0.3)
                    except Exception:
                        pass
            finally:
                def _done():
                    try:
                        self.status_label.setText("Refresh All complete")
                        self.refresh_all_btn.setEnabled(True)
                    except Exception:
                        pass

                try:
                    QApplication.instance().postEvent(self, _CallableEvent(_done))
                except Exception:
                    try:
                        _done()
                    except Exception:
                        pass

        threading.Thread(target=_worker, daemon=True).start()
    def on_prune_cache_clicked(self):
        """Handler for the 'Prune Cache' button: run prune in background and
        post a small notification to the main thread when complete."""
        # Support optional caller button so dialog buttons can be re-enabled
        # when the background prune completes. The button passed should be a
        # QPushButton instance (or None).
        def _inner(caller_btn=None):
            try:
                # footer prune button may have been removed; toggle only if present
                try:
                    pb = getattr(self, 'prune_btn', None)
                    if pb is not None:
                        pb.setEnabled(False)
                except Exception:
                    pass
                if caller_btn is not None:
                    try:
                        caller_btn.setEnabled(False)
                    except Exception:
                        pass

                self._prune_icon_cache()

                def _done():
                    try:
                        self.status_label.setText("Icon cache prune complete")
                        QMessageBox.information(self, "Prune cache", "Icon cache prune complete")
                    except Exception:
                        pass
                    try:
                        pb = getattr(self, 'prune_btn', None)
                        if pb is not None:
                            pb.setEnabled(True)
                    except Exception:
                        pass
                    if caller_btn is not None:
                        try:
                            caller_btn.setEnabled(True)
                        except Exception:
                            pass

                QApplication.instance().postEvent(self, _CallableEvent(_done))
            except Exception as e:
                def _err():
                    try:
                        QMessageBox.critical(self, "Prune cache error", str(e))
                    except Exception:
                        pass
                    try:
                        pb = getattr(self, 'prune_btn', None)
                        if pb is not None:
                            pb.setEnabled(True)
                    except Exception:
                        pass
                    if caller_btn is not None:
                        try:
                            caller_btn.setEnabled(True)
                        except Exception:
                            pass

                QApplication.instance().postEvent(self, _CallableEvent(_err))

        # start worker thread
        t = threading.Thread(target=lambda: _inner(None), daemon=True)
        t.start()

        # expose a variant that accepts a caller button
        def _start_with_caller(btn):
            t2 = threading.Thread(target=lambda: _inner(btn), daemon=True)
            t2.start()

        # store helper so callers (like settings dialog) can use it
        self._start_prune_with_caller = _start_with_caller

    def _fetch_and_update(self, item_type: str):
        try:
            # quick check: fetch currency overview to determine Divine Orb rate/icon
            try:
                currencies = self.client.fetch_overview("Currency")
                # Prefer exact matches for 'Divine Orb' and 'Chaos Orb'. If exact
                # entries are not found, fall back to the previous contains-based
                # heuristic so we still get a reasonable icon when PoE.Ninja differs.
                found_divine = False
                found_chaos = False
                for c in currencies:
                    nm = (c.get("name") or "")
                    try:
                        if isinstance(nm, str):
                            name_norm = nm.strip().lower()
                            # exact-name preference
                            if not found_divine and name_norm == "divine orb":
                                found_divine = True
                                v = c.get("chaosValue")
                                if v is not None:
                                    self._divine_rate = float(v)
                                icon_url = c.get("icon")
                                if icon_url and isinstance(icon_url, str):
                                    try:
                                        fetch_url = icon_url if icon_url.startswith("http") else ("https://web.poecdn.com" + icon_url)
                                        resp = requests.get(fetch_url, timeout=6)
                                        if resp.status_code == 200 and resp.content:
                                            self._divine_icon_bytes = resp.content
                                    except Exception:
                                        pass
                            if not found_chaos and name_norm == "chaos orb":
                                found_chaos = True
                                icon_url = c.get("icon")
                                if icon_url and isinstance(icon_url, str):
                                    try:
                                        fetch_url = icon_url if icon_url.startswith("http") else ("https://web.poecdn.com" + icon_url)
                                        resp = requests.get(fetch_url, timeout=6)
                                        if resp.status_code == 200 and resp.content:
                                            self._chaos_icon_bytes = resp.content
                                    except Exception:
                                        pass
                    except Exception:
                        pass
                # fallback: if exact entries weren't found, try a looser match
                if (not found_divine) or (not found_chaos):
                    for c in currencies:
                        nm = (c.get("name") or "")
                        try:
                            if isinstance(nm, str):
                                name_norm = nm.strip().lower()
                                if not found_divine and "divine" in name_norm:
                                    found_divine = True
                                    v = c.get("chaosValue")
                                    if v is not None:
                                        self._divine_rate = float(v)
                                    icon_url = c.get("icon")
                                    if icon_url and isinstance(icon_url, str):
                                        try:
                                            fetch_url = icon_url if icon_url.startswith("http") else ("https://web.poecdn.com" + icon_url)
                                            resp = requests.get(fetch_url, timeout=6)
                                            if resp.status_code == 200 and resp.content:
                                                self._divine_icon_bytes = resp.content
                                        except Exception:
                                            pass
                                if not found_chaos and "chaos" in name_norm:
                                    found_chaos = True
                                    icon_url = c.get("icon")
                                    if icon_url and isinstance(icon_url, str):
                                        try:
                                            fetch_url = icon_url if icon_url.startswith("http") else ("https://web.poecdn.com" + icon_url)
                                            resp = requests.get(fetch_url, timeout=6)
                                            if resp.status_code == 200 and resp.content:
                                                self._chaos_icon_bytes = resp.content
                                        except Exception:
                                            pass
                        except Exception:
                            pass
            except Exception:
                # don't let the divine lookup break the main fetch
                pass
            items = self.client.fetch_overview(item_type)
            # compute predictions and attach type/raw so downstream UI can use them
            rows = []
            for it in items:
                p = predict_item(it)
                # prefer the logical type returned by the client (so
                # currencyoverview items like Fragment are stored as
                # 'Fragment' not 'Currency::Fragment')
                p["type"] = it.get("type") or item_type
                p["raw"] = it.get("raw")
                # forward icon url if provided by the API
                p["icon"] = it.get("icon")
                rows.append(p)
            # sort by absolute score descending
            rows.sort(key=lambda r: abs(r.get("score", 0.0)), reverse=True)
            # update UI on main thread
            QApplication.instance().postEvent(self, _UpdateTableEvent(rows))
        except Exception as e:
            QApplication.instance().postEvent(self, _ErrorEvent(str(e)))

    def customEvent(self, event):
        # handle our posted events
        if isinstance(event, _UpdateTableEvent):
            if DEBUG:
                print(f"[GUI] received _UpdateTableEvent rows={len(event.rows)}")
            self._populate_table(event.rows)
            # After populating, immediately apply any cached icons for visible rows
            try:
                api_type = None
                try:
                    if event.rows and isinstance(event.rows, list) and len(event.rows) > 0:
                        api_type = event.rows[0].get('type')
                except Exception:
                    api_type = None
                if api_type:
                    try:
                        self._apply_cached_icons_for_visible_rows(api_type)
                    except Exception:
                        pass
            except Exception:
                pass
            self.status_label.setText("Last refresh complete")
            self.refresh_btn.setEnabled(True)
        elif isinstance(event, _ErrorEvent):
            self.status_label.setText("Error during fetch")
            QMessageBox.critical(self, "Fetch error", event.message)
            self.refresh_btn.setEnabled(True)
        elif isinstance(event, _CallableEvent):
            # run a small callable posted from background threads
            try:
                event.call()
            except Exception:
                pass

    def _populate_table(self, rows: List[dict]):
        # Disable sorting while populating to avoid Qt re-ordering causing empty-looking cells
        was_sorting = self.table.isSortingEnabled()
        if was_sorting:
            self.table.setSortingEnabled(False)

        self.table.setRowCount(0)
        for r in rows:
            row = self.table.rowCount()
            self.table.insertRow(row)
            name_item = QTableWidgetItem(str(r.get("name", "")))
            # Special-case: items with 'Scouting Report' should always use the
            # official scouting report icon URL (PoE CDN). This overrides any
            # API-provided icon so prefetch/download will fetch the right image.
            try:
                name_str = str(r.get("name", ""))
            except Exception:
                name_str = ""
            # tooltip shows full name when truncated in the table
            try:
                name_item.setToolTip(str(r.get("name", "")))
            except Exception:
                pass
            # Prefer embedded packaged icon by item name when available
            try:
                try:
                    if self._apply_embedded_icon_to_item(name_item, name_str):
                        # also persist a pseudo-mapping so other flows can reuse
                        try:
                            if name_str and name_str not in self._icon_name_map:
                                self._icon_name_map[name_str] = str(self._embedded_icons_dir / (self._normalize_name(name_str) + '.png'))
                        except Exception:
                            pass
                except Exception:
                    pass
            except Exception:
                pass
            name_item.setFlags(name_item.flags() ^ Qt.ItemIsEditable)
            # store the item type for precise history lookups, and raw data if present
            if r.get("type") is not None:
                name_item.setData(Qt.UserRole, r.get("type"))
            if r.get("raw") is not None:
                name_item.setData(Qt.UserRole + 1, r.get("raw"))
            # store the API-provided icon URL (if any) so hover/scroll can prefetch
            scouting_icon = "https://web.poecdn.com/gen/image/WzI1LDE0LHsiZiI6IjJESXRlbXMvQ3VycmVuY3kvU2NvdXRpbmdSZXBvcnQiLCJ3IjoxLCJoIjoxLCJzY2FsZSI6MX1d/584635f3c8/ScoutingReport.png"
            if "Scouting Report" in name_str:
                try:
                    name_item.setData(Qt.UserRole + 3, scouting_icon)
                except Exception:
                    pass
            else:
                if r.get("icon") is not None:
                    try:
                        name_item.setData(Qt.UserRole + 3, r.get("icon"))
                    except Exception:
                        pass
            self.table.setItem(row, 0, name_item)

            chaos = r.get("chaosValue")
            # Decide whether to display price in Chaos or in Divine Orbs.
            # If the chaos price is >= 300 and we have a divine conversion rate
            # prefer showing the price in Divine Orbs (icon + number). The tooltip
            # will always show the precise Chaos value for reference.
            try:
                display_text = self._format_chaos(chaos)
            except Exception:
                display_text = "—"

            show_as_divine = False
            try:
                if chaos is not None:
                    divine_rate = self._divine_rate or self._get_divine_rate(rows)
                    if divine_rate and float(chaos) >= 300:
                        try:
                            div_val = float(chaos) / float(divine_rate)
                            display_text = f"{div_val:.2f}"
                            show_as_divine = True
                        except Exception:
                            show_as_divine = False
            except Exception:
                show_as_divine = False

            chaos_item = NumericTableItem(display_text, float(chaos) if chaos is not None else None)
            # choose the appropriate icon: Divine orb when showing divines, else Chaos orb
            try:
                if show_as_divine:
                    if self._divine_icon_bytes:
                        pm = QPixmap()
                        pm.loadFromData(self._divine_icon_bytes)
                        chaos_item.setIcon(QIcon(pm))
                    else:
                        icon = self._get_divine_icon()
                        if icon is not None:
                            chaos_item.setIcon(icon)
                else:
                    if self._chaos_icon_bytes:
                        pm = QPixmap()
                        pm.loadFromData(self._chaos_icon_bytes)
                        chaos_item.setIcon(QIcon(pm))
                    else:
                        icon = self._get_chaos_icon()
                        if icon is not None:
                            chaos_item.setIcon(icon)
            except Exception:
                try:
                    if show_as_divine:
                        icon = self._get_divine_icon()
                        if icon is not None:
                            chaos_item.setIcon(icon)
                    else:
                        icon = self._get_chaos_icon()
                        if icon is not None:
                            chaos_item.setIcon(icon)
                except Exception:
                    pass

            # Tooltip: always show the precise Chaos value for clarity
            try:
                if chaos is not None:
                    chaos_item.setToolTip(f"{float(chaos):.6f} Chaos")
            except Exception:
                try:
                    if chaos is not None:
                        chaos_item.setToolTip(f"{chaos}")
                except Exception:
                    pass
            chaos_item.setFlags(chaos_item.flags() ^ Qt.ItemIsEditable)
            # store raw numeric chaos on the item for export and tooltips
            try:
                chaos_item.setData(Qt.UserRole + 2, float(chaos) if chaos is not None else None)
            except Exception:
                pass
            try:
                if chaos is not None:
                    chaos_item.setToolTip(f"{float(chaos):.6f}")
            except Exception:
                pass
            self.table.setItem(row, 1, chaos_item)

            # Trend prediction: interpret `score` as an expected fractional change
            # over the coming period and present it as a percent. If your
            # prediction pipeline uses a different scale adjust accordingly.
            try:
                # predictor.score is already a percent (e.g. 2.5 means +2.5%)
                score_val = float(r.get('score', 0.0))
            except Exception:
                score_val = 0.0
            pred_pct = score_val
            score_item = NumericTableItem(f"{pred_pct:+.2f}%", float(pred_pct))
            score_item.setFlags(score_item.flags() ^ Qt.ItemIsEditable)
            try:
                if pred_pct >= 0:
                    score_item.setForeground(Qt.green)
                else:
                    score_item.setForeground(Qt.red)
            except Exception:
                pass
            score_item.setToolTip("Predicted percent change over next 1 day")
            self.table.setItem(row, 2, score_item)

            # Compute % change over the last 7 days (or since day 1 if less data).
            pct_text = "—"
            try:
                hist = []
                try:
                    hist = db.get_history(name_str, r.get('type')) or []
                except Exception:
                    hist = []
                if hist:
                    # assume hist is list of (ts, value) sorted ascending
                    last_ts, last_val = hist[-1]
                    last_val = float(last_val) if last_val is not None else None
                    target_ts = int(last_ts) - (7 * 86400)
                    earlier_val = None
                    for ts, val in hist:
                        try:
                            if int(ts) >= target_ts:
                                earlier_val = float(val) if val is not None else None
                                break
                        except Exception:
                            continue
                    if earlier_val is None:
                        try:
                            earlier_val = float(hist[0][1]) if hist[0][1] is not None else None
                        except Exception:
                            earlier_val = None

                    if last_val is not None and earlier_val not in (None, 0):
                        pct = ((last_val - earlier_val) / earlier_val) * 100.0
                        pct_text = f"{pct:.2f}%"
                    elif last_val is not None and earlier_val in (0, None):
                        pct_text = "—"
            except Exception:
                pct_text = "—"

            pct_item = QTableWidgetItem(pct_text)
            pct_item.setFlags(pct_item.flags() ^ Qt.ItemIsEditable)
            try:
                if pct_text != "—":
                    if pct_text.startswith("-"):
                        pct_item.setForeground(Qt.red)
                    else:
                        pct_item.setForeground(Qt.green)
            except Exception:
                pass
            pct_item.setToolTip("% change over last 7 days (or since day 1)")
            self.table.setItem(row, 3, pct_item)

            up = r.get("up", False)
            pred_item = QTableWidgetItem("▲ Up" if up else "▼ Down")
            pred_item.setFlags(pred_item.flags() ^ Qt.ItemIsEditable)
            if up:
                pred_item.setForeground(Qt.green)
            else:
                pred_item.setForeground(Qt.red)
            self.table.setItem(row, 4, pred_item)

            # Prefer an explicit model confidence (from regressor ensemble) if present,
            # otherwise fall back to classifier probability.
            model_conf = r.get("model_confidence")
            model_prob = r.get("model_prob")
            display_conf = None
            if model_conf is not None:
                try:
                    display_conf = float(model_conf)
                except Exception:
                    display_conf = None
            elif model_prob is not None:
                try:
                    display_conf = float(model_prob)
                except Exception:
                    display_conf = None

            if display_conf is None:
                mp_item = QTableWidgetItem("—")
            else:
                try:
                    mp_item = QTableWidgetItem(f"{display_conf*100:.2f}%")
                except Exception:
                    mp_item = QTableWidgetItem(f"{display_conf:.2f}")
            mp_item.setFlags(mp_item.flags() ^ Qt.ItemIsEditable)
            self.table.setItem(row, 5, mp_item)

        # Progressive icon loading: download icons only for visible rows first.
        try:
            # Apply any icons already present on disk for all rows immediately
            # (do not trigger network). We perform disk reads in a background
            # thread and post main-thread callables to create QPixmaps/QIcons so
            # the UI remains responsive while cached icons appear quickly.
            try:
                threading.Thread(target=self._apply_all_cached_icons, daemon=True).start()
            except Exception:
                # fallback: try synchronous (best-effort)
                try:
                    self._apply_all_cached_icons()
                except Exception:
                    pass
            # Kick off background downloads for any remaining visible icons
            self._download_visible_icons()
        except Exception:
            pass

        try:
            self._notify_high_confidence(rows)
        except Exception:
            pass
        # restore sorting state
        if was_sorting:
            self.table.setSortingEnabled(True)

    def _notify_high_confidence(self, rows: List[dict]):
        # Show Windows toast notifications for very high/low confidence. Wrapped
        # in try/except and using threaded=True to avoid interfering with the
        # Qt event loop (some environments raise WNDPROC/LRESULT TypeErrors).
        if toaster is None:
            return
        for r in rows:
            prob = r.get("model_prob")
            name = r.get("name")
            if prob is None:
                continue
            try:
                if prob >= 0.9:
                    toaster.show_toast("Predictinator", f"High confidence UP: {name} ({prob:.2f})", duration=5, threaded=True)
                elif prob <= 0.1:
                    toaster.show_toast("Predictinator", f"High confidence DOWN: {name} ({prob:.2f})", duration=5, threaded=True)
            except Exception as e:
                if DEBUG:
                    print(f"[GUI] toast error: {e}")

    def on_auto_changed(self, state: int):
        enabled = state == Qt.Checked
        if enabled:
            self._start_auto()
        else:
            self._stop_auto()

    def on_settings_clicked(self):
        """Open a small settings dialog offering Auto-Update toggle and Prune Cache."""
        try:
            dlg = QDialog(self)
            dlg.setWindowTitle("Settings")
            layout = QVBoxLayout(dlg)

            # Auto-update checkbox (synced with main UI)
            auto_cb = QCheckBox("Auto-update")
            try:
                auto_cb.setChecked(self._auto_enabled)
            except Exception:
                pass
            auto_cb.stateChanged.connect(lambda s: self.set_auto_enabled(s == Qt.Checked))
            layout.addWidget(auto_cb)

            layout.addSpacing(8)

            # Prune cache button (uses same background worker as footer)
            prune_btn = QPushButton("Prune Cache")
            def _do_prune():
                try:
                    if hasattr(self, "_start_prune_with_caller"):
                        self._start_prune_with_caller(prune_btn)
                    else:
                        # fallback to original method
                        self.on_prune_cache_clicked()
                except Exception:
                    pass

            prune_btn.clicked.connect(_do_prune)
            layout.addWidget(prune_btn)

            # View training history
            hist_btn = QPushButton("View Training History")
            def _view_history():
                try:
                    dlg2 = QDialog(self)
                    dlg2.setWindowTitle("Training History")
                    v2 = QVBoxLayout(dlg2)
                    info_lbl = QLabel("Recent training runs (training_history.log)")
                    v2.addWidget(info_lbl)
                    txt = QLabel()
                    txt.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
                    # read last 100 lines from log if available
                    try:
                        lp = Path.home() / "AppData" / "Local" / "Predictinator" / "training_history.log"
                        if lp.exists():
                            with open(lp, "r", encoding="utf-8") as f:
                                lines = f.read().strip().splitlines()
                                last = lines[-100:]
                                txt.setText("\n".join(last[::-1]))
                        else:
                            txt.setText("No training history found.")
                    except Exception as e:
                        txt.setText(f"Error reading log: {e}")
                    from PySide6.QtWidgets import QScrollArea
                    sa = QScrollArea()
                    sa.setWidgetResizable(True)
                    sa.setWidget(txt)
                    v2.addWidget(sa)
                    close2 = QPushButton("Close")
                    close2.clicked.connect(dlg2.accept)
                    v2.addWidget(close2)
                    dlg2.exec()
                except Exception:
                    pass

            hist_btn.clicked.connect(_view_history)
            layout.addWidget(hist_btn)

            # Close button (added after Configure Refresh All button so it appears below)
            close_btn = QPushButton("Close")
            close_btn.clicked.connect(dlg.accept)

            # Configure which categories Refresh All should iterate
            def _configure_refresh_all():
                try:
                    d2 = QDialog(self)
                    d2.setWindowTitle("Configure Refresh All")
                    v = QVBoxLayout(d2)
                    from PySide6.QtWidgets import QListWidget, QListWidgetItem, QDialogButtonBox
                    lw = QListWidget()
                    # populate with all available types
                    for i in range(self.type_combo.count()):
                        try:
                            display = self.type_combo.itemText(i)
                            api_val = self.type_combo.itemData(i)
                            it = QListWidgetItem(display)
                            it.setData(Qt.UserRole, api_val)
                            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
                            # pre-check if in current config
                            try:
                                if hasattr(self, '_refresh_all_types') and api_val in self._refresh_all_types:
                                    it.setCheckState(Qt.Checked)
                                else:
                                    it.setCheckState(Qt.Unchecked)
                            except Exception:
                                it.setCheckState(Qt.Unchecked)
                            lw.addItem(it)
                        except Exception:
                            continue
                    v.addWidget(lw)
                    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
                    v.addWidget(buttons)
                    def _on_ok():
                        try:
                            sel = []
                            for idx in range(lw.count()):
                                try:
                                    itm = lw.item(idx)
                                    if itm.checkState() == Qt.Checked:
                                        val = itm.data(Qt.UserRole)
                                        if val:
                                            sel.append(val)
                                except Exception:
                                    continue
                            self._refresh_all_types = sel
                            # persist to config
                            try:
                                cfg_dir = Path.home() / "AppData" / "Local" / "Predictinator"
                                cfg_dir.mkdir(parents=True, exist_ok=True)
                                cfg_file = cfg_dir / "config.json"
                                try:
                                    raw = {}
                                    if cfg_file.exists():
                                        try:
                                            raw = json.loads(cfg_file.read_text(encoding='utf-8'))
                                        except Exception:
                                            raw = {}
                                    raw['refresh_all_types'] = self._refresh_all_types
                                    cfg_file.write_text(json.dumps(raw), encoding='utf-8')
                                except Exception:
                                    pass
                            except Exception:
                                pass
                        finally:
                            d2.accept()
                    buttons.accepted.connect(_on_ok)
                    buttons.rejected.connect(d2.reject)
                    d2.exec()
                except Exception:
                    pass

            cfg_btn = QPushButton("Configure Refresh All...")
            cfg_btn.clicked.connect(_configure_refresh_all)
            layout.addWidget(cfg_btn)

            # place Close under the Configure button per UI request
            try:
                layout.addWidget(close_btn)
            except Exception:
                pass

            dlg.exec()
        except Exception:
            pass

    def set_auto_enabled(self, enabled: bool):
        """Enable or disable auto-update from Settings dialog."""
        try:
            self._auto_enabled = bool(enabled)
            if self._auto_enabled:
                self._start_auto()
            else:
                self._stop_auto()
        except Exception:
            pass

    def _start_auto(self):
        def tick():
            try:
                if not self._auto_enabled:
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
        typ = None
        # attempt to find type in user data if available
        try:
            typ = name_item.data(Qt.UserRole)
        except Exception:
            typ = None
        if DEBUG:
            print(f"[GUI] selection changed -> name={name!r} type={typ!r}")
        # we no longer show a detail pane; update status only
        try:
            self.status_label.setText(f"Selected: {name}")
        except Exception:
            pass

    def _show_detail(self, name: str, typ: str | None = None):
        # Details pane removed; keep a minimal status update only.
        try:
            hist = db.get_history(name, typ)
            self.status_label.setText(f"History available for {name}: {len(hist)} points")
        except Exception:
            try:
                self.status_label.setText(f"Selected: {name}")
            except Exception:
                pass

    def _clear_detail_table(self):
        # Details pane removed; nothing to clear.
        return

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
        # Show a simple modal progress dialog while training runs in background
        try:
            dlg = QDialog(self)
            dlg.setWindowTitle("Training Model")
            dlg.setModal(True)
            v = QVBoxLayout(dlg)
            lbl = QLabel("Training model — this may take a minute...")
            v.addWidget(lbl)
            pb = QProgressBar()
            pb.setRange(0, 0)  # indeterminate
            v.addWidget(pb)
            # disable train button while running
            try:
                self.train_btn.setEnabled(False)
            except Exception:
                pass

            def job():
                report = train_model(1)

                def done():
                    try:
                        dlg.accept()
                    except Exception:
                        pass
                    try:
                        self.train_btn.setEnabled(True)
                    except Exception:
                        pass
                    if report is None:
                        QMessageBox.information(self, "Train", "Not enough data to train the model.")
                    else:
                        QMessageBox.information(self, "Train", f"Training complete:\n\n{report}")

                QApplication.instance().postEvent(self, _CallableEvent(done))

            t = threading.Thread(target=job, daemon=True)
            t.start()
            dlg.exec()
        except Exception:
            try:
                # fallback to previous behavior
                def job2():
                    report = train_model()

                    def done2():
                        if report is None:
                            QMessageBox.information(self, "Train", "Not enough data to train the model.")
                        else:
                            QMessageBox.information(self, "Train", f"Training complete:\n\n{report}")

                    QApplication.instance().postEvent(self, _CallableEvent(done2))

                t2 = threading.Thread(target=job2, daemon=True)
                t2.start()
            except Exception:
                pass


def run_app():
    app = QApplication([])
    w = MainWindow()
    w.show()
    return app.exec()

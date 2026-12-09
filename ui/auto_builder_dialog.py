from __future__ import annotations

from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtCore import QRegularExpression
from PySide6.QtWidgets import (
    QButtonGroup, QComboBox, QDialog, QDoubleSpinBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QRadioButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from core.freight_builder import (
    DIESEL, ELECTRIC, LOAD_ANY, LOAD_EMPTY, LOAD_LOADED, MAX_WAGONS, MIX, RANDOM,
    RANDOM_BRAKE_VANS, TRACTION_ANY,
    FreightCatalog, FreightSpec, bulk_names,
)
from core.passenger_builder import RANDOM as P_RANDOM, PassengerCatalog, PassengerSpec
from ui import theme
from ui.widgets import SectionTitle

MAX_BULK = 500


def _key(stock) -> str:
    return f"{stock[0]}\t{stock[1]}"


def _select(combo: QComboBox, data) -> None:
    index = combo.findData(data)
    if index >= 0:
        combo.setCurrentIndex(index)


class AutoBuilderDialog(QDialog):
    """Asks how to build consists.

    Freight: one to review in the New Consist page, or many written straight
    to TRAINS\\CONSISTS with a name prefix and a number.
    Passenger: a real train, by number; its coach positions are looked up
    online when the consist is generated. `defaults` holds the last choices
    (saved in settings); `taken` the lower-case names of existing consists."""

    def __init__(self, catalog: FreightCatalog, passenger: PassengerCatalog, defaults: dict,
                 taken: set[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Auto Builder")
        self.setModal(True)
        self.setMinimumWidth(560)
        self._catalog = catalog
        self._passenger = passenger
        self._taken = taken
        d = defaults or {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(SectionTitle(
            "Auto Builder", "Make consists automatically from the stock installed in your trainset"))

        type_row = QHBoxLayout()
        type_row.addWidget(QLabel("Consist type:"))
        self._freight = QRadioButton("Freight")
        self._passenger_btn = QRadioButton("Passenger")
        self._type_group = QButtonGroup(self)
        for button in (self._freight, self._passenger_btn):
            self._type_group.addButton(button)
            type_row.addWidget(button)
        type_row.addStretch()
        (self._passenger_btn if d.get("type") == "passenger" else self._freight).setChecked(True)
        layout.addLayout(type_row)

        self._build_passenger_box(layout, d)

        # What to build
        self._mode_row = QWidget()
        top = QHBoxLayout(self._mode_row)
        top.setContentsMargins(0, 0, 0, 0)
        self._single = QRadioButton("One consist (review it before saving)")
        self._bulk = QRadioButton("Bulk: many consists at once")
        self._mode_group = QButtonGroup(self)
        for button in (self._single, self._bulk):
            self._mode_group.addButton(button)
            top.addWidget(button)
        top.addStretch()
        (self._bulk if d.get("mode") == "bulk" else self._single).setChecked(True)
        layout.addWidget(self._mode_row)

        # Locomotives
        self._loco_box = loco_box = QGroupBox("Locomotive")
        loco_form = QFormLayout(loco_box)
        self._traction = QComboBox()
        for label, traction in (("Any", TRACTION_ANY), ("Electric", ELECTRIC), ("Diesel", DIESEL)):
            count = len(catalog.loco_classes(traction))
            self._traction.addItem(f"{label}   ({count} loco types)", traction)
        self._loco_class = QComboBox()
        self._loco = QComboBox()
        self._loco_count = QSpinBox()
        self._loco_count.setRange(1, 8)
        self._loco_count.setValue(int(d.get("loco_count", 1)))
        loco_form.addRow("Traction:", self._traction)
        loco_form.addRow("Loco type:", self._loco_class)
        loco_form.addRow("Loco:", self._loco)
        loco_form.addRow("No. of locomotives:", self._loco_count)
        layout.addWidget(loco_box)

        # Brake vans
        self._van_box = van_box = QGroupBox("Brake van (caboose)")
        van_form = QFormLayout(van_box)
        self._van_count = QComboBox()
        self._van_count.addItem("None", 0)
        self._van_count.addItem("1: at the end of the train", 1)
        self._van_count.addItem("2: one behind the loco, one at the end", 2)
        self._van = QComboBox()
        self._van.addItem("Random", RANDOM)
        for van in catalog.brake_vans:
            self._van.addItem(f"{van[0]}   ({van[1]})", _key(van))
        if not catalog.brake_vans:
            self._van_count.setEnabled(False)
            self._van.setEnabled(False)
            self._van.setToolTip("No brake van is installed")
        else:
            _select(self._van_count, 1)
            _select(self._van, d.get("brake_van", RANDOM))
        van_form.addRow("No. of brake vans:", self._van_count)
        van_form.addRow("Brake van:", self._van)
        layout.addWidget(van_box)

        # Wagons
        self._wagon_box = wagon_box = QGroupBox("Wagons")
        wagon_form = QFormLayout(wagon_box)
        self._wagon_type = QComboBox()
        for wagon_type, wagons in sorted(catalog.wagons.items()):
            self._wagon_type.addItem(f"{wagon_type}   ({len(wagons)} installed)", wagon_type)
        self._load = QComboBox()
        self._load.addItem("Any", LOAD_ANY)
        self._load.addItem("Loaded", LOAD_LOADED)
        self._load.addItem("Empty", LOAD_EMPTY)
        self._wagon = QComboBox()
        wagon_form.addRow("Wagon type:", self._wagon_type)
        wagon_form.addRow("Load:", self._load)
        wagon_form.addRow("Wagon:", self._wagon)

        size_row = QHBoxLayout()
        self._by_count = QRadioButton("No. of wagons")
        self._count = QSpinBox()
        self._count.setRange(1, MAX_WAGONS)
        self._count.setValue(int(d.get("wagon_count", 40)))
        self._by_length = QRadioButton("Max train length")
        self._length = QDoubleSpinBox()
        self._length.setRange(30, 5000)
        self._length.setDecimals(0)
        self._length.setSuffix(" m")
        self._length.setValue(float(d.get("max_length_m", 650)))
        self._size_group = QButtonGroup(self)
        self._size_group.addButton(self._by_count)
        self._size_group.addButton(self._by_length)
        (self._by_length if d.get("by_length") else self._by_count).setChecked(True)
        for widget in (self._by_count, self._count, self._by_length, self._length):
            size_row.addWidget(widget)
        size_row.addStretch()
        wagon_form.addRow("Train size:", size_row)
        layout.addWidget(wagon_box)

        # Bulk
        self._bulk_box = QGroupBox("Bulk")
        bulk_form = QFormLayout(self._bulk_box)
        self._bulk_count = QSpinBox()
        self._bulk_count.setRange(1, MAX_BULK)
        self._bulk_count.setValue(int(d.get("bulk_count", 10)))
        self._prefix = QLineEdit(d.get("prefix", ""))
        self._prefix.setPlaceholderText("e.g. FRT_BOXN")
        self._names_lbl = QLabel()
        self._names_lbl.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        self._names_lbl.setWordWrap(True)
        bulk_form.addRow("No. of consists:", self._bulk_count)
        bulk_form.addRow("Name prefix:", self._prefix)
        bulk_form.addRow("", self._names_lbl)
        hint = QLabel("Each consist gets its own random loco and wagon designs from your "
                      "choices above wherever \"Random\" is picked.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        bulk_form.addRow("", hint)
        layout.addWidget(self._bulk_box)

        self._error_lbl = QLabel()
        self._error_lbl.setStyleSheet(f"color:{theme.WARNING};")
        self._error_lbl.setWordWrap(True)
        layout.addWidget(self._error_lbl)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self._ok = QPushButton()
        self._ok.setObjectName("primary")
        self._ok.setDefault(True)
        self._ok.clicked.connect(self._accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self._ok)
        layout.addLayout(buttons)

        # Wiring, then the saved choices (each step refills the next combo)
        _select(self._traction, d.get("traction", TRACTION_ANY))
        self._fill_loco_classes()
        self._traction.currentIndexChanged.connect(self._fill_loco_classes)
        self._loco_class.currentIndexChanged.connect(self._fill_locos)
        self._wagon_type.currentIndexChanged.connect(self._fill_wagons)
        self._load.currentIndexChanged.connect(self._fill_wagons)
        self._van_count.currentIndexChanged.connect(self._update)
        self._mode_group.buttonToggled.connect(self._sync_random_items)
        self._size_group.buttonToggled.connect(self._update)
        self._bulk_count.valueChanged.connect(self._update)
        self._prefix.textChanged.connect(self._update)
        self._type_group.buttonToggled.connect(self._update)
        self._train.textChanged.connect(self._update)
        self._shed.currentIndexChanged.connect(self._fill_passenger_locos)

        self._sync_random_items()
        if catalog.brake_vans:
            _select(self._van_count, d.get("brake_vans", 1))
        _select(self._loco_class, d.get("loco_class"))
        self._fill_locos()
        _select(self._loco, d.get("loco", RANDOM))
        _select(self._wagon_type, d.get("wagon_type"))
        _select(self._load, d.get("load", LOAD_ANY))
        self._fill_wagons()
        _select(self._wagon, d.get("wagon", RANDOM))
        self._update()

    # ── passenger ────────────────────────────────────────────────────────

    def _build_passenger_box(self, layout: QVBoxLayout, d: dict) -> None:
        self._passenger_box = QGroupBox("Passenger train")
        form = QFormLayout(self._passenger_box)
        self._train = QLineEdit(d.get("train_number", ""))
        self._train.setPlaceholderText("e.g. 17015")
        self._train.setMaxLength(5)
        self._train.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,5}"), self))
        self._p_traction = QComboBox()
        for label, traction in (("Any", TRACTION_ANY), ("Electric", ELECTRIC), ("Diesel", DIESEL)):
            count = len(self._passenger.loco_classes(traction))
            self._p_traction.addItem(f"{label}   ({count} loco types)", traction)
        self._p_class = QComboBox()
        self._shed = QComboBox()
        self._p_loco = QComboBox()
        self._maker = QComboBox()
        for maker in self._passenger.makers:
            self._maker.addItem(f"{maker.label}   ({maker.coaches} LHB coaches)", maker.key)
        form.addRow("Train number:", self._train)
        form.addRow("Traction:", self._p_traction)
        form.addRow("Loco type:", self._p_class)
        form.addRow("Loco shed:", self._shed)
        form.addRow("Loco:", self._p_loco)
        form.addRow("LHB coaches:", self._maker)
        hint = QLabel(
            "The coach positions are looked up on etrain.info when you click Generate "
            "(internet needed). Coaches with this train's boards are used first, also "
            "those made for its return train (17015 / 17016); the rest are generic "
            "coaches of the maker chosen above.")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{theme.TEXT_MUTED};")
        form.addRow("", hint)
        layout.addWidget(self._passenger_box)
        # Each step refills the next: traction -> loco type -> shed -> loco.
        _select(self._p_traction, d.get("passenger_traction", TRACTION_ANY))
        self._fill_passenger_classes()
        _select(self._p_class, d.get("passenger_class", P_RANDOM))
        self._fill_sheds()
        _select(self._shed, d.get("shed", P_RANDOM))
        self._fill_passenger_locos()
        _select(self._p_loco, d.get("passenger_loco", P_RANDOM))
        _select(self._maker, d.get("maker"))
        self._p_traction.currentIndexChanged.connect(self._fill_passenger_classes)
        self._p_class.currentIndexChanged.connect(self._fill_sheds)

    def _p_filters(self) -> tuple[str, str]:
        return (self._p_traction.currentData() or TRACTION_ANY,
                self._p_class.currentData() or P_RANDOM)

    def _fill_passenger_classes(self, *_args) -> None:
        current = self._p_class.currentData()
        self._p_class.blockSignals(True)
        self._p_class.clear()
        self._p_class.addItem("Random (a passenger loco type)", P_RANDOM)
        for loco_class, count in self._passenger.loco_classes(self._p_traction.currentData()
                                                              or TRACTION_ANY):
            self._p_class.addItem(f"{loco_class}   ({count} installed)", loco_class)
        if current is not None:
            _select(self._p_class, current)
        self._p_class.blockSignals(False)
        self._fill_sheds()

    def _fill_sheds(self, *_args) -> None:
        current = self._shed.currentData()
        traction, loco_class = self._p_filters()
        self._shed.blockSignals(True)
        self._shed.clear()
        self._shed.addItem(f"Any   ({len(self._passenger.locos_of(traction, loco_class))} locos)",
                           P_RANDOM)
        for shed, count in self._passenger.sheds(traction, loco_class):
            self._shed.addItem(f"{shed}   ({count} installed)", shed)
        if current is not None:
            _select(self._shed, current)
        self._shed.blockSignals(False)
        self._fill_passenger_locos()

    def _fill_passenger_locos(self, *_args) -> None:
        current = self._p_loco.currentData()
        self._p_loco.clear()
        self._p_loco.addItem("Random", P_RANDOM)
        traction, loco_class = self._p_filters()
        for loco in self._passenger.locos_of(traction, loco_class,
                                             self._shed.currentData() or P_RANDOM):
            self._p_loco.addItem(f"{loco.stock[0]}   ({loco.loco_class}, {loco.stock[1]})", loco.key)
        if current is not None:
            _select(self._p_loco, current)
        if hasattr(self, "_ok"):
            self._update()

    @property
    def is_passenger(self) -> bool:
        return self._passenger_btn.isChecked()

    def passenger_spec(self) -> PassengerSpec:
        traction, loco_class = self._p_filters()
        return PassengerSpec(
            train_number=self._train.text().strip(),
            traction=traction,
            loco_class=loco_class,
            shed=self._shed.currentData() or P_RANDOM,
            loco=self._p_loco.currentData() or P_RANDOM,
            maker=self._maker.currentData() or "",
        )

    # ── combos ───────────────────────────────────────────────────────────

    # (combo, data, text) of the "Random" entries offered only in bulk mode,
    # where each consist then gets its own pick.
    def _random_items(self):
        return (
            (self._loco_class, RANDOM, "Random (a freight loco type for each consist)"),  # first
            (self._van_count, RANDOM_BRAKE_VANS, "Random (1 or 2 for each consist)"),
            (self._wagon_type, RANDOM, "Random (a wagon type for each consist)"),
        )

    def _sync_random_items(self, *_args) -> None:
        bulk = self._bulk.isChecked()
        for combo, data, text in self._random_items():
            index = combo.findData(data)
            if bulk and index < 0:
                combo.insertItem(0, text, data)
            elif not bulk and index >= 0:
                was_current = combo.currentIndex() == index
                combo.removeItem(index)       # selection moves to a real choice
                if was_current and combo is self._van_count:
                    _select(combo, 1)
        self._update()

    def _fill_loco_classes(self, *_args) -> None:
        """Loco types of the chosen traction, most installed first."""
        current = self._loco_class.currentData()
        self._loco_class.blockSignals(True)
        self._loco_class.clear()
        classes = self._catalog.loco_classes(self._traction.currentData() or TRACTION_ANY)
        for loco_class in sorted(classes, key=lambda c: (-len(self._catalog.locos[c]), c)):
            self._loco_class.addItem(
                f"{loco_class}   ({len(self._catalog.locos[loco_class])} installed)", loco_class)
        if self._bulk.isChecked():
            combo, data, text = self._random_items()[0]
            combo.insertItem(0, text, data)
        if current is not None:
            _select(self._loco_class, current)
        self._loco_class.blockSignals(False)
        self._fill_locos()
        self._update()

    def _fill_locos(self, *_args) -> None:
        self._loco.clear()
        self._loco.addItem("Random", RANDOM)
        for loco in self._catalog.locos.get(self._loco_class.currentData(), []):
            self._loco.addItem(f"{loco.label}   ({loco.units[0][1]})", loco.key)

    def _fill_wagons(self, *_args) -> None:
        current = self._wagon.currentData()
        pool = self._catalog.wagons_for(self._wagon_type.currentData() or "",
                                        self._load.currentData() or LOAD_ANY)
        self._wagon.clear()
        self._wagon.addItem("Random (one design for the whole train)", RANDOM)
        self._wagon.addItem("Mixed (a random design for every wagon)", MIX)
        for wagon in pool:
            self._wagon.addItem(f"{wagon.stock[0]}   ({wagon.stock[1]})", _key(wagon.stock))
        _select(self._wagon, current)
        self._update()

    def _update(self, *_args) -> None:
        if not hasattr(self, "_ok"):
            return
        passenger = self.is_passenger
        bulk = self._bulk.isChecked() and not passenger
        self._passenger_box.setVisible(passenger)
        for widget in (self._mode_row, self._loco_box, self._van_box, self._wagon_box):
            widget.setVisible(not passenger)
        self._bulk_box.setVisible(bulk)
        self._count.setEnabled(self._by_count.isChecked())
        self._length.setEnabled(self._by_length.isChecked())
        self._van.setEnabled(bool(self._catalog.brake_vans) and self._van_count.currentData() != 0)
        count = self._bulk_count.value()
        self._ok.setText(f"Create {count} Consists" if bulk else "Generate")
        if bulk:
            names = self.names()
            shown = names[0] if count == 1 else f"{names[0]}, {names[1]} … {names[-1]}"
            self._names_lbl.setText(f"Will be named: {shown}")
        problem = self._problem()
        self._error_lbl.setText(problem)
        self._ok.setEnabled(not problem)
        self.adjustSize()

    def _problem(self) -> str:
        if self.is_passenger:
            if not self._passenger.locos:
                return "No locomotive with a recognisable class (WAP7, WDP4D …) is installed."
            if self._p_loco.count() <= 1:
                return "No locomotive matches the traction, loco type and shed chosen."
            if not self._passenger.makers:
                return "No set of LHB coaches (VG, BGPro …) is installed."
            if len(self._train.text().strip()) != 5:
                return "Enter the 5-digit train number."
            return ""
        if not self._catalog.locos:
            return "No locomotive with a recognisable class (WAG9, WDG4 …) is installed."
        if self._loco_class.count() == 0:
            return f"No {self._traction.currentText().split()[0].lower()} locomotive is installed."
        if not self._catalog.wagons:
            return "No freight wagon with a recognisable type (BOXN, BCNA …) is installed."
        if self._wagon_type.currentData() == RANDOM:
            if not self._catalog.wagon_types_for(self._load.currentData() or LOAD_ANY):
                return f"No {self._load.currentText().lower()} freight wagon is installed."
        elif self._wagon.count() <= 2:
            return f"No {self._load.currentText().lower()} {self._wagon_type.currentData()} wagon is installed."
        if self._bulk.isChecked() and not self._prefix.text().strip():
            return "Enter a name prefix for the consists."
        return ""

    def _accept(self) -> None:
        if not self._problem():
            self.accept()

    # ── results ──────────────────────────────────────────────────────────

    @property
    def is_bulk(self) -> bool:
        return self._bulk.isChecked() and not self.is_passenger

    def names(self) -> list[str]:
        return bulk_names(self._prefix.text() or "FRT", self._bulk_count.value(), self._taken)

    def spec(self) -> FreightSpec:
        by_length = self._by_length.isChecked()
        return FreightSpec(
            loco_class=self._loco_class.currentData() or "",
            traction=self._traction.currentData() or TRACTION_ANY,
            loco=self._loco.currentData() or RANDOM,
            loco_count=self._loco_count.value(),
            brake_vans=self._van_count.currentData() or 0,
            brake_van=self._van.currentData() or RANDOM,
            wagon_type=self._wagon_type.currentData() or "",
            load=self._load.currentData() or LOAD_ANY,
            wagon=self._wagon.currentData() or RANDOM,
            wagon_count=None if by_length else self._count.value(),
            max_length_m=self._length.value() if by_length else None,
        )

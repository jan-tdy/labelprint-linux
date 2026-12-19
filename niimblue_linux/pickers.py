"""Native device chooser dialogs (they replace the browser's Web Bluetooth / Web Serial pickers)."""

from __future__ import annotations

from typing import Any, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import ble, serial_port, util
from .aioloop import AsyncLoop
from .util import BleDeviceInfo, SerialPortInfo

ITEM_ROLE = Qt.ItemDataRole.UserRole


class _ChooserDialog(QDialog):
    """Base: a list, a status line, Rescan / Cancel / Select. Emits ``chosen`` or ``cancelled`` once."""

    chosen = pyqtSignal(object)
    cancelled = pyqtSignal()

    def __init__(self, title: str, hint: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumSize(460, 360)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._selected: Any = None

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(hint))
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        self.list.currentItemChanged.connect(self._update_buttons)
        layout.addWidget(self.list, 1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.extra_row = QHBoxLayout()
        layout.addLayout(self.extra_row)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.rescan_button = QPushButton("Rescan")
        self.rescan_button.clicked.connect(self.rescan)
        self.buttons.addButton(self.rescan_button, QDialogButtonBox.ButtonRole.ActionRole)
        self.select_button = self.buttons.addButton("Select", QDialogButtonBox.ButtonRole.AcceptRole)
        self.select_button.setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.finished.connect(self._on_finished)

    def _update_buttons(self) -> None:
        self.select_button.setEnabled(self.list.currentItem() is not None)

    def accept(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        self._selected = item.data(ITEM_ROLE)
        super().accept()

    def _on_finished(self, result: int) -> None:
        if result == QDialog.DialogCode.Accepted.value and self._selected is not None:
            self.chosen.emit(self._selected)
        else:
            self.cancelled.emit()

    def rescan(self) -> None:  # overridden
        pass


class BleChooserDialog(_ChooserDialog):
    _scan_done = pyqtSignal(int, object, str)

    def __init__(self, loop: AsyncLoop, parent: Optional[QWidget] = None, scan_seconds: float = 5.0) -> None:
        super().__init__("Select NIIMBOT printer (Bluetooth)", "Turn the printer on and keep it close.", parent)
        self._loop = loop
        self._scan_seconds = scan_seconds
        self._gen = 0
        self._devices: list[BleDeviceInfo] = []
        self._show_unnamed = QCheckBox("Show unnamed devices")
        self._show_unnamed.toggled.connect(lambda _on: self._fill())
        self.extra_row.addWidget(self._show_unnamed)
        self._scan_done.connect(self._on_scan_done)
        self.rescan()

    def rescan(self) -> None:
        self._gen += 1
        gen = self._gen
        self.rescan_button.setEnabled(False)
        self.status.setText("Scanning for Bluetooth devices...")
        fut = self._loop.submit(ble.scan_devices(self._scan_seconds))

        def done(f: Any) -> None:
            try:
                devices, error = f.result(), ""
            except BaseException as e:  # noqa: BLE001
                devices, error = [], util.exception_payload(e)["message"]
            try:
                self._scan_done.emit(gen, devices, error)
            except RuntimeError:  # dialog already destroyed
                pass

        fut.add_done_callback(done)

    def _on_scan_done(self, gen: int, devices: list, error: str) -> None:
        if gen != self._gen:
            return
        self.rescan_button.setEnabled(True)
        if error:
            self.status.setText(error)
            return
        self._devices = devices
        self._fill()

    def _fill(self) -> None:
        current = self.list.currentItem().data(ITEM_ROLE).address if self.list.currentItem() else None
        self.list.clear()
        ranked = util.rank_ble_devices(self._devices, include_unnamed=self._show_unnamed.isChecked())
        for info in ranked:
            star = "\u2605 " if util.ble_device_score(info) > 0 else ""
            rssi = f"  {info.rssi} dBm" if info.rssi is not None else ""
            item = QListWidgetItem(f"{star}{info.name or '(unnamed)'}   {info.address}{rssi}")
            item.setData(ITEM_ROLE, info)
            self.list.addItem(item)
            if current == info.address:
                self.list.setCurrentItem(item)
        if self.list.count() and self.list.currentItem() is None:
            self.list.setCurrentRow(0)
        self.status.setText(
            f"{len(ranked)} device(s) found." if ranked else "No devices found. Is the printer on? Try Rescan."
        )


class SerialChooserDialog(_ChooserDialog):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("Select NIIMBOT printer (USB)", "Connect the printer with a USB cable.", parent)
        self.rescan()

    def rescan(self) -> None:
        self.list.clear()
        try:
            ports: list[SerialPortInfo] = serial_port.list_ports()
        except Exception as e:  # noqa: BLE001
            self.status.setText(util.exception_payload(e)["message"])
            return
        for p in ports:
            item = QListWidgetItem(util.serial_port_label(p))
            item.setData(ITEM_ROLE, p)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)
            self.status.setText(
                "If opening fails with 'permission denied', add your user to the 'dialout' group and log in again."
            )
        else:
            self.status.setText("No serial ports found. Plug the printer in and press Rescan.")

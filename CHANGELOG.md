# 2026.10.1-linux.2

* Check Python packages on start and offer to install them (apt via pkexec on Debian/Ubuntu, or a private virtual environment), instead of failing with a pip hint that PEP 668 systems refuse.
* Use the private virtual environment automatically when the system Python lacks packages.
* Drop `requirements` from `codemaster-metadata.json`: Code Master guessed wrong apt names (`python3-pyqt6-webengine`, `python3-pyserial`).
* `main.py --version` works without Qt.
* Printing with the OS printer (`window.print()`) opens the system print dialog (printer or PDF file) instead of doing nothing.

# 2026.10.1-linux.1

Linux desktop fork of NiimBlue ([jan-tdy/labelprint-linux](https://github.com/jan-tdy/labelprint-linux)), based on upstream 2026.10.1.

* Add Linux desktop shell (PyQt6 + QtWebEngine, `python3 main.py`) around the existing editor.
* Add Bluetooth LE (bleak) and USB serial (pyserial) bridge, since the embedded browser has no Web Bluetooth / Web Serial.
* Ship the editor as a prebuilt bundle in `niimblue_linux/www`; add GitHub Action that rebuilds it on pull requests.
* Add `codemaster-metadata.json`, so the app is listed in Jadiv Code Master (id `niimblue-linux`).
* Add `install-launcher.sh` for an application menu entry.
* Remove the Windows (Tauri) and Android (Capacitor) standalone apps, Docker image, gitea workflows and web deployment.

# 2026.10.1

* Fix label options not open on disconnected printer

# 2026.10.0

* Support grayscale printing (currently supported on B1 Pro, B2 Pro, B21 Pro printers).
* Fix Arabic RTL text cursor and selection.
* Parse nested variables (example: `{dt+{var}d}`).
* Auto use `D110M_V4` print task for `protocolVersion 4+` printers.
* Standardize template and saved label JSON import/export.
* Add character spacing field.
* Add preset print offset and replace support.
* Move label delete and export buttons to popup on mobile.
* Most of the dropdowns are modal dialogs now.
* Custom input dialog when editing text.
* Custom confirm dialog.
* Larger label/template/preview dialogs.
* Warn on tab close with unsaved changes.
* Do not show warning when loading label if no unsaved changes.
* Fix size inputs resetting on every keystroke.
* Fix circle size: typing a size only grew the selection, and dragging a corner did not update the size inputs.
* Apply position and size inputs live.
* Fix position inputs not updating after centering, arrow key moves and dragging until the object was reselected.
* Fix rectangle, QR code and ArUco disappearing and shapes looking pixelated while resizing with handles.
* Fix page shifting sideways when the vertical scrollbar appears.
* Fix centered objects landing on half pixels, which looked blurry in preview and print.
* Add screentone effect.
* Move objects by 1 pixel with the mouse (5 pixel grid snapping only when the grid is enabled).
* Do not auto apply parameters when selecting label preset.
* Add auto shutdown option to the printer menu.
* Add saved templates sorting type/direction.
* Auto set label type from RFID in preview dialog.
* Replace barcode implementation with JsBarcode and add new barcode types.
* Barcode scaling is now automatic and calculated from the object size.
* Make post-process slider values editable number boxes in the print preview dialog.
* Fix slow printing and firmware transfers when the browser tab is in the background.
* Web Bluetooth: retry GATT connection when the link drops during service discovery.
* Printer menu: add "apply rfid dimensions" button.

# 2026.9.0

* Add changelog (starts from commit 48ce74).
* Add dual color printing support:
  - Add red color to vector objects.
  - Add red/black threshold post-processing.
* Use single PrintStart/PrintEnd session for multi-page printing.
* Fix print progress calculation.
* Display more characteristics at the printer info menu.
* Fix status poll not stopped sometimes.
* Fix version detection for non-very-old printer models.
* Fail on connecting to a non-printer port.
* Add send progress (on printing).
* Printer menu rework:
  - Strings are i18n now.
  - Menu now display most important things.
  - Details moved to separate menu.
  - RFID usage progress bars.
  - RFID paper type and dimensions (for modern printers).
  - Sound settings sliders.
* Add datetime duration parsing (example: `{dt+3d}`, `{dt-3h}`, `{dt+1w|YYYY-MM-DD}`).

# NiimBlue Linux

![ux](about/ux.png)

A Linux desktop app for designing labels and printing them on **NIIMBOT** printers over **Bluetooth LE** or **USB**.

> **Fork of [MultiMote/niimblue](https://github.com/MultiMote/niimblue)** (MIT). The label editor is NiimBlue's own Svelte
> app; this fork replaces the browser/Windows/Android delivery with a native Linux shell (PyQt6 + QtWebEngine) and
> bridges Bluetooth LE and USB serial from Python, because Web Bluetooth / Web Serial cannot be relied on inside an embedded Linux webview.
> Windows, Android and web-deployment builds were removed from this fork. For those, use upstream.

Printer communication is done by [NiimBlueLib](https://github.com/MultiMote/niimbluelib), which implements the
[NIIMBOT protocol](https://printers.niim.blue/interfacing/proto/).

## Features

* Everything stays local. Label data is stored in the app's own profile, nothing is uploaded (apart from importing ZPL labels, which uses an external converter, as upstream does).
* Rich label editor: text, shapes, images, barcodes, QR codes, ArUco markers, PDF import. Save/load and import/export of labels and templates.
* Templating and dynamic data (CSV import, batch printing).
* Print preview showing the label after post-processing; several dithering / threshold algorithms and print task versions.
* Bluetooth LE (via BlueZ) and USB serial connections, with a native device chooser.
* Menu entry via `./install-launcher.sh` and installation/updates through [Jadiv Code Master](https://github.com/jan-tdy/codemaster).

See the upstream [wiki](https://github.com/MultiMote/niimblue/wiki#features) for the full editor feature list.

## Supported printers

There is no exact list of supported models. The project aims to support as many NIIMBOT models as possible, but
which models work through this Linux shell has not been verified model by model. See the list of models tested by upstream
[here](https://github.com/MultiMote/niimbluelib/issues/1).

If your printer does not print, try a different print task version in the print preview dialog and lock it with the
"Lock" button. If it still fails, please make a [packet dump](https://github.com/MultiMote/niimblue/wiki/Making-packet-capture) of a print with the official app.

## Install

Requirements: Linux, Python 3.10+, and for printing a working BlueZ stack (Bluetooth) or a USB cable.

### With Jadiv Code Master (recommended)

[Jadiv Code Master](https://github.com/jan-tdy/codemaster) is a desktop app store that lists every jan-tdy repository
containing a `codemaster-metadata.json`. This repository has one, so **NiimBlue Linux** shows up in its Store
(category *Utilities*). Code Master fetches the app with git and adds it to your application menu; the app itself checks and installs
its Python packages on first start (see below) and updates it when new commits land on the branch.

### Manually

```bash
git clone https://github.com/jan-tdy/labelprint-linux.git
cd labelprint-linux
python3 main.py
```

On first start the app checks its Python packages. If something is missing it shows a dialog that installs it with apt
(Debian/Ubuntu family) or into a private virtual environment in `~/.local/share/niimblue-linux/venv` (any distribution;
plain `pip install --user` is refused on systems with an externally managed Python, PEP 668). To install the distro
packages yourself on Debian/Ubuntu:

```bash
sudo apt install python3-pyqt6 python3-pyqt6.qtwebengine python3-pyqt6.qtwebchannel python3-pyqt6.qtsvg python3-bleak python3-serial
```

The shell is tested with PyQt6-WebEngine 6.6 and 6.12; older Qt (e.g. Debian 12's 6.4) may work but is not tested.

Printing to an ordinary system printer or to a PDF file (the print preview's *Print with OS printer* button, i.e. the
editor's `window.print()`) opens Qt's standard print dialog (CUPS printers, *Print to File (PDF)*); errors are shown in a
message box. This needs `QtPrintSupport`, which ships with PyQt6 and Debian/Ubuntu's `python3-pyqt6`. The print path is
tested headless by printing to a PDF file (run locally with Qt 6.6, 6.7, 6.8, 6.9 and 6.12), but has not been tried with a
physical printer yet - please report problems together with your printer model and Qt version.

To add a launcher to your application menu (and remove it again):

```bash
./install-launcher.sh
./install-launcher.sh --uninstall
```

The editor is shipped prebuilt in `niimblue_linux/www/`, so Node.js is **not** needed to run the app.

### Bluetooth

BlueZ must be running and the adapter powered on:

```bash
bluetoothctl power on
```

### USB

Serial devices (`/dev/ttyACM*`, `/dev/ttyUSB*`) are usually owned by the `dialout` group. Add yourself and log in again:

```bash
sudo usermod -aG dialout $USER
```

## Images

Images may be outdated.

![ui](about/ui.png)

<details>
<summary>More images</summary>

Label properties:

![labels](about/labels.png)

Save/load menu:

![save_load](about/save_load.png)

Print preview dialog:

![print_preview](about/print_preview.png)

Post-processing:

![dither](about/dither.png)

Templating:

![templating](about/templating.png)

Dynamic data:

![batch](about/batch.png)

In real life:

![printed_b1](about/printed_b1.jpg)

![printed_d110](about/printed_d110.jpg)
</details>

## Development

Layout: the editor is a Svelte 5 + Vite project at the repository root (`src/`); the Linux shell is the Python package
`niimblue_linux/` started by `main.py`, which loads the prebuilt editor from `niimblue_linux/www/`.

Editor (needs [Node.js](https://nodejs.org)):

```bash
npm ci
npm run dev          # browser dev server; Chromium-based browsers have Web Bluetooth / Web Serial
npm run dev-check    # type check, then dev server
npm run lint
npm run build:app    # rebuild the committed bundle in niimblue_linux/www
```

Pull requests normally don't need a manual `build:app`: the **Build bundle** GitHub Action rebuilds
`niimblue_linux/www` for every PR and pushes a `chore: rebuild bundle` commit to the PR branch (for PRs from forks
it fails if the committed bundle is stale, since it cannot push there).

Run the Linux shell against the dev server (hot reload, with the BLE/USB bridge):

```bash
npm run dev
NIIMBLUE_DEV_URL=http://localhost:5173 python3 main.py
```

Tests and a headless smoke test of the shell:

```bash
python3 -m pip install -r requirements.txt -r requirements-dev.txt
python3 -m pytest tests/
QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS="--no-sandbox --disable-gpu" python3 main.py --smoke-test
```

How the shell talks to the printer: Qt WebEngine has no Web Bluetooth / Web Serial, so `niimblue_linux/` injects a Qt
WebChannel object as `window.__niimblueBridgeReady`. The editor's `NiimbotDesktopClient` (`src/utils/desktop_bridge.ts`)
moves the raw NIIMBOT packets through it; Python (`bleak` for Bluetooth LE, `pyserial` for USB) owns the actual link and
shows the native device chooser. In a normal browser the bridge does not exist and the editor falls back to Web
Bluetooth / Web Serial, so `npm run dev` keeps working.

Useful switches for the shell: `--debug` prints the page's console output, `--dev-url` / `NIIMBLUE_DEV_URL` loads a dev
server, `NIIMBLUE_WWW_DIR` serves a different bundle directory, `NIIMBLUE_DATA_DIR` moves the profile
(default `~/.local/share/niimblue-linux`, where saved labels live).

The project uses path aliases. VSCode (`settings.json`):

```json
{
  "typescript.preferences.importModuleSpecifier": "non-relative",
  "javascript.preferences.importModuleSpecifier": "non-relative"
}
```

## License and credits

[MIT](LICENSE). Copyright (c) 2024 MultiMote (NiimBlue), Copyright (c) 2026 JapySoft TDY (Linux fork).
Printer protocol implementation: [NiimBlueLib](https://github.com/MultiMote/niimbluelib) by MultiMote.

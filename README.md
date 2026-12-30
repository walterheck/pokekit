# PokéKit

[![Checks](https://github.com/walterheck/pokekit/actions/workflows/checks.yml/badge.svg)](https://github.com/walterheck/pokekit/actions/workflows/checks.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

PokéKit is a local Mac app for managing Pokémon GO nicknames and gifts on a
USB-connected Android phone. It reads the screen with Apple Vision and uses
Android Debug Bridge (ADB) to interact with the game. Your phone stays in
view and you choose when to start and stop.

![PokéKit showing Open & send with ten friends and optional stickers on a simulated Pixel](docs/toolbox.png)

## What it does

- **IV Renamer** reads appraisal bars and previews names such as `Pikachu♀98`.
  It preserves custom names and checks the Pokémon's identity before saving.
- **Open & send** opens an incoming gift when present, sends a postcard when
  possible, then swipes to the next friend. Add a sticker automatically or
  leave stickers off. When it recognizes the opening limit or an empty gift
  inventory, it continues with the remaining action.
- **Open gifts** and **Send gifts** work independently. Choose a batch or
  review a single postcard before acting.
- **Run history** shows each friend's results, sticker status, skip reasons
  and unverified actions. Check uncertain outcomes on the phone before retrying.

> [!IMPORTANT]
> PokéKit is unofficial. Automation may violate the
> [game's terms of service](https://explore.scopely.com/terms?hl=en) and put
> your account at risk. Gift actions cannot be undone. Sending a postcard
> shares its PokéStop location with the recipient.

## Quick start

You need a Mac with Python 3.12 or newer, Git, Make and the Swift compiler
(from Xcode or its Command Line Tools). For phone access, install
[Android SDK Platform-Tools](https://developer.android.com/tools/releases/platform-tools)
and put `adb` on your `PATH`.

```sh
git clone https://github.com/walterheck/pokekit.git
cd pokekit
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
make build-ocr
make doctor ARGS="--local"
make app
```

Open [127.0.0.1:8765](http://127.0.0.1:8765/) if your browser doesn't open
automatically. Leave the terminal running. On later launches you can
double-click [PokéKit.command](PokéKit.command) in Finder.

### First use

1. **Check the display.** Recognition is calibrated for the English game on a
   Pixel 10 Pro XL at **1080 × 2404 in portrait**. Other displays, scaling
   settings and game updates can change what the app sees. See the
   [device validation notes](docs/guide.md#device-validation-for-gifts).
2. **Connect your phone.** Enable USB debugging, connect by USB and authorize
   your Mac on the phone. Select the phone in PokéKit. For a read-only
   readiness check, open a Pokémon detail page and run `make doctor`.
3. **Start small.** Try **IV Renamer → Preview** with a limit of one. Preview
   operates the phone without saving. For gifts, open the first friend in
   your chosen order or use **Single gift → Scan postcard** for a read-only scan.

Use **Stop run** or run `touch STOP` in the project directory to request a
graceful stop. Closing the tab leaves a run active. Remove the `STOP` file
before restarting. **The CLI command `make run` saves nicknames with no
count limit by default.**

## Privacy and troubleshooting

The web app listens on loopback. Recognition runs locally. The ignored
`runs/` directory can contain trainer names, device identifiers, screenshots
and OCR text. Keep it private. Renaming uses the phone clipboard and attempts
to restore readable plain text. Review the [user guide](docs/guide.md) for
[automatic gifts](docs/guide.md#automatic-gifts), [naming rules](docs/guide.md#naming-rules)
and [logs and recovery](docs/guide.md#processing-logs-and-stopping).

## Contribute

Run `make check` for offline tests and syntax checks. On macOS, run
`make test-integration` after building the OCR helper. Both suites work
without a phone. See [Contributing](CONTRIBUTING.md) and
[private security reporting](SECURITY.md).

PokéKit is [MIT licensed](LICENSE). The bundled species data and scrcpy
server retain their [third-party licenses](THIRD_PARTY.md).

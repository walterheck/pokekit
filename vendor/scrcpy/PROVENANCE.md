# Official scrcpy server

- Project: https://github.com/Genymobile/scrcpy
- Version: 4.0
- Release: https://github.com/Genymobile/scrcpy/releases/tag/v4.0
- Asset: https://github.com/Genymobile/scrcpy/releases/download/v4.0/scrcpy-server-v4.0
- Downloaded: 2026-09-05
- Size: 732226 bytes
- SHA-256: `84924bd564a1eb6089c872c7521f968058977f91f5ff02514a8c74aff3210f3a`
- License: Apache-2.0; upstream `LICENSE` included.

The asset was verified against both the GitHub release API asset digest and the
official release `SHA256SUMS.txt`, which is included alongside it. The helper
verifies the server digest again before every phone connection. The upstream
release signature has not been independently verified.

`tools/scrcpy_unicode.py` uses this server without installing an Android package.
It runs temporarily through ADB `app_process`, with audio/video disabled, to set
and paste Unicode clipboard text. Each context uses a distinct Android socket
and temporary server filename, and removes its own ADB forwarding on exit.

The protocol definitions used are the v4.0 source files under
`server/src/main/java/com/genymobile/scrcpy/`: `Options.java`,
`device/DesktopConnection.java`, `control/ControlMessageReader.java`,
`control/DeviceMessageWriter.java`, and `control/Controller.java`.

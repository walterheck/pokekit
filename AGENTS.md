# PokéKit

- Use `.venv/bin/python`; dependencies are pinned in `requirements.txt`.
- `make app` opens the local toolbox. `make app ARGS="--no-browser"` starts
  only the loopback server. Opening the app does not control the phone.
- Gift scans are read-only. Test gift batches with synthetic phone responses.
  Obtain explicit authorization before running a live gift batch.
- Run `make check` for offline unit tests and Python syntax validation. Tests
  must not require a connected phone, private `runs/` contents, or Apple Vision.
- Run `make test-integration` for generated-image Vision checks on macOS outside
  the restricted sandbox. Build the helper with `make build-ocr` if needed.
- `make doctor ARGS="--local"` checks local prerequisites. Full `make doctor`
  reads the connected phone without sending UI input.
- Live `make run` saves nicknames by default and is not a validation command.
  Obtain explicit authorization for a live batch; never use it as a smoke test.
- Keep recognition conservative: uncertain identity, species, gender, or IVs
  must stop before saving. Retry observations only; never blindly repeat saves.
- Preserve private screenshots/logs in ignored `runs/` and do not use them as
  required test fixtures. Keep tests synthetic or use anonymized existing masks.
- Keep the Pixel 1080 × 2404 calibration explicit. Calibration or UI changes
  require separate device validation; passing mocks does not establish readiness.

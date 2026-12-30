# Contributing to PokéKit

For a bug, describe the starting screen, the tool and options you selected,
and what happened next. For a feature, describe the task you want to complete
and when the app should stop. Report security issues [privately](SECURITY.md).

Keep public issues, pull requests and test fixtures free of screenshots,
run logs, OCR output, trainer names, friend codes, postcard locations,
device serials and credentials. Use fictional names and generated images.

## Make a change

1. Fork the repository, create a branch and follow the [local setup guide](docs/guide.md#local-setup).
2. Keep the change focused. Add a regression test for a bug or cover the new
   behavior and its failure cases. Update the guide if the workflow changes.
3. Run the relevant checks below. Open a pull request describing the change,
   the results and any checks you could not run.

## Test without a phone

Run `make check` for offline tests and syntax checks. Use `.venv/bin/python`
for individual tests. Mock device commands and use synthetic screen responses.
Offline tests must work without Apple Vision, a connected device or files in
`runs/`.

For OCR changes, run these additional checks on macOS with the Swift toolchain
and Apple Vision available.

```sh
make build-ocr
make test-integration
make doctor ARGS="--local"
```

## Protect the device

- **`make run` saves nicknames by default.** Never use it as a smoke test.
  Even a rename preview moves through the phone UI. Live rename and gift
  batches need the device owner's explicit authorization.
- Preserve the device lock, foreground checks and stop controls. Retry screen
  reads only. An unclear result must never trigger a second save, open or send.
- Test that uncertain identity, species, gender or IVs block a nickname save.
  For gift changes, verify both the actions and the recorded skip reasons.
- Keep the 1080 × 2404 Pixel calibration explicit. Flag any UI or calibration
  changes that still need separate device validation.

## Community and licensing

Follow the [community guidelines](CODE_OF_CONDUCT.md). By contributing, you agree to
license your original work under the project's [MIT license](LICENSE).
Include the source and license for any third-party material.

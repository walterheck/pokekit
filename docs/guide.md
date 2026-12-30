# PokéKit advanced guide

[Back to PokéKit](../README.md) · [First-time setup](setup.md)

| I want to… | Go to |
| --- | --- |
| Use the browser toolbox | [Launching the app and viewing history](#open-the-app) |
| Manage gifts and stickers | [Automatic gifts](#automatic-gifts) or [a single postcard](#single-gift) |
| Check device compatibility | [Gift checks](#device-validation-for-gifts) and [renamer calibration](#renamer-device-validation) |
| Diagnose a problem | [Troubleshooting and privacy](#troubleshooting-and-privacy) |
| Use the command line | [Local setup](#local-setup), [running the renamer](#run) and [continuous mode](#continuous-mode) |
| Understand proposed names | [Naming rules](#naming-rules) |
| Investigate a stopped run | [Logs and stopping](#processing-logs-and-stopping) and [offline replay](#offline-replay-and-performance) |
| Change PokéKit | [Development and verification](#development-and-verification) and [dependencies](#sources-and-dependencies) |

## Open the app

After [local setup](#local-setup), double-click [PokéKit.command](../PokéKit.command)
in Finder or run

```sh
make app
```

The app opens [127.0.0.1:8765](http://127.0.0.1:8765/) in your browser. Leave
the terminal running. A second launch reopens the existing service. Use
`make app ARGS="--no-browser --port 8766"` to specify another port without
opening a tab. All assets are local. The server binds to loopback only.

- Use the **device menu** to select a phone and run setup checks. A green dot
  means ADB recognizes an authorized device. The full check expects a Pokémon
  detail page. Gift scans check the displayed postcard separately.
- **IV Renamer** starts in Preview with a ten-Pokémon limit. Preview operates
  the phone and swipes through cards without saving. Select Rename and confirm
  to save. The command-line `make run` still saves by default. Both share the
  same recognition, verification, logging and per-device lock.
- **Run history** shows up to 100 recent app and CLI runs. Open a row for
  counts and the latest 100 actions or friend visits. For longer gift runs, use
  **Show all visits** to see every friend. Check any unverified result on
  the phone before continuing.
- **Stop run** requests a graceful stop for the active rename or gift batch. Closing
  a tab leaves the server and run active. Reopen the app to monitor it or use
  Ctrl+C in its terminal to stop the server. The project-wide `STOP` file
  still works. Stopping cannot undo an action already sent.

### Automatic gifts

1. Filter or sort Friends on the phone and open the first friend. If an
   incoming postcard appears, leave it visible. In **Send gifts** you can also
   start on the outgoing gift list. PokéKit closes that list once to check
   the recipient's profile before selecting a gift.
2. Select **Open & send** for a combined run. For just one action, select
   **Open gifts** or **Send gifts** and leave **Automatic** selected.
   Set how many friends to visit, or choose **No limit** to continue until the
   list ends or the screen becomes unclear. Skipped and unverified visits
   count toward the limit. **Include a sticker** is optional for sending.
3. Review the scope and confirm the batch once. Keep the phone untouched.
   Use **Stop run** to cancel. A friend already visited in this pass or a
   swipe that leaves the same friend visible ends the run.

**Open & send** checks both directions before swiping left once. It opens a
visible incoming gift without pinning the postcard, waits for confirmation
and verifies the returning friend. It then checks Send Gift on that profile.
Even if there was no incoming gift, it sends to an eligible friend using the
same postcard and optional sticker selection as **Send gifts**. If the
returning name fails verification after opening, the opening is **Unverified**
and PokéKit skips sending to that profile.

Each friend counts once toward the limit. The live log and history show both
outcomes on one row, including skip reasons and the observed sticker state.
The **Opened** and **Sent** totals count verified actions independently.
**Skipped** counts friends for whom both actions were skipped. Stopping during
sticker selection keeps the completed opening in the log.

**Daily limits and empty inventory.** PokéKit watches for brief English
notifications after gift actions. It uses the game's messages instead of a
fixed daily count. In **Open & send**, a recognized opening limit switches
the rest of the run to sending only. PokéKit closes incoming cards without
opening them and keeps the sticker setting. An explicit empty inventory or
sending limit switches the run to opening only. A disabled Send Gift button
applies to that friend alone. When no requested action remains, the run
finishes without another swipe.

The live panel and history show the limit and each skipped action. A new
run checks availability again. PokéKit waits for the notice to clear and
verifies the next screen before continuing. If the screen stays unclear or
success and limit messages conflict, it stops without repeating the tap.

**Open gifts** opens each incoming postcard the game presents, waits for a
reward or confirmation and checks the returning profile against the sender
on the postcard. A profile without an incoming postcard is skipped. To open
a previously dismissed gift, re-enter that friend so the postcard is visible
before starting. This mode does not pin postcards or send return gifts.

The live log and **Run history** show each recognized trainer name and outcome.
“No incoming postcard was visible” means the app saw a stable friend profile
without a postcard. This can happen when a gift was previously dismissed.
Unconfirmed openings stay **Unverified**. A friend checked before a stop with
no opening attempt stays **Checked**. Older runs identify visits by number.

Within one automatic gift visit, PokéKit tolerates up to two substitutions
between `O` or `o` and `0`, or between `I` or `i` and `1`. The two names must
have the same length and at least three other characters must match exactly.
Each screen still needs two consistent readings. Live progress and history
show both spellings when a profile differs. Both count as visited, and a
third spelling or a conflict with a previous visit cannot confirm an action.

If the names still disagree on a stable friend profile, PokéKit records
**Unverified** with both names and moves on. If this happens after dismissing
an incoming card in **Send gifts**, it leaves the gift unsent. If the app
already tapped Open or Send, the action may have succeeded. It never retries
that tap. A completed batch can include unverified visits, counted separately
from opened, sent and skipped gifts. The usual friend limit and end-of-list
checks still apply. Single gift reviews keep their original strict checks.

**Send gifts** dismisses incoming postcards without opening them, matches the
sender to the friend, and checks whether Send Gift is enabled. It skips a
clearly disabled control. It picks the first top-left postcard, checks the
Send button, then waits for a matching notification or a newly disabled gift
control on the same friend's profile. Each postcard shares its PokéStop
location. See the [gift guide](https://scopelyexplore.helpshift.com/hc/en/5-pokemon-go/faq/1139-sending-receiving-gifts/).

With stickers enabled, the runner opens Add Sticker and chooses the largest
clearly readable positive stack among the first two full rows of Featured.
Ties go to the first stack in reading order. It checks the address throughout
the picker transition and requires Change Sticker before sending. If it
cannot confirm a stack or the attached sticker, it stops without sending.
[Each send uses one sticker](https://niantic.helpshift.com/hc/en/6-pokemon-go/faq/2553-what-are-gift-stickers/).
It never buys stickers.

For each send, the live log and **Run history** show the trainer and the
sticker state read from the final postcard. **Sticker attached** means the
app saw Change Sticker. **No sticker** means it saw Add Sticker. Only
verified deliveries count as **Sent**. An attempt can have a confirmed
sticker and still be **Unverified**. If the stated skip reason is a disabled
Send Gift button, the app cannot determine the underlying reason from that button.

After finishing a visit, the runner swipes left to the next friend. Each
target needs two matching screen observations and a fresh foreground
check. Unreadable or unstable profiles, errors, unclear eligibility, unrecognized limits,
overlays and missing confirmation on a matching profile still stop the batch.
It never repeats a send, open or selection tap.
Check any **Unverified** gift on the phone before restarting. The local
`runs/*/events.jsonl` logs include recognized trainer names for gift runs,
skip reasons, and the observed sticker state on outgoing gifts.
Gift logs omit screenshots and postcard locations.

### Single gift

In **Open gifts** or **Send gifts**, select **Single gift** for an individual review. On the phone, show an
incoming postcard with Open visible, or select a specific outgoing postcard
with Send visible. **Scan postcard** reads the screen without tapping. Confirm
the friend yourself. If you request a sticker, the app can open the picker.
Choose a sticker on the phone and scan again. The review expires after one
minute and is consumed on the first attempt. Only an explicit on-screen
success message marks a single gift verified. For a single send, the app
uses the name on the confirmation or two matching readings of the returning
profile with Send Gift disabled after a generic confirmation. If neither
identifies the recipient, history shows **Recipient not shown**.

### Device validation for gifts

On the 1080 × 2404 Pixel, navigation checks covered both three- and four-action
friend profiles, left and right swipes, incoming postcard dismissal, sender
matching, selecting the first outgoing postcard, opening the sticker picker,
reading stack counts and returning to the list. Separate read-only checks
identified Open, Send, Add Sticker and Change Sticker. Actual sticker selection
by the runner, gift submission, rewards, disabled controls and post-action
verification in the combined run have been tested with synthetic inputs only.
Generated images cover small English notices. The live wording, timing and
return screens after limits or empty inventory still need device validation.
The game server is not queried directly. Supervise the first short batch
after any interface change.

### Renamer device validation

The renamer was calibrated on a Pixel 10 Pro XL with Pokémon GO 0.425.1 at
1080 × 2404 in portrait. A game update or a change to the phone's resolution,
language or display scaling can invalidate recognition. Start with a supervised
preview and review the proposed names before enabling saves.

## Troubleshooting and privacy

- **No phone connected.** Unlock the phone, check USB debugging, and look
  for the authorization prompt. In the device menu click **Refresh devices**.
  If Terminal can't find `adb`, check the [Platform-Tools installation](setup.md#1-prepare-your-mac).
- **Setup check fails.** Start with `make doctor ARGS="--local"` in the
  project folder. This checks the Mac without a phone. Then open a Pokémon
  detail page on your phone and run `make doctor` to check the connection,
  screen size and recognition. Neither command sends input.
- **The tab closed mid-run.** Reopen [the toolbox](http://127.0.0.1:8765/)
  to check progress. Use **Stop run** or create a stop marker with
  `touch STOP` in the project directory. Wait for the run to finish and
  remove the marker before restarting.
- **A gift is marked Unverified.** Check the friend on your phone before
  starting another batch. The action may already have succeeded. Check
  [how PokéKit verifies gifts](#automatic-gifts) for details.
- **Sensitive data.** The app listens only on this Mac and uses Apple Vision
  locally. The ignored `runs/` folder may contain trainer names, device
  identifiers, screenshots and recognized text. Keep it private. Renaming
  uses the phone's clipboard and attempts to restore readable plain text.

## Local setup

Use Python 3.12+ on macOS, with Android platform-tools (`adb`) on `PATH` and
the Swift toolchain available. Run commands from the project directory in a
macOS terminal with access to Apple Vision.

Create the environment and build the OCR helper with the following commands.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
make build-ocr
```

Rebuild after updating `tools/ocr.swift`. The renamer now uses the helper's
persistent worker protocol. An older executable can read a single file but
will fail the worker handshake. `make doctor ARGS="--local"` checks both modes.

1. Connect the Android phone over USB, enable USB debugging, and authorize this
   computer on the phone.
2. Keep the phone unlocked and Pokémon GO in English. Preserve the calibrated
   resolution and display scaling. The runner switches to or starts Pokémon GO
   automatically if it is not foreground, then verifies that the game is active.
3. For renaming, open the detail screen for the first Pokémon to process. Select any
   desired storage filter and sort order before opening that Pokémon. A fresh
   game launch may show loading, login, the map, or a popup; the runner does not
   navigate those screens or choose a Pokémon for you.
4. With exactly one attached device, the script selects it automatically. With
   multiple devices, specify `--serial SERIAL` using the output of `adb devices`.
   Missing, offline, or unauthorized devices produce an error before processing.

## Run

Check readiness before starting:

```sh
make doctor
```

The doctor checks the virtual environment and pinned packages, bundled species
data and control-server checksum, log-directory access, `STOP` marker, and an
actual macOS Vision OCR probe. It then checks ADB authorization, Pokémon GO in
the foreground, screenshot resolution, and recognition of the starting detail
screen. Each failure includes a suggested fix; any failure produces a nonzero
exit status. It continues checking independent requirements after a failure.

With multiple devices use `make doctor ARGS="--serial SERIAL"`, then pass the
same serial to `make run`. For setup checks without a phone, use
`make doctor ARGS="--local"`; this explicitly leaves phone readiness untested.
The checks send no UI input and do not change nicknames or the clipboard. Unlike
the runner, the doctor does not launch or switch apps.
Screenshots used for diagnosis are temporary and removed afterward. A passing
doctor cannot verify appraisal transitions, paste/save behavior, game-server
connectivity, or every display-scaling setting; supervise the first short run.

**The following command saves nicknames with no count limit.** For a first
preview, use `make run ARGS="--dry-run --limit 1"` and supervise the phone.

```sh
make run
```

This automatically selects the sole attached device, saves names, and continues
until there is no further distinct Pokémon. There is no default count limit.
Existing custom names are preserved. Running `.venv/bin/python rename.py`
directly has the same defaults.

Only one runner per device can run from this project at a time, including
previews. A second runner exits before opening a control session. The operating
system releases the lock when a process exits; the small files under
`runs/.locks/` are retained and should not be deleted while a run is active.
Separate copies of this project do not share these locks.

Optional preview without saving, limited to ten Pokémon:

```sh
make run ARGS="--dry-run --limit 10"
```

Optional limit for a shorter run:

```sh
make run ARGS="--limit 100"
```

`--limit` counts visited Pokémon, including skipped custom names. Omit it to run
until the end in normal mode. Processing starts at the currently open Pokémon
and advances in the existing storage order. The runner looks for the Appraise
medal above the menu button and reads two complete appraisal frames.
After a save, `--verify visual` (the default) checks the nickname on the detail
page. When the reading is uncertain, it reopens the editor to verify the text
if it can safely locate the editor on the same card.

To check the exact Unicode text in the editor after **every** save, use

```sh
make run ARGS="--continuous --verify editor"
```

Past runs include two cases where the detail page matched the proposal but
the editor showed different text, including a trailing space in one case.
Visual confirmation can miss these differences. Neither mode checks the
game server directly.

Use the [replay report](#offline-replay-and-performance) to measure throughput.
Before these two shortcuts, one Pixel run averaged 22.65 seconds across 14
uninterrupted rename intervals. A later run using the shortcuts averaged
16.38 seconds across 15 intervals. Both measurements predate the split CP and
pencil-dot changes. Timing depends on the device, animation and editor fallbacks.

End detection compares the name, CP, HP, weight, and height after swiping and
allows an additional two seconds for a slow transition. If the next Pokémon is
still indistinguishable, the run finishes with “No further distinct Pokémon
detected.” In continuous mode it returns to waiting instead. Visually identical
neighbours or an ignored swipe can also cause this
conservative stop; it is not a count-based proof that every stored Pokémon was
visited. In normal mode an unknown screen still stops the run.

### Continuous mode

Start the runner before opening a Pokémon detail page:

```sh
make run ARGS="--continuous"
```

The runner switches to or starts Pokémon GO if needed, then waits for you to
open a plain Pokémon detail page. It does not navigate loading screens, login,
the map, or popups. While idle it waits one second between observations and requires two
consecutive matching, valid detail observations before processing. `WAIT` and
`READY` terminal events show this transition.

Once ready, it automatically renames or skips the current Pokémon and swipes
through the collection in the existing storage order. When it detects no
distinct next Pokémon, it closes the clipboard control session and waits for a
different stable detail page. The last successfully handled Pokémon's input
and resulting identities are suppressed while waiting, including across
temporary unreadable screens, so leaving that page open does not start another
batch. Visually indistinguishable Pokémon may also be suppressed; this is a
conservative screen comparison, not a unique Pokémon identifier.

Continuous mode runs until `STOP`, `Ctrl+C`, a limit, or an error. A limit counts
all visited Pokémon across batches, including custom-name skips, unreadable-page
skips and previews:

```sh
make run ARGS="--continuous --limit 100"
make run ARGS="--continuous --dry-run --limit 10"
```

After three unsuccessful detail observations at startup or after a swipe, a
recognizable plain Pokémon card is logged as `SKIP` and the runner swipes to the
next Pokémon. This requires a confident name and remaining detail anchors;
menus, dialogs and unrecognized screens are never blindly swiped.
Gender recognition also gets three observations before appraisal opens. Each
fresh frame must match the original full detail identity. If the symbol stays
unreadable, the runner logs `SKIP` and advances without opening appraisal or
saving a nickname.
When appraisal observations exhaust their retry window, the runner closes a
recognized appraisal and verifies the original full plain detail identity. It
then logs `SKIP` and continues without editing that Pokémon. A different
identity after dismissal stops processing.

**If you see PAUSE**, control has been released. This happens in continuous
mode when the runner cannot identify a screen while opening or trying to
close an appraisal before editing, or when the destination after a swipe is
unknown. A pre-edit skip counts toward the limit. An unknown destination
does not add another visit. Manually open a different plain Pokémon page.
The runner requires two matching detail frames with a visible card action
such as POWER UP, then rechecks the page after reconnecting control. It
suppresses the previous CP/HP pair during recovery, so a similar neighbour
may also be ignored. A loss of foreground during this pause stops the run.

Device failures, exhausted OCR execution retries, persistent identity
mismatches and uncertain saves stop processing. The runner never repeats a
paste or save to recover from an error. Continuous mode saves by default.

Keep the phone available to the automation while it runs. Popups, manual touches,
display changes, and unexpected screens can interrupt active processing in
either mode. There is no resume guarantee after an active-processing error:
stop, inspect the last logged event,
and restore the intended Pokémon detail screen manually before starting again.
Names already saved remain saved.

## Naming rules

Names concatenate the canonical species name, gender symbol, and IV percentage
without spaces or a percent sign:

```text
Pikachu♀98
Magnemite100
```

The percentage is the nearest integer to
`(Attack IV + Defense IV + HP IV) × 100 / 45`. Genderless Pokémon omit the gender
symbol. The species portion is shortened as needed so the complete nickname fits
within 12 UTF-16 code units; the gender and percentage suffix are preserved.

Only names matching the bundled English species whitelist are eligible. Matching
is exact apart from Unicode NFC normalization: capitalization, whitespace,
punctuation, apostrophe style, and gender signs must match. The script also reads
the actual species from the appraisal's catch paragraph in two screenshot frames
and checks that it equals the original nickname before saving. The appraisal's
introductory greeting can use a custom nickname, so it is not used as species
evidence. Custom names are skipped, including a nickname equal to a different
canonical species name. Ambiguous name or species readings cause the script to
stop.

Vision can mistake the light-grey edit pencil for a trailing bullet, slash
or period (`Ponyta •`, `Squirtle /`, `Rolycoly .`), with or without a space.
The reader checks an enlarged crop of the dark name ink. It accepts a correction
only when the crop independently reads the same name without the extra icon.
Period recovery also requires pale pixels past the word and no remaining dark
marks. Canonical punctuation such as the period in `Mime Jr.` is preserved.
The editor must still show the original name before any replacement is pasted.

For an existing `<name><gender symbol><percentage>` nickname, Vision can
misread `♂` or `♀` as letters, digits, or punctuation. The reader matches the
actual inline symbol against binary glyph masks, then reads the name and
percentage from separate crops. It does not infer the symbol from OCR text or
from the Pokémon's separate gender icon. A missing or ambiguous glyph leaves
the original reading unchanged. Genderless names omit the symbol. Existing
formatted names are preserved.

## Processing, logs, and stopping

The runner warms one local Apple Vision process before capture. It sends
each fresh PNG and any enlarged crops through a private socket, with request
IDs and bounded replies. The calibrated 1080 × 2404 full-screen OCR pass masks
the first 109 rows of Android status text. The original, unmasked pixel data
is used for gender and IV measurement. A worker failure invalidates the
observation. A replacement warms up before another capture.

Foreground checks and native editor dumps share an ADB shell for this run.
Every foreground check still reads the current activity. Each editor read
uses a fresh, uniquely named XML dump and requests cleanup on exit. The
original name and pasted text are always checked in the editor before saving.
For a device without compatible shell support, `--one-shot-adb` uses separate ADB calls
for these observations. Input and screenshot commands are unchanged.

After a save, the initial wait starts at 300 ms and adapts between 200 and
650 ms. If all three confirmation labels still have identical pixels, the
first frame can be discarded without another OCR call. This comparison can
only delay verification. The runner requires a fresh plain detail page with
the same identity before continuing.

Visual confirmation requires matching CP, HP, weight and height, a visible
card action, and the complete proposed name. The full-screen reading must
agree with the focused name and percentage crops outside the pixel-verified
gender glyph. A genderless name requires an independent crop of the whole
name. If this evidence is missing or disagrees, the editor must show the
exact proposed text. A low-confidence name can only locate the editor after
saving if its box is unique and centered, all four identity anchors match and
a card action is visible. An unsafe target or a failed editor check stops the
run. The runner never repeats the paste or save.

Text recognition uses the local macOS Vision executable; IV values are read from
the appraisal-bar pixels. The Python/Swift script processes each Pokémon locally,
without per-Pokémon language-model calls or external data API requests. This keeps
the bulk operation independent of model-token usage. Pokémon GO itself still
requires its normal connection. Nickname entry uses scrcpy paste, with clipboard
restoration when the initial plain-text clipboard can be read. Scrcpy also sends
timed finger gestures. The medal shortcut checks the rim and ribbon glyph at
the calibrated Pixel position (931, 2033). A missing or ambiguous medal uses
the usual menu and its APPRAISE label. An ignored medal tap can fall back to
that menu only after a fresh observation of the same plain card with a visible
action. Both paths handle the team-leader greeting and require matching
appraisal readings.
The script stops on uncertain readings or errors instead of guessing. Plain
detail checks reject appraisal overlays and team-leader greetings; preview and
custom-name skips also verify the original identity after dismissing appraisal.
Name, CP, HP, dimension, and catch-species readings require an OCR confidence score
of at least 0.90. Malformed coordinates or nonfinite confidence values are rejected.
Weight and height are checked only on plain detail pages and compared in a
stable order, independent of OCR result order. During appraisal, the trainer
can obscure these values, so identity checks use the previously verified name,
CP and HP instead. Full identity is checked again after closing appraisal.
Unreadable dimensions can still be absent on plain detail pages, so visually
identical Pokémon remain subject to the conservative navigation stop described
above.

The appraisal panel moves vertically as the catch paragraph changes length.
The runner checks the order, alignment and gaps of its labels, and searches
for the species below the bars. A partial column blocks plain-card navigation.
Two aligned, confident Attack and Defense labels can identify an open panel
for dismissal. A conflicting HP label or a dialog blocks that action. Reading
IVs still requires all three labels and three complete segmented bars.
Missing labels trigger an enlarged strip read on subsequent fresh frames.
Three consecutive layout failures end that attempt. Eight consecutive
unreadable CP/HP observations with identical counter pixels on an otherwise
complete panel also end early. Moving counters keep the longer retry window.

Small HP counters are recognized separately from an enlarged crop of the actual
screenshot. This avoids a dropped OCR digit falsely reporting that the Pokémon
changed when the appraisal overlay opens. Only fixed UI labels receive limited
lookalike-character normalization; Pokémon names and HP digits are never guessed.
A missing or uncertain CP header gets an independent crop when HP is visible.
If Vision splits a header into two aligned pieces such as `CP1^` and `89`,
the crop must read a single complete CP label at the same position, with the
same visible digits and length. A caret or question mark at the split can
represent one obscured digit. Only the crop supplies that digit. If recovery
fails, neither fragment can act as a CP on its own. The recovered CP still
has to match the previously observed card before editing.
During appraisal only, if sparkles obscure the decorative `CP` label, a unique
confident number in the calibrated CP position must exactly match the CP already
read on the plain detail page. If animation hides CP completely, the runner
waits and takes fresh screenshots until it becomes readable. It never fills in
the expected CP or accepts an appraisal with CP missing.
Uncertain detail readings retry up to three observations. Appraisal readings
allow up to 16 attempts within a 30-second observation window, using varied
delays to avoid repeatedly sampling the same phase of pulsing animation. A
successful attempt still requires two complete frames with the same name,
CP and HP, matching IVs, and matching independently read species. Full plain
identity is checked again after closing appraisal, before editing or advancing.
The appraisal retry deadline is checked between observations; an in-flight capture or
OCR call uses its own timeout and can finish after that window. OCR execution has a
15-second timeout per request and a separate 45-second startup timeout.
Each observation allows up to three capture attempts.
Retries appear as `RETRY` in the terminal and audit log. These retries do not
repeat paste/save actions. Persistent mismatches or a `STOP` marker still stop
processing. If Pokémon GO loses focus, the runner sends one launcher request and
waits up to 20 seconds for it to become foreground. Before a batch starts, it then
reads the screen normally. During an active batch, it restores the app and stops
before further input: previously read coordinates, identity, or editor selection
may be stale. Restore the intended detail screen and restart the run. A locked
phone, failed launch, or timeout also stops the run. `STOP` takes priority over
app recovery.

Each run uses a unique timestamp-prefixed directory and writes its event log to
`runs/*/events.jsonl`. Check this log when
reviewing proposed names or investigating an interrupted batch.
The terminal shows readable timestamps and colored OPEN, START, WAIT, READY, READ, SAVE, CHECK, SAVED,
PAUSE, SKIP, RETRY, DONE, and STOP labels. Colors are automatic for interactive terminals
and disabled when output is redirected or `NO_COLOR` is set. Use
`make run ARGS="--color always"` to force color or `--color never` to disable it.
The JSON audit log always remains free of ANSI color codes.
The `proposed` event records `appraisal_route` as `medal`, `menu` or
`menu_fallback`. The `renamed` event records `verification` as `visual`
for a match on the detail page, `editor` for an explicitly requested exact
check or `editor_fallback` for an exact check after an uncertain read. The
terminal's SAVED line identifies which check succeeded.

Before an automatic editor check, CHECK explains the first failed visual
check. The `verification_fallback` event stores a reason code such as
`percentage_disagrees`, `glyph_unconfirmed` or `missing_card_action` without
copying OCR text. On success, `renamed.fallback_reason` carries the same code.
Forced `--verify editor` checks do not count as fallbacks. A final `save_pending`
without `renamed` requires checking that Pokémon before resuming.
`last.png` and `last.ocr.json` contain the last screen processed by OCR.
Screenshots and OCR can contain personal details. Keep `runs/` private.

For a graceful stop, create `STOP` in the project directory from a second terminal.
The script checks this marker before foreground actions and between screenshot
operations:

```sh
touch STOP
```

You can also interrupt the running process with `Ctrl+C`. Before a new run, remove
the stop marker if present and restore the phone to the intended detail screen:

```sh
rm -f STOP
```

## Offline replay and performance

Replace `RUN_DIRECTORY` with the directory printed at startup.

```sh
make replay ARGS="runs/RUN_DIRECTORY"
make replay ARGS="runs/RUN_DIRECTORY --reocr"
```

The first command works without a phone or Apple Vision. It reports pending
and verified saves, interrupted attempts, the number of proposals and saves
using each path where recorded, and cycle times excluding idle gaps and skips.
Fallback reasons count attempts, including checks interrupted before confirmation.
Older logs only have the counts they recorded.
If present, `timings.jsonl` gives counts, failures, averages,
medians, p95 and totals for capture, decoding, OCR, each editor operation,
foreground checks, waits and gestures. Parent stages include child operations,
so adding every row double-counts time. Compare consecutive verified renames
to measure the full cycle.

Replay checks the saved PNG digest before pairing it with the OCR record.
Older records without a digest are marked unverified. `--reocr` uses the
current local Vision worker on the saved image, including focused recovery.
The report evaluates layout, identity anchors, catch species and bars
independently. A single screenshot cannot prove a safe rename or reconstruct
earlier frames. Neither command changes the run, connects to a phone or
sends input.

### Native editor timing

In the 21-rename Pixel run, the two pre-save editor checks averaged 4.71 s
per rename. The two `editor.dump` calls together took 4.45 s. Foreground
checks took 0.26 s and the remaining overhead was about 2 ms. The dump
stage already runs through a shared ADB shell, but each read still launches
`uiautomator dump --compressed` and transfers fresh XML.

Android's [dump command](https://github.com/aosp-mirror/platform_frameworks_base/blob/main/cmds/uiautomator/cmds/uiautomator/src/com/android/commands/uiautomator/DumpCommand.java#L78-L118)
connects, requests a one-second [quiet period](https://developer.android.com/reference/android/app/UiAutomation#waitForIdle(long,%20long))
and disconnects on each invocation. Existing timings cannot isolate that wait
from startup, hierarchy traversal and transfer on this Pixel.

A useful next benchmark would compare at least 20 paired reads against a
persistent Android UI automation session in a supervised test editor. Measure
startup separately and compare median and p95 latency. Require fresh results,
the correct package, one focused text field, exact Unicode including spaces,
and valid OK button bounds. Test focus changes and stale replies before
considering any change to the two pre-save checks.

## Development and verification

The browser UI lives in `web/`. To add a tool, implement its device logic
in a dedicated Python module like `gifts.py`. Add its specific action to
`App.api` in `app.py` and its controls in `web/index.html` and `web/app.js`.
Use `App.idle()` and `DeviceLock` for exclusive access, validate the selected
phone and screen immediately before input, and keep each mutating step explicit.
Extend `app_history.py` for new event types. Test with synthetic screens and
mocked device calls before separate device validation.

```sh
make check             # Offline unit tests and Python syntax checks
make test              # Offline unit tests only
make test-integration  # Real Apple Vision on generated images; macOS required
make doctor ARGS="--local"
```

The offline suite needs only the pinned Python dependencies. It does not use a
phone, run macOS Vision, or depend on private screenshots in `runs/`. The separate
integration suite checks both Vision modes, status masking, crop mapping,
focused recovery and worker restart with generated images. Missing macOS/helper
prerequisites fail explicitly. Run it in
a normal terminal with access to macOS Vision services.

Regression coverage includes uncertain identities and appraisals, malformed OCR,
catalogue integrity, preview/skip transitions, medal detection and menu fallback,
visual confirmation and exact saved Unicode verification,
device-lock contention, fragmented scrcpy messages, acknowledgement deadlines,
and cleanup after partial startup or transport failure. Clipboard restoration
and resource cleanup are attempted independently; one failure does not suppress
the remaining cleanup steps. Cleanup warnings mean the relevant resource may
still need attention.

Passing these checks does not verify the current game's UI or a live rename.
Use the non-mutating doctor first and supervise any explicitly requested live
batch. Keep fixtures synthetic or anonymized; screenshots and run logs stay
local and ignored by Git.

## Sources and dependencies

- English species names and gender rates come from the
  [PokeAPI community dataset](https://github.com/PokeAPI/pokeapi), pinned to commit
  `d4f9a4af58ade123fbc0558f68b1c69daa97d9e4`. The 1,025 records are in
  [data/species.json](../data/species.json); source CSV URLs, SHA-256 hashes, retrieval
  time, and transformation details are in
  [data/species.provenance.json](../data/species.provenance.json). This is a species
  catalogue, not a Pokémon GO account API, and includes species that may not be
  available in Pokémon GO.
- Android display/control and paste support use
  [scrcpy by Genymobile](https://github.com/Genymobile/scrcpy), together with
  [Android Debug Bridge](https://developer.android.com/tools/adb). The exact
  vendored server's source, checksum, and license are recorded in
  [vendor/scrcpy/PROVENANCE.md](../vendor/scrcpy/PROVENANCE.md).
- Local OCR is implemented in [tools/ocr.swift](../tools/ocr.swift) using Apple's
  Vision framework. To rebuild the helper on macOS with the Swift toolchain:

  ```sh
  make build-ocr
  ```

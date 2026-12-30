# Set up PokéKit

You'll need a Mac, an unlocked Android phone and a USB cable that carries
data. PokéKit reads the game screen, so the layout matters. It was calibrated
on a Pixel 10 Pro XL in portrait at **1080 × 2404**, with Pokémon GO in English.

## 1. Prepare your Mac

Open **Terminal** on your Mac. You can find it by pressing **Command + Space**
and typing “Terminal”. Run each group of commands in order. If a command
fails, stop there and check its message before continuing.

Install Apple's Command Line Tools. If they're already installed, continue.

```sh
xcode-select --install
```

Wait for installation to finish. If you don't have [Homebrew](https://brew.sh/),
follow its installation instructions, including any “Next steps” it prints.
Then install [Python](https://formulae.brew.sh/formula/python@3.14) and
[Android Platform-Tools](https://formulae.brew.sh/cask/android-platform-tools).

```sh
brew install python@3.14
brew install --cask android-platform-tools
```

Already have Python 3.12 or newer and `adb` installed? You can skip the
Homebrew steps and use your Python command in place of `python3.14` below.

## 2. Install and open PokéKit

In Terminal, run these commands to create a folder called `pokekit` in your
home folder, install its dependencies and open the toolbox.

```sh
cd ~
git clone https://github.com/walterheck/pokekit.git
cd pokekit
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
make build-ocr
make app
```

Leave Terminal open. The toolbox should open in your browser. If it doesn't,
visit [PokéKit on this Mac](http://127.0.0.1:8765/). Seeing **No phone connected**
is normal at this point.

## 3. Connect your phone

1. On a Pixel, open **Settings → About phone** and tap **Build number** seven
   times to enable developer options. If the menus differ, see
   [Android's instructions](https://developer.android.com/studio/debug/dev-options).
2. Search Settings for **USB debugging** and turn it on. Connect your phone to
   the Mac with the USB cable. Allow debugging on the phone only if you trust
   this Mac. You can turn debugging off when you're done.
3. In PokéKit, look for your phone's name and a green dot at the top right.
   If it's missing, click the device menu and **Refresh devices**. Check the
   phone for a permission prompt or try another data cable.
4. Open a Pokémon's detail page on your phone. In PokéKit's device menu,
   select your phone and click **Run setup check**. This reads the screen
   without tapping anything. Follow the advice next to any failed check.

[Try your first preview](../README.md#preview-a-nickname).
Keep your phone unlocked and leave it untouched while PokéKit is working.

## Next time

In Finder, open your home folder with **Command + Shift + H**, open
`pokekit`, then double-click **PokéKit.command**. You only need to install
the tools once.

To quit, click **Stop run** if a run is active and wait for it to finish.
Then press **Control + C** in the Terminal window running PokéKit.
See the [advanced guide](guide.md) for more help.

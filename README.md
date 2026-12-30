# PokéKit

Open and send Pokémon GO gifts, add stickers, and preview nicknames based
on appraisals. PokéKit runs on your Mac and controls your Android phone over USB.

**[Set up PokéKit on your Mac and phone →](docs/setup.md)**

PokéKit expects Pokémon GO in English, in portrait at **1080 × 2404**.
It was built for the Pixel 10 Pro XL.

## Start the web interface

After setup, open the `pokekit` folder in Finder and double-click
**PokéKit.command**. Or run these commands in Terminal if you used the
default install folder.

```sh
cd ~/pokekit
make app
```

Keep the Terminal window open. The toolbox opens in your browser. If it
doesn't, visit [http://127.0.0.1:8765/](http://127.0.0.1:8765/) on your Mac.

![PokéKit with Open & send selected and stickers turned on](docs/toolbox.png)

## Preview a nickname

1. On your phone, open a Pokémon with its original name.
2. On your Mac, select **IV Renamer → Preview** and set **Pokémon limit** to **1**.
3. Click **Start preview**. You'll see a suggestion like `Pikachu♀98` for a
   female Pikachu with 98% IVs. Preview leaves the name unchanged.

## Try gifts with one friend

1. Open a friend on your phone. Leave any incoming postcard visible.
2. Choose **Open & send**, set **Friend limit** to **1** and decide whether
   to **Include a sticker**.
3. Click **Start gift run** and review the confirmation. PokéKit opens any
   incoming gift and sends one if possible.

Raise the limit to visit more friends automatically. **Run history** shows
each result and skip reason.

**Click Stop run before closing the tab.** The app keeps working if you
just close the browser.

> PokéKit is unofficial. Automation may put your account at risk under the
> [game rules](https://explore.scopely.com/terms?hl=en). Gift actions are
> permanent and sent postcards share the PokéStop location.

[Advanced guide](docs/guide.md) · [Contributing](CONTRIBUTING.md) ·
[Security](SECURITY.md) · [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY.md)

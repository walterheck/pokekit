# Third-party notices

The [MIT license](LICENSE) covers PokéKit's original code and documentation.
Keep these notices and the accompanying license files when redistributing the
bundled data or binaries.

## Species data

[species.json](data/species.json) contains 1,025 species IDs, English names
and gender rates derived from the [PokéAPI dataset](https://github.com/PokeAPI/pokeapi/tree/d4f9a4af58ade123fbc0558f68b1c69daa97d9e4).
Copyright © 2013–2023 Paul Hallett and PokéAPI contributors.
See the [BSD 3-Clause license and trademark notice](data/LICENSE.md) and
the [source files, checksums and transformation details](data/species.provenance.json).

## Android control server

PokéKit bundles the unmodified [scrcpy 4.0 server](https://github.com/Genymobile/scrcpy/releases/tag/v4.0).
Copyright © 2018 Genymobile and © 2018–2026 Romain Vimont.
See the [Apache License 2.0](vendor/scrcpy/LICENSE),
[server provenance](vendor/scrcpy/PROVENANCE.md) and
[release checksums](vendor/scrcpy/SHA256SUMS.txt).

The server includes the Kotlin standard library, copyright JetBrains s.r.o.
and Kotlin contributors, under Apache License 2.0. The
[Kotlin 2.2.10 license index](https://github.com/JetBrains/kotlin/blob/v2.2.10/license/README.md)
lists the following additional attributions for the standard library.

- Google Web Toolkit, copyright © 2007–2008 Google Inc., and Guava,
  copyright © 2011 The Guava Authors, under [Apache License 2.0](vendor/scrcpy/LICENSE).
- ThreeTenBP, copyright © 2007–present Stephen Colebourne and Michael Nascimento
  Santos, under the [BSD 3-Clause license](vendor/scrcpy/threetenbp_license.txt).
- Boost.Math, copyright © 2001 Eric Ford and Hubert Holin, under the
  [Boost Software License 1.0](vendor/scrcpy/boost_LICENSE.txt).

## Installed separately

[NumPy](https://numpy.org/) and [Pillow](https://python-pillow.org/) are
installed from [requirements.txt](requirements.txt). Apple Vision, the Swift
toolchain, Android SDK Platform-Tools and Pokémon GO are supplied separately.

Pokémon and Pokémon character names are trademarks of Nintendo. All trademarks
belong to their respective owners. PokéKit is an independent project with no
affiliation with or endorsement from the game publishers or rights holders.

# Third-party material

Music Dash is MIT-licensed (see [LICENSE](LICENSE)). The parts below come from
others and keep their own licences; the MIT licence does not apply to them.

## In this repository

| What | Where | Origin | Licence |
|---|---|---|---|
| iTunesDB hash for the nano 3G and the classic (HASH58) | `web/app/ipod/hash58.py` | libgpod, © 2007 Christophe Fergeau, based on code by wtbw | BSD-style, 3 clauses (notice kept in the file) |
| iPod model tables (`source = 'libgpod'` rows, serial table, generation names) | `db/sql/ipod_models.sql`, built by `tools/ipod_models_build.py` | libgpod `src/itdb_device.c`, © 2002-2007 Jorg Schuler and the gtkpod project; serial table from podsleuth | GNU LGPL 2.1 or later |
| iPod model rows with `source = 'The Apple Wiki'` (nano 7, touch 5-7) | `db/sql/ipod_models.sql` | [The Apple Wiki](https://theapplewiki.com/wiki/Models) | CC BY-SA |
| iPod USB product ids | `web/app/ipodmodels.py` (`USB_PRODUCTS`) | [linux-usb.org usb.ids](http://www.linux-usb.org/usb.ids) | GPL 2.0 or later, or BSD 3-Clause |

The iPod pictures (`web/static/img/ipods` and `docs/assets/ipod-art`, `docs/assets/ipod-models`)
are generated images made for this project. They resemble Apple's iPods but are not
photos or Apple artwork, and they fall under the MIT licence with the rest of Music
Dash. iPod, iTunes and Apple are trademarks of Apple Inc. Music Dash is not
affiliated with or endorsed by Apple.

## Downloaded when the image is built

`web/fetch_assets.py` downloads these into the web image; they are not stored in
the repository.

| What | Licence |
|---|---|
| [Archivo](https://fonts.google.com/specimen/Archivo) font | SIL Open Font License 1.1 |
| [JetBrains Mono](https://www.jetbrains.com/lp/mono/) font | SIL Open Font License 1.1 |
| [Phosphor Icons](https://phosphoricons.com) 2.1.1 (light and fill; cut down at build time to the icons the app uses) | MIT |

Python packages and the base images (`python:3.12-slim`, `postgres:17-alpine`) are
installed from their usual registries under their own licences.

## Data fetched while running

Lyrics from [LRCLIB](https://lrclib.net), covers and artist pictures, and podcast
feeds are fetched on demand and stored in your own database and cache. They belong
to their owners.

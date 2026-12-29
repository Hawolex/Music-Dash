# iPod models: every type, colour and size

One line per combination of type, generation, colour and size, with the order numbers that are that
combination. The same rows are in the database tables `ipod_generations`, `ipod_models` and `ipod_serials`
(`db/sql/ipod_models.sql`). Made by `tools/ipod_models_build.py`: change that, not this file.

- **Sources:** the model table of [libgpod](https://sourceforge.net/projects/gtkpod/) (`src/itdb_device.c`,
  GNU LGPL 2.1 or later) up to the nano 6 and the touch 4. The nano 7 and the touch 5 to 7 are newer than
  libgpod and come from [The Apple Wiki](https://theapplewiki.com/wiki/Models) (Creative Commons
  Attribution-ShareAlike). The A numbers are Apple's model numbers, printed on the back of each iPod.
- **Order number:** Apple's model number without its first letter (`MB261` is `B261`). A classic iPod has
  it in `iPod_Control/Device/SysInfo` as `ModelNumStr`; a touch shows it in Settings, General, About.
  A number that starts with 3 is an in-store demonstration unit.
- **Name:** libgpod's name for the generation; for the newer ones a name in the same style.
- **Colour:** as the source names it. A dash means it names none: the iPods before the Mini, the Photo and
  the first Shuffle were made in white only; U2 is the black and red U2 edition.
- **One A number, two generations:** A1238 is on both Classic 6 and 7, and A1051 on both Minis. Tell them
  apart by the order number.

255 combinations, 282 order numbers (263 of them iPods), 267 serial-number endings (WEE, YX7 each match two models).

## iPods

| Type | Generation | Name | Colour | Size | A number | Order numbers |
|---|---|---|---|---|---|---|
| iPod Classic | 1 | Regular (1st Gen.) | – | 5 GB | M8541 | 8513, 8541, 8697 |
| iPod Classic | 1 | Regular (1st Gen.) | – | 10 GB | M8541 | 8709 |
| iPod Classic | 2 | Regular (2nd Gen.) | – | 10 GB | A1019 | 8737, 8740 |
| iPod Classic | 2 | Regular (2nd Gen.) | – | 20 GB | A1019 | 8738, 8741 |
| iPod Classic | 3 | Regular (3rd Gen.) | – | 10 GB | A1040 | 8976 |
| iPod Classic | 3 | Regular (3rd Gen.) | – | 15 GB | A1040 | 8946, 9460 |
| iPod Classic | 3 | Regular (3rd Gen.) | – | 20 GB | A1040 | 9244 |
| iPod Classic | 3 | Regular (3rd Gen.) | – | 30 GB | A1040 | 8948 |
| iPod Classic | 3 | Regular (3rd Gen.) | – | 40 GB | A1040 | 9245 |
| iPod Classic | 4 | Regular (4th Gen.) | – | 20 GB | A1059 | 9282 |
| iPod Classic | 4 | Regular (4th Gen.) | U2 | 25 GB | A1059 | 9787 |
| iPod Classic | 4 | Regular (4th Gen.) | – | 40 GB | A1059 | 9268, E436 |
| iPod Photo / Color | – | Photo | – | 20 GB | A1099 | A079 |
| iPod Photo / Color | – | Photo | U2 | 20 GB | A1099 | A127 |
| iPod Photo / Color | – | Photo | – | 30 GB | A1099 | 9829, S492 |
| iPod Photo / Color | – | Photo | – | 40 GB | A1099 | 9585 |
| iPod Photo / Color | – | Photo | – | 60 GB | A1099 | 9830, 9586 |
| iPod Classic Video | 5 | Video (1st Gen.) | Black | 30 GB | A1136 | A146 |
| iPod Classic Video | 5 | Video (1st Gen.) | U2 | 30 GB | A1136 | A452 |
| iPod Classic Video | 5 | Video (1st Gen.) | White | 30 GB | A1136 | A002 |
| iPod Classic Video | 5 | Video (1st Gen.) | Black | 60 GB | A1136 | A147 |
| iPod Classic Video | 5 | Video (1st Gen.) | White | 60 GB | A1136 | A003 |
| iPod Classic Video | 5 | Video (2nd Gen.) | Black | 30 GB | A1136 | A446 |
| iPod Classic Video | 5 | Video (2nd Gen.) | U2 | 30 GB | A1136 | A664 |
| iPod Classic Video | 5 | Video (2nd Gen.) | White | 30 GB | A1136 | A444 |
| iPod Classic Video | 5 | Video (2nd Gen.) | Black | 80 GB | A1136 | A450 |
| iPod Classic Video | 5 | Video (2nd Gen.) | White | 80 GB | A1136 | A448 |
| iPod Classic | 6 | Classic | Black | 80 GB | A1238 | B147 |
| iPod Classic | 6 | Classic | Silver | 80 GB | A1238 | B029 |
| iPod Classic | 6 | Classic | Black | 160 GB | A1238 | B150 |
| iPod Classic | 6 | Classic | Silver | 160 GB | A1238 | B145 |
| iPod Classic | 6 | Classic | Black | 120 GB | A1238 | B565 |
| iPod Classic | 6 | Classic | Silver | 120 GB | A1238 | B562 |
| iPod Classic | 7 | Classic | Black | 160 GB | A1238 | C297 |
| iPod Classic | 7 | Classic | Silver | 160 GB | A1238 | C293 |
| iPod Mini | 1 | Mini (1st Gen.) | Blue | 4 GB | A1051 | 9436 |
| iPod Mini | 1 | Mini (1st Gen.) | Gold | 4 GB | A1051 | 9437 |
| iPod Mini | 1 | Mini (1st Gen.) | Green | 4 GB | A1051 | 9434 |
| iPod Mini | 1 | Mini (1st Gen.) | Pink | 4 GB | A1051 | 9435 |
| iPod Mini | 1 | Mini (1st Gen.) | Silver | 4 GB | A1051 | 9160 |
| iPod Mini | 2 | Mini (2nd Gen.) | Blue | 4 GB | A1051 | 9802 |
| iPod Mini | 2 | Mini (2nd Gen.) | Green | 4 GB | A1051 | 9806 |
| iPod Mini | 2 | Mini (2nd Gen.) | Pink | 4 GB | A1051 | 9804 |
| iPod Mini | 2 | Mini (2nd Gen.) | Silver | 4 GB | A1051 | 9800 |
| iPod Mini | 2 | Mini (2nd Gen.) | Blue | 6 GB | A1051 | 9803 |
| iPod Mini | 2 | Mini (2nd Gen.) | Green | 6 GB | A1051 | 9807 |
| iPod Mini | 2 | Mini (2nd Gen.) | Pink | 6 GB | A1051 | 9805 |
| iPod Mini | 2 | Mini (2nd Gen.) | Silver | 6 GB | A1051 | 9801 |
| iPod Nano | 1 | Nano (1st Gen.) | Black | 1 GB | A1137 | A352 |
| iPod Nano | 1 | Nano (1st Gen.) | White | 1 GB | A1137 | A350 |
| iPod Nano | 1 | Nano (1st Gen.) | Black | 2 GB | A1137 | A099 |
| iPod Nano | 1 | Nano (1st Gen.) | White | 2 GB | A1137 | A004 |
| iPod Nano | 1 | Nano (1st Gen.) | Black | 4 GB | A1137 | A107 |
| iPod Nano | 1 | Nano (1st Gen.) | White | 4 GB | A1137 | A005 |
| iPod Nano | 2 | Nano (2nd Gen.) | Silver | 2 GB | A1199 | A477 |
| iPod Nano | 2 | Nano (2nd Gen.) | Blue | 4 GB | A1199 | A428 |
| iPod Nano | 2 | Nano (2nd Gen.) | Green | 4 GB | A1199 | A487 |
| iPod Nano | 2 | Nano (2nd Gen.) | Pink | 4 GB | A1199 | A489 |
| iPod Nano | 2 | Nano (2nd Gen.) | Red | 4 GB | A1199 | A725 |
| iPod Nano | 2 | Nano (2nd Gen.) | Silver | 4 GB | A1199 | A426 |
| iPod Nano | 2 | Nano (2nd Gen.) | Black | 8 GB | A1199 | A497 |
| iPod Nano | 2 | Nano (2nd Gen.) | Red | 8 GB | A1199 | A726 |
| iPod Nano | 3 | Nano Video (3rd Gen.) | Silver | 4 GB | A1236 | A978 |
| iPod Nano | 3 | Nano Video (3rd Gen.) | Black | 8 GB | A1236 | B261 |
| iPod Nano | 3 | Nano Video (3rd Gen.) | Blue | 8 GB | A1236 | B249 |
| iPod Nano | 3 | Nano Video (3rd Gen.) | Green | 8 GB | A1236 | B253 |
| iPod Nano | 3 | Nano Video (3rd Gen.) | Red | 8 GB | A1236 | B257 |
| iPod Nano | 3 | Nano Video (3rd Gen.) | Silver | 8 GB | A1236 | A980 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Blue | 4 GB | A1285 | B651 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Green | 4 GB | A1285 | B663 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Orange | 4 GB | A1285 | B660 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Pink | 4 GB | A1285 | B654 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Purple | 4 GB | A1285 | B657 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Silver | 4 GB | A1285 | B480 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Yellow | 4 GB | A1285 | B666 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Black | 8 GB | A1285 | B754 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Blue | 8 GB | A1285 | B732 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Green | 8 GB | A1285 | B745 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Orange | 8 GB | A1285 | B742 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Pink | 8 GB | A1285 | B735 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Purple | 8 GB | A1285 | B739 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Red | 8 GB | A1285 | B751 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Silver | 8 GB | A1285 | B598 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Yellow | 8 GB | A1285 | B748 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Black | 16 GB | A1285 | B918 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Blue | 16 GB | A1285 | B905 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Green | 16 GB | A1285 | B913 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Orange | 16 GB | A1285 | B911 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Pink | 16 GB | A1285 | B907 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Purple | 16 GB | A1285 | B909 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Red | 16 GB | A1285 | B917 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Silver | 16 GB | A1285 | B903 |
| iPod Nano | 4 | Nano Video (4th Gen.) | Yellow | 16 GB | A1285 | B915 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Black | 8 GB | A1320 | C031 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Blue | 8 GB | A1320 | C037 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Green | 8 GB | A1320 | C040 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Orange | 8 GB | A1320 | C046 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Pink | 8 GB | A1320 | C050 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Purple | 8 GB | A1320 | C034 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Red | 8 GB | A1320 | C049 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Silver | 8 GB | A1320 | C027 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Yellow | 8 GB | A1320 | C043 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Black | 16 GB | A1320 | C062 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Blue | 16 GB | A1320 | C066 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Green | 16 GB | A1320 | C068 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Orange | 16 GB | A1320 | C072 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Pink | 16 GB | A1320 | C075 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Purple | 16 GB | A1320 | C064 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Red | 16 GB | A1320 | C074 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Silver | 16 GB | A1320 | C060 |
| iPod Nano | 5 | Nano with camera (5th Gen.) | Yellow | 16 GB | A1320 | C070 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Black | 8 GB | A1366 | C688 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Blue | 8 GB | A1366 | C689 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Green | 8 GB | A1366 | C690 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Orange | 8 GB | A1366 | C691 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Pink | 8 GB | A1366 | C692 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Red | 8 GB | A1366 | C693 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Silver | 8 GB | A1366 | C525 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Black | 16 GB | A1366 | C694 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Blue | 16 GB | A1366 | C695 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Green | 16 GB | A1366 | C696 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Orange | 16 GB | A1366 | C697 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Pink | 16 GB | A1366 | C698 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Red | 16 GB | A1366 | C699 |
| iPod Nano | 6 | Nano touch (6th Gen.) | Silver | 16 GB | A1366 | C526 |
| iPod Nano | 7 | Nano (7th Gen.) | Blue | 16 GB | A1446 | D477, KN02 |
| iPod Nano | 7 | Nano (7th Gen.) | Gold | 16 GB | A1446 | KMX2 |
| iPod Nano | 7 | Nano (7th Gen.) | Green | 16 GB | A1446 | D478 |
| iPod Nano | 7 | Nano (7th Gen.) | Pink | 16 GB | A1446 | D475, KMV2 |
| iPod Nano | 7 | Nano (7th Gen.) | Purple | 16 GB | A1446 | D479 |
| iPod Nano | 7 | Nano (7th Gen.) | Red | 16 GB | A1446 | D744, KN72 |
| iPod Nano | 7 | Nano (7th Gen.) | Silver | 16 GB | A1446 | D480, KN22 |
| iPod Nano | 7 | Nano (7th Gen.) | Slate | 16 GB | A1446 | D481 |
| iPod Nano | 7 | Nano (7th Gen.) | Space Gray | 16 GB | A1446 | E971, KN52 |
| iPod Nano | 7 | Nano (7th Gen.) | Yellow | 16 GB | A1446 | D476 |
| iPod Shuffle | 1 | Shuffle (1st Gen.) | – | 512 MB | A1112 | 9724 |
| iPod Shuffle | 1 | Shuffle (1st Gen.) | – | 1 GB | A1112 | 9725 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Blue | 1 GB | A1204 | A949, B227, B228 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Gold | 1 GB | A1204 | C167 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Green | 1 GB | A1204 | A951, B229 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Orange | 1 GB | A1204 | A953 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Pink | 1 GB | A1204 | A947 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Purple | 1 GB | A1204 | B233 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Red | 1 GB | A1204 | B231 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Silver | 1 GB | A1204 | A546, B225 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Blue | 2 GB | A1204 | B520 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Green | 2 GB | A1204 | B522 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Purple | 2 GB | A1204 | B526 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Red | 2 GB | A1204 | B524 |
| iPod Shuffle | 2 | Shuffle (2nd Gen.) | Silver | 2 GB | A1204 | B518 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Black | 2 GB | A1271 | C323 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Blue | 2 GB | A1271 | C384 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Green | 2 GB | A1271 | C381 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Pink | 2 GB | A1271 | C387 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Silver | 2 GB | A1271 | C306 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Black | 4 GB | A1271 | C164 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Blue | 4 GB | A1271 | C328 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Green | 4 GB | A1271 | C307 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Pink | 4 GB | A1271 | C331 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Silver | 4 GB | A1271 | B867 |
| iPod Shuffle | 3 | Shuffle (3rd Gen.) | Stainless | 4 GB | A1271 | C303 |
| iPod Shuffle | 4 | Shuffle (4th Gen.) | Blue | 2 GB | A1373 | C751 |
| iPod Shuffle | 4 | Shuffle (4th Gen.) | Green | 2 GB | A1373 | C750 |
| iPod Shuffle | 4 | Shuffle (4th Gen.) | Orange | 2 GB | A1373 | C749 |
| iPod Shuffle | 4 | Shuffle (4th Gen.) | Pink | 2 GB | A1373 | C585 |
| iPod Shuffle | 4 | Shuffle (4th Gen.) | Silver | 2 GB | A1373 | C584 |
| iPod Touch | 1 | Touch | Silver | 8 GB | A1213 | A623 |
| iPod Touch | 1 | Touch | Silver | 16 GB | A1213 | A627 |
| iPod Touch | 1 | Touch | Silver | 32 GB | A1213 | B376 |
| iPod Touch | 2 | Touch (2nd Gen.) | Silver | 8 GB | A1288 | B528, C086 |
| iPod Touch | 2 | Touch (2nd Gen.) | Silver | 16 GB | A1288 | B531 |
| iPod Touch | 2 | Touch (2nd Gen.) | Silver | 32 GB | A1288 | B533 |
| iPod Touch | 3 | Touch (3rd Gen.) | Silver | 32 GB | A1318 | C008 |
| iPod Touch | 3 | Touch (3rd Gen.) | Silver | 64 GB | A1318 | C011 |
| iPod Touch | 4 | Touch (4th Gen.) | Silver | 8 GB | A1367 | C540 |
| iPod Touch | 4 | Touch (4th Gen.) | Silver | 32 GB | A1367 | C544 |
| iPod Touch | 4 | Touch (4th Gen.) | Silver | 64 GB | A1367 | C547 |
| iPod Touch | 5 | Touch (5th Gen.) | Blue | 16 GB | A1421 | GG32 |
| iPod Touch | 5 | Touch (5th Gen.) | Pink | 16 GB | A1421 | GFY2 |
| iPod Touch | 5 | Touch (5th Gen.) | Red | 16 GB | A1421 | GG72 |
| iPod Touch | 5 | Touch (5th Gen.) | Space Gray | 16 GB | A1421 | GG82 |
| iPod Touch | 5 | Touch (5th Gen.) | White & Silver | 16 GB | A1421 | GG52 |
| iPod Touch | 5 | Touch (5th Gen.) | Yellow | 16 GB | A1421 | GG12 |
| iPod Touch | 5 | Touch (5th Gen.) | Black & Slate | 32 GB | A1421 | D723 |
| iPod Touch | 5 | Touch (5th Gen.) | Blue | 32 GB | A1421 | D717 |
| iPod Touch | 5 | Touch (5th Gen.) | Pink | 32 GB | A1421 | C903 |
| iPod Touch | 5 | Touch (5th Gen.) | Red | 32 GB | A1421 | D749 |
| iPod Touch | 5 | Touch (5th Gen.) | Space Gray | 32 GB | A1421 | E978 |
| iPod Touch | 5 | Touch (5th Gen.) | White & Silver | 32 GB | A1421 | D720, E108 |
| iPod Touch | 5 | Touch (5th Gen.) | Yellow | 32 GB | A1421 | D714 |
| iPod Touch | 5 | Touch (5th Gen.) | Black & Slate | 64 GB | A1421 | D724 |
| iPod Touch | 5 | Touch (5th Gen.) | Blue | 64 GB | A1421 | D718 |
| iPod Touch | 5 | Touch (5th Gen.) | Pink | 64 GB | A1421 | C904 |
| iPod Touch | 5 | Touch (5th Gen.) | Red | 64 GB | A1421 | D750 |
| iPod Touch | 5 | Touch (5th Gen.) | Space Gray | 64 GB | A1421 | E979 |
| iPod Touch | 5 | Touch (5th Gen.) | White & Silver | 64 GB | A1421 | D721 |
| iPod Touch | 5 | Touch (5th Gen.) | Yellow | 64 GB | A1421 | D715 |
| iPod Touch | 5 | Touch (5th Gen., A1509) | Black & Silver | 16 GB | A1509 | E643 |
| iPod Touch | 6 | Touch (6th Gen.) | Blue | 16 GB | A1574 | KH22, 3A650 |
| iPod Touch | 6 | Touch (6th Gen.) | Gold | 16 GB | A1574 | KH02 |
| iPod Touch | 6 | Touch (6th Gen.) | Pink | 16 GB | A1574 | KGX2 |
| iPod Touch | 6 | Touch (6th Gen.) | Red | 16 GB | A1574 | KH82 |
| iPod Touch | 6 | Touch (6th Gen.) | Silver | 16 GB | A1574 | KH42, 3A651 |
| iPod Touch | 6 | Touch (6th Gen.) | Space Gray | 16 GB | A1574 | KH62, 3A652 |
| iPod Touch | 6 | Touch (6th Gen.) | Blue | 32 GB | A1574 | KHV2 |
| iPod Touch | 6 | Touch (6th Gen.) | Gold | 32 GB | A1574 | KHT2 |
| iPod Touch | 6 | Touch (6th Gen.) | Pink | 32 GB | A1574 | KHQ2 |
| iPod Touch | 6 | Touch (6th Gen.) | Red | 32 GB | A1574 | KJ22 |
| iPod Touch | 6 | Touch (6th Gen.) | Silver | 32 GB | A1574 | KHX2 |
| iPod Touch | 6 | Touch (6th Gen.) | Space Gray | 32 GB | A1574 | KJ02 |
| iPod Touch | 6 | Touch (6th Gen.) | Blue | 64 GB | A1574 | KHE2 |
| iPod Touch | 6 | Touch (6th Gen.) | Gold | 64 GB | A1574 | KHC2 |
| iPod Touch | 6 | Touch (6th Gen.) | Pink | 64 GB | A1574 | KGW2 |
| iPod Touch | 6 | Touch (6th Gen.) | Red | 64 GB | A1574 | KHN2 |
| iPod Touch | 6 | Touch (6th Gen.) | Silver | 64 GB | A1574 | KHJ2 |
| iPod Touch | 6 | Touch (6th Gen.) | Space Gray | 64 GB | A1574 | KHL2 |
| iPod Touch | 6 | Touch (6th Gen.) | Blue | 128 GB | A1574 | KWP2 |
| iPod Touch | 6 | Touch (6th Gen.) | Gold | 128 GB | A1574 | KWM2 |
| iPod Touch | 6 | Touch (6th Gen.) | Pink | 128 GB | A1574 | KWK2 |
| iPod Touch | 6 | Touch (6th Gen.) | Red | 128 GB | A1574 | KWW2 |
| iPod Touch | 6 | Touch (6th Gen.) | Silver | 128 GB | A1574 | KWR2 |
| iPod Touch | 6 | Touch (6th Gen.) | Space Gray | 128 GB | A1574 | KWU2 |
| iPod Touch | 7 | Touch (7th Gen.) | Blue | 32 GB | A2178 | VHU2 |
| iPod Touch | 7 | Touch (7th Gen.) | Gold | 32 GB | A2178 | VHT2 |
| iPod Touch | 7 | Touch (7th Gen.) | Pink | 32 GB | A2178 | VHR2 |
| iPod Touch | 7 | Touch (7th Gen.) | Red | 32 GB | A2178 | VHX2, 3F761 |
| iPod Touch | 7 | Touch (7th Gen.) | Silver | 32 GB | A2178 | VHV2 |
| iPod Touch | 7 | Touch (7th Gen.) | Space Gray | 32 GB | A2178 | VHW2 |
| iPod Touch | 7 | Touch (7th Gen.) | Blue | 128 GB | A2178 | VJ32 |
| iPod Touch | 7 | Touch (7th Gen.) | Gold | 128 GB | A2178 | VJ22 |
| iPod Touch | 7 | Touch (7th Gen.) | Pink | 128 GB | A2178 | VHY2 |
| iPod Touch | 7 | Touch (7th Gen.) | Red | 128 GB | A2178 | VJ72 |
| iPod Touch | 7 | Touch (7th Gen.) | Silver | 128 GB | A2178 | VJ52 |
| iPod Touch | 7 | Touch (7th Gen.) | Space Gray | 128 GB | A2178 | VJ62 |
| iPod Touch | 7 | Touch (7th Gen.) | Blue | 256 GB | A2178 | VJC2 |
| iPod Touch | 7 | Touch (7th Gen.) | Gold | 256 GB | A2178 | VJ92 |
| iPod Touch | 7 | Touch (7th Gen.) | Pink | 256 GB | A2178 | VJ82 |
| iPod Touch | 7 | Touch (7th Gen.) | Red | 256 GB | A2178 | VJF2 |
| iPod Touch | 7 | Touch (7th Gen.) | Silver | 256 GB | A2178 | VJD2 |
| iPod Touch | 7 | Touch (7th Gen.) | Space Gray | 256 GB | A2178 | VJE2 |

## Not iPods

libgpod also lists the first iPhones, the first iPad and the mobile phones that had iTunes built in. They
are in the same tables, marked `ipod = false` in `ipod_generations`, and have no A number here.

| Type | Generation | Name | Colour | Size | A number | Order numbers |
|---|---|---|---|---|---|---|
| iPhone | 1 | iPhone | – | 4 GB | – | A501 |
| iPhone | 1 | iPhone | – | 8 GB | – | A712 |
| iPhone | 1 | iPhone | – | 16 GB | – | B384 |
| iPhone | 2 | iPhone 3G | Black | 8 GB | – | B046 |
| iPhone | 2 | iPhone 3G | Black | 16 GB | – | B048, B496 |
| iPhone | 2 | iPhone 3G | White | 16 GB | – | B500 |
| iPhone | 3 | iPhone 3GS | Black | 16 GB | – | C131 |
| iPhone | 3 | iPhone 3GS | Black | 32 GB | – | C133 |
| iPhone | 3 | iPhone 3GS | White | 32 GB | – | C134 |
| iPhone | 4 | iPhone 4 | Black | 16 GB | – | C603 |
| iPhone | 4 | iPhone 4 | Black | 32 GB | – | C605 |
| iPad | 1 | iPad | – | 16 GB | – | B292, C349 |
| iPad | 1 | iPad | – | 32 GB | – | B293, C496 |
| iPad | 1 | iPad | – | 64 GB | – | B294, C497 |
| Mobile phone | – | Mobile Phones | – | – | – | mobile1 |

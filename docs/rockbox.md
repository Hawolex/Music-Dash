# Modded iPods and Rockbox in Music Dash: technical plan

Status: plan only, nothing built (2026-12-29). Parked until there is an iPod to
test with (an iPod nano 1G or 2G is planned as the test device). Every point
marked **check on device** has to be tried on it before it is relied on.

Which iPods can run it: Rockbox releases stable builds for the iPod 1G–4G, Mini,
Photo/Color, **nano 1st and 2nd generation**, Video (5G/5.5G) and Classic (6G/7G).
The nano 3G and 4G exist in the code but get no release; the nano 5G, 6G and 7G
are not supported at all (Rockbox `tools/builds.pm`). Rockpod is Classic and Video
only, so a nano test device runs plain Rockbox.

## Why

Music Dash fills an iPod the Apple way: it writes the iTunesDB (signed with
hash58 where the model needs it), puts the files under `iPod_Control/Music/Fxx/`
with scrambled names and converts everything the Apple firmware cannot play
(FLAC, ALAC, Ogg, Opus...) to MP3. An iPod running **Rockbox** does not use any of
that: it browses folders and builds its own database from the tags in the files,
and it plays FLAC. A choice per iPod, "This iPod runs Rockbox", would let Music
Dash put the original files in plain folders instead.

Hardware mods (iFlash SD/CF adapters, SSDs, large batteries) are covered at the
end. They change capacity and identity, not the sync itself.

## What Rockbox and Rockpod are

- **Rockbox** is open-source replacement firmware for many players, the iPod
  Classic (6G/7G) and Video (5G/5.5G) among them. Version 4.0 came out in
  April 2025, and the code is still active (commits in 2026).
- **Rockpod** ([nuxcodes/rockpod](https://github.com/nuxcodes/rockpod)) is the
  best-known iPod fork of Rockbox, for the Classic and the Video. It adds digital
  audio out through the dock, a rewritten Cover Flow, colours taken from the
  album art and power management for SSDs. Its README calls it "a drop-in
  replacement for the official Rockbox firmware, with no reformatting or data
  loss": same `.rockbox` folder, same database, same folder layout. Latest
  release v5.5; last commit 2026-08-29. For Music Dash, Rockbox and Rockpod are
  the same target.

## How Rockbox sees the iPod (what the plan rests on)

| Topic | What Rockbox does | Source |
|---|---|---|
| Library | Ignores the iTunesDB. Browses folders, and builds its own database ("tagcache") on the player from the files' tags. "Initialize Now" builds it from scratch (5–10 min); "Update Now" picks up new and deleted files; "Auto Update" does that at every boot. A computer cannot build the database for it. | [Rockbox wiki: DataBase](https://www.rockbox.org/wiki/DataBase), [podkit: Rockbox](https://jvgomg.github.io/podkit/devices/rockbox) |
| Files from an iTunes-style sync | Play, but show up in the file browser as `KCDI.m4a`; only the database shows real names. iTunesDB playlists and `.ithmb` artwork are not seen. | podkit |
| Album art | Looks for, in order: `<track name>.jpg/.bmp` and `<album>.jpg/.bmp` in the song's folder, `cover.jpg/.bmp`, `folder.jpg`, the same names in the parent folder, then `.rockbox/albumart/<artist>-<album>.jpg`. podkit says embedded art is read too. The JPEG decoder handles progressive files, but only at reduced scale, so baseline JPEG is the safe choice. | Rockbox source `apps/recorder/albumart.c`, `apps/recorder/jpeg_load.c`; podkit |
| Playlists | M3U files of its own (`.m3u`/`.m3u8`). Where they go and whether relative paths work: **check on device**. | podkit |
| Plays and ratings | Its own runtime database (play count, last played, rating), not shared with the iTunesDB. "Export Modifications" writes it as text to `/.rockbox/database_changelog.txt`. | Rockbox wiki: DataBase |
| Scrobbler log | When switched on (Playback Settings), each song listened to past 50 % (and longer than 30 s) is written to `/.scrobbler.log` in the Audioscrobbler 1.1 format (one tab-separated line per play: artist, album, title, track number, length, L/S, time). | [Rockbox wiki: LastFMLog](https://www.rockbox.org/wiki/LastFMLog) |
| Resume and bookmarks | Bookmark files: `<folder or playlist>.bmark` next to what was played, and `/.rockbox/most-recent.bmark`. | Rockbox source `apps/bookmark.c` |
| Podcasts | No feeds. The database can list podcasts by genre "Podcast" or a folder path containing `/podcast`, with "new" and "old" views from the play count. | Rockbox wiki: DataBase |
| USB | USB mass storage, with the Apple vendor id 0x05AC (product 0x1261 on the Classic), so the browser reaches the drive the same way as today. MTP: not seen in the iPod config. | Rockbox source `firmware/export/config/ipod6g.h`, `firmware/export/config.h` |
| Disk format | Rockbox needs FAT32 (a Windows-formatted iPod). A Mac-formatted (HFS+) iPod has to be restored to FAT32 first. **Check** against the install guide. | (general Rockbox install requirement, not re-read here) |
| Codecs on the iPod | MP3, AAC, ALAC, FLAC, Ogg Vorbis, Opus, WavPack and more. Whether 24-bit/96 kHz+ FLAC plays smoothly: **check on device**. | (Rockbox manual not readable from here) |
| Dual boot | The Rockbox bootloader can still start the Apple firmware, and the iTunes-synced files play in both. Whether Rockbox leaves `iPod_Control` untouched: **check on device**. | podkit |

## How Music Dash would talk to a Rockbox iPod

Nothing changes in how the browser reaches the iPod. Chrome or Edge holds the
drive through the File System Access API, and the server sends the files. What
changes is what gets written.

### 1. Telling the iPods apart

- On connect, the browser looks for `/.rockbox/` (and `/.rockbox/rockbox-info.txt`
  for the version, where Rockpod should show its own). If it is there, the iPod
  page proposes Rockbox mode; the owner confirms.
- New per-iPod setting `firmware`: `apple` (today), `rockbox` or `both` (dual boot).
  It is stored with the iPod on the server (`devices`), like the capacity is now.
- Where it is set: on the profile page under "Your iPods", next to the existing
  rename, "Change model" and size settings ("Firmware: Apple / Rockbox / Both",
  and for Rockbox the "Save space" switch, see 2).
  That covers an iPod that is already registered and gets modded or Rockboxed
  later, without connecting it first. The suggestion on connect (above) only
  pre-fills the same setting.
- Switching an iPod that already has songs from Music Dash:
  - Apple → Rockbox: the songs synced the Apple way stay and keep playing (Rockbox
    finds them through its database). Music Dash still knows them from the
    iTunesDB, so the iPod page can offer "Move to Rockbox layout": put the
    originals in `/Music/...` and remove the converted copies, in one sync, so
    nothing is on the iPod twice. Until then new songs go the Rockbox way.
  - Rockbox → Apple: the files in `/Music/...` are not in the iTunesDB, so the
    Apple firmware does not see them. The page offers to remove them (from the
    manifest) and the songs are queued again the Apple way.
  - Either way nothing is deleted without the owner's click.
- An iPod in Rockbox mode needs no FireWire GUID and no hash58: there is no
  iTunesDB to sign. Music Dash writes its own id file,
  `/.musicdash/device.json` (a random id + the server it belongs to), and knows
  the iPod by that. SysInfo and the WebUSB read still give the model where they work.

### 2. Files: originals in plain folders

- Path on the iPod: `/Music/<folder_artist>/<album_dir>/<file name>`, the same
  layout as the library, so the Rockbox file browser makes sense too. Singles from
  `Mix` folders go to `/Music/<artist>/Singles/`.
- Formats: copied **as they are** by default: no conversion step. People who run
  Rockbox know FLAC is bigger, and modded iPods are large. Only if a device test
  shows that the iPod cannot play some files (very high sample rates) does a
  conversion for those come back. `GET /api/ipod/file` gets a `raw=1` switch that
  serves the library file itself.
- Optional per iPod, next to the firmware choice on the profile page: **"Save
  space: lossless as MP3"** (off by default). With it on, FLAC, ALAC, WAV and
  other lossless files are sent as MP3, the same conversion and cached copies as
  the Apple sync uses today (LAME, `IPOD_BITRATE`); MP3, AAC, Ogg and Opus stay as
  they are. The manifest notes which files are converted, so switching the
  option later can offer to replace them (MP3 → original, or the other way) at
  the next sync instead of leaving a mix.
- What Music Dash put there is listed in `/.musicdash/manifest.json` (path on the
  iPod, library path, size, mtime). That is the Rockbox counterpart of the
  iTunesDB: removing, re-syncing and "is it already there" come from it, and only
  Music Dash's own files are ever deleted. Several servers can share one iPod, as
  they can now: each has its own manifest (`manifest-<server>.json`).
- Space: unchanged (`space.js` sums the files on the drive).

### 3. Album art

Write `cover.jpg` into each album folder: baseline JPEG, 500×500, from the same
pipeline the site uses. That includes covers found with **Find covers**, which
are *not* embedded in the files (about 5,300 Mix singles today). For singles,
`<title>.jpg` next to the song (Rockbox tries the song's own image first). This
also feeds Rockbox's Cover Flow (PictureFlow), which builds its cache from these.

### 4. Playlists

The playlists marked for that iPod are written as `/Playlists/<name>.m3u8`
(UTF-8), one path per song. Whether to use absolute (`/Music/...`) or relative
(`../Music/...`) paths: **check on device**, then use the one that works on
both Rockbox and Rockpod. Removed lists are deleted; the manifest lists the
playlists too.

### 5. Plays back into Music Dash

- At each sync the browser reads `/.scrobbler.log`, sends it to a new endpoint
  (`POST /api/ipod/rockbox/plays`), and the server matches each line to a library
  song: artist + title (`names.song_key`, the key the iPod sync already uses),
  with the length to tell versions apart. Each match becomes a row in `plays`, the
  same table the music apps fill, so Most played, Recently played and top songs
  include the iPod. Lines with L ("listened") count; S ("skipped") do not.
- After a successful import the log is cut back to its header, so nothing counts twice.
- Ratings: Rockbox keeps them in its database. Only via "Export Modifications"
  (`database_changelog.txt`) can Music Dash read them. Phase 5, if wanted.

### 6. Podcasts

- Episodes go to `/Podcasts/<show>/<date> - <title>.<ext>`, with genre
  "Podcast" in the tag where the file allows it, so Rockbox's podcast views find them.
- Played: a scrobbler line for an episode marks it played in Music Dash (the same
  `mark_played` as the apps use). The rules per iPod (how many episodes, which
  shows) and removing played episodes work as today, from the manifest.
- Position: Rockbox keeps it in `.bmark` files. Reading them back into
  `episodes.position_ms` is possible but needs the bookmark format checked on a
  device. Later phase.

### 7. Dual boot ("both")

Keep today's iTunesDB sync. In Apple firmware those files are already converted
(MP3/AAC) and play in both. Rockbox finds them through its database, as long as the
tags are in the files and the art is embedded (today's sync embeds it; **check**).
Nothing more is needed, except telling the owner to switch on Auto Update in Rockbox.
Writing a second, FLAC copy for Rockbox next to the Apple copy would double the space,
so it should not be the default.

### What the owner has to do on the iPod

Once: switch on Database → Auto Update (so new music shows up after a reboot)
and Playback → Last.fm Log (so plays come back). The iPod page should say so
after the first Rockbox sync.

## Modded hardware (iFlash, SSD, battery)

- **Capacity and model: already handled.** The owner sets the size by hand
  ("Set size", `askSize`), and `space.js` uses that before the model's size; the
  model is chosen by hand in the picker when the serial or back plate does not
  match. Nothing to build for mods here. The GUID check by song-list signature is
  unaffected; in Rockbox mode the id file takes the GUID's place.
- **Large libraries on Apple firmware**: the iTunesDB has to hold all songs, and
  the stock firmware gets slow with very large ones. The real limits per model
  (number of songs, maximum disk size on the 5G/5.5G with older Apple firmware)
  have to be **checked** before Music Dash warns about them.
- **Disk format**: iFlash cards are usually formatted FAT32 (or exFAT on large
  cards, which the Apple firmware does not read). The iPod page could show the
  format and warn before a sync that would not play.

## Testing without an iPod

- **Rockbox simulator**: Rockbox builds as a desktop program (the "simulator")
  for the iPod Classic target. It uses a folder on the computer, `simdisk/`, as
  the iPod's disk. Music Dash can sync to that folder from Chrome (the File
  System Access API just picks the folder), and the simulator then shows whether
  the database, album art, playlists and scrobbler log behave as planned. That
  covers everything except hardware limits (battery, hi-res decoding speed).
  Build it in a container rather than natively, to keep the build machine clean.
- **Real device** for the rest. Most of the **check on device** points above can
  be settled in an hour with one Rockbox iPod.

## Phases

1. **Detection and setting**: find `.rockbox`, the `firmware` setting per iPod,
   and the id file.
2. **Rockbox file sync**: originals into `/Music`, `cover.jpg`, manifest,
   remove and re-sync, space. Test in the simulator.
3. **Playlists** as `.m3u8`.
4. **Plays back** from `.scrobbler.log` into `plays`, and "played" for podcasts.
5. **Podcasts** in folders with positions from bookmarks; ratings from
   `database_changelog.txt` if wanted.
6. **Dual boot** notes and checks.

## Sources

- Rockbox wiki: [DataBase](https://www.rockbox.org/wiki/DataBase) and
  [LastFMLog](https://www.rockbox.org/wiki/LastFMLog) (both revised April 2025)
- Rockbox source, GitHub mirror [Rockbox/rockbox](https://github.com/Rockbox/rockbox):
  `apps/recorder/albumart.c`, `apps/recorder/jpeg_load.c`, `apps/bookmark.c`,
  `firmware/export/config/ipod6g.h`, `firmware/export/config.h`
- [Rockpod](https://github.com/nuxcodes/rockpod) README and release v5.5
- [podkit: Rockbox compatibility](https://jvgomg.github.io/podkit/devices/rockbox)
- [Hackaday: Rockbox 4.0 released](https://hackaday.com/2025/04/19/rockbox-4-0-released) (April 2025)

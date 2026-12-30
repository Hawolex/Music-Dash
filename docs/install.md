# Installing and running Music Dash

Everything about setting up Music Dash on your own server: the first start, every
setting in the app and in `.env`, what each optional part needs, how users and music apps log in,
and what happens under the hood. Back to the [README](../README.md) for the overview
and screenshots; what changed when is in the [changelog](CHANGELOG.md).

**Contents**

- [Quick start](#quick-start)
- [First start](#first-start)
- [Where your data is](#where-your-data-is)
- [Settings in the app](#settings-in-the-app)
- [Fine-tuning (`.env`)](#fine-tuning-env)
- [Features one by one](#features-one-by-one)
- [Login and users](#login-and-users)
- [Single sign-on step by step](#single-sign-on-step-by-step)
- [Music apps (Subsonic / OpenSubsonic)](#music-apps-subsonic--opensubsonic)
- [Importing downloads, rips and uploads](#importing-downloads-rips-and-uploads)
- [Services](#services)
- [How syncing works](#how-syncing-works)
- [Database](#database)
- [Upgrading](#upgrading)
- [Upgrading from v.0.29.12.26](#upgrading-from-v0291226)

## Quick start

Music Dash needs two files, `compose.yml` and `.env`. The images are downloaded
ready-made; nothing is built on your server.

```bash
mkdir music-dash && cd music-dash
curl -fLO https://musicdash.app/compose.yml
curl -fL -o .env https://musicdash.app/.env.example
chmod 600 .env
nano .env             # fill in MUSIC_DIR and DB_PASSWORD; that is all
docker compose up -d
```

musicdash.app hands out the two files as they are on `main`. The same files are on
git.skui.io (`https://git.skui.io/MusicDash/music-dash/raw/branch/main/compose.yml`)
and GitHub (`https://raw.githubusercontent.com/Hawolex/Music-Dash/main/compose.yml`).
(Or `git clone https://github.com/Hawolex/Music-Dash.git` and use the same two
files from there. To build the images yourself, see `compose.build.yml`.)

Then open `http://<server>:8095` in a browser **within 15 minutes** and make the
admin account (see First start).

`MUSIC_DIR` and `DB_PASSWORD` have no default: while either is empty,
`docker compose up` stops and names the one that is missing. Make the password with
`openssl rand -hex 24`.

Music Dash runs as user 1000 unless `PUID`/`PGID` in `.env` say otherwise. That
user must be able to read your music folder. The `data` folders are handed to it
at every start (the short-lived `data-owner` container does that), so it does not
matter whether you cloned as root or as yourself.

## First start

The first visit to the site opens the **setup screen**. It has four short steps:

1. **Your account.** The admin's name, e-mail (optional) and password (at least
   10 characters). You are logged in straight away.
2. **Internet.** Four switches, all on: lyrics from LRCLIB, covers and artist
   pictures from MusicBrainz, the Cover Art Archive and Deezer, podcast search
   through Apple's podcast directory, and new releases (at start and every 3 hours the server asks
   git.skui.io for the release tags of MusicDash/music-dash; when one is newer than
   the release that runs, everyone sees "Update available" under the version in the
   left column). Switch off what you do not want; Music Dash
   then makes no requests to that service. They can be changed later under
   Server settings.
3. **Your library.** What Music Dash found: the music folder, whether it may
   change files there, import folders, single sign-on, music apps, and any data
   folder it cannot write to (with the command that fixes it). Meanwhile the
   indexer is already reading your music; the count goes up as you watch.
4. **Look.** Pick a theme. Each user can change it later.

Then a short tour shows where things are. Every new user gets the tour on their
first login; "Show the tour again" on the profile page replays it.

**The 15 minutes.** The account step is open for 15 minutes after the `web`
container starts, so nobody who finds a fresh server on the network later can
make the admin first. Missed it? Run `docker compose restart web` and reload the
page: you get 15 new minutes. Once the admin has a password the step is gone for
good. Setting `MD_ADMIN_PASSWORD` in `.env` before the first start skips it: the
admin is then `admin` with that password (for scripted installs).

The indexer starts reading your music right away; looking things up on the
internet waits until the setup is done. The rail at the bottom left shows the
indexer: "Indexing… 12,000 / 27,000" during the first scan, "Synced 2 minutes
ago" afterwards. The first scan reads the tags of every file; on a slow disk pool
expect about 30 min for ~27k files. The site works during the scan and fills up
as it goes.

If the rail says **No music found** after the first scan, the indexer saw no audio file:
`MUSIC_DIR` points at the wrong or an empty folder, or the user in `PUID`/`PGID` cannot read it.
Correct `.env`, run `docker compose up -d` again and press the Sync now arrows in the rail.
"Indexer needs attention" with "cannot be read by user 1000:1000" means the same for a folder that is there but closed to that user:
give the user access, or set `PUID`/`PGID` to the folder's owner (`id -u`, `id -g`).

Follow the indexer with `docker compose logs -f indexer`.

## Where your data is

Everything Music Dash keeps is in plain folders next to `compose.yml`, so you can
see it, back it up and move it:

| Folder | What | Lost if deleted |
|---|---|---|
| `data/db` | The database: users, playlists, favourites, ratings, iPods, podcasts, settings, lyrics | Everything except your music (the catalogue is read again from the files) |
| `data/cache` | Converted copies for browsers and iPods, covers and artist pictures found online | Nothing: made again when needed |
| `data/podcasts` | Downloaded podcast episodes | Downloaded episodes (fetched again) |
| `data/uploads` | Albums uploaded on the Import page that are not imported yet | Those uploads |

Your data is not in docker volumes, so `docker compose down -v` deletes none of it. (It
does remove the old volumes kept for upgrades from v.0.29.12.26; see that section.)
`DATA_DIR` in `.env` puts the four folders elsewhere (for example on a bigger
disk); `PODCASTS_DIR` moves only the episodes. Your music folder is never part of
this: Music Dash reads it, and changes it only when an admin switches on deleting
or sorting.

To back up, stop the site (`docker compose stop`), copy the `data` folder, start
it again. `data/db` belongs to the database's own user (70), so copy it with
`sudo`.

## Settings in the app

An admin changes these in **Server settings** (Manage in the left column): the
on/off settings are a board of switches that save at once, the values below are
saved with one button. They are kept in the
database and take effect at once. A value set in `.env` (the name in brackets)
wins: the app then shows it locked with "Set in .env".

| Group | Setting | Default |
|---|---|---|
| Access | Music apps (`APPS_API`): off closes the Subsonic API to every app; the web player still works | on |
| Internet | Lyrics, covers and artist pictures, podcast search (on/off) | on after setup |
| Library | Delete duplicates (`ALLOW_DELETE`), Sort and import (`ALLOW_SORT`) | off |
| iPod | MP3 quality (`IPOD_BITRATE`), space for iPod copies (`IPOD_CACHE_MB`) | `256k`, 4096 MB |
| Podcasts | Check feeds every (`PODCAST_REFRESH_HOURS`), extra episodes kept (`PODCAST_BUFFER`) | 3 h, 10 |
| Storage | Space for converted songs (`TRANSCODE_CACHE_MB`) | 4096 MB |
| SQL console | Stop a query after (`SQL_TIMEOUT_MS`), rows shown at most (`SQL_MAX_ROWS`) | 5000 ms, 1000 |

Switching on deleting or sorting asks first, and needs the music folder to be
writable for the app (it is mounted writable unless `WEB_MUSIC_MODE=ro`, and the
host folder must allow user `PUID`). Nothing in the music folder changes until
one of the two is switched on.

## Fine-tuning (`.env`)

Only `MUSIC_DIR` and `DB_PASSWORD` are needed. Add any line below to `.env` and run
`docker compose up -d` to apply it.

| Variable | Default | Meaning |
|---|---|---|
| `MUSIC_DIR` | (required) | Host folder with the music. Always read-only for the indexer. `<Artist>/<Album>/<tracks>` gives the best artist/album pages |
| `DB_PASSWORD` | (required) | Admin role `music` (used by the indexer) |
| `WEB_DB_PASSWORD` | `DB_PASSWORD` | Own password for the read-only role `musicweb_ro` (used by the web site). Changing it and restarting the indexer re-keys the role |
| `WEB_PORT` / `WEB_BIND` | `8095` / `0.0.0.0` | Where the site listens |
| `DB_PORT` / `DB_BIND` | `5432` / `127.0.0.1` | Postgres for SQL clients. Set `DB_BIND=0.0.0.0` for LAN access |
| `MD_VERSION` | `latest` | Which release of the images to run, e.g. `v.0.29.12.26`. Unset = the newest; `docker compose pull` then fetches each new release |
| `DATA_DIR` | `./data` | Where the database, caches, podcast episodes and uploads are kept (see Where your data is) |
| `PUID` / `PGID` | `1000` | User the indexer and web run as; must be able to read `MUSIC_DIR` and write in the `data` folders |
| `WEB_MUSIC_MODE` | `rw` | How the music folder is mounted into the web site. `ro` makes it read-only for good: deleting duplicates, sorting and importing then stay off and are shown locked in the app |
| `APPS_API` | (from the app) | `true` or `false` fixes Music apps (the Subsonic API), so the app cannot change it. Unset = an admin decides in Server settings |
| `ALLOW_DELETE` / `ALLOW_SORT` | (from the app) | `true` or `false` fixes Delete duplicates / Sort and import, so the app cannot change it. Unset = an admin decides in Server settings |
| `SCAN_WORKERS` | `8` | Parallel tag readers |
| `RECONCILE_HOURS` | `6` | Full re-check interval; `0` = only at start-up |
| `WATCH` | `true` | inotify watching; `false` = periodic re-check only |
| `DEBOUNCE_SECONDS` | `5` | Quiet time after the last change before a batch is synced |
| `MAX_BATCH_SECONDS` | `60` | Longest wait after the first change, so files show up during a long copy too |
| `LOG_LEVEL` | `INFO` | Log detail of the indexer and the web site: `DEBUG`, `INFO`, `WARNING` or `ERROR` |
| `TRANSCODE_CACHE_MB` | (from the app) 4096 | Disk space (MB) for Apple Lossless files converted to FLAC for browsers; the files used longest ago go first when it is full |
| `IPOD_CACHE_MB` | (from the app) 4096 | Disk space (MB) for MP3 copies of files an iPod cannot play (FLAC, Apple Lossless, Ogg ...); trimmed the same way |
| `IPOD_BITRATE` | (from the app) `256k` | Quality of those MP3 copies. A new value applies to copies made from then on |
| `SQL_TIMEOUT_MS` / `SQL_MAX_ROWS` | (from the app) `5000` / `1000` | SQL console: a query is stopped after this long and shows at most this many rows |
| `IMPORT_DIR` | (unset) | Finished downloads for the Import page. Mounted read-only; files are hard-linked into the library (copied if that is impossible) so torrents keep seeding |
| `RIPS_DIR` | (unset) | CD rips for the Import page. Files are moved into the library and the emptied rip folder is removed |
| `PODCASTS_DIR` | `data/podcasts` | Where the Podcasts page keeps downloaded episodes (`<podcast id>/<episode id>.<ext>`). A host folder must be writable by `PUID` |
| `PODCAST_REFRESH_HOURS` | (from the app) `3` | How often every subscribed feed is re-read and new episodes downloaded |
| `PODCAST_BUFFER` | (from the app) `10` | Episodes kept downloaded on each side of a podcast's "next N" window |
| `MD_ADMIN_PASSWORD` | (unset) | Skips the account step of the setup screen: the first admin, `admin`, gets this password on the first start (for scripted installs). Unset = the admin is made in the browser (see First start) |
| `MD_OIDC_ISSUER` / `MD_OIDC_CLIENT_ID` / `MD_OIDC_CLIENT_SECRET` | (unset) | Single sign-on through an OpenID Connect provider (Pocket ID, Authentik, Keycloak ...); on when all three are set. See Single sign-on step by step |
| `MD_OIDC_NAME` | (issuer host) | What the login screen calls the provider: "Log in with `<name>`" |
| `MD_SECRET_KEY` | (from `DB_PASSWORD`) | Secret that encrypts the generated **app passwords** for music apps (see Music apps). Unset = a key is worked out from `DB_PASSWORD`, so app passwords work without it. Set it (any long random string, kept stable) to keep the two apart; changing it, or `DB_PASSWORD` while it is unset, makes every app password stop working, and the profile page asks for a new one |
| `MD_OIDC_REDIRECT` | (from the request) | Callback URL registered with the provider, when the proxy headers do not give the right one |

## Features one by one

Each part of Music Dash, what it does, and exactly what it needs. Nothing beyond
the first block is required.

**1. Catalogue, search and playback** (always on)
- Needs: `MUSIC_DIR` and `DB_PASSWORD`.
- Phones and tablets: "Add to Home Screen" installs Music Dash as an app in its own
  window (web app manifest; nothing is cached offline).
- Host: `PUID`/`PGID` must be able to read `MUSIC_DIR`. Nothing is ever written
  there by this part.

**1b. Favourites, ratings and playlists** (always on)
- Needs: nothing. Favourites (the star) and ratings (1-5, right-click → Rate, the
  stars in any song table, or the stars of the playing song in the player bar,
  the queue panel and the pop-out player) are per user.
- Playlists: right-click a song, an album, an artist or a genre → "Add to
  <last used list>" (one click) or "Add to another playlist" (any list, or a new
  one: for an album, artist or genre its name is already filled in);
  "Add all to playlist" above the search results (a search or filter as a
  list, up to 1,000 songs); "Save as playlist" in the queue panel; "Import M3U" on
  /#/playlists; the editor (/#/playlist-edit/<id>) finds songs by text, artist,
  genre, year, favourite and rating. Removals can be undone (toast button, Ctrl+Z).
- Queue panel: click / Ctrl+click / Shift+click picks several upcoming tracks; the
  bar under "Up next" (and the right-click menu) moves, removes, rates or saves them
  together.
- Lists with the iPod switch on are copied to the iPod as playlists at the next sync.
  A new list starts with the switch off: turn it on with "Sync to the iPod" in
  the list's menu on /#/playlists.
- Share (on a playlist or in its menu) gives the list to other users on the
  server, in one of two ways. "Work on it together": the list shows up among
  theirs, marked "by <owner>"; they can add, remove and move songs (on the web and
  in music apps) and switch the iPod sync on for their own iPods, but only the
  owner renames, shares or deletes it, and they can leave it. Music apps show the
  list with its owner; an app that lets only the owner edit a list will let them
  play it there and edit it on the web. "Send a copy": each person gets a list of
  their own with the same songs, separate from then on.
- "Everyone on this server can listen" (in Share, or "Public playlist" in music
  apps such as Substreamer) makes a list public: every user sees it, marked
  "Public list by <owner>", and can play it, put it in the play queue, or make a
  copy of their own; only the owner and the people it is shared with change it.
- "Smart playlist" on /#/playlists makes a list that fills itself from rules:
  genres, an artist, a year range, your stars and favourites, added in the last
  week/month/…, played or not played lately (or never), lossless only, albums or
  mixes, then an order (random, most played, played lately, newest, best rated,
  by artist) and how many songs (up to 1,000). The box counts what matches as you
  choose. The server fills the list when it is made, when the rules change, when
  it is opened (if older than 2 minutes; a random one keeps its draw), with
  "Refresh", and every hour in the background (a random one gets a new draw once
  a day). Music apps, the iPod sync, Share and M3U see an ordinary list; nobody
  adds, removes or moves its songs by hand (apps get error 50). Stars, ratings and
  plays are the owner's, also for the people it is shared with. "Send a copy" and
  "Duplicate" give an ordinary list with the songs it has now.

**1c. Menus and keys** (always on)
- Right-click (long-press on touch, or Shift+F10 on a focused row) opens a menu on
  songs, albums, artists, playlists, queue rows, the player bar, the pop-out player, podcasts and
  episodes, known iPods, genres (Library stats, album and artist pages), the
  top-artist lists on Library stats, and the rows of the Import, Sort and
  Duplicates pages. A genre's menu plays a random mix of up to 200 of its songs,
  or puts such a mix in a playlist or on the iPod: a quick way to a new list.
  Ctrl+click / Shift+click pick several rows first; the menu then acts on all. On a
  touch screen, long-press → "Pick more rows", then tap rows on and off.
  On a phone (or in a narrow window) "Add to playlist" and "Rate" open under
  their item when tapped, with the "New playlist name" field right there.
- Keys: `/` jumps to search (on the search page), Space plays/pauses, Shift+→ / Shift+←
  skip, Ctrl+Z undoes a playlist removal, Delete removes queue rows, Alt+↑ / Alt+↓
  move a queue row, Ctrl+A picks every queue row, ↑ / ↓ walk a menu.
- Lock screen, headset buttons, media keys and a car's display work too: play,
  pause, next, previous and dragging the position. Podcast episodes also get
  skip back / skip ahead (30 s); music keeps previous / next there.

**2. Login** (always on)
- Needs: nothing. The first admin is made on the setup screen (see First start);
  there is no default password. Add users on the profile page. Ten wrong
  passwords for one name lock that name for ten minutes (also when they come
  through a music app, see Music apps). An admin sees "Locked out" on the
  profile page's user list and can let them in at once with Unlock; a new
  password from the admin does the same.
- Only admins can change the library (delete duplicates, sort, import, upload
  an album) and use the SQL console; everybody else plays, rates, makes
  playlists and syncs their own iPod.
- The session cookie lasts while the browser is open.

**3. Single sign-on** (optional)
- Needs: `MD_OIDC_ISSUER`, `MD_OIDC_CLIENT_ID`, `MD_OIDC_CLIENT_SECRET`.
- Provider: an OpenID Connect client with callback
  `https://<host>/api/auth/oidc/callback`. The site must be reached over https
  for the cookie to be sent back (a reverse proxy such as Traefik or Caddy).
- Only users an admin has created here can log in through SSO.
- Step by step with Pocket ID: see Single sign-on step by step.

**4. Delete duplicates** (optional)
- Needs: an admin switches on "Delete duplicates" in Server settings.
- Host: `PUID`/`PGID` must be able to write in `MUSIC_DIR`.
- Deletes only the extra copies the Duplicates page lists; the best copy stays.

**5. Sort** (optional)
- Needs: an admin switches on "Sort and import" in Server settings.
- Host: write access as in 4.
- Moves albums out of download packs into `<Artist>/<Album>/` inside `MUSIC_DIR`.

**6. Import downloads** (optional)
- Needs: everything in 5, plus `IMPORT_DIR=<finished downloads>`.
- Host: `IMPORT_DIR` is mounted read-only; files are hard-linked into the library
  when both are on one mount inside the container, otherwise copied. Torrents keep
  seeding either way. See "Importing downloads and rips" below for the one-mount
  override.

**7. Import CD rips** (optional)
- Needs: everything in 5, plus `RIPS_DIR=<rip folder>`.
- Host: `RIPS_DIR` must be writable (files are moved out and the emptied folder removed).

**8. Podcasts** (optional, on by default)
- Needs: nothing; episodes go to `data/podcasts`. Set `PODCASTS_DIR` for another
  host folder (writable by `PUID`). How often feeds are checked and how many extra
  episodes are kept are set in Server settings.
- Internet access from the web container to the feeds.
- Per podcast: how many unplayed episodes are kept ready, the listening order ("Newest
  first, then older" or "Forward from an episode, then newer"; the web player goes on in
  that order) and whether they go onto the iPod. With several iPods of your own each
  podcast has a line per iPod: whether it goes to that iPod and how many episodes that
  iPod carries. Listening state is one per episode: it follows you between the web
  player and every iPod.

**9. iPod sync** (optional, on by default)
- Needs: nothing on the server. In the browser: Chrome or Edge on a computer
  (Windows, Mac or Linux with the iPod mounted), and the page opened over https or
  `http://localhost`; over plain http on a LAN address, enable
  `chrome://flags/#unsafely-treat-insecure-origin-as-secure` for the site
  (the iPod page explains this).
- Brave works too once `brave://flags/#file-system-access-api` is set to Enabled
  (it is off by default). Firefox has no File System Access API. iPhone and iPad
  cannot sync at all: every browser there is WebKit, which does not offer the
  API, and iOS does not mount the iPod as a drive.
- The iPod is written directly from the browser (File System Access API); the server
  only streams the files.
- Order of a sync: tracks marked for removal (and finished podcast episodes) leave
  first, in a write of their own, so a full iPod has room before anything is copied.
  Then the queued songs and playlists are copied and the song list is written last.
- Ratings go both ways. A rating given here is pushed to the iPod at the next sync.
  A rating changed on the iPod is read in when the iPod page reads the device (the
  iPod keeps it in its "Play Counts" file until a sync). When both changed, the newer
  one wins: the Play Counts file's time against the rating's time here. The "Changed"
  stat on the iPod page shows those times.
- Which model an iPod is, is found when the iPod page reads it: the iPod has Apple's order
  number in `iPod_Control/Device/SysInfo` (`ModelNumStr`, for example `MB261`), and the end of
  its serial number gives it too. The server looks that up in its model tables and keeps the
  result with the iPod, so Home shows each of your iPods with a picture of its
  model, generation, colour, size and Apple's A number. The profile page shows the same
  under "Your iPods", with buttons to rename an iPod, change its model or forget it. Home's
  iPod card can connect the iPod and run a sync without opening the iPod page.
- Several iPods: one is the active one. "Add to iPod" sends songs to it without asking and
  the iPod page shows what waits for it. It is chosen under "Your iPods" on the iPod page,
  and an iPod you connect becomes the active one. Playlists say which iPods they go to
  ("Which iPods" on the iPod page), and podcasts have a line per iPod.
- Most iPods from the classic and the third nano on keep neither their model number nor
  their serial number in a file (iTunes asks the device for them, which a web page cannot),
  and not their FireWire GUID either, which Music Dash knows an iPod by and a nano 3G or a
  classic needs its song list signed with. For those:
  - The GUID is found without typing. When the iPod is one of yours already, the server
    recognises it by the signature of its song list. Otherwise the iPod page asks "Which
    iPod is this?" with one button: the browser reads the GUID from the iPod over USB
    (WebUSB; you choose "iPod" in the browser's own list once, after that it is seen by
    itself). Typing the GUID is still possible. A GUID that the signature proves is written
    to the iPod's `Device/SysInfo` as `FirewireGuid: 0x...`, the line other iPod software
    reads too, so the iPod says which one it is everywhere from then on.
  - The model: the same USB read gives the generation (the iPod's USB product id). Home then
    shows the kind and a link to the profile page, where the model is set: "Set model" on an
    iPod that is not identified opens the picture picker: the kind, then the colour, then the
    size when the colour was sold in several. Instead of choosing you can type the serial
    number (engraved on the back of the iPod) or the model number (Settings, About, for
    example `MB261LL`). "Change model" on an identified iPod opens the same picker.
  The pictures are in `web/static/img/ipods`; which model gets which one is written out in
  `web/app/ipodmodels.py`.

**10. One iPod, several servers** (optional)
- Needs: nothing. Podcast settings and played state travel on the iPod
  (`iTunes/musicdash-podcasts.json`); playlists synced elsewhere are adopted by name.

**11. Pop-out player** (optional)
- Needs: Chrome or Edge (Document Picture-in-Picture). Other browsers hide the button.

## Login and users

Every page needs a login (session cookie; it ends when the browser is closed, and
server-side after 3 idle days or 30 days). The first admin is made on the setup screen (or is `admin` with
`MD_ADMIN_PASSWORD`, see First start). Admins create
users (`POST /api/users`), set passwords and the admin flag; everyone can change
their own password. Playlists and favourites belong to the user who made them
and so do iPods and the
"Add to iPod" queue: users do not see each other's lists or iPods, except a
playlist its owner shares with them (Share; see 1b). To share, a user sees the
names of the other users, nothing more. An iPod goes to
whoever connects it first; its owner hands it over with Owner: Nobody on the iPod
page, and an admin sees every iPod and can give one to a named user. Each user
follows their own podcasts (one followed by several is downloaded once). The SQL console is for admins only and sees the music library only (its own
database user `musicweb_console`, made by the indexer with the same password as `musicweb_ro`).

With `MD_OIDC_*` set, "Log in with <provider>" (the name is `MD_OIDC_NAME`,
else the issuer's host name) sends the browser to the provider
(authorization code + PKCE). A single sign-on login only works for a user an admin
has created here: the account is matched by the provider's subject, else by
e-mail, else by user name. Register the client with the callback
`https://<host>/api/auth/oidc/callback`.

## Single sign-on step by step

Single sign-on lets users log in with an account they already have, for example in
Pocket ID, Authentik or Keycloak. It is optional; the normal password login keeps
working beside it. The example uses Pocket ID; other providers have the same
three fields under other names.

1. **Reach Music Dash over https.** Put it behind a reverse proxy (Caddy, Traefik,
   Nginx Proxy Manager ...) with a certificate, for example
   `https://music.example.com`. The login cookie of single sign-on is only sent
   back over https.
2. **Make a client in the provider.** In Pocket ID: *OIDC Clients → Add OIDC
   client*. Name: `Music Dash`. Callback URL:
   `https://music.example.com/api/auth/oidc/callback`. Save, and copy the
   *Client ID* and the *Client secret* (Pocket ID shows the secret once).
3. **Put three lines in `.env`:**
   ```
   MD_OIDC_ISSUER=https://id.example.com
   MD_OIDC_CLIENT_ID=<the client ID>
   MD_OIDC_CLIENT_SECRET=<the client secret>
   ```
   `MD_OIDC_ISSUER` is the provider's own address (Pocket ID: the address you open
   it on, without a path). Optional: `MD_OIDC_NAME=Pocket ID` for the button text.
4. **Apply it:** `docker compose up -d`. The login page now has "Log in with
   Pocket ID".
5. **Make the users in Music Dash.** Single sign-on only logs in users that exist
   here: on the profile page, add each user with the same e-mail address (or user
   name) as in the provider. The first login links the two accounts.

Does the button send you back with an error? Check that the callback URL in the
provider is exactly the one above (https, no slash at the end), and look in
`docker compose logs web`. Behind a proxy that does not pass on the original host
and scheme, set `MD_OIDC_REDIRECT` to the full callback URL.

## Music apps (Subsonic / OpenSubsonic)

Phone and desktop players that speak the Subsonic/OpenSubsonic API — Substreamer,
play:Sub, DSub, Tempo, Ultrasonic and others — can stream the library. The API is
served under `/rest` (e.g. `https://<host>/rest/ping.view`) and covers browsing,
search, cover art, streaming, playlists and star/rating.

A Subsonic app signs in on every request with a user name and a password, not the
web session or single sign-on. On **Your profile → Music apps** each user can
**generate an app password** (shown once); point the app at the server URL, the
user name and that password. Only the app password works in apps, never the
password for the web site: a generated app password cannot be guessed through the
API, and an app may send the password in the address, where it would end up in logs. Generating app passwords needs
a key to encrypt them at rest: `MD_SECRET_KEY` when set, else one worked out from
`DB_PASSWORD`. When that key changes, the old app passwords stop working and the
profile page says so; make a new one there. App passwords are never the web login password.

Wrong passwords through an app count against the same limit as the login page:
ten wrong ones for one name within ten minutes lock that name for ten minutes,
in the apps and on the web alike. An app asks many things at once when it opens,
so one wrong password typed into it can use up all ten in a moment. Fix the
password in the app, then an admin unlocks the name on the profile page (Unlock
on the user list), or wait the ten minutes.

An app that still has one of your *earlier* app passwords (the last three, for 90
days after you made a new one or removed it) is not guessing, so it does not count:
it gets "This app password was replaced", and Profile → Music apps names it ("This
app uses an old app password: Amperfy, last tried …") until you press Done.

What the apps can do besides browsing, search, streaming, playlists and
stars/ratings:

- **Lower bit rate.** When an app asks for a maximum bit rate (mobile data,
  offline downloads) or another format, lossless files and files above the
  limit are sent as an MP3 copy at that rate (made once, kept in the transcode
  cache). "Download" always sends the original file.
- **Podcasts.** The Podcasts page's subscriptions and episodes, streamed from
  their downloads. Subscribing, unsubscribing and refreshing work from the app;
  which episodes are downloaded still follows each podcast's Keep setting.
  Where you stop in an episode and that you finished it are shared with the
  site and the iPod.
  Not every app has a podcast section: Amperfy shows them, Substreamer (version 8)
  has none.
- **Carry on elsewhere.** An app can save its play queue and bookmarks, and
  another device picks them up.
- **Most played, Recently played, Highest rated.** Plays reported by the apps
  are stored per user and feed these lists and an artist's top songs.
- **Radio / similar songs and similar artists**, from the library's genres.
- **Lyrics.** From the file's own tags, else downloaded from
  [LRCLIB](https://lrclib.net) (time-synced where it has them) and kept in the
  database; a song's lyrics are fetched when it starts playing. No setting and
  no key needed; misses are tried again after 30 days. The same lyrics are on the
  site's Now playing page (the Lyrics pane), synced lines following the song.

Cover art in the apps matches the web player: each song has its own cover
(so the singles in a `Mix` folder are not all shown with the first one's), and
an album without a folder image or embedded art uses the first of its songs that
has one, including covers found with **Find covers**. Where nothing has a cover
the app gets the placeholder record as a JPEG.

## Importing downloads, rips and uploads

The Import page (needs "Sort and import" switched on in Server settings) lists the folders
with music in `IMPORT_DIR` and `RIPS_DIR`, works out `<Artist>/<Album>/` from the tags
(or the folder name) the same way the Sort page does, and brings them into the library.
Nothing in the library is overwritten. Which folders were imported is remembered.

**Upload** on the same page takes a zip of an album (or loose audio files) from the
browser, unpacks it into the *Uploads* source and imports it from there like a rip:
the files are moved into the library and the upload folder removed. Uploads need no
setting; they wait in `data/uploads` (zips up to 8 GiB, only audio, covers,
.cue/.log/.txt/.m3u are kept).

A hard link only works when the library and the downloads are on the same mount
*inside the container*. With the default setup they are two separate bind mounts
(`/music` and `/import`), so downloads are **copied**. When both live under one
parent folder on the host (e.g. `/srv/media/music` and `/srv/media/downloads/music`),
mount the parent once with a `compose.override.yml` next to `compose.yml`:

```yaml
services:
  web:
    environment:
      MUSIC_ROOT: /data/music
      IMPORT_ROOT: /data/downloads/music
    volumes:
      - /srv/media:/data:rw
```

Keep `IMPORT_DIR=/srv/media/downloads/music` in `.env` (it switches the source on and is
shown on the page). The importer never changes anything under the downloads folder.

## Services

| Service | What |
|---|---|
| `db` | `postgres:17-alpine`, with its data in `data/db`. The tables, the iPod lookup tables and the read-only web role come from the indexer |
| `data-owner` | Runs once at every start and exits: hands `data/cache`, `data/podcasts` and `data/uploads` to `PUID`:`PGID` when they belong to someone else. After an upgrade from v.0.29.12.26 it first copies the old volumes into them, once |
| `indexer` | `indexer/`: Python, mutagen, psycopg, watchdog. Syncs `MUSIC_DIR` into table `tracks` |
| `web` | `web/`: Crate, FastAPI + vanilla JS. Connects only as `musicweb_ro` (SELECT only, read-only transactions) |

**Logs.** `docker compose logs web` (or `indexer`, `db`). Each container keeps at
most 3 log files of 10 MB (`x-logging` in compose.yml), with docker's `json-file`
driver. Send the logs elsewhere (journald, Loki) by giving each service its own
`logging:` in a `compose.override.yml`. The web log hides what music apps send as
their login (`p`, `t`, `s`) and shows `***` instead; a reverse proxy in front keeps
its own log of the same addresses.

`tools/` holds the checks to run before a commit and the builder of the iPod model
tables; see [tools/README.md](../tools/README.md). [ripping.md](ripping.md) describes
the planned CD ripping into the library.

## How syncing works

1. **Start-up.** The indexer applies the schema and the web role (idempotent), starts
   the inotify watch, then runs a full scan.
2. **Full scan (reconcile).** Walks `MUSIC_DIR`, compares every audio file
   (`.mp3`, `.flac`, `.m4a`) with the database by path + size + mtime, reads tags only
   for new or changed files (thread pool), upserts them in batches and deletes rows of
   files that are gone. A first scan reads everything; later scans mostly just `stat`.
   If the folder is empty or missing while the database has rows, the scan refuses to
   delete anything (an unmounted disk must not wipe the catalogue).
3. **Watch.** inotify events (create, write, move, delete, for files and folders) are
   collected and synced in batches once the folder has been quiet for
   `DEBOUNCE_SECONDS` (at most 60 s after the first event). Events only say *where* to
   look: the batch re-checks those files and folders against the disk, so a moved
   album folder is one delete + one insert per track.
4. **Periodic reconcile** every `RECONCILE_HOURS` catches anything inotify missed
   (network file systems, overflowed event queues, changes while the indexer was down).

`python -m indexer sync` inside the indexer container runs one full reconcile and
waits for it, e.g. from a script that needs the catalogue complete:
`docker compose exec -T indexer python -m indexer sync`.

inotify needs one watch per folder. With very large libraries raise
`fs.inotify.max_user_watches` on the host; if watching cannot start, the indexer logs
it and relies on the periodic reconcile.

## Database

- **`tracks`**: one row per audio file: path (relative to `MUSIC_DIR`), folder
  artist/album, tags, ORIGALBUM/ORIGALBUMARTIST, normalised artist/title, audio
  properties, size, mtime (UTC), `loaded_at`, and `genres` (generated: the genre tag
  split on `|` `;` `/` `,` into normalised keys, so "Hip-Hop", "hip hop" and "HipHop" are one
  genre and "R&B" equals "R and B"; filler such as "Various" or "Unknown" is dropped; GIN-indexed).
- **Views:** `artists`; `duplicates` (what the Duplicates page lists).
- **`index_status`**: one row with the indexer's state and progress.

Connect with `psql -h <host> -p $DB_PORT -U musicweb_ro music` (read-only) or `-U music`.

## Upgrading

The short version, also for when the site says "Update available", is in
[update.md](update.md):

```bash
docker compose pull && docker compose up -d --force-recreate
```

With `MD_VERSION` unset this fetches the newest release (`latest`). When a release
changes `compose.yml` its notes say so at the top; download it again (or
`git pull` in a clone). Building yourself: `git pull`, then `docker compose up -d --build`
with `compose.build.yml` in `COMPOSE_FILE`.

Which release runs: the bottom of the left column shows "Music Dash v.…" (with
"Update available" under it when a newer release is out and the check is on),
Server settings shows it to admins, and music apps show it as the server version
(for v.0.30.12.26: `0.30.12.26`).

The indexer re-applies `db/sql/schema.sql` on every start (`CREATE … IF NOT EXISTS`,
`CREATE OR REPLACE VIEW`, `ADD COLUMN IF NOT EXISTS`), so an existing database is
upgraded in place (new settings start at their defaults), and only changed files are re-read. It applies `db/sql/ipod_models.sql`
the same way: three lookup tables (`ipod_generations`, `ipod_models`, `ipod_serials`) that
tell which iPod an order number or a serial number belongs to. Their rows come from libgpod
(GNU LGPL 2.1 or later) and, for the nano 7 and the touch 5 to 7, from The Apple Wiki (Creative
Commons Attribution-ShareAlike); see the head of that file. The full list is in [ipod-models.md](ipod-models.md).
The iPod page uses them to find the model of a connected iPod (`web/app/ipodmodels.py`).

## Upgrading from v.0.29.12.26

v.0.29.12.26 kept its data in docker volumes; newer versions keep it in the `data`
folder (see Where your data is). The first start of the new version copies the
volumes into `data` by itself. Your accounts, playlists and settings carry over;
your music folder is not touched. In the same folder as before (the volumes are
found by the folder's name):

```bash
# 1. Get the new compose.yml: git pull in a clone, or download it again.
git pull

# 2. Download the new images and start them.
docker compose pull
docker compose up -d
```

The copy runs once, before the site starts; with many podcast episodes it can take
a few minutes. `docker compose logs db data-owner` shows lines starting with `md:`
for each volume copied. Compose may also warn that a volume "already exists but
was not created by Docker Compose": that is harmless, it only means the volume was
made by an older compose or by hand, and it is still found. The old volumes are
only read, so until you remove them they still hold everything as it was before
the upgrade. The copy needs as much
free disk as the volumes use; if there is not enough, nothing is copied, the log
says so and the site does not start until there is room.

Then open the site and log in as before: the setup screen does not show, because
your server already has an admin. Lyrics, covers and podcast search stay on, as
they were. Deleting duplicates and sorting keep what `.env` said
(`ALLOW_DELETE`/`ALLOW_SORT`); remove those lines to choose in the app instead.
`MD_ADMIN_PASSWORD` can go from `.env`; it is no longer used once the admin has a
password.

When everything looks right, free the space the old volumes use. Compose named them
after the folder, for example `music-dash_db-data`:

```bash
P=$(docker compose config | sed -n 's/^name: //p')
docker compose down
docker volume rm ${P}_db-data ${P}_web-cache ${P}_podcasts ${P}_uploads
docker compose up -d
```

The next `up` makes them again, empty; that is harmless, and a later release stops
asking for them.

**If you see the setup screen instead of your login**, the old volumes were not
found (most often because the folder was renamed or moved). Do not make an account.
Stop with `docker compose down`, delete the new `data/db` folder, set
`COMPOSE_PROJECT_NAME` in `.env` to the old folder name (`docker volume ls` shows it
before `_db-data`) and run `docker compose up -d` again.

# Changelog

Newest first.

## v.0.30.12.26 (2026-12-30)

**BREAKING CHANGE: music apps sign in only with an app password.** An app (Substreamer,
Amperfy and others) set up with your password for the web site stops working after
this update. Make an app password under Your profile → Music apps and enter it in the
app instead. Apps already using an app password are not affected.

**Fix, same version (2026-12-30 04:30):** the `v.0.30.12.26` and `latest` images were
built again with two small changes; `docker compose pull && docker compose up -d` gets them.

- **Admins can add or change a user's e-mail afterwards** (Users: the envelope
  button or right-click). Setup said this was possible, but until now an e-mail
  could only be given when the user was made.
- **The version in the side bar links to its release notes** on musicdash.app,
  the project's new site (also linked at the top of the README).

**In this release:**

- **Setup screen on the first visit.** Make the admin account in the browser (open
  for 15 minutes after start), choose what may go online and a theme. No password
  in `.env` any more; `MD_ADMIN_PASSWORD` still works for scripted installs.
- **Podcasts per user.** Everyone follows their own podcasts, with their own Keep,
  order and auto-sync, and their own played marks and positions (web, music apps
  and their iPod). A podcast two people follow is still read and downloaded once.
  Unsubscribing removes it only from your list; when nobody follows it any more,
  its downloads are deleted. Podcasts you had before the update, and where you were
  in them, go to every admin account; other users start with an empty list.
- **Share a playlist** with other people on the server (Share on the playlist).
  "Work on it together": the people you pick see the list and can add, remove and
  move songs, in the web app and in music apps; each picks their own iPods for it.
  Only you rename or delete it; they can leave it. "Send a copy": each gets a list
  of their own with the same songs. "Everyone on this server can listen" (also the
  "Public playlist" switch in music apps) lets every user play a list without
  changing it.
- **Future is the default look** for a browser that has not picked one (Original
  dark and light are still in the theme menu, and a choice already made is kept).
- **The banner's iPod is the logo:** in the left column, on the login and setup
  screens, as the browser tab icon (animated in Firefox) and as the app icon on a
  phone's home screen. It stands still with "reduce motion".
- **The login screen moves:** a sound wave in thin lines of the accent colour
  drifts behind the card (also on the setup screen), with beats running along it, and grows where the
  pointer is. On a phone it runs under the card. One still frame with "reduce
  motion"; it stops as soon as you are logged in.
- **Smart playlists** ("Smart playlist" on Playlists): pick genres, an artist,
  years, stars, favourites, recently added, played or not played lately, then an
  order and how many songs; the box counts what matches as you choose. The list
  fills itself and keeps up as you play, rate and add music, and works like any
  other list in music apps, on the iPod and when shared. Each fill takes well
  under 0.1 s on a 55,000-song library.
- **Cover Flow by genre:** a row of genre buttons under the order buttons. Pick
  one and the wall shows only that genre's albums, in the order you chose. The most
  common genres are buttons, the rest are in a list. "No Various Artists" hides the
  compilations.
- **One bad song no longer stops an iPod sync:** a song the server cannot give (gone
  from the disk, or it could not be converted) is skipped, the rest is copied, and
  the result names it; it stays in the queue for the next sync. Eight failures in
  a row still stop the sync, as that points to a bigger problem.
- **Cover Flow fits a laptop screen:** the album name under the covers was hidden
  behind the player bar on windows up to about 900 pixels high; the covers now
  size to the window.
- **Cover Flow:** the mouse wheel moves one cover per notch, and back when you turn
  it back (a fast wheel could skip three at a time and keep going forward). The
  front cover is larger (9 %), and when you stop on one it is presented: it comes a
  little closer and settles back. Right-click (or a long press) gives the album
  menu: play, queue, add to a playlist or an iPod, favourite.
- **Version in the left column**, under the library figures, and "Update
  available" there when a newer release is out (Server settings →
  "Check for a new release"; asks git.skui.io at start and every 3 hours, sends nothing about you).
  The link leads to the new [update guide](update.md): `docker compose pull && docker compose up -d --force-recreate`.
- **A short tour** for every new user, and "Show the tour again" on the profile page.
- **Settings in the app.** Server settings (its own page under Manage): a board of
  switches that save at once (music apps, deleting duplicates, sorting and importing,
  internet lookups), and the values for iPod copies, podcasts, cache sizes and the SQL
  console. A value in `.env` still wins and is shown locked.
- **See how often you played a song.** Song lists have a Plays column, and Library
  stats lists your 25 most played songs. Plays from the web player, music apps and
  your iPod all count.
- **Plays on the iPod come into Music Dash.** At each sync the songs played on the
  iPod since the last one count as plays for the iPod's owner, matched by artist and
  title. A sync that is run again does not count them twice.
- **Music apps can be switched off.** One switch closes the Subsonic API for every
  app (`APPS_API` in `.env` fixes it); the web player keeps working. It is on by
  default, so an update changes nothing.
- **Deleting and sorting are switched on in the app**, with a question first. The
  music folder is now mounted writable by default, but nothing in it changes until
  an admin switches one of them on; `WEB_MUSIC_MODE=ro` still locks it for good.
- **Internet lookups can be switched off** one by one: lyrics, covers and artist
  pictures, podcast search. Off means no request to that service.
- **Data in plain folders.** Database, caches, podcast episodes and uploads live in
  `data/` next to `compose.yml` instead of docker volumes. Upgrading from
  v.0.29.12.26 copies the old volumes into `data/` by itself on the first start
  (`docker compose pull && docker compose up -d` is all it takes). The copy needs
  as much free disk as the volumes use; the old volumes are left as they were
  until you remove them: see "Upgrading from v.0.29.12.26" in the install guide.
- **Ready-made images.** `compose.yml` downloads the images from git.skui.io
  (`latest`, or the release in `MD_VERSION`) instead of building them, and needs no
  other file from the repository: `compose.yml` and `.env` are the whole install.
  Upgrading is `docker compose pull && docker compose up -d`. To build yourself, add
  `compose.build.yml` (see the install guide).
- **`.env` needs two lines:** `MUSIC_DIR` and `DB_PASSWORD`. Everything else is
  fine-tuning; `.env.example` shows where the data folders are.
- **Data folders get the right owner by themselves.** A short-lived `data-owner`
  container hands them to `PUID`:`PGID` at every start, so a clone made as root works.
- **A Manage menu for admins.** Duplicates, Sort, Import and the SQL console sit
  under Manage, which only admins see; Library stats moved to the end of Listen.
  Other users can no longer open the Duplicates, Sort or Import lists, and see no
  "Move album" button.
- **Passwords:** an eye button shows what is in a password field (handy when the
  browser filled it in), and new passwords need at least 10 characters. Existing
  passwords keep working.
- **App passwords without `MD_SECRET_KEY`:** the key is worked out from the
  database password when it is not set.
- **Single sign-on step by step** in the install guide.
- The Sort page explains what gets moved where, with an example for each kind.
- The setup screen points people who upgraded without copying their old volumes to the guide.
- Artist pages without a picture show the newest album's cover; Deezer's grey
  stand-in picture is no longer used.
- Clearer help texts for the space kept for iPod copies and for converted songs.
- **Music plays on after a dropped connection:** when the network drops mid-song
  (a phone between networks, the server restarting), the player says "Connection
  lost. Trying again…" and picks the song up where it stopped: at once when the
  browser is back online, otherwise a few times over about 40 seconds. It used to
  wait forever, or call the file broken. Pausing stops the tries. A song started
  while Music Dash cannot be reached says so instead of "could not be played".
- **Less work for the database when idle:** the podcast check every 30 seconds
  skips its two big queries when no podcast data changed (169 ms → 3 ms on a slow
  server), and the sync status no longer counts every song each time it is asked.
- **Lighter first visit:** the icon fonts hold only the icons Music Dash uses
  (about 210 of 1,530), so a first visit, and the first visit after an update,
  loads about 260 KB less.
- **The Album field in advanced search** uses the search index: 15-25 ms instead of
  165 ms and more (it read every song, slower the longer the text).

**Fixes**

- **Home, "Now playing":** next to a tall iPod card (an iPod with its details and
  other iPods below) the song sat at the top over an empty half. It now sits in the
  middle, with a bigger cover on a wide card.
- **Home, "Recently added" on screens up to 1280 px wide:** the first four sleeves
  were squeezed into thin strips; the row now shows four full sleeves.
- **Home cards keep their content inside** on windows around 1000–1300 px wide or
  with larger text: the song time, the repeat button and the "+ Add" button no
  longer stick out past the card's edge. Below 1240 px "Now playing" and the iPod
  card each take a full row; a narrow "Now playing" card hides shuffle and repeat
  (the player bar has them).
- **Messages on phones** (such as "Added to queue") float above the tab bar instead
  of covering half of it.
- **Small phones and large text:** the Artists sort buttons no longer wrap out of
  their pill; on a narrow screen they read Tracks, Space, Albums and A–Z. Counts
  such as "11,948 tracks, 160.1 GB" break only after the comma, the page buttons
  under a list move to a row of their own, and no sort or filter control is cut
  off (checked from 300 px wide with text up to 20 px).
  The profile and iPod pages no longer run past the right edge of a phone under
  375 px, the podcast episode buttons and stat cards stay inside their boxes, and
  the search field's hint shortens ("Search the library", then "Search") instead
  of being cut off.
  The grey hints in a song's menu ("end of the play queue") take two lines
  instead of ending in "…", and the tour's "Skip the tour" stays on one line.
  The podcast search hint shortens like the library search, and the profile's
  counts read "tracks, albums and artists" in full. On Home the iPod drawing is
  smaller on a small phone, so "No iPod yet" is not cut to "No iP…".
- **Unlock a locked-out user.** Ten wrong passwords lock a name for ten minutes,
  in apps and on the web alike, and an app that opens with an old password uses
  all ten at once. Admins now see "Locked out" on the user list and can Unlock
  it; giving the user a new password unlocks too.
- **An app with an old app password no longer locks you out.** It is told the
  password was replaced, and Profile → Music apps names the app ("This app uses an
  old app password: Amperfy"), so you know which one to fix. Your other apps and
  the web site keep working. Wrong passwords that were never yours still count.
- **Music apps see the real version.** Music Dash told apps such as Substreamer
  it was version 1.0.0; it now gives its release (0.30.12.26). Admins see it on
  the profile page too, beside Server. The green "next" mark on a podcast card is a
  little darker in the light theme, so it reads against its grey.
- **Music apps that ask before they play** (a HEAD request for a song, a download
  or a cover) get the file's type and length instead of "not found". Such a request
  cannot scrobble or star anything: those calls answer 405.
- **"Try again" only where it can help:** an error that will not change (not
  allowed, not found, invalid) no longer offers it; a server that did not answer
  still does.
- **A phone on its side:** Now playing puts the cover at the left and the title
  beside it (the title used to sit below the screen); the play queue scrolls as a
  whole instead of pushing its buttons over the player; a song's menu that is
  taller than the screen scrolls, so its last items can be reached. The login and
  first-run setup boxes start at the top and scroll, instead of losing their top
  edge above the screen.
- **Admin pages opened by address** (Duplicates, Import, Sort, SQL console) tell
  anyone who is not an admin "For admins only" instead of showing an empty page
  or "Admin only. Try again". The server already refused them.
- **Old or mistyped links** show "Page not found" with a way back to Home, instead
  of the search page. An album link without its folder says "Album not found"
  instead of "Something went wrong (422)".
- **Typed addresses work:** `/artists` or `/album/…` in the address bar opens that
  page (it used to show `{"detail":"Not Found"}`). API, app and file addresses
  still answer 404 as before.
- **A NUL character** in a search, a name or a login answers "Text cannot contain a
  NUL character." (400) instead of a server error (500).
- **A very long file or folder name** in a cover, stream or iPod address answers
  "Not found" instead of a server error.
- **Music apps:** a huge count or offset (such as `songOffset=99999999999999999999`)
  reads as "all" or "past the end" instead of a server error, and a NUL character
  gets a normal Subsonic error.
- **A file or folder whose name is not UTF-8** (old rips with Latin-1 names) that
  is added while the indexer watches is skipped with a warning in the log, as the
  full scan already did, instead of failing the rest of that batch of changes.
- **Byte ranges follow the standard:** a player that asks for a range in another
  form (several ranges, another unit, extra spaces) gets the whole file or the
  range it asked for, instead of "range not satisfiable" (416). 416 is now only
  for a range past the end of the file.
- **Uptime monitors** that check with HEAD get "200 OK" from `/` and `/api/health`
  (it was "405 Method Not Allowed").
- **Clearer message when Music Dash cannot be reached:** "Music Dash did not
  answer. Check your connection, then try again." also when a proxy in front of it
  answers 502-504 (it used to say "Request failed (502).").
- **Easier to read and to use with a screen reader:** the grey help text in the
  light theme and the white labels on the blue chart bars now have enough
  contrast; chart bars are read out with their label; the Sort and Import lists
  hold only list items. An accessibility check (axe) finds nothing serious or
  critical on any page in the three themes.
- **No more memory creep in long sessions:** every song list ever opened stayed in
  memory through its star buttons until something was starred (after 80 page
  visits: 63,000 page elements and growing). Now it levels off at about 12,000.
- **SQL console on phones:** the Run button no longer sticks out past the bar
  under the editor; the buttons go under the status line.
- **Player bar on narrower windows:** the parts on the right no longer slide under
  the buttons in the middle. When room runs out they give way in turn: the
  quality tag, a shorter volume slider, the rating stars, the pop-out button.
- **"null" no longer shows beside "Sort by"** on Search for users who are not admins.
- **Menus keep long names inside:** the grey notes no longer stick out past the edge.
- **Profile says "you follow" for podcasts** instead of "shared by everyone".
- **Future theme on a phone:** shuffle and repeat leave the player bar (they are on
  Home's "Now playing" card), so the song title has room.
- **Home in the light theme:** the iPod picture no longer has a dark, smoky edge; it
  stands on a light reflection. The dark themes keep the glow.
- **Cover Flow no longer opens with an orange frame**; Tab still shows it.
- **Sort, Duplicates and Import no longer jump** when their summary line arrives,
  and Duplicates points to "Other versions" when no song exists twice.
- **The log says once where to set up a new install**, not once per web worker.
- **Backups can be restored.** A `pg_dump` of the database could not be read back
  with `pg_restore`: it stopped at the tracks table. Fixed for dumps made from this
  version on; take a new dump after upgrading.
- **Faster start.** Every indexer start re-checked the genre of every track, which
  took 25-30 s on a large library and held up the web site meanwhile. Now about 2 s.
- **A database restart no longer causes errors.** The web site tests each database
  connection before it uses it, so it does not need a restart of its own afterwards.
- **The web site waits for the database after an upgrade** instead of starting
  before the indexer has brought it up to date (which showed errors for a moment).
- **Back and Forward show the page at once, where you left it.** Scroll down the
  artists, open one, go Back: the list is there in 20-50 ms at the same place,
  instead of loading again from the top. Lists seen in the last two minutes are
  kept in the browser for this; any change you make (a star, a rating, a playlist)
  clears them, so Back never shows something out of date.
- **Moving between pages is quicker:** the page fades in over 0.14 s instead of 0.36 s.
- **Home opens faster after the library changed:** "Recently added" takes 4 ms
  instead of 150-190 ms the first time after a scan or an import.
- **No wait after a scan or an import.** Lists that are the same for everyone are
  worked out again in the background once the library has been quiet for 10
  seconds, instead of by the first visitor: the statistics page 961 → 8 ms, the
  search filters 513 → 6 ms, the music apps' album list 187 → 8 ms and genre list
  350 → 6 ms the first time after a change.
- **Favourites open faster:** the page and its playlist file take 25 ms instead of
  64 ms (49 favourites on a 55,000-song library).
- **Artists and albums open as you click.** When the pointer rests on one (or a
  finger touches it), its page starts loading, so it is ready by the click: 79 →
  13 ms from click to page over a connection with 40 ms delay, 29 → 16 ms on the
  local network.
- **Search keeps up with your typing.** The first one or two letters used to sort
  nearly the whole library: "a" took 193 ms and "lo" 181 ms, now 65 and 25 ms, and
  "love" 17 ms instead of 33. Searches also no longer get slow after a while: the
  database could settle on one plan for every search text after a few searches on
  the same connection, which turned a 6 ms search into 270 ms. Three small
  "starts with" indexes (4.3 MB on a 55,000-song library) are made by the first
  start after the upgrade, in a few seconds.
- **Music apps find "artist song" too.** An app's search matched the typed text only
  as one piece, so "linkin park numb" found no songs at all. Now every word counts, in
  any order, and songs come in the web search's order: Linkin Park's Numb first
  (12-14 ms). Paging through the results stays steady. Albums match every word as
  well ("linkin park hybrid theory" finds Hybrid Theory), and an artist named at the
  start or end of a search is listed first, in the apps and in the web search's
  artist row.
- **"Did you mean …?"** A search that finds nothing suggests artists spelt nearly like
  it: "linkn park" offers Linkin Park, one click searches for it.
- **Listening in the browser counts as a play.** A song heard halfway (or for four
  minutes) is counted once, as music apps already did. The apps' "most played" and
  "recently played" lists now include what you play on the web site, and Home has
  a "Played lately" row with the albums you played last.
- **Shorter pause between songs.** The next song starts loading in the last 30 seconds
  of the one playing, so it starts at once: on the local network the pause went from
  55-200 ms to 10-40 ms, more is saved over the internet.
- **Sleep timer.** The moon in the player bar (on phones: in the play queue) stops
  playing after 15 minutes to 1.5 hours, with the sound fading out, or at the end
  of the song that plays now.
- **Podcast speed.** Episodes play at 0.8× to 2× (the button shows while an episode
  plays, and in the play queue); music always plays at normal speed. The choice is
  kept on the device.
- **Music apps can start a library scan** (admins: startScan, the same as "Sync now"),
  see when one runs and when the last one finished. Apps that ask for internet radio
  or shares get an empty list instead of an error.
- **Music apps refresh the artist list without downloading it again.** getIndexes
  now says when the list last changed, and an app that already has that copy gets
  an empty answer: 220 bytes instead of 1.4 MB (270 KB packed) for 13,000 artists.
- **Keyboard shortcuts at a glance.** Press `?` (or open the account menu →
  Keyboard shortcuts) to see every key the site knows. `/` jumps to Search from
  any page, and in a song list the up and down arrows move between the songs.
- **"Artist song" searches put that song first.** Typing an artist and a title,
  in either order ("linkin park numb", "numb linkin park"), lists that artist's songs
  first, the song whose title is the rest of the words at the top. Before, the song
  could end up eighth behind songs by other artists that merely mention the artist.
  "Artist album" works the same way: "linkin park hybrid theory" lists that album
  first, in track order. Such a search takes 9 ms on a 55,000-song library.
- **On a phone, tap a song to play it.** A tap used to only mark the row; you had
  to hit the small cover. Long-press still opens the song's menu, and after "Pick
  more rows" a tap marks rows as before.
- **Albums without a cover show a music note** instead of the browser's
  broken-picture sign, in tiles, song lists, the queue and everywhere else.
- **Lists no longer jump while a page opens.** On Search the list was pushed down
  by 300-380 pixels when the "New in the crate" or the artists row arrived just
  after it, and on Artists and Cover Flow by one line when the count came in; the
  iPod page's panels moved down by 450 pixels when the list of known iPods
  arrived. Those parts now keep their place from the start, or appear together
  (layout shift 0.25-0.30 → 0 on a phone).
- **The first visit opens faster.** The page now names every script it needs up
  front, so the browser fetches them all at once instead of finding them one
  layer at a time: Home shows after 320-540 ms instead of about 900 ms over a
  connection with 40-100 ms delay (HTTP/2, as behind most proxies). The icons are
  asked for at once too, and show about 120 ms sooner.
- **Covers show at once on pages you have seen before.** The browser keeps them and
  checks for a newer one in the background, instead of asking the server about every
  cover (30-100 ms each, 30-60 on a page) before showing it. A cover you change
  yourself ("Find cover", an upload) shows everywhere at once; one changed by
  someone else shows from your next visit after that.
- **Pages load faster.** The site's own files are sent compressed (about a quarter of
  the size) and the browser keeps them until the next version, so opening the site
  again asks the server for nothing but the page and its data. Answers from the
  server (lists, search, the app API) are compressed too. Pages used now and then
  (iPod, statistics, profile and the admin pages) load when first opened.
- **Library figures and lists answer at once.** Totals, recently added, Cover Flow,
  statistics and the filter lists are worked out once and kept until the library
  changes, instead of on every visit. The statistics, the filter lists, the figures
  in the side column and the Cover Flow wall are worked out as soon as the server
  starts, and busy browsing no longer pushes them out: the statistics page no
  longer takes a second now and then (939 → 10 ms).
- **The playlist list is faster:** 140 → 10 ms for most people, 145 → 38 ms with
  ten lists of 900 songs (web and music apps). Only your own and visible lists'
  songs are looked up, not everyone's.
- **Search and Browse are much faster.** On a library of 55,000 songs: searching for
  a word 234 → 17 ms, browsing everything newest first 561 → 11 ms, by your stars
  or ratings 691/849 → 89/87 ms, the artist list 116 → 11 ms. The first start
  after the update adds the new search indexes (see "Search keeps up with your
  typing"), which takes a few seconds on a large library.
- **Songs start at once in music apps set to a lower bit rate** (common on mobile
  data): about 0.2 s instead of 4-7 s for a 4-minute song, and minutes for a long
  mix. The MP3 copy is sent while it is being made, then kept as before. An app that
  asks for the exact length first (`estimateContentLength`) still waits for the copy.
- **Music apps open faster.** Album lists (newest, A–Z, random, by year, by genre,
  starred) 126–196 → 4–10 ms; your most played, last played and best rated albums
  307–485 → 7–9 ms; starred items 259 → 12 ms; random songs 456 → 26 ms; the
  artist list 184 → 26 ms; search 242 → 13-20 ms, and 977 → 64 ms for a single letter
  while you type. Apps that copy the whole library through search get each page of
  500 songs in 0.1-0.2 s instead of 1.8 s. Album search now matches the album as the
  app shows it (title, folder or artist), so an album no longer turns up under the
  name of one of its songs with only that song counted. The album and artist lists are
  kept in memory until the library changes: about 31 MB on a library this size
  (see [measurements](metrics.md#speed)).
- **Music apps show how many albums each genre has** (it was always 0), and the
  genre list answers from memory: 327 → under 10 ms.
- **Names sort with letters first** in every list, on the web and in music apps:
  "ABBA" comes before "10cc", and the apps' "#" group is at the end of the A–Z
  index. Artists named "The …" sit under their own letter in the apps' index.
- **Music apps page through search results in a fixed order**, so no song is shown
  twice or skipped when an app loads the next page.
- **Podcast pictures are sent at the size shown**: feeds often ship pictures of
  several megabytes, now resized once on the server (for example 344 KB → 9 KB).
- **"Play all" on an artist** fetches all their songs in one go instead of one
  request per album, and the page starts with one round trip less.
- **Up to 8 s faster start.** The indexer and the web site start within 2 s of the
  database being ready, instead of waiting for docker's next 10-second check.
- **No more empty anonymous docker volume** left behind by the data-owner container.
- **Data folders copied from old volumes are no longer writable by every user** on
  the server; data-owner sets them to the usual 755.

**Safety**

- **The setup screen only opens on a new install.** It no longer opens again after a
  restart when no admin has a password (for example an admin who only uses single
  sign-on), so nobody can take over the server that way.
- **Only admins can** find or upload album covers, copy songs from an iPod into the
  library, and start a full re-check of the music folder ("Sync now"). Those write to
  the music folder or keep it busy; the buttons are hidden for other users.
- **Music apps only see what you are playing yourself** ("now playing"); an admin
  still sees everyone's.
- **Single sign-on links an admin by e-mail only when the provider says the address
  is verified.**
- **Ten wrong passwords lock a name for ten minutes, counted once for the whole
  server.** Both web workers count together and a restart no longer resets the
  count, on the login page and in music apps alike.
- **Music apps only accept the app password**, never the web password. A generated
  app password (20 random characters) cannot be guessed through the app API, while a
  password people choose can; apps may also send it in the address, where it ends up
  in logs (see the BREAKING CHANGE above).
- **Music Dash's own log no longer holds app logins.** The log line for each
  request showed what a music app sent in the address: the app password (`p`) or
  the token and salt (`t`, `s`), which work again if copied. They now show as `***`,
  as does the one-time code of a single sign-on login. A reverse proxy in front
  keeps its own log: check what it writes there.
- **Container logs stop growing at 30 MB:** each container keeps at most three log
  files of 10 MB (they had no limit). See "Logs" in docs/install.md to send them
  elsewhere.
- **The SQL console only sees the music library** (songs, artists, duplicates and
  iPod models). It runs as its own database user, so a query can no longer read
  users, password hashes, logins, playlists, plays or podcasts. The example
  "Most singles per artist" works again.
- The health check (`/api/health`) no longer tells strangers how many songs there
  are, and costs no database scan. Logging out only accepts the site's own requests.

## v.0.29.12.26 (2026-12-29)

First public release.

- Catalogue of a music folder in Postgres, kept in sync by an inotify watcher and a
  periodic rescan.
- Web player with search and filters, Cover Flow, artist and album pages, favourites,
  ratings, playlists, a play queue that survives reloads, a pop-out player and synced
  lyrics. Two looks: Original (dark or light) and Future.
- Subsonic/OpenSubsonic API for music apps such as Substreamer and Amperfy, with
  transcoding, scrobbles, Instant Mix, play queues, bookmarks, podcasts and lyrics.
- iPod sync from Chrome or Edge without iTunes: songs, playlists, ratings both ways
  and podcasts; the model, colour and size of each iPod are recognised.
- Podcasts with "keep the next N episodes", shared position between web, apps and iPod.
- Library care: duplicates, sorting download packs, importing downloads, CD rips and
  uploads, finding covers, library stats and a read-only SQL console.
- Users with passwords or single sign-on (OpenID Connect).

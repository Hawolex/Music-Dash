# Resource and traffic measurements

What Music Dash uses, measured on a running install (a 24-thread Xeon server)
in December 2026. One user, library of 54,685 songs (47,073 MP3, 6,578 FLAC, 1,034 M4A). The
music files themselves are left out of every number here (they live wherever
`MUSIC_DIR` points).

## Memory and CPU

`docker stats --no-stream`, idle with the web site open and the indexer watching:

| Container | Memory | CPU |
|---|---|---|
| web (uvicorn, 2 workers) | 204 MB | 0.7 % |
| db (Postgres) | 256 MB | 0 % |
| indexer | 153 MB | 0 % |
| **Total** | **~0.6 GB** | **~0** |

Playing a song as it is (`format=raw`, or MP3/AAC in the web player) only sends
the file: no measurable CPU.

Heavier work, which comes in short bursts:

| Job | Cost |
|---|---|
| FLAC → MP3 256k (a music app asking for a lower bit rate, or an iPod sync of a lossless file) | 269 s song, 16 bit/44.1 kHz: 8.8 s wall, 10.4 s CPU on one core, 60 MB peak (ffmpeg + LAME). Done once per song; later requests use the cached copy |
| Import and indexing | Tag reads and cover thumbnails: one core at a time, little memory |

## Speed

How long the server takes to answer, median of five requests, on a small VM
(2 vCPU, 4 GB RAM) with a copy of the same library (55,121 songs, 1,994 albums,
13,416 artist folders). Before is v.0.29.12.26, after is v.0.30.12.26.

| What | Before | After |
|---|---|---|
| Web: search for a word ("love") | 234 ms | 17 ms |
| Web: search while typing one or two letters ("a", "lo") ¹ | 193 / 181 ms | 65 / 25 ms |
| Web: browse everything, newest first | 561 ms | 11 ms |
| Web: browse everything by your stars / ratings | 691 / 849 ms | 89 / 87 ms |
| Web: artists, first page / search "love" | 116 / 41 ms | 11 / 6 ms |
| App: album lists (newest, A–Z, random, by year, starred) | 126–188 ms | 4–5 ms |
| App: your most played / last played / best rated albums | 446 / 307 / 485 ms | 9 / 8 / 7 ms |
| App: albums of a genre | 196 ms | 10 ms |
| App: artist list (getArtists, 1.36 MB) | 184 ms | 26 ms |
| App: search ("love") | 242 ms | 16 ms |
| App: search while typing one letter ("a") ¹ | 977 ms | 64 ms (ranked, since 30.12) |
| App: copy the whole library through search, 500 songs a page, page 50 / page 110 ¹ | 1,817 / 1,854 ms | 105 / 166 ms |
| App: genre list | 329 ms | 5 ms |
| App: starred items | 259 ms | 12 ms |
| App: random songs (50) | 456 ms | 26 ms |
| App: songs of a genre (50) | 11 ms | 10 ms |
| App: start a 4-minute song at a lower bit rate (first byte, new MP3 copy) ¹ | 3,820-6,647 ms | 145-174 ms |
| Web: first visit, until Home shows (HTTP/2, 40-100 ms delay, nothing in the browser yet) ¹ | ~900 ms | 320-540 ms |
| Web: pause between two songs, local network (FLAC / MP3) ¹ | ~190 / 55-160 ms | ~30 / 10-30 ms |
| Web: Home's "Played lately" with 100,000 plays ¹ | 430 ms | 5 ms |
| App: most / last played albums with 100,000 plays ¹ | 440 ms | 180 ms |
| App: refresh the artist index when nothing changed (getIndexes) | 1.39 MB (270 KB packed) | 220 bytes |
| Background: podcast downloads and clean-up check, every 30 s (test server) | 169 ms of database time | 3 ms when nothing changed (full check after a change, a wake-up, or every 10 min) |
| Web and apps: sync status poll (index-status, getScanStatus) | 11-13 ms (counted every song) | under 1 ms (count kept until the library changes) |
| Web: first visit, fonts and icons over the wire (the icon fonts cut to the ~210 icons used) | 382 KB fonts + 75 KB CSS | 139 KB fonts + 56 KB CSS |

¹ Before is the version just before this change (v.0.29.12.26 could not be
timed the same way: it keeps app passwords differently).


### The memory this costs

The answers that are the same for every user (all albums and all artists with
their figures and their place in each order) are worked out once and kept in
the web site's memory until the library changes; only your own stars, plays and
ratings are read per request. Free-text search and "newest first" have their
own indexes in the database, and so does the folder order music apps page
through when they search.

| What | Memory |
|---|---|
| Album list (1,994 albums) | 2.5 MB per web worker |
| Artist list (13,416 artists) | 6.8 MB per web worker |
| The apps' artist index, ready to send (+ its XML, once an app asks for XML) | 3.4 + 2.6 MB per web worker |
| All of it, for the 2 workers | ~31 MB |
| Search index + "newest first" + "by folder" indexes (Postgres) | 9.2 + 8.4 + 8.5 MB, on disk and in the database cache |
| "Starts with" indexes for search (title, artist, artist folder; Postgres) | 2.3 + 1.2 + 0.8 MB, on disk and in the database cache |

About 57 MB in all, roughly 9 % of the ~0.6 GB the whole install uses, for
answers that come 3 to 70 times faster. It grows with the number of albums and
artists, not with songs or plays: a library twice this size costs about twice
as much. The lists are worked out again in a fraction of a second after the
library changes, in the background once the library has been quiet for 10
seconds, so the first visitor after a scan or import does not wait for them.

## Disk (besides the music)

| What | Size |
|---|---|
| Postgres database | 82 MB |
| `/cache` total | 2.9 GB |
| — album art found online (`albumart`) | 1.8 GB |
| — cover thumbnails (`covers`) | 700 MB |
| — iPod copies (`ipod`, capped by `IPOD_CACHE_MB`, 4096) | 262 MB |
| — MP3 copies for apps (`transcode`, capped by `TRANSCODE_CACHE_MB`, 4096) | 162 MB |
| Images: web / indexer | 632 MB / 135 MB |

With both caches at their caps the local disk needs about 12 GB plus the images.

## Traffic out while playing

Method: the web container's transmitted bytes (`/proc/net/dev`, eth0) read
every 5 seconds, next to the requests in its log. The web site and the
Subsonic API run in the same container, so the counter is everything Music
Dash sends.

```sh
# in the folder with compose.yml
tx(){ docker compose exec -T web cat /proc/net/dev | awk '/eth0/{print $10}'; }
prev=$(tx); for i in $(seq 1 24); do sleep 5; now=$(tx)
  printf "%s %7.1f kB/s\n" "$(date +%T)" "$(echo "($now-$prev)/5/1024" | bc -l)"; prev=$now; done
```

| Test | Requests | Sent | Pattern |
|---|---|---|---|
| Substreamer, 2 min, skipping between songs | 5 × `/rest/stream` with `format=raw` (the original file) | 118.7 MB (avg 8.3 Mbit/s) | Each song fetched whole in 1–5 s at 2.5–7.8 MB/s, then nothing while it plays from the app's own copy |
| Web player, 3 min, changing artist and list and playing | 11 × `/api/stream`, 107 × `/api/cover`, 8 album + 4 artists + 3 artist pages | 72.1 MB (avg 3.4 Mbit/s) | Same as the app: a song is fetched in a few large pieces right after it starts (58 MB in 15 s at the start, smaller bursts on each change); browsing costs a few MB (covers are small and cached by the browser) |
| Web site open, nothing playing, 2 min | status polls (`index-status`, `health`) | ~0 MB (3 kbit/s) | — |

What follows from it: over time the traffic equals the size of the songs
started. Skipping costs more, since every started song is fetched before it is
heard out. Browsing is negligible. The web player starts loading the next song
30 seconds before the playing one ends (so it starts without a pause); that is
the same traffic, only earlier, unless you stop or skip in those 30 seconds.

## Bit rate of the library and 24/7 estimates

From `size_bytes × 8 / length_s` over all 6,578 FLAC files: average
**1,056 kbit/s**, median 950 kbit/s, highest 5,241 kbit/s; 902 files are hi-res
(above 48 kHz or 16 bit).

| One user playing around the clock | Per day | Per 30 days | Per year |
|---|---|---|---|
| FLAC, library average (1,056 kbit/s) | 11.4 GB | 342 GB | 4.2 TB |
| Hi-res FLAC only (up to 5.2 Mbit/s) | up to 57 GB | up to 1.7 TB | — |
| MP3 320k | 3.5 GB | 104 GB | 1.3 TB |

An iPod sync is outgoing too, but only what is new is copied; filling a 512 GB
iPod from empty once is about 2.5 % of a 20 TB month.

## What it means for hosting

- **Size**: a small VM is plenty. With 2 vCPU and 4 GB RAM about 2.5 GB stays
  free while Music Dash is idle; two conversions at once fill both cores for a
  few seconds.
- **Traffic**: many cloud providers bill only outgoing traffic. With 20 TB a
  month included, one user streaming FLAC around the clock uses about 1.7 % of
  it (about 58 such users fit). Copying music *to* the server is incoming
  traffic.
- **Mobile data**: setting a maximum bit rate in the app makes Music Dash send
  an MP3 copy instead of the original (one conversion per song, then cached).

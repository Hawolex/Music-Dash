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
heard out. Browsing is negligible.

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

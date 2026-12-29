# CD ripping into Music Dash

The goal is to insert a CD in the box and have it handled automatically, with no further steps:
1. Music Dash checks whether we already have the album.
2. If not, the disc is ripped losslessly (FLAC) and verified.
3. Metadata and cover art are looked up in MusicBrainz.
4. The rip is placed in the library following the structure `<Artist>/<Album>/<NN - Title>.flac`.
5. The indexer picks it up, so it shows up in Music Dash.

## Status today

- **No optical drive on the box.**
  - No `/dev/sr*` devices are present, and none show up in `lsblk` or `lsscsi`.
  - None of `abcde`, `whipper`, `cyanrip` or `cdparanoia` is installed.
- **A drive must be added.**
  - A USB DVD/CD drive is the easiest option: plug and play, it becomes `/dev/sr0`, and it can be moved.
  - Internal SATA is also possible, but the board's SATA ports partly carry ZFS pool disks after the 2026-08 HBA incident, so do not take one of those.

## Software surveyed (free/open source)

| Tool | What it does | Accuracy | Docker | Fit |
|---|---|---|---|---|
| **[cyanrip](https://github.com/cyanreg/cyanrip)** | CLI ripper built on FFmpeg; MusicBrainz lookup and cover art by default | AccurateRip v1/v2 + EAC CRC32 verification, automatic drive-offset detection | community image `ep76/cyanrip` (third-party: build our own) | **Chosen ripper** |
| **[whipper](https://github.com/whipper-team/whipper)** | Python ripper on cd-paranoia, test & copy, MusicBrainz | AccurateRip, drive calibration | no maintained image | Good, but heavier and slower |
| **abcde** | Shell script that rips, looks up, tags and encodes | No AccurateRip verification | used inside ARM | OK, less precise |
| **[Automatic Ripping Machine (ARM)](https://hub.docker.com/r/automaticrippingmachine/automatic-ripping-machine)** | Full appliance: detects disc insert via udev, audio through abcde + MusicBrainz, also DVD/Blu-ray video | as abcde | official image, v2.x | Strong for "insert and forget", but large and video-oriented, and its own UI and folder structure do not match ours |
| **[beets](https://docs.linuxserver.io/images/docker-beets/)** | MusicBrainz autotagger and library organiser (`linuxserver/beets`) | — (does not rip) | yes | Useful fallback for tagging |

Sources:
- cyanrip: [GitHub](https://WWW.GITHUB.COM/cyanreg/cyanrip)
- whipper: [GitHub](https://github.com/whipper-team/whipper) and [man page](https://manpages.debian.org/bookworm/whipper/whipper.1)
- ARM: [Docker Hub](https://hub.docker.com/r/automaticrippingmachine/automatic-ripping-machine) and [abcde config](https://github.com/automatic-ripping-machine/automatic-ripping-machine/wiki/config-abcde.conf)
- beets: [linuxserver docs](https://docs.linuxserver.io/images/docker-beets/)

## Recommendation: a `ripper` service in Music Dash built on cyanrip

### Why cyanrip
- It has the best accuracy of the tools surveyed (AccurateRip and offset detection).
- It handles MusicBrainz and cover art on its own.
- It is a single binary that fits in a small container.

### Why not ARM
- It brings a web UI, video ripping and its own structure that we would have to undo afterwards.
- Our library layout, duplicate rules and indexer are already in Music Dash.

### Flow

```
disc inserted ─▶ ripper (polls /dev/sr0 for a disc, every 5 s)
   │
   ├─ 1. Compute the MusicBrainz disc ID (libdiscid) and look up the release
   ├─ 2. "Do we already have it?": query musicdb
   │      - same norm(albumartist) + norm(album), or
   │      - ≥ 80 % of the release's tracks already exist (norm_artist + norm_title)
   │      → yes: skip, eject, log "already in library" (shown in Crate)
   ├─ 3. cyanrip -o flac  (AccurateRip check; failure → mark "unverified", keep the rip)
   ├─ 4. Write to staging/<discid>/, then move it into MUSIC_DIR/<Artist>/<Album>/
   │      - NN - Title.flac, cover.jpg, rip log (.log/.cue) kept beside the files
   │      - multi-disc: "Album (Disc 2)", or discnumber tag + one folder
   │      - no MusicBrainz match: MUSIC_DIR/_unidentified/<discid>/ for manual tagging
   ├─ 5. Eject
   └─ 6. The indexer sees the new files (inotify) → musicdb → Music Dash
```

### Compose sketch (optional profile, so installs without a drive are not affected)

```yaml
  ripper:
    build: ./ripper            # debian-slim + cyanrip + libdiscid + psycopg
    profiles: ["ripper"]       # docker compose --profile ripper up -d
    devices:
      - ${CDROM_DEVICE:-/dev/sr0}:/dev/sr0
    group_add: ["cdrom"]
    environment:
      MUSIC_DIR: /music
      DB_DSN: ...              # read-only role is enough for the "do we have it" check
    volumes:
      - ${MUSIC_DIR}:/music    # read-write: the ripper writes new albums
      - ripper-staging:/staging
```

### Rules that follow the library structure
- The structure is the same as the Sort page's: `<primary albumartist>/<album>/`.
  - Compilations with several artists go under `Various Artists/<album>/`, or onto the track artists following the VA rule.
  - Classical music goes under the composer.
- Lossless only (FLAC). A CD will always beat an existing MP3 copy, so on a match against an MP3 the ripper can offer to replace it. The Duplicates page then keeps the FLAC, because lossless ranks first.
- The rip log (AccurateRip result) is kept so the quality is documented.

### Before building
1. Buy or connect a USB CD/DVD drive and check that `/dev/sr0` shows up on the box.
2. Run `cyanrip -f` once to find the drive offset, or let cyanrip detect it automatically through AccurateRip.
3. Implement `ripper/` as described above and test with a few CDs: a normal album, a multi-disc set, a compilation and an unknown disc.

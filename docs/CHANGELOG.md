# Changelog

Newest first.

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

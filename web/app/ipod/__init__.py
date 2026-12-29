"""The binary databases of a classic iPod, read and written without the iPod at hand.

itunesdb.py (tracks, playlists, albums) with userplaylists.py and the hash58.py
checksum; artworkdb.py, thumbs.py and artwork.py for cover art. Nothing here
does I/O: callers pass in the files' bytes and get new bytes back.
"""

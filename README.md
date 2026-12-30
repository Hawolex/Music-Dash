<p align="center">
  <img src="docs/assets/banner.svg" alt="Music Dash: your music, your server, your iPod" width="100%">
</p>

<p align="center">
  <img alt="Python 3.12" src="https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white">
  <img alt="PostgreSQL 17" src="https://img.shields.io/badge/PostgreSQL-17-4169E1?style=for-the-badge&logo=postgresql&logoColor=white">
  <img alt="Docker Compose" src="https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white">
  <img alt="OpenSubsonic API" src="https://img.shields.io/badge/OpenSubsonic-API-f5c518?style=for-the-badge&logoColor=black">
  <img alt="iPod sync without iTunes" src="https://img.shields.io/badge/iPod-no%20iTunes%20needed-dc2626?style=for-the-badge&logo=apple&logoColor=white">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/License-MIT-22c55e?style=for-the-badge"></a>
</p>

<p align="center">
  <a href="#-quick-start"><b>Quick start</b></a> ·
  <a href="#-a-look-around"><b>Screenshots</b></a> ·
  <a href="docs/install.md"><b>Install guide</b></a> ·
  <a href="docs/CHANGELOG.md"><b>Changelog</b></a>
</p>

<br>

<p align="center">
  <img src="docs/screenshots/now-playing.jpg" alt="Now playing with synced lyrics" width="100%">
</p>

You have a folder full of music: CD rips, downloads, the albums you bought twenty
years ago. Maybe there is an iPod in a drawer too. **Music Dash turns that folder
into your own streaming service and gives the iPod a job again.** Point it at the
music and start it. It reads every track, keeps itself up to date when files come
and go, and serves a fast, good-looking player for the browser, your phone and the
music apps you already use.

No iTunes. No subscription. No cloud. Just your music.

## ✨ What it does

<table>
<tr>
<td width="33%" valign="top">

### 🎧 Plays it all
MP3, FLAC and AAC/Apple Lossless (`.m4a`), hi-res included, right in the browser. A
queue that survives reloads, the next song loaded before it starts, a sleep timer, a
pop-out mini player, and media keys, lock-screen and car controls.

</td>
<td width="33%" valign="top">

### 💿 Cover Flow
Flip through your albums as 3D sleeves with the wheel, a drag or the arrow keys. Click
a sleeve to open the album. Yes, *that* Cover Flow feeling.

</td>
<td width="33%" valign="top">

### 🎤 Synced lyrics
From the file's tags or fetched from [LRCLIB](https://lrclib.net). The current line
lights up and follows the song. Click a line to jump there.

</td>
</tr>
<tr>
<td valign="top">

### 📱 Subsonic app support
Music Dash speaks the Subsonic/OpenSubsonic API, the standard that dozens of music
apps use. Make an app password on your profile, add your server in **Substreamer**
or **Amperfy** (iPhone), **DSub**, **Tempo** or **Ultrasonic** (Android) and stream
the whole library: offline
downloads, lower bit rates on mobile data, Instant Mix, play queues that move
between devices. **Amperfy plays your podcasts too.**

</td>
<td valign="top">

### 🔌 iPod sync from the browser
Plug in a Classic, Video, Nano or Mini and sync from Chrome or Edge, with no iTunes and
no driver. Songs, playlists, ratings (both ways) and podcasts. It even shows a
picture of *your* exact model and colour.

</td>
<td valign="top">

### 🎙️ Podcasts
Everyone follows their own podcasts, and Music Dash keeps the next episodes
downloaded (once, however many follow one). Play them faster or slower; where
you stopped is shared between the web player, apps like Amperfy and your iPod.

</td>
</tr>
<tr>
<td valign="top">

### 🔎 Search that knows audio
Type "artist song" in any order, or filter by format, quality, genre, year and length.
A typo gets a "Did you mean …?". Messy genre tags such as `Hip-Hop`, `hip hop` and
`Rap/Hip Hop` are cleaned up automatically.

</td>
<td valign="top">

### 🧹 Library care
Finds duplicates, sorts download packs into `Artist/Album`, imports downloads and CD
rips (hard links, so torrents keep seeding) and finds missing covers.

</td>
<td valign="top">

### 👥 For the whole household
Each user gets their own favourites, ratings, playlists and iPods. Log in with a
password or single sign-on (OpenID Connect: Pocket ID, Authentik, Keycloak …).

</td>
</tr>
</table>

**Always in sync.** Copy an album into the folder and it shows up a few seconds later. **Light on its
feet.** A library of 54,685 tracks (705 GB) runs in about 0.6 GB of RAM and idles at
close to 0 % CPU ([measurements](docs/metrics.md)).

## 📸 A look around

<table>
<tr>
<td width="50%"><img src="docs/screenshots/home.jpg" alt="Home: now playing, your iPod, queue and podcasts"><br><sub><b>Home</b>: what's playing, your iPod, the queue and new podcast episodes</sub></td>
<td width="50%"><img src="docs/screenshots/coverflow.jpg" alt="Cover Flow"><br><sub><b>Cover Flow</b>: 1,940 albums as 3D sleeves</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/artists.jpg" alt="Artists with pictures"><br><sub><b>Artists</b>: with pictures, sorted by tracks, space or name</sub></td>
<td><img src="docs/screenshots/album.jpg" alt="Album page"><br><sub><b>Album</b>: play, rate, add to the iPod or a playlist, fix the cover</sub></td>
</tr>
<tr>
<td><img src="docs/screenshots/stats.jpg" alt="Library stats"><br><sub><b>Library stats</b>: formats, bit rates, hi-res and how much of it there is</sub></td>
<td><img src="docs/screenshots/podcasts.jpg" alt="Podcasts"><br><sub><b>Podcasts</b>: the next episodes ready, on the iPod if you like</sub></td>
</tr>
</table>

### In your pocket

Open it on your phone and choose **Add to Home Screen**: Music Dash then runs in its
own window like an app.

<p align="center">
  <img src="docs/screenshots/mobile-home.jpg" alt="Home on a phone" width="30%">
  &nbsp;
  <img src="docs/screenshots/mobile-lyrics.jpg" alt="Lyrics on a phone" width="30%">
  &nbsp;
  <img src="docs/screenshots/mobile-artists.jpg" alt="Artists on a phone" width="30%">
</p>

## 🚀 Quick start

You need Docker with Compose and a folder of music.

```bash
mkdir music-dash && cd music-dash
curl -fLO https://raw.githubusercontent.com/Hawolex/Music-Dash/main/compose.yml
curl -fL -o .env https://raw.githubusercontent.com/Hawolex/Music-Dash/main/.env.example
chmod 600 .env && nano .env    # set MUSIC_DIR and DB_PASSWORD; that is all
docker compose up -d
```

Open **`http://<your-server>:8095`** within 15 minutes. A short setup makes your
admin account and asks what may go online; a quick tour shows the rest. The first
scan reads every file's tags (about 30 minutes for ~27,000 files on a slow disk).
You can start listening right away: the library fills up as the scan goes.

Everything Music Dash keeps is in the `data` folder next to `compose.yml`: easy to
see and back up, no hidden docker volumes.

👉 **Everything else is in the [install guide](docs/install.md):** every setting,
single sign-on step by step, music apps, iPod sync, importing, upgrading and troubleshooting.

## 🧩 How it fits together

```mermaid
flowchart LR
    M[("🎵 Your music folder")] -- "watch + rescan" --> I["Indexer"]
    I --> D[("PostgreSQL")]
    D --> W["Web server<br/>FastAPI"]
    W --> B["🖥️ Browser player"]
    W --> A["📱 Subsonic apps"]
    B -- "USB, from the browser" --> P["🎧 iPod"]
    W -. "lyrics, covers,<br/>podcast feeds" .-> N["🌐 Internet"]
```

Three containers: **`db`** (Postgres), **`indexer`** (keeps the database in step with
the music folder) and **`web`** (the site and the API). The web side reads the
catalogue through a read-only database role, and nothing in the music folder changes
until an admin switches on the tools that move or delete files.

## 📚 Documentation

| Document | What is in it |
|---|---|
| 🛠️ [Install guide](docs/install.md) | Setup, every `.env` setting, features one by one, users, apps, importing, upgrading |
| ⬆️ [Update](docs/update.md) | When the site says "Update available": one command, and what to check first |
| 📝 [Changelog](docs/CHANGELOG.md) | What changed when |
| 📊 [Measurements](docs/metrics.md) | Memory, CPU, disk and streaming traffic, measured on a real library |
| 🎧 [iPod models](docs/ipod-models.md) | Every iPod model Music Dash can recognise |
| 🧰 [Developer tools](tools/README.md) | Checks to run before a commit, and the iPod model table builder |

## 🗺️ On the horizon

- **Rockbox iPods.** Sync to iPods running Rockbox: originals copied as they are, play
  counts read back. The [plan](docs/rockbox.md) is ready and waits for a test device.
- **CD ripping** straight into the library ([plan](docs/ripping.md)).

## 📄 License

Music Dash is released under the [MIT License](LICENSE). A few parts come from
others and keep their own licences: the iPod model tables and the iPod hash. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

<br>

<p align="center">
  <sub>Made for people who still own a click wheel. 🎶</sub>
</p>

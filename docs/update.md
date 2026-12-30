# ⬆️ Updating Music Dash

Back to the [README](../README.md) · full [install guide](install.md) · what changed in the [changelog](CHANGELOG.md)

## 🔔 How you know

When a new release is out, Music Dash says so at the bottom of the left column,
under the version that runs: **Update available**. Everyone who is logged in sees
it; the link leads here.

<p align="center">
  <img src="screenshots/update-available.jpg" alt="The left column: library figures, Music Dash v.0.30.12.26 and Update available" width="300">
  <br><sub><b>Update available</b>: a newer release is out</sub>
</p>

To know, the server asks git.skui.io for the newest release number when it starts,
and every 3 hours after that. Nothing about you or your music is sent. An admin
switches it on or off in **Server settings → Internet**:

<p align="center">
  <img src="screenshots/update-setting.jpg" alt="The setting Check for a new release, switched on" width="80%">
  <br><sub><b>Check for a new release</b>: on or off for the whole server</sub>
</p>

## 🚀 Update

In the folder that holds your `compose.yml` and `.env`:

```bash
docker compose pull && docker compose up -d --force-recreate
```

- `docker compose pull` downloads the new images.
- `docker compose up -d --force-recreate` starts every container again on them.

Your music, accounts, playlists and settings stay as they are. The database is
brought up to date by itself at the start, and the site waits until that is done.
After a minute or two, reload the page: the left column shows the new version,
and **Update available** is gone.

## 📋 Before you update

- **Read what is new** in the [changelog](CHANGELOG.md). A release that needs more
  than the command above says so at the top, marked **BREAKING CHANGE**.
- **A release that changes `compose.yml`** says so too. Download the new
  `compose.yml` first (or run `git pull` in a clone), then run the command.
- **Pinned to one release?** With `MD_VERSION` set in `.env`, `pull` keeps fetching
  that release. Change `MD_VERSION` to the new one, or remove the line to always
  follow the newest (`latest`).
- **Building the images yourself** (`compose.build.yml` in `COMPOSE_FILE`): run
  `git pull`, then `docker compose up -d --build --force-recreate`.

## 🛟 If something goes wrong

- `docker compose logs -f web indexer` shows what the site and the indexer are doing.
- To go back, set `MD_VERSION` in `.env` to the release you had (for example
  `MD_VERSION=v.0.30.12.26`) and run the command again. A release that has already
  changed the database says in the changelog whether going back is safe.

More in the [install guide](install.md#upgrading).

-- Music Dash catalogue schema.
--
-- Idempotent: applied by the indexer on every start (it is in the indexer image),
-- so a new database gets everything and an existing one picks up new views/columns.
-- The `duplicates` view holds the rules the Duplicates page uses.

CREATE TABLE IF NOT EXISTS tracks (
  path text PRIMARY KEY, folder_artist text, album_dir text, filename text, ext text,
  artist text, albumartist text, album text, title text, tracknumber text, discnumber text,
  date text, genre text, origalbum text, origalbumartist text,
  primary_artist text, norm_artist text, norm_title text,
  length_s real, bitrate_kbps int, sample_rate int, bits_per_sample int, channels int,
  size_bytes bigint, mtime timestamptz, loaded_at timestamptz DEFAULT now());
CREATE INDEX IF NOT EXISTS tracks_norm ON tracks (norm_artist, norm_title);
CREATE INDEX IF NOT EXISTS tracks_folder ON tracks (folder_artist, album_dir);

-- Song identity for duplicate finding: the title with edition/version noise
-- removed ("(Bonus Track)", "(Remastered 2011)", "(Explicit)", "(Radio Edit)",
-- " - Remastered"), then only letters and digits. Remixes keep their name.
-- v2: a bracket is dropped only when it holds nothing but such a label. A
-- bracket that says more is part of the song: "(Clean)", "(Intro Dirty)",
-- "(Hype Edit)" and other DJ-pool edits are different versions, not copies.
CREATE OR REPLACE FUNCTION md_song_key_v2(title text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT regexp_replace(lower(
           regexp_replace(
             regexp_replace(coalesce(title, ''),
               '\s*[\(\[]\s*(((19|20)\d\d\s+)?(digital(ly)?\s+)?remaster(ed)?(\s+(19|20)\d\d)?(\s+version)?|bonus( track)?|explicit( version)?|dirty|album version|single version|lp version|mono|stereo|radio (edit|version)|original mix|explicit album version)\s*[\)\]]',
               '', 'gi'),
             '\s+-\s+((19|20)\d\d\s+)?(digital(ly)?\s+)?remaster.*$', '', 'i')),
         '[^[:alnum:]]', '', 'g')
$$;
-- The stored song_key column follows the rules above. When an older volume
-- still has it computed by the v1 rules, drop it (and the views on it) so it is
-- re-created below with the new rules.
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_attrdef d JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
             WHERE d.adrelid = 'tracks'::regclass AND a.attname = 'song_key'
               AND pg_get_expr(d.adbin, d.adrelid) NOT LIKE '%md_song_key_v2%') THEN
    DROP VIEW IF EXISTS duplicates;
    DROP VIEW IF EXISTS versions;
    DROP VIEW IF EXISTS dupe_candidates;
    ALTER TABLE tracks DROP COLUMN song_key;
  END IF;
END
$$;
ALTER TABLE tracks ADD COLUMN IF NOT EXISTS song_key text
  GENERATED ALWAYS AS (md_song_key_v2(title)) STORED;
-- Old name, kept for SQL-console users.
CREATE OR REPLACE FUNCTION md_song_key(title text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT public.md_song_key_v2(title)
$$;
CREATE INDEX IF NOT EXISTS tracks_song ON tracks (norm_artist, song_key);

-- Tracks that can take part in duplicate finding: classical movement titles
-- ("3. Allegro" repeats across works) and placeholders (Track 8, Untitled,
-- Intro) never count.
DROP VIEW IF EXISTS duplicates;
DROP VIEW IF EXISTS versions;
DROP VIEW IF EXISTS dupe_candidates;
-- Titles that say nothing about the song (track 12, intro, classical tempo marks):
-- never treated as duplicates. Stored, so the regexes run once per row on write
-- instead of on every duplicates query. (Changing the regexes needs a DROP COLUMN.)
ALTER TABLE tracks ADD COLUMN IF NOT EXISTS generic_title boolean
  GENERATED ALWAYS AS (coalesce(title, '') ~* '^\s*(track\s*\d+|untitled(\s*\d+)?|intro|outro|interlude|skit|\d+)\s*$'
                       OR coalesce(title, '') ~* '^[0-9ivx.\s-]*((allegro|allegretto|adagio|adagietto|andante|andantino|largo|larghetto|lento|presto|prestissimo|vivace|moderato|grave|menuetto|minuetto|minuet|menuet|rondo|scherzo|finale|trio|gigue|sarabande|courante|allemande|gavotte|bourr[eé]e|aria|recitativo|overture|ouverture|introduction|intro|prelude|pr[eé]lude|non|molto|ma|troppo|assai|con|brio|moto|poco|piu|più|sostenuto|cantabile|maestoso|spiritoso|tempo|di|e|un)\y[\s,.()_-]*)+$') STORED;

CREATE VIEW dupe_candidates AS
  SELECT * FROM tracks
  WHERE song_key <> '' AND norm_artist <> '' AND NOT generic_title;

-- Same song: same primary artist + song key, lengths within 15 s of another copy.
CREATE VIEW duplicates AS
  WITH d AS (
    SELECT a.* FROM dupe_candidates a
    WHERE EXISTS (SELECT 1 FROM dupe_candidates b WHERE b.norm_artist = a.norm_artist
                  AND b.song_key = a.song_key AND b.path <> a.path
                  AND abs(b.length_s - a.length_s) <= 15))
  SELECT norm_artist, song_key, count(*) AS copies,
         array_agg(path ORDER BY path) AS paths
  FROM d GROUP BY 1, 2 HAVING count(*) > 1;

-- Other versions: same artist + song key, but lengths more than 15 s apart
-- (radio edit vs extended, live vs studio). Never cleaned up automatically.
CREATE VIEW versions AS
  SELECT norm_artist, song_key, count(*) AS copies,
         array_agg(path ORDER BY length_s) AS paths
  FROM dupe_candidates GROUP BY 1, 2
  HAVING count(*) > 1 AND max(length_s) - min(length_s) > 15;

CREATE OR REPLACE VIEW artists AS
  SELECT folder_artist, count(*) AS tracks, count(DISTINCT album_dir) AS albums,
         round(sum(size_bytes) / 1e9, 2) AS gb
  FROM tracks GROUP BY 1;

-- Genres. A genre tag often holds several genres ("Rock | Hard Rock", "Rock; Pop",
-- "Rock/Pop", "Rock, Pop"), and one genre is spelled several ways across files
-- ("Hip Hop", "Hip-Hop", "HipHop"; "R&B", "R'n'B"; "Rock & Roll", "Rock'n'Roll").
--   md_genre_key     one genre as its matching key: lower case, "&", "and" and
--                    "'n'" read as one, spaces and punctuation dropped
--                    ("Hip-Hop" -> hiphop, "Drum And Bass" -> drumnbass).
--   md_genre_labels  a tag split into its genres in their own spelling: on | ; , /
--                    except a "/" inside brackets (Beatport's "Techno (Peak Time /
--                    Driving)" stays one genre), a leading "& " or "and " dropped
--                    ("Folk, World, & Country"), one per key, and no filler values
--                    (MD_GENRE_JUNK: "Music", "Other", "Unknown", ...).
--   md_genre_keys    the keys of md_genre_labels, stored in tracks.genres.
-- The label shown for a key is its most common spelling (web/app/genres.py).
-- Calls between these functions name the schema (public.): pg_restore runs with
-- an empty search_path, and a generated column that calls an unqualified
-- function then fails, so a pg_dump backup could not be restored.
CREATE OR REPLACE FUNCTION md_genre_key(label text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT regexp_replace(
           regexp_replace(replace(lower(coalesce(label, '')), chr(8217), ''''),
                          '''n''|&|\yand\y', 'n', 'g'),
           '[[:space:][:punct:]]+', '', 'g')
$$;
CREATE OR REPLACE FUNCTION md_genre_junk(k text) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT k IN ('', 'various', 'va', 'music', 'other', 'others', 'genre', 'unknown', 'misc', 'none', 'general', 'default')
$$;
CREATE OR REPLACE FUNCTION md_genre_labels(raw text) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT coalesce(array_agg(label ORDER BY first_pos), '{}')
  FROM (SELECT DISTINCT ON (public.md_genre_key(label)) label, pos AS first_pos
        FROM (SELECT btrim(replace(regexp_replace(btrim(part), '^(&|and)\s+', '', 'i'), chr(8725), '/')) AS label, pos
              FROM regexp_split_to_table(
                     -- a "/" inside brackets is kept (as U+2215 while splitting)
                     regexp_replace(coalesce(raw, ''), '/(?=[^()]*\))', chr(8725), 'g'),
                     '[|;/,]') WITH ORDINALITY AS s(part, pos)) p
        WHERE NOT public.md_genre_junk(public.md_genre_key(label))
        ORDER BY public.md_genre_key(label), pos) d
$$;
CREATE OR REPLACE FUNCTION md_genre_keys(raw text) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT coalesce(array_agg(public.md_genre_key(label)), '{}') FROM unnest(public.md_genre_labels(raw)) AS label
$$;
-- Filled by Postgres itself, so new rows and rows of an upgraded volume get the
-- same normalisation without a re-scan.
ALTER TABLE tracks ADD COLUMN IF NOT EXISTS genres text[]
  GENERATED ALWAYS AS (md_genre_keys(genre)) STORED;
CREATE INDEX IF NOT EXISTS tracks_genres ON tracks USING gin (genres);
-- A stored column is not recomputed when the functions above change: touch the
-- rows whose stored keys no longer match (none, once they are up to date).
-- Checked once per distinct genre, not per track: per track it took 25-30 s on
-- 55k tracks at every indexer start, inside the schema transaction (MATERIALIZED
-- keeps the planner from pushing the check back down to every row).
WITH pairs AS MATERIALIZED (SELECT DISTINCT genre, genres FROM tracks),
     stale AS (SELECT genre FROM pairs WHERE genres IS DISTINCT FROM md_genre_keys(genre))
UPDATE tracks t SET genre = t.genre FROM stale WHERE t.genre IS NOT DISTINCT FROM stale.genre;

-- Live state of the indexer (exactly one row), read by the web UI.
CREATE TABLE IF NOT EXISTS index_status (
  id int PRIMARY KEY DEFAULT 1 CHECK (id = 1),
  state text NOT NULL DEFAULT 'starting',   -- starting | scanning | watching | polling | error
  scanning boolean NOT NULL DEFAULT false,
  scan_kind text,                            -- initial | reconcile | manual
  scan_started_at timestamptz,
  scan_finished_at timestamptz,
  scan_seconds real,
  files_found int,                           -- audio files seen by the current/last scan
  files_todo int,                            -- new or changed files that need a tag read
  files_done int,                            -- tag reads finished so far
  added int, updated int, removed int,       -- result of the current/last scan
  last_sync_at timestamptz,                  -- last time the DB was known to match disk
  last_change_at timestamptz,                -- last time a row was written or removed
  watching boolean NOT NULL DEFAULT false,   -- inotify watcher running
  message text,
  updated_at timestamptz NOT NULL DEFAULT now());
INSERT INTO index_status (id) VALUES (1) ON CONFLICT (id) DO NOTHING;
-- Set by the web UI's "Sync now" button; the indexer polls it and runs a full re-check.
ALTER TABLE index_status ADD COLUMN IF NOT EXISTS sync_requested_at timestamptz;

-- Favourites ("stars") set from the web site: whole albums or single tracks,
-- e.g. to pick what to sync to an iPod. A track is keyed by its path, with its
-- normalised artist + title kept so it can be found again after a move/rename;
-- an album by "folder_artist/album_dir". The web role may insert/delete here
-- (and nowhere else); see web_role.sql.
CREATE TABLE IF NOT EXISTS favorites (
  kind text NOT NULL CHECK (kind IN ('track', 'album', 'artist')),
  ref text NOT NULL,
  norm_artist text, norm_title text,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, ref));
-- Artists can be starred too (ref = folder_artist); widen the check on older volumes.
ALTER TABLE favorites DROP CONSTRAINT IF EXISTS favorites_kind_check;
ALTER TABLE favorites ADD CONSTRAINT favorites_kind_check CHECK (kind IN ('track', 'album', 'artist'));

-- Import page: which download/rip folders were brought into the library, and where.
CREATE TABLE IF NOT EXISTS imports (
  source text NOT NULL,           -- 'downloads' or 'rips'
  folder text NOT NULL,           -- folder relative to that source
  target text NOT NULL,           -- where it went in the library (or "N artists / Mix")
  files integer NOT NULL DEFAULT 0,
  imported_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, folder));

-- Folders the user chose to skip on the Import page: hidden from "New" but not
-- imported and not deleted, so the source files are left untouched.
CREATE TABLE IF NOT EXISTS import_skips (
  source text NOT NULL,
  folder text NOT NULL,
  skipped_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, folder));

-- Playlists made in the web UI (and synced to the iPod when `ipod` is set).
-- A new playlist stays off the iPod until its owner switches it on.
-- An item is stored like a starred track: the library path when it was added,
-- plus its normalised artist + title, so it follows the song after a move/rename.
-- Positions are 0..n-1 in play order; the web app rewrites them on reorder.
CREATE TABLE IF NOT EXISTS playlists (
  id serial PRIMARY KEY,
  name text NOT NULL,
  ipod boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now());
-- Older volumes were created with DEFAULT true (every new list went to the iPod).
-- Only the default changes; lists that exist keep their setting.
ALTER TABLE playlists ALTER COLUMN ipod SET DEFAULT false;
CREATE TABLE IF NOT EXISTS playlist_items (
  playlist_id int NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
  position int NOT NULL,
  ref text NOT NULL,
  norm_artist text, norm_title text,
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (playlist_id, position));

-- Podcast subscriptions (Podcasts page). `keep` = how many of the newest
-- episodes stay downloaded and on the iPod (like iTunes); `auto_sync` = put new
-- episodes on the iPod automatically.
CREATE TABLE IF NOT EXISTS podcasts (
  id serial PRIMARY KEY,
  feed_url text NOT NULL UNIQUE,
  title text NOT NULL DEFAULT '',
  author text, description text, image_url text,
  keep int NOT NULL DEFAULT 3,
  auto_sync boolean NOT NULL DEFAULT true,
  added_at timestamptz NOT NULL DEFAULT now(),
  checked_at timestamptz,
  error text);
-- One row per feed item. `file` is relative to PODCASTS_ROOT when downloaded.
-- position_ms / played / play_count / on_ipod are read from the iPod at each sync.
CREATE TABLE IF NOT EXISTS episodes (
  id serial PRIMARY KEY,
  podcast_id int NOT NULL REFERENCES podcasts (id) ON DELETE CASCADE,
  guid text NOT NULL,
  title text NOT NULL DEFAULT '',
  description text,
  published timestamptz,
  url text,
  size bigint,
  duration_s int,
  file text,
  downloaded_at timestamptz,
  position_ms int NOT NULL DEFAULT 0,
  played boolean NOT NULL DEFAULT false,
  play_count int NOT NULL DEFAULT 0,
  on_ipod boolean NOT NULL DEFAULT false,
  ipod_dbid text,
  state_at timestamptz,
  UNIQUE (podcast_id, guid));
CREATE INDEX IF NOT EXISTS episodes_url ON episodes (url);
-- When the web player last saved a listening position (state_at is the iPod's).
ALTER TABLE episodes ADD COLUMN IF NOT EXISTS web_at timestamptz;
-- Which episodes `keep` counts: the newest unplayed ones ('newest'), or the
-- unplayed ones from start_episode_id onward in date order ('forward', for
-- listening to an old podcast from the beginning). A finished episode leaves
-- the window and the next one takes its place.
ALTER TABLE podcasts ADD COLUMN IF NOT EXISTS direction text NOT NULL DEFAULT 'newest';
ALTER TABLE podcasts ADD COLUMN IF NOT EXISTS start_episode_id int;
-- When keep/direction/auto-sync were last set by hand (NULL: never). The iPod
-- carries these settings between Music Dash servers (podcastshare.py): the
-- newer setting wins, and a server that never set them takes the iPod's.
ALTER TABLE podcasts ADD COLUMN IF NOT EXISTS settings_at timestamptz;

-- People and their iPods. The login columns of `users` are added further down
-- (they came later); the first version only had this default user ("user") so
-- that devices could be assigned to somebody. An iPod is
-- known by its FireWire GUID (the iPod page reads it from the device); the name
-- given here is what the pages show, so with several iPods one can say which
-- songs and playlists go to which one.
CREATE TABLE IF NOT EXISTS users (
  id serial PRIMARY KEY,
  name text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now());
-- (The first version made a default user called 'user' here. It is no longer
-- made: a new install starts with 'admin' alone. Where it exists it stays.)
CREATE TABLE IF NOT EXISTS ipod_devices (
  guid text PRIMARY KEY,                           -- 16 hex digits, upper case
  name text NOT NULL,
  user_id int REFERENCES users (id) ON DELETE SET NULL,
  drive text,                                      -- drive name the browser saw last
  tracks int,                                      -- song count at the last read
  first_seen timestamptz NOT NULL DEFAULT now(),
  last_seen timestamptz NOT NULL DEFAULT now());
-- Which model it is (web/app/ipodmodels.py): `model_num` is ModelNumStr as the
-- iPod reports it, `order_number` the row of ipod_models it was matched to
-- (NULL = not identified). No foreign key: ipod_models.sql is applied after
-- this file.
ALTER TABLE ipod_devices ADD COLUMN IF NOT EXISTS model_num text;
ALTER TABLE ipod_devices ADD COLUMN IF NOT EXISTS order_number text;
-- For an iPod that reports no model in its files: `usb_product` is its USB
-- product id as the browser read it, `generation` the ipod_generations key
-- that id stands for (NULL when the id is shared by several generations).
ALTER TABLE ipod_devices ADD COLUMN IF NOT EXISTS usb_product integer;
ALTER TABLE ipod_devices ADD COLUMN IF NOT EXISTS generation text;
-- The usable size its owner set, in bytes (a browser cannot read it, and a
-- modded iPod has another size than its model). NULL = worked out from the model.
ALTER TABLE ipod_devices ADD COLUMN IF NOT EXISTS size_bytes bigint;
-- Which iPods a playlist goes to; no row = every iPod (when playlists.ipod is set).
CREATE TABLE IF NOT EXISTS playlist_devices (
  playlist_id int NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
  guid text NOT NULL REFERENCES ipod_devices (guid) ON DELETE CASCADE,
  PRIMARY KEY (playlist_id, guid));
-- A podcast's own rule for one iPod (web/app/podcastipod.py). No row: the
-- podcast's own auto_sync and keep apply to that iPod. `enabled` false keeps
-- the podcast off the iPod; `keep` is that iPod's own number of episodes
-- (NULL = the podcast's).
CREATE TABLE IF NOT EXISTS podcast_devices (
  podcast_id int NOT NULL REFERENCES podcasts (id) ON DELETE CASCADE,
  guid text NOT NULL REFERENCES ipod_devices (guid) ON DELETE CASCADE,
  enabled boolean NOT NULL DEFAULT true,
  keep int CHECK (keep BETWEEN 1 AND 100),
  PRIMARY KEY (podcast_id, guid));
-- What each iPod held at its last sync: one row per episode on it, with the
-- position and the played state that iPod itself had. With two iPods carrying
-- one episode this tells "unchanged on this iPod, listened to elsewhere" from
-- "listened to on this iPod".
CREATE TABLE IF NOT EXISTS episode_devices (
  episode_id int NOT NULL REFERENCES episodes (id) ON DELETE CASCADE,
  guid text NOT NULL REFERENCES ipod_devices (guid) ON DELETE CASCADE,
  position_ms int NOT NULL DEFAULT 0,
  played boolean NOT NULL DEFAULT false,
  ipod_dbid text,
  seen_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (episode_id, guid));

-- Login and ownership. Users log in with a password (scrypt hash, see
-- web/app/passwords.py) or through single sign-on (oidc_sub). Playlists and
-- favourites belong to one user each, and so do iPods and the "Add to iPod"
-- queue (users do not see each other's); podcasts stay shared. Playlists and
-- favourites from before logins existed are given to the first admin.
ALTER TABLE users ADD COLUMN IF NOT EXISTS password_hash text;
ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin boolean NOT NULL DEFAULT false;
ALTER TABLE users ADD COLUMN IF NOT EXISTS email text;
ALTER TABLE users ADD COLUMN IF NOT EXISTS oidc_sub text;
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_login timestamptz;
-- A generated "app password" for music apps (Subsonic/OpenSubsonic clients such
-- as Substreamer), encrypted with MD_SECRET_KEY (web/app/subsonic/). NULL = none
-- generated; such a user signs in to those apps with their normal password
-- instead. Never the web login password, which stays a one-way scrypt hash.
ALTER TABLE users ADD COLUMN IF NOT EXISTS subsonic_pw text;
CREATE UNIQUE INDEX IF NOT EXISTS users_oidc_sub ON users (oidc_sub) WHERE oidc_sub IS NOT NULL;
ALTER TABLE playlists ADD COLUMN IF NOT EXISTS user_id int REFERENCES users (id) ON DELETE CASCADE;
ALTER TABLE favorites ADD COLUMN IF NOT EXISTS user_id int REFERENCES users (id) ON DELETE CASCADE;
-- Shown once to each user after their first login (web/static/js/tour.js); NULL = not yet.
ALTER TABLE users ADD COLUMN IF NOT EXISTS tour_done_at timestamptz;
-- A new install starts with one admin, 'admin', without a password: the setup
-- screen in the browser gives it one (or MD_ADMIN_PASSWORD does, web/app/auth.py).
-- Made only while there is no admin at all, so renaming it in setup does not
-- bring a second 'admin' back at the next start. Nobody is promoted here.
INSERT INTO users (name, is_admin) SELECT 'admin', true
  WHERE NOT EXISTS (SELECT 1 FROM users WHERE is_admin)
  ON CONFLICT (name) DO NOTHING;

-- Server settings changed in the app (web/app/settings.py); a value set in .env wins.
-- `setup_done_at` marks that the first-start setup has run.
-- The first time this table is made on an install that is already in use (a user
-- has a password), setup counts as done, the internet lookups stay on as they were
-- and the existing users skip the tour. Only then: this file runs at every start,
-- and a new install that is half-way through its setup must not be marked done.
DO $$
BEGIN
  IF to_regclass('public.settings') IS NULL THEN
    CREATE TABLE settings (
      key text PRIMARY KEY,
      value jsonb NOT NULL,
      updated_at timestamptz NOT NULL DEFAULT now(),
      updated_by int REFERENCES users (id) ON DELETE SET NULL);
    IF EXISTS (SELECT 1 FROM users WHERE password_hash IS NOT NULL) THEN
      INSERT INTO settings (key, value) VALUES
        ('setup_done_at', to_jsonb(now())),
        ('online.lyrics', 'true'), ('online.covers', 'true'), ('online.podcast_search', 'true');
      UPDATE users SET tour_done_at = now() WHERE tour_done_at IS NULL;
    END IF;
  END IF;
END $$;

UPDATE playlists SET user_id = (SELECT id FROM users WHERE is_admin ORDER BY id LIMIT 1) WHERE user_id IS NULL;
ALTER TABLE playlists ALTER COLUMN user_id SET NOT NULL;
CREATE INDEX IF NOT EXISTS playlists_user ON playlists (user_id);

-- A playlist shared to work on together (web/app/playlistshare.py): one row per
-- person in it besides the owner. Only the owner renames, shares or deletes the
-- list; the people in it add, remove and reorder songs, or leave. `ipod` and
-- `devices` are that person's own iPod choice for the list (the owner's stay in
-- playlists.ipod and playlist_devices); devices [] = all of their iPods.
CREATE TABLE IF NOT EXISTS playlist_members (
  playlist_id int NOT NULL REFERENCES playlists (id) ON DELETE CASCADE,
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  ipod boolean NOT NULL DEFAULT false,
  devices text[] NOT NULL DEFAULT '{}',
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (playlist_id, user_id));
CREATE INDEX IF NOT EXISTS playlist_members_user ON playlist_members (user_id);
-- A public playlist (the owner's choice; Subsonic `public`): everyone on the
-- server sees and plays it, but only the owner and the people in
-- playlist_members change it.
ALTER TABLE playlists ADD COLUMN IF NOT EXISTS public boolean NOT NULL DEFAULT false;
-- A smart playlist (web/app/smartlists.py): `rules` says which songs it holds
-- (NULL: an ordinary list). The server fills playlist_items from the rules, so
-- apps, the iPod and sharing see an ordinary list; `rules_at` is when it last did.
ALTER TABLE playlists ADD COLUMN IF NOT EXISTS rules jsonb;
ALTER TABLE playlists ADD COLUMN IF NOT EXISTS rules_at timestamptz;

-- favorites: the (kind, ref) primary key becomes unique per user.
UPDATE favorites SET user_id = (SELECT id FROM users WHERE is_admin ORDER BY id LIMIT 1) WHERE user_id IS NULL;
ALTER TABLE favorites ALTER COLUMN user_id SET NOT NULL;
ALTER TABLE favorites DROP CONSTRAINT IF EXISTS favorites_pkey;
CREATE UNIQUE INDEX IF NOT EXISTS favorites_user_kind_ref ON favorites (user_id, kind, ref);

-- An iPod without an owner stays that way until somebody connects it (web/app/devices.py):
-- "Owner: Nobody" is how a user hands an iPod over, so nothing here re-assigns it.

-- The "Add to iPod" queue: songs waiting to be copied to an iPod. guid NULL =
-- whichever iPod syncs next. Kept here instead of in the browser so a queue
-- made on one computer (or a phone) can be synced from another.
CREATE TABLE IF NOT EXISTS ipod_queue (
  id serial PRIMARY KEY,
  guid text REFERENCES ipod_devices (guid) ON DELETE CASCADE,
  path text NOT NULL,
  title text NOT NULL DEFAULT '',
  artist text NOT NULL DEFAULT '',
  user_id int REFERENCES users (id) ON DELETE SET NULL,
  added_at timestamptz NOT NULL DEFAULT now());
-- The queue is per user (web/app/ipodqueue.py): the same song may wait in two
-- users' queues, so the uniqueness includes the user. Entries of a deleted
-- user have no owner left and are dropped.
DROP INDEX IF EXISTS ipod_queue_device_path;
DELETE FROM ipod_queue WHERE user_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS ipod_queue_user_device_path ON ipod_queue (user_id, coalesce(guid, ''), path);

-- Browser sessions (the cookie holds a random token; only its SHA-256 is stored).
-- Shared by every web worker; expiry is checked on read (web/app/auth.py).
CREATE TABLE IF NOT EXISTS sessions (
  token_hash text PRIMARY KEY,
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_seen timestamptz NOT NULL DEFAULT now(),
  user_agent text);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions (user_id);
-- PKCE state of an OIDC login in progress (one row per started login, minutes old at most).
CREATE TABLE IF NOT EXISTS oidc_states (
  state text PRIMARY KEY,
  verifier text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now());

-- Song ratings (1-5) per user; the star in favorites stays "favourite".
CREATE TABLE IF NOT EXISTS ratings (
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  path text NOT NULL,
  rating smallint NOT NULL CHECK (rating BETWEEN 1 AND 5),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, path));

-- Where library files went when Music Dash moved them (Sort page, web/app/relink.py):
-- old path -> where the file is now. Playlists, favourites, ratings and the
-- iPod queue are re-pointed at move time; this table is for references the
-- server cannot reach, such as the play queue a browser remembers
-- (POST /api/tracks/locate).
CREATE TABLE IF NOT EXISTS path_moves (
  old_path text PRIMARY KEY,
  new_path text NOT NULL,
  moved_at timestamptz NOT NULL DEFAULT now());

-- Music apps (the Subsonic API, web/app/subsonic/). Five small tables:
--   plays        a song played in an app (scrobble) or heard halfway in the web
--                player (web/app/plays.py), per user. Feeds "Most played",
--                "Recently played", Home's "Played lately" and top songs.
--   play_queues  the queue an app saved to carry on from on another device
--                (savePlayQueue): Subsonic ids in order, the current one and
--                how far into it, one queue per user.
--   bookmarks    where a user stopped in a song or podcast episode (Subsonic id).
--   now_playing  what each user's app said it is playing (scrobble with
--                submission=false), shown by getNowPlaying for 15 minutes.
--   lyrics       song lyrics downloaded from LRCLIB (web/app/lyrics.py), keyed
--                by normalised artist + title; found = false remembers a miss.
CREATE TABLE IF NOT EXISTS plays (
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  path text NOT NULL,
  played_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS plays_user_path ON plays (user_id, path);
CREATE INDEX IF NOT EXISTS plays_path ON plays (path);
-- A user's latest plays first ("Played lately", "Recently played"): without it
-- a long history is read in full, 430 ms for 100,000 plays instead of 1 ms.
CREATE INDEX IF NOT EXISTS plays_user_latest ON plays (user_id, played_at DESC);
CREATE TABLE IF NOT EXISTS play_queues (
  user_id int PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  items text[] NOT NULL DEFAULT '{}',
  current text,
  position_ms bigint NOT NULL DEFAULT 0,
  changed_at timestamptz NOT NULL DEFAULT now(),
  changed_by text);
CREATE TABLE IF NOT EXISTS bookmarks (
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  item text NOT NULL,
  position_ms bigint NOT NULL DEFAULT 0,
  comment text,
  created_at timestamptz NOT NULL DEFAULT now(),
  changed_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, item));
CREATE TABLE IF NOT EXISTS now_playing (
  user_id int PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
  item text NOT NULL,
  player text,
  started_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE IF NOT EXISTS lyrics (
  norm_artist text NOT NULL,
  norm_title text NOT NULL,
  plain text,
  synced text,
  source text,
  found boolean NOT NULL,
  fetched_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (norm_artist, norm_title));

-- A library file moved from old_paths[i] to new_paths[i]: re-point everything
-- that names a song by its path, and remember the move. The one place this rule
-- lives; called by the web app when the Sort page moves files (web/app/relink.py)
-- and by the indexer when it finds a file moved by anything else
-- (indexer/indexer/store.py). Runs with the caller's rights.
--   path_moves      remember where each file went (an earlier move that ended
--                   at the old path now ends at the new one)
--   playlist_items  same position, new path
--   favorites       copied to the new path, old row dropped (the web role may
--                   not UPDATE them)
--   ratings, ipod_queue  moved, unless the new path already has one
--   plays        moved (a play history follows its song)
CREATE OR REPLACE FUNCTION md_relink(old_paths text[], new_paths text[]) RETURNS void
LANGUAGE sql AS $$
  INSERT INTO path_moves (old_path, new_path) SELECT m.old, m.new FROM unnest(old_paths, new_paths) AS m(old, new)
  ON CONFLICT (old_path) DO UPDATE SET new_path = excluded.new_path, moved_at = now();
  UPDATE path_moves p SET new_path = m.new FROM unnest(old_paths, new_paths) AS m(old, new) WHERE p.new_path = m.old;
  DELETE FROM path_moves WHERE old_path = new_path;
  UPDATE playlist_items i SET ref = m.new FROM unnest(old_paths, new_paths) AS m(old, new) WHERE i.ref = m.old;
  INSERT INTO favorites (user_id, kind, ref, norm_artist, norm_title, created_at)
  SELECT f.user_id, f.kind, m.new, f.norm_artist, f.norm_title, f.created_at
  FROM favorites f JOIN unnest(old_paths, new_paths) AS m(old, new) ON f.ref = m.old WHERE f.kind = 'track'
  ON CONFLICT DO NOTHING;
  DELETE FROM favorites f USING unnest(old_paths, new_paths) AS m(old, new) WHERE f.kind = 'track' AND f.ref = m.old;
  UPDATE ratings r SET path = m.new FROM unnest(old_paths, new_paths) AS m(old, new) WHERE r.path = m.old
  AND NOT EXISTS (SELECT 1 FROM ratings x WHERE x.user_id = r.user_id AND x.path = m.new);
  DELETE FROM ratings r USING unnest(old_paths, new_paths) AS m(old, new) WHERE r.path = m.old;
  UPDATE ipod_queue q SET path = m.new FROM unnest(old_paths, new_paths) AS m(old, new) WHERE q.path = m.old
  AND NOT EXISTS (SELECT 1 FROM ipod_queue x WHERE x.user_id IS NOT DISTINCT FROM q.user_id
  AND x.guid IS NOT DISTINCT FROM q.guid AND x.path = m.new);
  DELETE FROM ipod_queue q USING unnest(old_paths, new_paths) AS m(old, new) WHERE q.path = m.old;
  UPDATE plays p SET path = m.new FROM unnest(old_paths, new_paths) AS m(old, new) WHERE p.path = m.old;
$$;

-- Podcasts per user (web/app/podcasts.py). The feed and its episodes (podcasts,
-- episodes) and the downloaded files are shared: a feed is read and each file
-- downloaded once, however many people follow it. Who follows it, with which
-- Keep, direction and auto-sync, is one row per user in podcast_subscriptions;
-- what each person has heard (played, position, on their iPod) is one row per
-- user and episode in episode_states (no row: not started). A user sees only
-- the podcasts they follow; when the last follower leaves, the podcast and its
-- files go. The old shared columns (podcasts.keep ... settings_at,
-- episodes.position_ms ... web_at) are no longer read or written since schema
-- version 4; they stay so that an older version still finds them.
CREATE TABLE IF NOT EXISTS podcast_subscriptions (
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  podcast_id int NOT NULL REFERENCES podcasts (id) ON DELETE CASCADE,
  keep int NOT NULL DEFAULT 3 CHECK (keep BETWEEN 1 AND 100),
  auto_sync boolean NOT NULL DEFAULT true,
  direction text NOT NULL DEFAULT 'newest',
  start_episode_id int REFERENCES episodes (id) ON DELETE SET NULL,
  settings_at timestamptz,
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, podcast_id));
CREATE INDEX IF NOT EXISTS podcast_subscriptions_podcast ON podcast_subscriptions (podcast_id);
CREATE TABLE IF NOT EXISTS episode_states (
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  episode_id int NOT NULL REFERENCES episodes (id) ON DELETE CASCADE,
  position_ms int NOT NULL DEFAULT 0,
  played boolean NOT NULL DEFAULT false,
  play_count int NOT NULL DEFAULT 0,
  on_ipod boolean NOT NULL DEFAULT false,
  ipod_dbid text,
  state_at timestamptz,    -- when an iPod last reported it
  web_at timestamptz,      -- when the web player or a music app last saved it
  PRIMARY KEY (user_id, episode_id));
CREATE INDEX IF NOT EXISTS episode_states_episode ON episode_states (episode_id);
-- Once, on the way to version 4: the podcasts and the listening state that were
-- shared until now go to every admin account.
-- (schema_version is added here too: a database from before it has no such column yet.)
ALTER TABLE index_status ADD COLUMN IF NOT EXISTS schema_version int NOT NULL DEFAULT 0;
INSERT INTO podcast_subscriptions (user_id, podcast_id, keep, auto_sync, direction, start_episode_id, settings_at, added_at)
  SELECT u.id, p.id, least(greatest(p.keep, 1), 100), p.auto_sync, p.direction,
         (SELECT e.id FROM episodes e WHERE e.id = p.start_episode_id AND e.podcast_id = p.id), p.settings_at, p.added_at
  FROM podcasts p CROSS JOIN users u
  WHERE u.is_admin AND (SELECT schema_version FROM index_status WHERE id = 1) < 4
  ON CONFLICT DO NOTHING;
INSERT INTO episode_states (user_id, episode_id, position_ms, played, play_count, on_ipod, ipod_dbid, state_at, web_at)
  SELECT u.id, e.id, e.position_ms, e.played, e.play_count, e.on_ipod, e.ipod_dbid, e.state_at, e.web_at
  FROM episodes e CROSS JOIN users u
  WHERE u.is_admin AND (SELECT schema_version FROM index_status WHERE id = 1) < 4
    AND (e.played OR e.position_ms > 0 OR e.play_count > 0 OR e.on_ipod OR e.state_at IS NOT NULL OR e.web_at IS NOT NULL)
  ON CONFLICT DO NOTHING;

-- Wrong passwords per user name (lower case), from the web login and music apps
-- (web/app/auth.py: locked_out). In the database, so both web workers count
-- together and a restart does not reset the count. Rows older than the window
-- are deleted as new ones come in.
CREATE TABLE IF NOT EXISTS login_failures (
  name text NOT NULL,
  at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS login_failures_name ON login_failures (name, at);
CREATE INDEX IF NOT EXISTS login_failures_at ON login_failures (at);

-- Earlier app passwords (encrypted like users.subsonic_pw), the last few per user
-- for a while after they were replaced or removed. A music app that still signs
-- in with one is told to use the new password and listed on the profile page,
-- and its tries do not count towards the login lock (subsonic/credentials.py).
CREATE TABLE IF NOT EXISTS app_password_history (
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  secret text NOT NULL,
  replaced_at timestamptz NOT NULL DEFAULT now());
CREATE INDEX IF NOT EXISTS app_password_history_user ON app_password_history (user_id, replaced_at);
-- The music apps (`c` of the request) that signed in with such an old password.
CREATE TABLE IF NOT EXISTS stale_app_logins (
  user_id int NOT NULL REFERENCES users (id) ON DELETE CASCADE,
  client text NOT NULL,
  first_at timestamptz NOT NULL DEFAULT now(),
  last_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, client));

-- Fast search and browse (web/app/search.py).
--   md_search_text  the text free-text search looks in: artist, title, album,
--                   artist folder and file name, lower case, joined by chr(1) so a
--                   word never matches across two of them. A trigram index on it
--                   answers "contains this word" without reading every track.
--                   If the body ever changes, the index must be rebuilt
--                   (REINDEX INDEX tracks_search_trgm), or it gives wrong answers.
--   tracks_newest   "newest first" (the default browse order, and sort by Added)
--                   read from an index; its order must match the ORDER BY exactly
--                   (TIEBREAK in web/app/search.py: names with letters first).
--   tracks_by_folder songs by artist folder, album folder, age and path: the order
--                   music apps page through (search3, web/app/subsonic/search.py),
--                   so a deep page does not sort the whole library first.
--   tracks_*_prefix title, artist and artist folder in lower case: the songs that
--                   start with the search text (relevance order in web/app/search.py,
--                   _relevance_hits). text_pattern_ops, so LIKE 'abc%' can use them.
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE OR REPLACE FUNCTION md_search_text(artist text, title text, album text, folder_artist text, filename text)
RETURNS text LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT lower(coalesce(artist, '') || chr(1) || coalesce(title, '') || chr(1) || coalesce(album, '')
               || chr(1) || coalesce(folder_artist, '') || chr(1) || coalesce(filename, ''))
$$;
CREATE INDEX IF NOT EXISTS tracks_search_trgm ON tracks
  USING gin (md_search_text(artist, title, album, folder_artist, filename) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS tracks_newest ON tracks (mtime DESC NULLS LAST,
  (folder_artist !~ '^[[:alpha:]]'), lower(folder_artist), (album_dir !~ '^[[:alpha:]]'), lower(album_dir), path);
CREATE INDEX IF NOT EXISTS tracks_by_folder ON tracks ((folder_artist !~ '^[[:alpha:]]'), lower(folder_artist),
  (album_dir !~ '^[[:alpha:]]'), lower(album_dir), mtime, path);
CREATE INDEX IF NOT EXISTS tracks_title_prefix ON tracks (lower(title) text_pattern_ops);
CREATE INDEX IF NOT EXISTS tracks_artist_prefix ON tracks (lower(artist) text_pattern_ops);
CREATE INDEX IF NOT EXISTS tracks_folder_prefix ON tracks (lower(folder_artist) text_pattern_ops);

-- Schema version: the web site waits at start until the database has at least
-- the version it was built for (SCHEMA_VERSION in web/app/db.py), so after an
-- upgrade it does not run before the indexer has applied this file. Bump both
-- together when a change here is one the web site needs.
ALTER TABLE index_status ADD COLUMN IF NOT EXISTS schema_version int NOT NULL DEFAULT 0;
UPDATE index_status SET schema_version = 7 WHERE id = 1 AND schema_version < 7;

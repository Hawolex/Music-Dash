-- Read-only role for the web app.
--
-- Expects two session settings, set by the caller before running this file:
--   md.web_role      role name (e.g. musicweb_ro)
--   md.console_role  the SQL console's role (e.g. musicweb_console)
--   md.web_password  their password
-- (the indexer sets them with set_config(); the password never appears in this
-- file or in the SQL text.)
--
-- Idempotent: creates the role if missing, (re)sets the password and re-applies
-- exactly the grants the app needs. Run after schema.sql.
DO $$
DECLARE
  r  text := current_setting('md.web_role');
  pw text := current_setting('md.web_password');
  db text := current_database();
BEGIN
  IF coalesce(pw, '') = '' THEN
    RAISE EXCEPTION 'web role password is empty (set WEB_DB_PASSWORD)';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
    EXECUTE format('CREATE ROLE %I LOGIN', r);
  END IF;
  EXECUTE format('ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT '
                 'NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 30 PASSWORD %L', r, pw);
  EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', r);
  EXECUTE format('ALTER ROLE %I SET statement_timeout = %L', r, '15s');
  EXECUTE format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L', r, '30s');

  -- Nothing by default, then exactly what the app needs.
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM %I', db, r);
  EXECUTE format('REVOKE CREATE, TEMPORARY ON DATABASE %I FROM PUBLIC', db);
  REVOKE CREATE ON SCHEMA public FROM PUBLIC;
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', r);
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', db, r);
  EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', r);
  EXECUTE format('GRANT SELECT ON tracks, duplicates, versions, dupe_candidates, artists, index_status TO %I', r);
  -- iPod model lookup (db/sql/ipod_models.sql): read only.
  EXECUTE format('GRANT SELECT ON ipod_generations, ipod_models, ipod_serials TO %I', r);
  -- Stars. Writes need an explicit READ WRITE transaction because the role
  -- defaults to read-only.
  EXECUTE format('GRANT SELECT, INSERT, DELETE ON favorites TO %I', r);
  -- Song ratings (1-5), per user.
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON ratings TO %I', r);
  -- Import page bookkeeping (which folders were imported).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON imports TO %I', r);
  -- Import page: folders the user skipped (hidden from New, files left alone).
  EXECUTE format('GRANT SELECT, INSERT, DELETE ON import_skips TO %I', r);
  -- Playlists (and the sequence behind playlists.id, for new lists).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON playlists, playlist_items, playlist_members TO %I', r);
  EXECUTE format('GRANT USAGE ON SEQUENCE playlists_id_seq TO %I', r);
  -- Podcasts: subscriptions, episodes and their iPod state (+ sequences for new rows).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON podcasts, episodes TO %I', r);
  EXECUTE format('GRANT USAGE ON SEQUENCE podcasts_id_seq, episodes_id_seq TO %I', r);
  -- Wrong passwords per name (the login throttle in web/app/auth.py).
  EXECUTE format('GRANT SELECT, INSERT, DELETE ON login_failures TO %I', r);
  EXECUTE format('GRANT SELECT, INSERT, DELETE ON app_password_history TO %I', r);
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON stale_app_logins TO %I', r);
  -- Podcasts per user: who follows which podcast with which settings, and what each has heard.
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON podcast_subscriptions, episode_states TO %I', r);
  -- Users and their iPods (device names by FireWire GUID), playlist -> device targeting.
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON users, ipod_devices, playlist_devices TO %I', r);
  EXECUTE format('GRANT USAGE ON SEQUENCE users_id_seq TO %I', r);
  -- Podcasts per iPod: a podcast's rule for one iPod, and what each iPod held at its last sync.
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON podcast_devices, episode_devices TO %I', r);
  -- The "Add to iPod" queue (web/app/ipodqueue.py).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON ipod_queue TO %I', r);
  EXECUTE format('GRANT USAGE ON SEQUENCE ipod_queue_id_seq TO %I', r);
  -- Where moved library files went (web/app/relink.py).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON path_moves TO %I', r);
  -- Login: browser sessions and OIDC logins in progress (web/app/auth.py, oidc.py).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO %I', r);
  EXECUTE format('GRANT SELECT, INSERT, DELETE ON oidc_states TO %I', r);
  -- Music apps: plays (scrobbles; UPDATE for md_relink), saved queues, bookmarks,
  -- what is playing now, and the downloaded lyrics cache (web/app/subsonic/, web/app/lyrics.py).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON plays, play_queues, bookmarks, now_playing, lyrics TO %I', r);
  -- ... and the "Sync now" request flag (that one column only).
  EXECUTE format('GRANT UPDATE (sync_requested_at) ON index_status TO %I', r);
  -- Server settings and the setup flag (web/app/settings.py).
  EXECUTE format('GRANT SELECT, INSERT, UPDATE ON settings TO %I', r);
END
$$;
-- The SQL console's role (web/app/sqlconsole.py). It logs in with the web
-- role's password but owns nothing and is a member of no role, so a console
-- query cannot switch to the web role: it sees the music catalogue only, never
-- users, sessions, passwords, plays or playlists.
DO $$
DECLARE
  r  text := current_setting('md.console_role');
  pw text := current_setting('md.web_password');
  db text := current_database();
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
    EXECUTE format('CREATE ROLE %I LOGIN', r);
  END IF;
  EXECUTE format('ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT '
                 'NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5 PASSWORD %L', r, pw);
  EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', r);
  EXECUTE format('ALTER ROLE %I SET statement_timeout = %L', r, '15s');
  EXECUTE format('ALTER ROLE %I SET idle_in_transaction_session_timeout = %L', r, '30s');
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM %I', db, r);
  EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', r);
  EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', r);
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', db, r);
  EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', r);
  EXECUTE format('GRANT SELECT ON tracks, duplicates, versions, dupe_candidates, artists, index_status TO %I', r);
  EXECUTE format('GRANT SELECT ON ipod_generations, ipod_models, ipod_serials TO %I', r);
END
$$;
-- Forget the password for the rest of this session.
RESET md.web_password;

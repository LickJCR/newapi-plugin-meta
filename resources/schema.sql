-- Run with psql as the database owner in the New API PostgreSQL database.
-- No changes to public tables. Reapplying this migration preserves all data.
\set ON_ERROR_STOP on
BEGIN;
DO $init$ BEGIN
 IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='meta_resources_app') THEN
    CREATE ROLE meta_resources_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
 ELSIF NOT EXISTS (SELECT FROM pg_namespace WHERE nspname='meta_resources')
       OR EXISTS (SELECT FROM pg_roles WHERE rolname='meta_resources_app'
                    AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls)) THEN
    RAISE EXCEPTION 'Reserved role already exists or has unsafe privileges';
 END IF;
END $init$;
CREATE SCHEMA IF NOT EXISTS meta_resources;
REVOKE ALL ON SCHEMA meta_resources FROM PUBLIC;
GRANT USAGE ON SCHEMA meta_resources TO meta_resources_app;
CREATE TABLE IF NOT EXISTS meta_resources.files (
 seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 id text UNIQUE NOT NULL CHECK (id ~ '^file-[0-9]{20,42}$'),
 owner_id bigint NOT NULL,
 filename text NOT NULL, mime text NOT NULL,
 created_at bigint NOT NULL, expires_at bigint,
 content bytea NOT NULL, bytes integer GENERATED ALWAYS AS (octet_length(content)) STORED
);
CREATE INDEX IF NOT EXISTS files_owner_seq ON meta_resources.files(owner_id, seq);
CREATE INDEX IF NOT EXISTS files_expiry ON meta_resources.files(expires_at) WHERE expires_at IS NOT NULL;
-- A project has no implicit members or resources. Only an operator grants access.
CREATE TABLE IF NOT EXISTS meta_resources.members (
 project text NOT NULL CHECK(project ~ '^[a-zA-Z0-9_-]{1,64}$'),
 user_id bigint NOT NULL, can_reuse boolean NOT NULL DEFAULT false,
 PRIMARY KEY(project,user_id)
);
CREATE TABLE IF NOT EXISTS meta_resources.shares (
 project text NOT NULL, owner_id bigint NOT NULL, resource text NOT NULL,
 PRIMARY KEY(project,resource),
 FOREIGN KEY(project,owner_id) REFERENCES meta_resources.members(project,user_id) ON DELETE CASCADE
);
CREATE OR REPLACE FUNCTION meta_resources.principal(fingerprint bytea)
RETURNS bigint LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog AS $auth$
 SELECT t.user_id::bigint FROM public.tokens t JOIN public.users u ON t.user_id=u.id
 WHERE sha256(convert_to(t.key,'UTF8'))=fingerprint AND t.deleted_at IS NULL
 AND u.deleted_at IS NULL AND t.status=1 AND u.status=1
 AND (t.expired_time=-1 OR t.expired_time>extract(epoch FROM now()))
 AND (t.unlimited_quota OR t.remain_quota>0)
 AND (NOT t.model_limits_enabled OR 'muse-video-2.0'=ANY(string_to_array(t.model_limits,',')))
$auth$;
-- Limit the database projection to public job IDs, lifecycle and two hostnames.
-- Never select a channel key, prompt, raw task payload, user token or signed URL.
CREATE OR REPLACE VIEW meta_resources.video WITH (security_barrier=true) AS
 SELECT t.id AS seq, t.task_id AS id, t.user_id AS owner_id, t.created_at,
        t.status, t.channel_id,
        (nullif(c.settings,'')::jsonb->'plugin_config'->>'primary_domain') AS primary_domain,
        (nullif(c.settings,'')::jsonb->'plugin_config'->>'compat_domain') AS compat_domain
 FROM public.tasks t JOIN public.channels c ON t.channel_id=c.id
 WHERE c.type=61 AND nullif(c.setting,'')::jsonb->>'task_plugin_key'='meta-muse-video'
 AND t.platform='meta-muse-video' AND t.action IN
 ('text_to_video','video_edit','image_to_video','video_extension','audio_to_video');
REVOKE ALL ON ALL TABLES IN SCHEMA meta_resources FROM PUBLIC;
REVOKE ALL ON FUNCTION meta_resources.principal(bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION meta_resources.principal(bytea) TO meta_resources_app;
GRANT SELECT ON meta_resources.video, meta_resources.members, meta_resources.shares TO meta_resources_app;
GRANT SELECT,INSERT,DELETE ON meta_resources.files TO meta_resources_app;
DO $check$ BEGIN
 IF has_table_privilege('meta_resources_app','public.tokens','SELECT')
 OR has_table_privilege('meta_resources_app','public.channels','SELECT')
 OR has_table_privilege('meta_resources_app','public.tasks','SELECT')
 OR has_table_privilege('meta_resources_app','public.users','SELECT') THEN
    RAISE EXCEPTION 'Restricted role unexpectedly has access to private tables';
 END IF;
END $check$;
COMMIT;

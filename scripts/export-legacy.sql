-- Only the three private 2.2 tables. Can be run against a restored offline copy.
-- psql -XqAt -v ON_ERROR_STOP=1 -f scripts/export-legacy.sql
\set ON_ERROR_STOP on
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SELECT json_build_object('kind','meta-resources-2.2','files',count(*),'bytes',coalesce(sum(bytes),0),
 'members',(select count(*) from meta_resources.members),'shares',(select count(*) from meta_resources.shares))
 FROM meta_resources.files;
SELECT json_build_object('kind','file','seq',seq,'id',id,'owner',owner_id,'name',filename,'mime',mime,
 'created',created_at,'expires',expires_at,'bytes',bytes,'sha256',encode(sha256(content),'hex'),
 'content',replace(encode(content,'base64'),E'\n','')) FROM meta_resources.files ORDER BY seq;
SELECT json_build_object('kind','member','project',project,'owner',user_id,'reuse',can_reuse)
 FROM meta_resources.members ORDER BY project,user_id;
SELECT json_build_object('kind','share','project',project,'owner',owner_id,'id',resource)
 FROM meta_resources.shares ORDER BY project,resource;
SELECT '{"kind":"end"}';
COMMIT;

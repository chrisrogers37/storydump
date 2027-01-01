-- The Library's page and the media list show the newest photos, and read and sorted
-- every photo of the workspace for it. Its own file, for the reason that the file of
-- `ix_jobs_open_kind` gives.
-- runner:postcondition SELECT count(*) = 1 AND bool_and(i.indisvalid) FROM pg_index i WHERE i.indexrelid = to_regclass('public.ix_media_newest')
-- runner:postcondition SELECT count(*) = 1 FROM pg_indexes WHERE schemaname = 'public' AND indexname = 'ix_media_newest' AND indexdef = 'CREATE INDEX ix_media_newest ON public.media_items USING btree (workspace_id, created_at DESC, id) WHERE (state = ''available''::text)'

SET LOCAL search_path = public, pg_temp;

CREATE INDEX ix_media_newest ON media_items (workspace_id, created_at DESC, id) WHERE state = 'available';

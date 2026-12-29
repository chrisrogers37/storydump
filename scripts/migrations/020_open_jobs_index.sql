-- The clock asks on every tick whether a recurring kind has an open job, and went
-- through every job there is. One table a file: the app's transactions lock
-- several, in more than one order, and a file that kept one table while it waited
-- for the next could deadlock with them.
-- runner:postcondition SELECT count(*) = 1 AND bool_and(i.indisvalid) FROM pg_index i WHERE i.indexrelid = to_regclass('public.ix_jobs_open_kind')
-- runner:postcondition SELECT count(*) = 1 FROM pg_indexes WHERE schemaname = 'public' AND indexname = 'ix_jobs_open_kind' AND indexdef = 'CREATE INDEX ix_jobs_open_kind ON public.jobs USING btree (kind) WHERE (state = ANY (ARRAY[''ready''::text, ''leased''::text]))'

SET LOCAL search_path = public, pg_temp;

CREATE INDEX ix_jobs_open_kind ON jobs (kind) WHERE state IN ('ready', 'leased');

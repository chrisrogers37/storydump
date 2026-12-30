-- Each delivery to a chat first looks for sends that a lost lease left unfinished,
-- and went through every message there is. Its own file, for the reason that the
-- file of `ix_jobs_open_kind` gives.
-- runner:postcondition SELECT count(*) = 1 AND bool_and(i.indisvalid) FROM pg_index i WHERE i.indexrelid = to_regclass('public.ix_outbox_sending')
-- runner:postcondition SELECT count(*) = 1 FROM pg_indexes WHERE schemaname = 'public' AND indexname = 'ix_outbox_sending' AND indexdef = 'CREATE INDEX ix_outbox_sending ON public.channel_outbox USING btree (binding_id) WHERE (state = ''sending''::text)'

SET LOCAL search_path = public, pg_temp;

CREATE INDEX ix_outbox_sending ON channel_outbox (binding_id) WHERE state = 'sending';

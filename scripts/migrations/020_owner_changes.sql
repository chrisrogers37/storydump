-- One immutable preview and one terminal receipt. The existing connection
-- owns its lifetime, including early erasure and fn_owner_read_prune.
-- runner:postcondition SELECT count(*) = 1 FROM pg_class WHERE oid = to_regclass('public.owner_changes') AND relkind = 'r' AND relrowsecurity AND NOT relforcerowsecurity
-- runner:postcondition SELECT string_agg(attname||' '||atttypid::regtype::text||CASE WHEN attnotnull THEN '!' ELSE '?' END,',' ORDER BY attnum) = 'id uuid!,connection_id uuid!,user_id uuid!,workspace_id uuid!,generation bigint!,operation text!,params jsonb!,proposal jsonb!,confirmation text!,created_at timestamp with time zone!,expires_at timestamp with time zone!,state text!,decided_at timestamp with time zone?,decided_via text?,review_ref text?' FROM pg_attribute WHERE attrelid = 'public.owner_changes'::regclass AND attnum > 0 AND NOT attisdropped
-- runner:postcondition SELECT count(*) = 1 FROM pg_constraint WHERE conrelid = 'public.owner_changes'::regclass AND contype = 'p' AND conkey = '{1}'::smallint[] AND convalidated
-- runner:postcondition SELECT count(*) = 1 FROM pg_index WHERE indexrelid = to_regclass('public.ix_owner_changes_latest') AND indrelid = 'public.owner_changes'::regclass AND indisvalid AND indkey::text = '2 10 1' AND indpred IS NULL
-- runner:postcondition SELECT count(*) = 1 FROM pg_constraint WHERE conrelid = 'public.owner_changes'::regclass AND contype = 'f' AND convalidated AND confdeltype = 'c' AND conkey = '{2,3,4}'::smallint[] AND confrelid = 'public.owner_read_connections'::regclass AND confkey = '{1,2,3}'::smallint[]
-- runner:postcondition SELECT count(*) = 2 FROM pg_constraint WHERE conrelid = 'public.owner_changes'::regclass AND contype = 'c' AND convalidated AND conname IN ('ck_owner_change_review','ck_owner_change_decision')
-- runner:postcondition SELECT count(*) = 2 AND bool_and(roles = ARRAY['svc_ingress']::name[] AND ((policyname = 'p_owner_change_bound' AND permissive = 'PERMISSIVE' AND cmd = 'ALL' AND qual LIKE '%app.actor_user_id%app.tenant_id%app.owner_connection_id%' AND with_check IS NULL) OR (policyname = 'p_owner_change_decide' AND permissive = 'RESTRICTIVE' AND cmd = 'UPDATE' AND qual = '(state = ''pending''::text)' AND with_check = '(state <> ''pending''::text)'))) FROM pg_policies WHERE schemaname = 'public' AND tablename = 'owner_changes'
-- runner:postcondition SELECT count(*) = 1 AND bool_and(g.grantee = 'svc_ingress'::regrole AND g.privilege_type = 'SELECT' AND NOT g.is_grantable) FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) g WHERE c.oid = 'public.owner_changes'::regclass AND g.grantee <> c.relowner
-- runner:postcondition SELECT count(*) = 13 AND bool_and(g.grantee = 'svc_ingress'::regrole AND NOT g.is_grantable AND ((g.privilege_type = 'INSERT' AND a.attname IN ('connection_id','user_id','workspace_id','generation','operation','params','proposal','confirmation','expires_at')) OR (g.privilege_type = 'UPDATE' AND a.attname IN ('state','decided_at','decided_via','review_ref')))) FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) g WHERE a.attrelid = 'public.owner_changes'::regclass AND a.attnum > 0 AND g.grantee <> (SELECT relowner FROM pg_class WHERE oid=a.attrelid)

SET LOCAL search_path = public, pg_temp;

CREATE TABLE owner_changes (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    connection_id UUID NOT NULL,
    user_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    generation BIGINT NOT NULL,
    operation TEXT NOT NULL,
    params JSONB NOT NULL,
    proposal JSONB NOT NULL,
    confirmation TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT statement_timestamp() NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    state TEXT DEFAULT 'pending' NOT NULL,
    decided_at TIMESTAMP WITH TIME ZONE,
    decided_via TEXT,
    review_ref TEXT,
    PRIMARY KEY (id),
    FOREIGN KEY(connection_id, user_id, workspace_id) REFERENCES owner_read_connections (id, user_id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT ck_owner_change_review CHECK (
        generation > 0 AND operation IN ('preview_settings','preview_reschedule','preview_publish','preview_plan','preview_story','preview_item','preview_source','preview_workspace','preview_mix','preview_team','preview_destination')
        AND confirmation IN ('browser','chat')
        AND expires_at > created_at AND expires_at <= created_at + interval '10 minutes'
    ),
    CONSTRAINT ck_owner_change_decision CHECK (
        ((state='verified' AND operation='preview_publish') = (review_ref IS NOT NULL))
        AND (review_ref IS NULL OR review_ref ~ '^[a-f0-9]{64}$') AND (
        (state = 'pending' AND decided_at IS NULL AND decided_via IS NULL)
        OR (state IN ('verified','declined','stale','refused','expired')
            AND decided_at IS NOT NULL AND decided_via IS NOT NULL
            AND decided_via IN ('browser','chat')
            AND (state <> 'verified' OR (decided_at < expires_at
                 AND (decided_via = 'browser' OR confirmation = 'chat')))))
    )
);

CREATE INDEX ix_owner_changes_latest ON owner_changes (connection_id, created_at DESC, id DESC);

ALTER TABLE public.owner_changes ENABLE ROW LEVEL SECURITY;

CREATE POLICY p_owner_change_bound ON public.owner_changes TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid
    AND workspace_id = nullif(current_setting('app.tenant_id', true), '')::uuid
    AND connection_id = nullif(current_setting('app.owner_connection_id', true), '')::uuid
);

CREATE POLICY p_owner_change_decide ON public.owner_changes AS RESTRICTIVE
    FOR UPDATE TO svc_ingress USING (state = 'pending') WITH CHECK (state <> 'pending');

GRANT SELECT, INSERT (connection_id, user_id, workspace_id, generation, operation,
    params, proposal, confirmation, expires_at), UPDATE (state, decided_at, decided_via, review_ref)
    ON public.owner_changes TO svc_ingress;

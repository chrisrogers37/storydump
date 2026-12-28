-- Issuer storage and the personal stop ledger. Probe the three relations
-- first, so adoption can report this file pending with no new objects.
-- runner:postcondition SELECT count(*) = 3 FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relname IN ('owner_read_exchanges','owner_read_refreshes','owner_read_retirements') AND relkind = 'r'
-- runner:postcondition SELECT count(*) = 3 FROM pg_class WHERE oid IN ('public.owner_read_exchanges'::regclass,'public.owner_read_refreshes'::regclass,'public.owner_read_retirements'::regclass) AND relrowsecurity AND NOT relforcerowsecurity
-- Check the ordered columns, types and nullability. A missing timestamp can
-- represent a pending decision, an unused refresh or a logout without a stop receipt.
-- runner:postcondition SELECT count(*) = 3 AND bool_and((relation,columns) IN (('owner_read_exchanges','connection_id uuid!,user_id uuid!,workspace_id uuid!,issuer text!,redirect_uri text!,state_hash text!,code_challenge text!,decided_at timestamp with time zone?,code_hash text?,code_until timestamp with time zone?,consumed_at timestamp with time zone?'),('owner_read_refreshes','digest text!,connection_id uuid!,user_id uuid!,workspace_id uuid!,generation bigint!,expires_at timestamp with time zone!,used_at timestamp with time zone?'),('owner_read_retirements','user_id uuid!,epoch bigint!,retired_at timestamp with time zone!,operation_id text?'))) FROM (SELECT c.relname AS relation, string_agg(a.attname||' '||a.atttypid::regtype::text||CASE WHEN a.attnotnull THEN '!' ELSE '?' END,',' ORDER BY a.attnum) AS columns FROM pg_class c JOIN pg_attribute a ON a.attrelid=c.oid WHERE c.relnamespace='public'::regnamespace AND c.relname IN ('owner_read_exchanges','owner_read_refreshes','owner_read_retirements') AND a.attnum>0 AND NOT a.attisdropped GROUP BY c.relname) shape
-- runner:postcondition SELECT count(*) = 1 FROM pg_attrdef d JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum WHERE d.adrelid = 'public.owner_read_retirements'::regclass AND a.attname = 'retired_at' AND a.attnotnull AND pg_get_expr(d.adbin,d.adrelid) = 'clock_timestamp()'
-- runner:postcondition SELECT count(*) = 6 FROM pg_constraint WHERE convalidated AND (conrelid,pg_get_constraintdef(oid)) IN (('public.owner_read_exchanges'::regclass,'PRIMARY KEY (connection_id)'),('public.owner_read_exchanges'::regclass,'UNIQUE (code_hash)'),('public.owner_read_refreshes'::regclass,'PRIMARY KEY (digest)'),('public.owner_read_refreshes'::regclass,'UNIQUE (connection_id, generation)'),('public.owner_read_retirements'::regclass,'PRIMARY KEY (user_id, epoch)'),('public.owner_read_retirements'::regclass,'UNIQUE (user_id, operation_id)'))
-- runner:postcondition SELECT count(*) = 2 FROM pg_constraint WHERE contype = 'f' AND convalidated AND confdeltype = 'c' AND confrelid = 'public.owner_read_connections'::regclass AND confkey = '{1,2,3}'::smallint[] AND (conrelid,conkey) IN (('public.owner_read_exchanges'::regclass,'{1,2,3}'::smallint[]),('public.owner_read_refreshes'::regclass,'{2,3,4}'::smallint[]))
-- runner:postcondition SELECT count(*) = 1 FROM pg_constraint WHERE contype = 'f' AND convalidated AND confdeltype = 'c' AND conrelid = 'public.owner_read_retirements'::regclass AND conkey = '{1}'::smallint[] AND confrelid = 'public.owner_read_people'::regclass AND confkey = '{1}'::smallint[]
-- runner:postcondition SELECT count(*) = 7 AND bool_and(convalidated AND (conrelid,conname,pg_get_constraintdef(oid)) IN (('public.owner_read_exchanges'::regclass,'ck_owner_read_code','CHECK ((code_hash ~ ''^[0-9a-f]{64}$''::text))'),('public.owner_read_exchanges'::regclass,'ck_owner_read_decision','CHECK ((((code_hash IS NULL) AND (code_until IS NULL) AND (consumed_at IS NULL)) OR ((decided_at IS NOT NULL) AND (code_hash IS NOT NULL) AND (code_until IS NOT NULL))))'),('public.owner_read_exchanges'::regclass,'ck_owner_read_s256','CHECK ((code_challenge ~ ''^[A-Za-z0-9_-]{43}$''::text))'),('public.owner_read_exchanges'::regclass,'ck_owner_read_state','CHECK ((state_hash ~ ''^[0-9a-f]{64}$''::text))'),('public.owner_read_refreshes'::regclass,'ck_owner_read_generation','CHECK ((generation > 0))'),('public.owner_read_refreshes'::regclass,'ck_owner_read_refresh','CHECK ((digest ~ ''^[0-9a-f]{64}$''::text))'),('public.owner_read_retirements'::regclass,'ck_owner_read_stop','CHECK (((octet_length(operation_id) >= 1) AND (octet_length(operation_id) <= 100)))'))) FROM pg_constraint WHERE contype = 'c' AND conrelid IN ('public.owner_read_exchanges'::regclass,'public.owner_read_refreshes'::regclass,'public.owner_read_retirements'::regclass)
-- runner:postcondition SELECT count(*) = 1 FROM pg_index WHERE indexrelid = to_regclass('public.uq_owner_read_unused') AND indrelid = 'public.owner_read_refreshes'::regclass AND indisvalid AND indisunique AND indkey::text = '2' AND pg_get_expr(indpred,indrelid) = '(used_at IS NULL)'
-- runner:postcondition SELECT count(*) = 1 FROM pg_index WHERE indexrelid = to_regclass('public.ix_owner_read_retired') AND indrelid = 'public.owner_read_retirements'::regclass AND indisvalid AND indkey::text = '3' AND indpred IS NULL

-- Compare runtime predicates with the existing member and workspace gates.
-- runner:postcondition SELECT count(*) = 2 FROM pg_policies p JOIN pg_policies b ON b.schemaname = p.schemaname AND b.tablename = 'owner_read_connections' AND b.policyname = p.policyname AND b.qual = p.qual WHERE p.schemaname = 'public' AND p.tablename IN ('owner_read_exchanges','owner_read_refreshes') AND p.permissive = 'PERMISSIVE' AND p.policyname = 'p_owner_read_bound' AND p.roles = ARRAY['svc_ingress']::name[] AND p.cmd = 'ALL' AND p.with_check IS NULL
-- runner:postcondition SELECT count(*) = 1 FROM pg_policies p JOIN pg_policies b ON b.schemaname = p.schemaname AND b.tablename = 'owner_read_people' AND b.policyname = p.policyname AND b.qual = p.qual WHERE p.schemaname = 'public' AND p.tablename = 'owner_read_retirements' AND p.permissive = 'PERMISSIVE' AND p.policyname = 'p_owner_read_self' AND p.roles = ARRAY['svc_ingress']::name[] AND p.cmd = 'SELECT'
-- runner:postcondition SELECT count(*) = 2 FROM pg_policies WHERE schemaname = 'public' AND tablename IN ('owner_read_exchanges','owner_read_refreshes') AND permissive = 'PERMISSIVE' AND policyname = 'p_owner_read_lookup' AND roles = ARRAY['svc_membership']::name[] AND cmd = 'SELECT' AND qual = 'true'
-- runner:postcondition SELECT count(*) = 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'owner_read_retirements' AND permissive = 'PERMISSIVE' AND policyname = 'p_owner_read_retire' AND roles = ARRAY['svc_membership']::name[] AND cmd = 'INSERT' AND with_check = 'true'
-- runner:postcondition SELECT count(*) = 3 FROM pg_policies WHERE schemaname = 'public' AND permissive = 'PERMISSIVE' AND policyname = 'p_owner_read_prune' AND roles = ARRAY['svc_maintenance']::name[] AND qual = 'true' AND (tablename,cmd) IN (('owner_read_exchanges','SELECT'),('owner_read_connections','ALL'),('owner_read_retirements','ALL'))
-- runner:postcondition SELECT count(*) = 8 FROM pg_policies WHERE schemaname = 'public' AND tablename IN ('owner_read_exchanges','owner_read_refreshes','owner_read_retirements')

-- Table grants and the columns needed for each lifecycle transition.
-- runner:postcondition SELECT count(*) = 4 AND bool_and(has_table_privilege('svc_ingress',oid,'SELECT')) AND bool_and(has_table_privilege('svc_maintenance',oid,'DELETE') = (relname IN ('owner_read_connections','owner_read_retirements'))) FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relname IN ('owner_read_connections','owner_read_exchanges','owner_read_refreshes','owner_read_retirements')
-- runner:postcondition SELECT count(*) = 6 AND NOT bool_or(g.is_grantable) FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) g WHERE c.relnamespace = 'public'::regnamespace AND c.relname IN ('owner_read_connections','owner_read_exchanges','owner_read_refreshes','owner_read_retirements') AND g.grantee <> c.relowner
-- runner:postcondition SELECT NOT EXISTS (SELECT 1 FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relname IN ('owner_read_connections','owner_read_exchanges','owner_read_refreshes','owner_read_retirements') AND (has_any_column_privilege('svc_worker',oid,'SELECT,INSERT,UPDATE,REFERENCES') OR has_table_privilege('svc_worker',oid,'DELETE,TRUNCATE,TRIGGER')))
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_ingress',attrelid,attnum,'INSERT')) = 'user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes,pending_until' AND string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_ingress',attrelid,attnum,'UPDATE')) = 'scopes,generation,approved_at,revoked_at,expires_at,access_hash,access_until,first_read_at,last_read_at' FROM pg_attribute WHERE attrelid = 'public.owner_read_connections'::regclass AND attnum > 0
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_ingress',attrelid,attnum,'INSERT')) = 'connection_id,user_id,workspace_id,issuer,redirect_uri,state_hash,code_challenge' AND string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_ingress',attrelid,attnum,'UPDATE')) = 'decided_at,code_hash,code_until,consumed_at' FROM pg_attribute WHERE attrelid = 'public.owner_read_exchanges'::regclass AND attnum > 0
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_ingress',attrelid,attnum,'INSERT')) = 'digest,connection_id,user_id,workspace_id,generation,expires_at' AND string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_ingress',attrelid,attnum,'UPDATE')) = 'used_at' FROM pg_attribute WHERE attrelid = 'public.owner_read_refreshes'::regclass AND attnum > 0
-- runner:postcondition SELECT NOT has_any_column_privilege('svc_ingress','public.owner_read_retirements','INSERT,UPDATE')
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_membership',attrelid,attnum,'SELECT')) = 'id,user_id,workspace_id,session_id,client_id,audience,resource,revoked_at,access_hash' AND string_agg(attname,',' ORDER BY attnum) FILTER (WHERE has_column_privilege('svc_membership',attrelid,attnum,'UPDATE')) = 'revoked_at' FROM pg_attribute WHERE attrelid = 'public.owner_read_connections'::regclass AND attnum > 0
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) = 'connection_id,code_hash' FROM pg_attribute WHERE attrelid = 'public.owner_read_exchanges'::regclass AND attnum > 0 AND has_column_privilege('svc_membership',attrelid,attnum,'SELECT')
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) = 'digest,connection_id' FROM pg_attribute WHERE attrelid = 'public.owner_read_refreshes'::regclass AND attnum > 0 AND has_column_privilege('svc_membership',attrelid,attnum,'SELECT')
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) = 'user_id,epoch,operation_id' FROM pg_attribute WHERE attrelid = 'public.owner_read_retirements'::regclass AND attnum > 0 AND has_column_privilege('svc_membership',attrelid,attnum,'INSERT')
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) = 'id,user_id,session_id,epoch,pending_until,revoked_at,expires_at' FROM pg_attribute WHERE attrelid = 'public.owner_read_connections'::regclass AND attnum > 0 AND has_column_privilege('svc_maintenance',attrelid,attnum,'SELECT')
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) = 'connection_id,code_until' FROM pg_attribute WHERE attrelid = 'public.owner_read_exchanges'::regclass AND attnum > 0 AND has_column_privilege('svc_maintenance',attrelid,attnum,'SELECT')
-- runner:postcondition SELECT string_agg(attname,',' ORDER BY attnum) = 'user_id,epoch,retired_at' FROM pg_attribute WHERE attrelid = 'public.owner_read_retirements'::regclass AND attnum > 0 AND has_column_privilege('svc_maintenance',attrelid,attnum,'SELECT')
-- Reject additional column grants beyond the four sets checked above.
-- runner:postcondition SELECT count(*) = 35 + 15 + 9 + 6 AND NOT bool_or(g.is_grantable) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid CROSS JOIN LATERAL aclexplode(a.attacl) g WHERE c.relnamespace = 'public'::regnamespace AND c.relname IN ('owner_read_connections','owner_read_exchanges','owner_read_refreshes','owner_read_retirements') AND g.grantee <> c.relowner

-- Check each signature and result, ownership, search path and the entire
-- execution ACL, including the default PUBLIC grant if a revoke was missed.
-- runner:postcondition SELECT count(*) = 1 FROM pg_proc WHERE oid = to_regprocedure('public.fn_owner_read_exchange_route(text,text,text,text)') AND prosecdef AND proowner = 'svc_membership'::regrole AND pg_get_function_result(oid) = 'TABLE(id uuid, user_id uuid, workspace_id uuid, session_id uuid)'
-- runner:postcondition SELECT count(*) = 1 FROM pg_proc WHERE oid = to_regprocedure('public.trg_owner_read_epoch_retire()') AND prosecdef AND proowner = 'svc_membership'::regrole AND prorettype = 'trigger'::regtype AND provolatile = 'v'
-- runner:postcondition SELECT count(*) = 1 FROM pg_proc WHERE oid = to_regprocedure('public.fn_owner_read_prune()') AND prosecdef AND proowner = 'svc_maintenance'::regrole AND prorettype = 'integer'::regtype AND NOT proretset AND provolatile = 'v'
-- runner:postcondition SELECT count(*) = 2 FROM pg_roles WHERE rolname IN ('svc_maintenance','svc_membership') AND NOT rolcanlogin AND NOT rolsuper AND NOT rolbypassrls
-- runner:postcondition SELECT count(*) = 3 FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ('fn_owner_read_exchange_route','trg_owner_read_epoch_retire','fn_owner_read_prune') AND 'search_path=pg_catalog, public, pg_temp' = ANY(p.proconfig) AND NOT has_function_privilege('svc_worker',p.oid,'EXECUTE') AND has_function_privilege('svc_ingress',p.oid,'EXECUTE') = (p.proname = 'fn_owner_read_exchange_route')
-- runner:postcondition SELECT count(*) = 1 AND bool_and(p.proname = 'fn_owner_read_exchange_route' AND g.grantee = 'svc_ingress'::regrole AND NOT g.is_grantable) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) g WHERE p.pronamespace = 'public'::regnamespace AND p.proname IN ('fn_owner_read_exchange_route','trg_owner_read_epoch_retire','fn_owner_read_prune') AND g.grantee <> p.proowner
-- runner:postcondition SELECT count(*) = 1 AND bool_and(tgname = 'tg_owner_read_epoch_retire' AND tgrelid = 'public.owner_read_people'::regclass AND tgenabled = 'O' AND tgtype = 17 AND tgattr::text = '2' AND tgqual IS NULL) FROM pg_trigger WHERE tgfoid = to_regprocedure('public.trg_owner_read_epoch_retire()') AND NOT tgisinternal

SET LOCAL search_path = public, pg_temp;

-- The preceding change added storage only. Freeze writers before checking for unexpected
-- selections. Their deadlines and prior stops cannot be inferred safely.
LOCK TABLE public.owner_read_people, public.owner_read_connections IN SHARE ROW EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.owner_read_connections) THEN
        RAISE EXCEPTION '018 refuses pre-issuer owner_read_connections';
    END IF;
END $$;

CREATE TABLE public.owner_read_exchanges (
    connection_id UUID NOT NULL,
    user_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    issuer TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    state_hash TEXT NOT NULL,
    code_challenge TEXT NOT NULL,
    decided_at TIMESTAMP WITH TIME ZONE,
    code_hash TEXT,
    code_until TIMESTAMP WITH TIME ZONE,
    consumed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (connection_id),
    FOREIGN KEY (connection_id, user_id, workspace_id)
        REFERENCES public.owner_read_connections (id, user_id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT ck_owner_read_state CHECK (state_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_owner_read_s256 CHECK (code_challenge ~ '^[A-Za-z0-9_-]{43}$'),
    CONSTRAINT ck_owner_read_code CHECK (code_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_owner_read_decision CHECK (
        (code_hash IS NULL AND code_until IS NULL AND consumed_at IS NULL)
        OR (decided_at IS NOT NULL AND code_hash IS NOT NULL AND code_until IS NOT NULL)
    ),
    UNIQUE (code_hash)
);

CREATE TABLE public.owner_read_refreshes (
    digest TEXT NOT NULL,
    connection_id UUID NOT NULL,
    user_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    generation BIGINT NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    used_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (digest),
    FOREIGN KEY (connection_id, user_id, workspace_id)
        REFERENCES public.owner_read_connections (id, user_id, workspace_id) ON DELETE CASCADE,
    CONSTRAINT ck_owner_read_refresh CHECK (digest ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_owner_read_generation CHECK (generation > 0),
    CONSTRAINT uq_owner_read_generation UNIQUE (connection_id, generation)
);

CREATE UNIQUE INDEX uq_owner_read_unused ON public.owner_read_refreshes (connection_id)
    WHERE used_at IS NULL;

CREATE TABLE public.owner_read_retirements (
    user_id UUID NOT NULL,
    epoch BIGINT NOT NULL,
    retired_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    operation_id TEXT,
    PRIMARY KEY (user_id, epoch),
    CONSTRAINT uq_owner_read_stop UNIQUE (user_id, operation_id),
    CONSTRAINT ck_owner_read_stop CHECK (octet_length(operation_id) BETWEEN 1 AND 100),
    FOREIGN KEY (user_id) REFERENCES public.owner_read_people (user_id) ON DELETE CASCADE
);

CREATE INDEX ix_owner_read_retired ON public.owner_read_retirements (retired_at);

-- Route a credential to its tenant transaction. Used refresh digests still
-- resolve so the issuer can recognize reuse and retire the family atomically.
CREATE FUNCTION public.fn_owner_read_exchange_route(text, text, text, text)
RETURNS TABLE (id uuid, user_id uuid, workspace_id uuid, session_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT c.id, c.user_id, c.workspace_id, c.session_id
      FROM public.owner_read_connections c
      JOIN (
          SELECT connection_id FROM public.owner_read_exchanges
           WHERE $1 = 'code' AND code_hash = $2
          UNION ALL
          SELECT connection_id FROM public.owner_read_refreshes
           WHERE $1 = 'refresh' AND digest = $2
      ) credential ON credential.connection_id = c.id
     WHERE c.client_id = $3 AND c.resource = $4 AND c.revoked_at IS NULL
$$;

-- The personal stop and sign-out everywhere both advance the epoch. The
-- latter leaves the transaction-local operation id empty. Failure to record
-- the original termination instant also rolls back the advance.
CREATE FUNCTION public.trg_owner_read_epoch_retire() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF NEW.epoch <> OLD.epoch + 1 THEN
        RAISE EXCEPTION 'Expected one owner read epoch advance' USING ERRCODE = '23514';
    END IF;
    INSERT INTO public.owner_read_retirements (user_id, epoch, operation_id)
    VALUES (OLD.user_id, OLD.epoch, nullif(current_setting('app.owner_stop_id', true), ''));
    RETURN NULL;
END $$;

-- Owner-only maintenance. The caller sets statement_timeout before issuing
-- the SELECT so PostgreSQL arms its timer for the outer statement too.
-- The issuer caps both parent deadlines at the session's absolute
-- maximum. Include sliding expiry, either revocation and the exact epoch.
-- Binding replaces the pending and code clocks with the family deadline.
-- Access expiry alone leaves the family refreshable.
-- A separate DELETE sees which epochs lost their final parent.
CREATE FUNCTION public.fn_owner_read_prune() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp
SET lock_timeout = '1s' SET statement_timeout = '10s' AS $$
DECLARE
    cutoff constant timestamptz := clock_timestamp() - interval '720 hours';
    spent integer := coalesce(nullif(current_setting('app.owner_read_pruned', true), '')::integer, 0);
    parents integer;
    events integer;
BEGIN
    IF spent < 0 OR spent >= 100 THEN
        RETURN 0;
    END IF;

    WITH deadlines AS (
        SELECT c.id, c.revoked_at, c.expires_at, c.pending_until, x.code_until,
               least(s.expires_at, s.revoked_at, r.retired_at) AS stopped_at
          FROM public.owner_read_connections c
          JOIN public.session_tokens s ON s.id = c.session_id
          LEFT JOIN public.owner_read_exchanges x ON x.connection_id = c.id
          LEFT JOIN public.owner_read_retirements r ON r.user_id = c.user_id AND r.epoch = c.epoch
    ), oldest AS (
        SELECT id, stopped_at, code_until FROM deadlines
         ORDER BY least(stopped_at, revoked_at, coalesce(expires_at, least(pending_until, code_until))), id
         LIMIT 100 - spent
    )
    DELETE FROM public.owner_read_connections c USING oldest d
     WHERE c.id = d.id
       AND least(d.stopped_at, c.revoked_at,
                 coalesce(c.expires_at, least(c.pending_until, d.code_until))) <= cutoff;
    GET DIAGNOSTICS parents = ROW_COUNT;

    WITH oldest AS (
        SELECT r.user_id, r.epoch FROM public.owner_read_retirements r
         WHERE r.retired_at <= cutoff
           AND NOT EXISTS (SELECT 1 FROM public.owner_read_connections c
                            WHERE c.user_id = r.user_id AND c.epoch = r.epoch)
         ORDER BY r.retired_at, r.user_id, r.epoch
         LIMIT 100 - spent - parents
    )
    DELETE FROM public.owner_read_retirements r USING oldest d
     WHERE r.user_id = d.user_id AND r.epoch = d.epoch AND r.retired_at <= cutoff
       AND NOT EXISTS (SELECT 1 FROM public.owner_read_connections c
                        WHERE c.user_id = r.user_id AND c.epoch = r.epoch);
    GET DIAGNOSTICS events = ROW_COUNT;

    IF clock_timestamp() > statement_timestamp() + interval '10 seconds' THEN
        RAISE EXCEPTION 'Owner read maintenance exceeded its time limit' USING ERRCODE = '57014';
    END IF;
    PERFORM set_config('app.owner_read_pruned', (spent + parents + events)::text, true);
    RETURN parents + events;
END $$;

CREATE TRIGGER tg_owner_read_epoch_retire AFTER UPDATE OF epoch ON public.owner_read_people
    FOR EACH ROW EXECUTE FUNCTION public.trg_owner_read_epoch_retire();

ALTER TABLE public.owner_read_exchanges ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.owner_read_refreshes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.owner_read_retirements ENABLE ROW LEVEL SECURITY;

CREATE POLICY p_owner_read_bound ON public.owner_read_exchanges TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid
    AND workspace_id = nullif(current_setting('app.tenant_id', true), '')::uuid
);

CREATE POLICY p_owner_read_bound ON public.owner_read_refreshes TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid
    AND workspace_id = nullif(current_setting('app.tenant_id', true), '')::uuid
);

CREATE POLICY p_owner_read_self ON public.owner_read_retirements FOR SELECT TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid
);

CREATE POLICY p_owner_read_lookup ON public.owner_read_exchanges FOR SELECT TO svc_membership USING (true);
CREATE POLICY p_owner_read_lookup ON public.owner_read_refreshes FOR SELECT TO svc_membership USING (true);
CREATE POLICY p_owner_read_retire ON public.owner_read_retirements FOR INSERT TO svc_membership WITH CHECK (true);

CREATE POLICY p_owner_read_prune ON public.owner_read_connections TO svc_maintenance USING (true);
CREATE POLICY p_owner_read_prune ON public.owner_read_retirements TO svc_maintenance USING (true);
CREATE POLICY p_owner_read_prune ON public.owner_read_exchanges FOR SELECT TO svc_maintenance USING (true);

GRANT CREATE ON SCHEMA public TO svc_membership, svc_maintenance;
ALTER FUNCTION public.fn_owner_read_exchange_route(text, text, text, text) OWNER TO svc_membership;
ALTER FUNCTION public.trg_owner_read_epoch_retire() OWNER TO svc_membership;
ALTER FUNCTION public.fn_owner_read_prune() OWNER TO svc_maintenance;
REVOKE CREATE ON SCHEMA public FROM svc_membership, svc_maintenance;

GRANT INSERT (pending_until) ON public.owner_read_connections TO svc_ingress;
GRANT SELECT, INSERT (connection_id, user_id, workspace_id, issuer, redirect_uri, state_hash, code_challenge),
    UPDATE (decided_at, code_hash, code_until, consumed_at) ON public.owner_read_exchanges TO svc_ingress;
GRANT SELECT, INSERT (digest, connection_id, user_id, workspace_id, generation, expires_at),
    UPDATE (used_at) ON public.owner_read_refreshes TO svc_ingress;
GRANT SELECT ON public.owner_read_retirements TO svc_ingress;

GRANT SELECT (client_id) ON public.owner_read_connections TO svc_membership;
GRANT SELECT (connection_id, code_hash) ON public.owner_read_exchanges TO svc_membership;
GRANT SELECT (connection_id, digest) ON public.owner_read_refreshes TO svc_membership;
GRANT INSERT (user_id, epoch, operation_id) ON public.owner_read_retirements TO svc_membership;

GRANT SELECT (id, user_id, session_id, epoch, pending_until, expires_at, revoked_at), DELETE
    ON public.owner_read_connections TO svc_maintenance;
GRANT SELECT (user_id, epoch, retired_at), DELETE ON public.owner_read_retirements TO svc_maintenance;
GRANT SELECT (connection_id, code_until) ON public.owner_read_exchanges TO svc_maintenance;

REVOKE ALL ON FUNCTION public.fn_owner_read_exchange_route(text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.fn_owner_read_exchange_route(text, text, text, text) TO svc_ingress;
REVOKE ALL ON FUNCTION public.trg_owner_read_epoch_retire() FROM PUBLIC;
REVOKE ALL ON FUNCTION public.fn_owner_read_prune() FROM PUBLIC;

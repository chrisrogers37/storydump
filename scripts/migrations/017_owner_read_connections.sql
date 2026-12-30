-- Additive storage only. No connections, credentials or backfill.
-- runner:postcondition SELECT count(*) = 4 FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relname IN ('owner_read_people','owner_read_connections','owner_read_calls','owner_read_issued') AND relkind = 'r' AND relrowsecurity
-- runner:postcondition SELECT count(*) = 5 FROM pg_policies WHERE schemaname = 'public' AND (tablename, policyname) IN (('owner_read_people','p_owner_read_self'),('owner_read_connections','p_owner_read_bound'),('owner_read_connections','p_owner_read_internal'),('owner_read_calls','p_owner_read_bound'),('owner_read_issued','p_owner_read_reserve'))
-- runner:postcondition SELECT count(*) = 2 FROM pg_proc p WHERE p.oid IN (to_regprocedure('public.fn_owner_read_route(text,text,text)'),to_regprocedure('public.trg_owner_read_connections_retire()')) AND p.prosecdef AND p.proowner = 'svc_membership'::regrole AND NOT has_function_privilege('svc_worker', p.oid, 'EXECUTE') AND has_function_privilege('svc_ingress', p.oid, 'EXECUTE') = (p.proname = 'fn_owner_read_route')
-- runner:postcondition SELECT count(*) = 3 FROM pg_trigger WHERE tgfoid = to_regprocedure('public.trg_owner_read_connections_retire()') AND NOT tgisinternal AND tgenabled = 'O' AND (tgrelid, tgname) IN (('public.users'::regclass, 'tg_users_retire_owner_reads'), ('public.workspaces'::regclass, 'tg_workspaces_retire_owner_reads'), ('public.session_tokens'::regclass, 'tg_session_tokens_retire_owner_reads'))

SET LOCAL search_path = public, pg_temp;

CREATE TABLE owner_read_issued (
    digest TEXT NOT NULL,
    PRIMARY KEY (digest),
    CONSTRAINT ck_owner_read_digest CHECK (digest ~ '^[0-9a-f]{64}$')
);

CREATE TABLE owner_read_people (
    user_id UUID NOT NULL,
    epoch BIGINT DEFAULT 0 NOT NULL,
    PRIMARY KEY (user_id),
    CONSTRAINT ck_owner_read_epoch CHECK (epoch >= 0),
    FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE owner_read_connections (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    user_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    session_id UUID NOT NULL,
    workspace_ref TEXT DEFAULT 'ws_' || replace(gen_random_uuid()::text, '-', '') NOT NULL,
    epoch BIGINT NOT NULL,
    client_id TEXT NOT NULL,
    audience TEXT NOT NULL,
    resource TEXT NOT NULL,
    scopes TEXT[] NOT NULL,
    generation BIGINT DEFAULT 0 NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    pending_until TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() + interval '10 minutes' NOT NULL,
    approved_at TIMESTAMP WITH TIME ZONE,
    revoked_at TIMESTAMP WITH TIME ZONE,
    expires_at TIMESTAMP WITH TIME ZONE,
    access_hash TEXT,
    access_until TIMESTAMP WITH TIME ZONE,
    first_read_at TIMESTAMP WITH TIME ZONE,
    last_read_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(workspace_id, user_id) REFERENCES workspace_members (workspace_id, user_id) ON DELETE CASCADE,
    CONSTRAINT uq_owner_read_subject UNIQUE (id, user_id, workspace_id),
    CONSTRAINT ck_owner_read_audience CHECK (audience IN ('cli','mcp')),
    CONSTRAINT ck_owner_read_scopes CHECK (cardinality(scopes) > 0 AND array_position(scopes,NULL) IS NULL),
    CONSTRAINT ck_owner_read_hash CHECK (access_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT ck_owner_read_approval CHECK ((approved_at IS NULL AND generation = 0 AND access_hash IS NULL AND expires_at IS NULL AND access_until IS NULL) OR (approved_at IS NOT NULL AND generation > 0 AND access_hash IS NOT NULL AND expires_at IS NOT NULL AND access_until IS NOT NULL AND access_until <= expires_at)),
    FOREIGN KEY(user_id) REFERENCES owner_read_people (user_id) ON DELETE CASCADE,
    FOREIGN KEY(session_id) REFERENCES session_tokens (id) ON DELETE CASCADE,
    UNIQUE (workspace_ref),
    UNIQUE (access_hash)
);

CREATE INDEX ix_owner_read_person ON owner_read_connections (user_id, workspace_id);

CREATE INDEX ix_owner_read_session ON owner_read_connections (session_id);

CREATE INDEX ix_owner_read_workspace ON owner_read_connections (workspace_id);

CREATE TABLE owner_read_calls (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    connection_id UUID NOT NULL,
    user_id UUID NOT NULL,
    workspace_id UUID NOT NULL,
    generation BIGINT NOT NULL,
    operation TEXT NOT NULL,
    version INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    occurred_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(connection_id, user_id, workspace_id) REFERENCES owner_read_connections (id, user_id, workspace_id) ON DELETE CASCADE
);

CREATE INDEX ix_owner_read_latest ON owner_read_calls (connection_id, occurred_at DESC);

-- Route only a digest. The tenant transaction rechecks the entire selection.
CREATE FUNCTION fn_owner_read_route(text, text, text)
RETURNS TABLE (id uuid, user_id uuid, workspace_id uuid, session_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
    SELECT c.id, c.user_id, c.workspace_id, c.session_id
      FROM public.owner_read_connections c
    WHERE c.access_hash = $1 AND c.audience = $2 AND c.resource = $3 AND c.revoked_at IS NULL
$$;

-- Retire pending and active grants even when a subject is later restored.
CREATE FUNCTION trg_owner_read_connections_retire() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME = 'users' THEN
        UPDATE public.owner_read_connections SET revoked_at = clock_timestamp()
          WHERE user_id = NEW.id AND revoked_at IS NULL;
    ELSIF TG_TABLE_NAME = 'workspaces' THEN
        UPDATE public.owner_read_connections SET revoked_at = clock_timestamp()
          WHERE workspace_id = NEW.id AND revoked_at IS NULL;
    ELSE
        UPDATE public.owner_read_connections SET revoked_at = clock_timestamp()
          WHERE session_id = NEW.id AND revoked_at IS NULL;
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER tg_users_retire_owner_reads AFTER UPDATE OF state ON public.users
    FOR EACH ROW WHEN (NEW.state <> 'active') EXECUTE FUNCTION trg_owner_read_connections_retire();
CREATE TRIGGER tg_workspaces_retire_owner_reads AFTER UPDATE OF state ON public.workspaces
    FOR EACH ROW WHEN (NEW.state <> 'active') EXECUTE FUNCTION trg_owner_read_connections_retire();
CREATE TRIGGER tg_session_tokens_retire_owner_reads AFTER UPDATE OF revoked_at ON public.session_tokens
    FOR EACH ROW WHEN (NEW.revoked_at IS NOT NULL) EXECUTE FUNCTION trg_owner_read_connections_retire();

ALTER TABLE public.owner_read_issued ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.owner_read_people ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.owner_read_connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.owner_read_calls ENABLE ROW LEVEL SECURITY;

-- The personal epoch spans workspaces. Every connection and call also
-- requires the selected tenant. ALL policies check new rows with USING.
CREATE POLICY p_owner_read_reserve ON public.owner_read_issued FOR INSERT TO svc_ingress WITH CHECK (true);

CREATE POLICY p_owner_read_self ON public.owner_read_people TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid
);

CREATE POLICY p_owner_read_bound ON public.owner_read_connections TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid
    AND workspace_id = nullif(current_setting('app.tenant_id', true), '')::uuid
);

CREATE POLICY p_owner_read_bound ON public.owner_read_calls TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id', true), '')::uuid
    AND workspace_id = nullif(current_setting('app.tenant_id', true), '')::uuid
);

CREATE POLICY p_owner_read_internal ON public.owner_read_connections TO svc_membership USING (true);

GRANT CREATE ON SCHEMA public TO svc_membership;
ALTER FUNCTION fn_owner_read_route(text, text, text) OWNER TO svc_membership;
ALTER FUNCTION trg_owner_read_connections_retire() OWNER TO svc_membership;
REVOKE CREATE ON SCHEMA public FROM svc_membership;

GRANT INSERT ON public.owner_read_issued TO svc_ingress;
GRANT SELECT, INSERT (user_id), UPDATE (epoch) ON public.owner_read_people TO svc_ingress;
GRANT SELECT, INSERT (user_id, workspace_id, session_id, epoch, client_id, audience, resource, scopes),
    UPDATE (scopes, generation, approved_at, revoked_at, expires_at, access_hash, access_until,
            first_read_at, last_read_at) ON public.owner_read_connections TO svc_ingress;
GRANT SELECT, INSERT ON public.owner_read_calls TO svc_ingress;
GRANT SELECT (id, user_id, workspace_id, session_id, access_hash, audience, resource, revoked_at),
    UPDATE (revoked_at) ON public.owner_read_connections TO svc_membership;
REVOKE ALL ON FUNCTION fn_owner_read_route(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fn_owner_read_route(text, text, text) TO svc_ingress;
REVOKE ALL ON FUNCTION trg_owner_read_connections_retire() FROM PUBLIC;

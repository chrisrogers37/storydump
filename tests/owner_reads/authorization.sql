-- Test overlay only. Loaded after ddl.build on a disposable private cluster.
-- No public endpoints, token issuer, deployed grants or migration registration.
CREATE SCHEMA owner_read;
REVOKE ALL ON SCHEMA owner_read FROM PUBLIC;
CREATE ROLE owner_read_lookup NOLOGIN;
GRANT USAGE ON SCHEMA owner_read TO svc_ingress, owner_read_lookup;

CREATE TABLE owner_read.people (
    user_id uuid PRIMARY KEY REFERENCES public.users ON DELETE CASCADE,
    epoch bigint NOT NULL DEFAULT 0 CHECK (epoch >= 0)
);
CREATE TABLE owner_read.connections (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL REFERENCES owner_read.people ON DELETE CASCADE,
    workspace_id uuid NOT NULL,
    session_id uuid NOT NULL REFERENCES public.session_tokens ON DELETE CASCADE,
    workspace_ref text UNIQUE NOT NULL DEFAULT 'ws_' || replace(gen_random_uuid()::text, '-', ''),
    epoch bigint NOT NULL,
    client_id text NOT NULL,
    audience text NOT NULL CHECK (audience IN ('cli','mcp')),
    resource text NOT NULL,
    scopes text[] NOT NULL CHECK (cardinality(scopes) > 0 AND array_position(scopes,NULL) IS NULL),
    generation bigint NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    pending_until timestamptz NOT NULL DEFAULT clock_timestamp() + interval '10 minutes',
    approved_at timestamptz,
    revoked_at timestamptz,
    expires_at timestamptz,
    access_hash text UNIQUE CHECK (access_hash ~ '^[0-9a-f]{64}$'),
    access_until timestamptz,
    first_read_at timestamptz,
    last_read_at timestamptz,
    UNIQUE (id, user_id, workspace_id),
    FOREIGN KEY (workspace_id,user_id)
      REFERENCES public.workspace_members(workspace_id,user_id) ON DELETE CASCADE,
    CHECK ((approved_at IS NULL AND generation = 0 AND access_hash IS NULL
            AND expires_at IS NULL AND access_until IS NULL)
        OR (approved_at IS NOT NULL AND generation > 0 AND access_hash IS NOT NULL
            AND expires_at IS NOT NULL AND access_until IS NOT NULL
            AND access_until <= expires_at))
);
CREATE INDEX connections_person ON owner_read.connections(user_id,workspace_id);
CREATE INDEX connections_session ON owner_read.connections(session_id);
CREATE INDEX connections_workspace ON owner_read.connections(workspace_id);
CREATE TABLE owner_read.calls (
    connection_id uuid NOT NULL,
    user_id uuid NOT NULL,
    workspace_id uuid NOT NULL,
    generation bigint NOT NULL,
    operation text NOT NULL,
    version integer NOT NULL,
    outcome text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (connection_id,user_id,workspace_id)
      REFERENCES owner_read.connections(id,user_id,workspace_id) ON DELETE CASCADE
);
CREATE INDEX calls_latest ON owner_read.calls(connection_id,occurred_at DESC);

-- Reject accidental re-issuance of an older handle after rotation. No raw
-- value, subject or client metadata, and no read privilege for ingress.
CREATE TABLE owner_read.issued (
    digest text PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$')
);
ALTER TABLE owner_read.issued ENABLE ROW LEVEL SECURITY;
CREATE POLICY reserve ON owner_read.issued FOR INSERT TO svc_ingress WITH CHECK (true);
GRANT INSERT ON owner_read.issued TO svc_ingress;

ALTER TABLE owner_read.people ENABLE ROW LEVEL SECURITY;
ALTER TABLE owner_read.connections ENABLE ROW LEVEL SECURITY;
ALTER TABLE owner_read.calls ENABLE ROW LEVEL SECURITY;
CREATE POLICY self ON owner_read.people TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id',true),'')::uuid
);
CREATE POLICY bound ON owner_read.connections TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id',true),'')::uuid
    AND workspace_id = nullif(current_setting('app.tenant_id',true),'')::uuid
);
CREATE POLICY bound ON owner_read.calls TO svc_ingress USING (
    user_id = nullif(current_setting('app.actor_user_id',true),'')::uuid
    AND workspace_id = nullif(current_setting('app.tenant_id',true),'')::uuid
);
GRANT SELECT, INSERT (user_id), UPDATE (epoch) ON owner_read.people TO svc_ingress;
GRANT SELECT, INSERT (user_id,workspace_id,session_id,epoch,client_id,audience,resource,scopes),
    UPDATE (scopes,generation,approved_at,revoked_at,expires_at,access_hash,access_until,
            first_read_at,last_read_at) ON owner_read.connections TO svc_ingress;
GRANT SELECT, INSERT ON owner_read.calls TO svc_ingress;

-- Only route a digest. The caller still needs all tenant, subject and time checks.
GRANT SELECT (id,user_id,workspace_id,session_id,access_hash,audience,resource,revoked_at),
    UPDATE (revoked_at) ON owner_read.connections TO owner_read_lookup;
CREATE POLICY internal ON owner_read.connections TO owner_read_lookup USING (true);
CREATE FUNCTION owner_read.route(text,text,text)
RETURNS TABLE (id uuid,user_id uuid,workspace_id uuid,session_id uuid)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog,pg_temp AS $$
    SELECT c.id,c.user_id,c.workspace_id,c.session_id FROM owner_read.connections c
    WHERE c.access_hash=$1 AND c.audience=$2 AND c.resource=$3 AND c.revoked_at IS NULL
$$;
REVOKE ALL ON FUNCTION owner_read.route(text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION owner_read.route(text,text,text) TO svc_ingress;

-- Deactivation must survive restoration even if no one called during the gap.
-- Membership deletion already cascades. Session sign-out affects pending rows too.
CREATE FUNCTION owner_read.retire() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog,pg_temp AS $$
BEGIN
    IF TG_TABLE_NAME = 'users' THEN
        UPDATE owner_read.connections SET revoked_at=clock_timestamp()
          WHERE user_id=NEW.id AND revoked_at IS NULL;
    ELSIF TG_TABLE_NAME = 'workspaces' THEN
        UPDATE owner_read.connections SET revoked_at=clock_timestamp()
          WHERE workspace_id=NEW.id AND revoked_at IS NULL;
    ELSE
        UPDATE owner_read.connections SET revoked_at=clock_timestamp()
          WHERE session_id=NEW.id AND revoked_at IS NULL;
    END IF;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION owner_read.retire() FROM PUBLIC;
CREATE TRIGGER retire_disabled AFTER UPDATE OF state ON public.users
    FOR EACH ROW WHEN (NEW.state <> 'active') EXECUTE FUNCTION owner_read.retire();
CREATE TRIGGER retire_suspended AFTER UPDATE OF state ON public.workspaces
    FOR EACH ROW WHEN (NEW.state <> 'active') EXECUTE FUNCTION owner_read.retire();
CREATE TRIGGER retire_signed_out AFTER UPDATE OF revoked_at ON public.session_tokens
    FOR EACH ROW WHEN (NEW.revoked_at IS NOT NULL) EXECUTE FUNCTION owner_read.retire();
GRANT CREATE ON SCHEMA owner_read TO owner_read_lookup;
ALTER FUNCTION owner_read.route(text,text,text) OWNER TO owner_read_lookup;
ALTER FUNCTION owner_read.retire() OWNER TO owner_read_lookup;
REVOKE CREATE ON SCHEMA owner_read FROM owner_read_lookup;

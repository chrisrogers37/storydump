-- Serialize direct admission with a link claim; a delivered link lasts seven days.
-- Existing owners and EXECUTE grants are retained by CREATE OR REPLACE.
-- runner:postcondition SELECT (SELECT provolatile = 'v' AND prosrc LIKE '%FOR UPDATE%' FROM pg_proc WHERE oid = 'public.fn_signup_admitted(text)'::regprocedure) AND (SELECT prosrc LIKE '%7 days%' FROM pg_proc WHERE oid = 'public.fn_signup_claim(text)'::regprocedure)

SET LOCAL search_path = public, pg_temp;

CREATE OR REPLACE FUNCTION fn_signup_admitted(p_email text)
RETURNS boolean
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT EXISTS (SELECT 1 FROM signup_admissions a
                  WHERE a.email = lower(p_email) AND a.claimed_at IS NULL
                    FOR UPDATE)
      OR EXISTS (SELECT 1 FROM workspace_invitations i
                   JOIN workspaces w ON w.id = i.workspace_id AND w.state = 'active'
                   JOIN workspace_members m ON m.workspace_id = i.workspace_id
                                           AND m.user_id = i.invited_by_user_id
                                           AND m.role IN ('owner', 'admin')
                   JOIN users u ON u.id = i.invited_by_user_id AND u.state = 'active'
                  WHERE lower(i.email) = lower(p_email)
                    AND i.state = 'pending' AND i.expires_at > now())
$$;

CREATE OR REPLACE FUNCTION fn_signup_claim(p_token_hash text)
RETURNS boolean
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  WITH claimed AS (
    UPDATE signup_admissions a SET claimed_at = now(), claim_token_hash = NULL
     WHERE a.claim_token_hash = p_token_hash AND a.claimed_at IS NULL
       AND a.emailed_at > now() - interval '7 days'
       AND NOT EXISTS (SELECT 1 FROM users u WHERE lower(u.primary_email) = a.email)
    RETURNING a.email
  )
  SELECT EXISTS (SELECT 1 FROM claimed)
$$;

-- Match fn_invitation_accept's removal cutoff in the shared invitation list
-- used for previews and resends. Keep its signature, owner and grants.
-- fn_invitation_for_link returns details only for the link's recipient.
-- The runner wraps this file and its ledger row in one transaction.
-- runner:postcondition SELECT count(*) = 1 FROM pg_proc WHERE oid = to_regprocedure('public.fn_invitation_for_link(text,uuid,text)') AND prosecdef AND provolatile = 's' AND proowner = 'svc_membership'::regrole AND 'search_path=pg_catalog, public, pg_temp' = ANY(proconfig) AND pg_get_function_result(oid) = 'TABLE(o_workspace_name text, o_role text, o_invited_by uuid, o_expires_at timestamp with time zone)'
-- runner:postcondition SELECT count(*) = 1 AND bool_and(g.grantee = 'svc_ingress'::regrole AND g.privilege_type = 'EXECUTE' AND NOT g.is_grantable) FROM pg_proc p CROSS JOIN LATERAL aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) g WHERE p.oid = to_regprocedure('public.fn_invitation_for_link(text,uuid,text)') AND g.grantee <> p.proowner

SET LOCAL search_path = public, pg_temp;

CREATE OR REPLACE FUNCTION fn_invitations_for(p_user uuid, p_email text, p_limit integer)
RETURNS TABLE (o_invitation_id uuid, o_workspace_name text, o_role text, o_invited_by uuid,
               o_expires_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT i.id, w.name, i.role, i.invited_by_user_id, i.expires_at
    FROM workspace_invitations i
    JOIN workspaces w ON w.id = i.workspace_id AND w.state = 'active'
    JOIN workspace_members a ON a.workspace_id = i.workspace_id
                            AND a.user_id = i.invited_by_user_id
                            AND a.role IN ('owner', 'admin')
    JOIN users u ON u.id = i.invited_by_user_id AND u.state = 'active'
   WHERE i.delivery_channel = 'email' AND lower(i.email) = lower(p_email)
     AND i.state = 'pending' AND i.expires_at > now()
     AND NOT EXISTS (SELECT 1 FROM workspace_members m
                      WHERE m.workspace_id = i.workspace_id AND m.user_id = p_user)
     AND NOT EXISTS (SELECT 1 FROM workspace_member_removals r
                      WHERE r.workspace_id = i.workspace_id AND r.user_id = p_user
                        AND r.removed_at >= i.created_at)
   ORDER BY i.created_at DESC, i.id
   LIMIT p_limit
$$;

-- The invitation one link opens, for the person it is addressed to: the row
-- fn_invitations_for has for p_user and p_email whose stored token hash is
-- p_token_hash, so both answer by one rule. Workspace name, role, inviter and
-- expiry, without the id. No row for any other link or person. The caller
-- proves the person. SECURITY DEFINER owned by svc_membership with EXECUTE
-- granted to svc_ingress.
CREATE FUNCTION fn_invitation_for_link(p_token_hash text, p_user uuid, p_email text)
RETURNS TABLE (o_workspace_name text, o_role text, o_invited_by uuid, o_expires_at timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT f.o_workspace_name, f.o_role, f.o_invited_by, f.o_expires_at
    FROM fn_invitations_for(p_user, p_email, NULL) f
    JOIN workspace_invitations i ON i.id = f.o_invitation_id
   WHERE i.token_hash = p_token_hash
$$;

GRANT CREATE ON SCHEMA public TO svc_membership;
ALTER FUNCTION fn_invitation_for_link(text, uuid, text) OWNER TO svc_membership;
REVOKE CREATE ON SCHEMA public FROM svc_membership;

REVOKE ALL ON FUNCTION fn_invitation_for_link(text, uuid, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fn_invitation_for_link(text, uuid, text) TO svc_ingress;

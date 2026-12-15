-- Earlier Google sign-ins recorded an address without recording its authority.
-- Keep addresses and memberships, and begin using each address for invitations
-- when this subject signs in with Google authority or proves its mailbox.
-- runner:postcondition SELECT count(*) = 2 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'users' AND column_name IN ('email_verified_for', 'email_verified_until')
-- runner:postcondition SELECT count(*) = 4 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 'oauth_states' AND column_name IN ('mailbox_subject_hash', 'mailbox_address_hash', 'mailbox_code_hash', 'mailbox_attempts')
-- runner:postcondition SELECT NOT has_column_privilege('svc_worker', 'public.users', 'email_verified_until', 'UPDATE') AND has_column_privilege('svc_ingress', 'public.users', 'email_verified_until', 'UPDATE')
-- runner:postcondition SELECT to_regclass('public.uq_oauth_mailbox_subject') IS NOT NULL
-- runner:postcondition SELECT prosrc LIKE '%(provider, purpose) <> (''google'', ''signin'') OR expires_at <= now()%' FROM pg_proc WHERE oid = 'public.fn_auth_plane_sweep(interval,interval,interval,integer)'::regprocedure
-- runner:postcondition SELECT prosrc LIKE '%u.email_verified_for = u.primary_email AND u.email_verified_until > now()%' FROM pg_proc WHERE oid = 'public.fn_activation_stalled(timestamp with time zone,interval,integer)'::regprocedure

SET LOCAL search_path = public, pg_temp;

ALTER TABLE users ADD COLUMN email_verified_for text, ADD COLUMN email_verified_until timestamptz;
ALTER TABLE oauth_states
  ADD COLUMN mailbox_subject_hash text,
  ADD COLUMN mailbox_address_hash text,
  ADD COLUMN mailbox_code_hash text,
  ADD COLUMN mailbox_attempts integer;
CREATE UNIQUE INDEX uq_oauth_mailbox_subject ON oauth_states (mailbox_subject_hash)
  WHERE mailbox_subject_hash IS NOT NULL;

-- The worker retains its original user columns. Only ingress writes mailbox proof.
REVOKE INSERT, UPDATE ON users FROM svc_worker;
GRANT INSERT (id, primary_email, state, created_at, updated_at, activation_nudge_at),
      UPDATE (id, primary_email, state, created_at, updated_at, activation_nudge_at) ON users TO svc_worker;

-- Exclude missing or expired proof before applying the sweep's batch limit.
CREATE OR REPLACE FUNCTION fn_activation_stalled(p_since timestamptz, p_stall interval, p_limit int)
RETURNS TABLE (o_user_id uuid, o_stage int)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT s.o_user_id, s.o_first_missing
    FROM fn_activation_stages(p_since) s
    JOIN users u ON u.id = s.o_user_id
   WHERE u.activation_nudge_at IS NULL
     AND u.email_verified_for = u.primary_email AND u.email_verified_until > now()
     AND s.o_first_missing IN (3, 4, 5)
     AND (s.o_first_missing < 5 OR s.o_first_card IS NOT NULL)
     AND GREATEST(s.o_last_active, s.o_first_card) < now() - p_stall
   ORDER BY GREATEST(s.o_last_active, s.o_first_card) DESC, s.o_user_id
   LIMIT p_limit
$$;

-- Keep the Google sign-in available for a mailbox challenge through expiry,
-- and keep pinned states for the final check after provider I/O.
CREATE OR REPLACE FUNCTION fn_auth_plane_sweep(p_state_slack interval, p_session_keep interval,
                                    p_dedup_keep interval, p_batch int)
RETURNS int LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE n int := 0; c int;
BEGIN
  DELETE FROM oauth_states WHERE state IN (
    SELECT state FROM oauth_states
     WHERE ((consumed_at IS NOT NULL AND consumed_at < now() - p_state_slack)
        OR expires_at < now() - p_state_slack)
       AND ((provider, purpose) <> ('google', 'signin') OR expires_at <= now())
       AND (reconnect_target IS NULL OR expires_at <= now())
     LIMIT p_batch);
  GET DIAGNOSTICS c = ROW_COUNT; n := n + c;
  DELETE FROM session_tokens WHERE id IN (
    SELECT id FROM session_tokens
     WHERE (revoked_at IS NOT NULL AND revoked_at < now() - p_session_keep)
        OR expires_at < now() - p_session_keep
     LIMIT p_batch);
  GET DIAGNOSTICS c = ROW_COUNT; n := n + c;
  DELETE FROM command_dedup WHERE (channel, principal, external_ref) IN (
    SELECT channel, principal, external_ref FROM command_dedup
     WHERE created_at < now() - p_dedup_keep LIMIT p_batch);
  GET DIAGNOSTICS c = ROW_COUNT; n := n + c;
  RETURN n;
END $$;

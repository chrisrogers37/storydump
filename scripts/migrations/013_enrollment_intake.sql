-- Start in compatibility mode. The owner can choose an intake cap later.
-- runner:postcondition SELECT to_regclass('public.enrollment_decisions') IS NOT NULL AND to_regprocedure('public.fn_enrollment_view()') IS NOT NULL AND NOT has_table_privilege('svc_ingress', to_regclass('public.enrollment_policy'), 'UPDATE')

SET LOCAL search_path = public, pg_temp;

CREATE TABLE enrollment_policy (
  singleton boolean NOT NULL PRIMARY KEY,
  revision integer NOT NULL,
  mode text NOT NULL,
  wave text,
  seat_limit integer,
  used integer NOT NULL,
  closes_at timestamptz,
  effective_at timestamptz NOT NULL,
  reason text,
  CONSTRAINT ck_enrollment_singleton CHECK (singleton),
  CONSTRAINT ck_enrollment_revision CHECK (revision >= 1),
  CONSTRAINT ck_enrollment_mode CHECK (mode IN ('compatibility', 'paused', 'managed')),
  CONSTRAINT ck_enrollment_capacity CHECK (
    (wave IS NULL AND seat_limit IS NULL AND used = 0 AND closes_at IS NULL AND mode <> 'managed') OR
    (wave IS NOT NULL AND seat_limit > 0 AND seat_limit IS NOT NULL
     AND used BETWEEN 0 AND seat_limit AND mode <> 'compatibility')
  )
);

CREATE TABLE enrollment_decisions (
  request_key uuid NOT NULL PRIMARY KEY,
  actor_user_id uuid NOT NULL,
  effective_at timestamptz NOT NULL,
  prior_revision integer NOT NULL,
  resulting_revision integer NOT NULL,
  opened_wave text,
  request jsonb NOT NULL,
  snapshot jsonb NOT NULL,
  CONSTRAINT uq_enrollment_opened_wave UNIQUE (opened_wave),
  CONSTRAINT uq_enrollment_decision_revision UNIQUE (resulting_revision),
  CONSTRAINT ck_enrollment_decision_revision CHECK (
    prior_revision >= 1 AND resulting_revision = prior_revision + 1
  )
);

ALTER TABLE signup_admissions ADD COLUMN enrollment_wave text;

-- The snapshot contains only the policy, never an admission or a decision actor.
CREATE FUNCTION fn_enrollment_snapshot(p_policy enrollment_policy, p_now timestamptz)
RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT jsonb_build_object(
    'mode', p_policy.mode, 'revision', p_policy.revision, 'wave', p_policy.wave,
    'limit', p_policy.seat_limit, 'used', p_policy.used,
    'remaining', p_policy.seat_limit - p_policy.used, 'closes_at', p_policy.closes_at,
    'effective_at', p_policy.effective_at, 'reason', p_policy.reason,
    'cutoff_reached', COALESCE(p_policy.closes_at <= p_now, false),
    'can_resume', p_policy.wave IS NOT NULL AND p_policy.used < p_policy.seat_limit
      AND (p_policy.closes_at IS NULL OR p_policy.closes_at > p_now),
    'admission_state', CASE
      WHEN p_policy.mode = 'compatibility' THEN 'open'
      WHEN p_policy.mode = 'paused' THEN 'paused'
      WHEN p_policy.used >= p_policy.seat_limit OR p_policy.closes_at <= p_now THEN 'full'
      ELSE 'open'
    END)
$$;

CREATE FUNCTION fn_enrollment_view()
RETURNS jsonb
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT fn_enrollment_snapshot(p, statement_timestamp()) FROM enrollment_policy p WHERE singleton
$$;

-- The ingress has already authenticated and classified the actor. Recheck the
-- action against that authority here. The same row gates admission and changes.
CREATE FUNCTION fn_enrollment_change(
    p_actor uuid, p_authority text, p_key uuid, p_revision integer, p_action text,
    p_reason text, p_wave text, p_limit integer, p_closes_at timestamptz)
RETURNS jsonb
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  policy enrollment_policy%ROWTYPE;
  previous enrollment_decisions%ROWTYPE;
  wanted jsonb;
  answer jsonb;
  effective timestamptz;
BEGIN
  IF p_actor IS NULL OR (p_authority IS DISTINCT FROM 'owner' AND
      (p_authority IS DISTINCT FROM 'responder' OR p_action IS DISTINCT FROM 'pause')) THEN
    RETURN jsonb_build_object('error', 'enrollment_forbidden');
  END IF;
  IF p_key IS NULL OR p_revision IS NULL OR p_action IS NULL OR p_reason IS NULL
      OR p_reason NOT IN ('operator_decision', 'capacity', 'incident', 'planned_review')
      OR p_action NOT IN ('pause', 'open', 'resume') THEN
    RETURN jsonb_build_object('error', 'enrollment_transition');
  END IF;
  SELECT * INTO policy FROM enrollment_policy WHERE singleton FOR UPDATE;
  IF NOT FOUND THEN
    RETURN jsonb_build_object('error', 'enrollment_unavailable');
  END IF;
  wanted := jsonb_build_object('action', p_action, 'reason', p_reason, 'wave', p_wave,
    'limit', p_limit, 'closes_at', p_closes_at AT TIME ZONE 'UTC', 'expected_revision', p_revision);
  SELECT * INTO previous FROM enrollment_decisions WHERE request_key = p_key;
  IF FOUND THEN
    IF previous.actor_user_id = p_actor AND previous.request = wanted THEN
      RETURN previous.snapshot;
    END IF;
    RETURN jsonb_build_object('error', 'enrollment_request_conflict');
  END IF;
  IF policy.revision <> p_revision THEN
    RETURN jsonb_build_object('error', 'enrollment_stale');
  END IF;
  effective := clock_timestamp();
  IF (p_action <> 'open' AND (p_wave IS NOT NULL OR p_limit IS NOT NULL OR p_closes_at IS NOT NULL))
      OR (p_action = 'pause' AND policy.mode = 'paused')
      OR (p_action <> 'pause' AND policy.mode <> 'paused')
      OR (p_action = 'resume' AND (policy.wave IS NULL OR policy.used >= policy.seat_limit
                                  OR policy.closes_at <= effective))
      OR (p_action = 'open' AND (p_wave IS NULL OR p_wave !~ '^[a-z0-9][a-z0-9-]{0,47}$'
                                OR p_limit IS NULL OR p_limit <= 0
                                OR p_closes_at <= effective
                                OR EXISTS (
                                  SELECT 1 FROM enrollment_decisions WHERE opened_wave = p_wave
                                ))) THEN
    RETURN jsonb_build_object('error', 'enrollment_transition');
  END IF;

  UPDATE enrollment_policy SET
    revision = policy.revision + 1,
    mode = CASE WHEN p_action = 'pause' THEN 'paused' ELSE 'managed' END,
    wave = CASE WHEN p_action = 'open' THEN p_wave ELSE policy.wave END,
    seat_limit = CASE WHEN p_action = 'open' THEN p_limit ELSE policy.seat_limit END,
    used = CASE WHEN p_action = 'open' THEN 0 ELSE policy.used END,
    closes_at = CASE WHEN p_action = 'open' THEN p_closes_at ELSE policy.closes_at END,
    effective_at = effective,
    reason = p_reason
  WHERE singleton RETURNING * INTO policy;
  answer := fn_enrollment_snapshot(policy, effective);
  INSERT INTO enrollment_decisions
    (request_key, actor_user_id, effective_at, prior_revision, resulting_revision,
     opened_wave, request, snapshot)
  VALUES (p_key, p_actor, effective, p_revision, policy.revision,
          CASE WHEN p_action = 'open' THEN p_wave END, wanted, answer);
  RETURN answer;
END $$;

-- Existing spots keep their own one-use rules. The capacity debit and email
-- job commit with the new spot, all under the same lock as the stop decision.
CREATE FUNCTION fn_signup_admit(p_email text, p_managed_issuer boolean, p_revision integer)
RETURNS text
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  policy enrollment_policy%ROWTYPE;
  prior_claim timestamptz;
  availability text;
BEGIN
  SELECT * INTO policy FROM enrollment_policy WHERE singleton FOR UPDATE;
  SELECT claimed_at INTO prior_claim FROM signup_admissions WHERE email = lower(p_email) FOR UPDATE;
  IF EXISTS (SELECT 1 FROM users WHERE lower(primary_email) = lower(p_email))
      OR prior_claim IS NOT NULL THEN
    RETURN 'signed_up';
  END IF;
  IF FOUND THEN
    RETURN 'admitted_before';
  END IF;
  IF policy.singleton IS NULL THEN
    RETURN 'enrollment_unavailable';
  END IF;
  availability := fn_enrollment_snapshot(policy, clock_timestamp()) ->> 'admission_state';
  IF availability = 'paused' THEN RETURN 'enrollment_paused'; END IF;
  IF availability = 'full' THEN RETURN 'enrollment_full'; END IF;
  IF policy.mode = 'managed' AND p_managed_issuer IS NOT TRUE THEN
    RETURN 'enrollment_forbidden';
  END IF;

  IF policy.mode = 'managed' AND p_revision IS DISTINCT FROM policy.revision THEN
    RETURN 'enrollment_stale';
  END IF;

  INSERT INTO signup_admissions (email, enrollment_wave)
    VALUES (lower(p_email), policy.wave) ON CONFLICT (email) DO NOTHING;
  IF NOT FOUND THEN RETURN 'admitted_before'; END IF;
  IF policy.mode = 'managed' THEN
    UPDATE enrollment_policy SET used = used + 1 WHERE singleton;
  END IF;
  RETURN 'admitted';
END $$;

-- Older adapters retain their authority in compatibility and can never issue
-- a new managed spot. They still traverse the stop gate.
CREATE OR REPLACE FUNCTION fn_signup_admit(p_email text)
RETURNS text
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT fn_signup_admit(p_email, false, NULL)
$$;

INSERT INTO enrollment_policy (singleton, revision, mode, used, effective_at)
  VALUES (true, 1, 'compatibility', 0, CURRENT_TIMESTAMP);

ALTER TABLE enrollment_policy ENABLE ROW LEVEL SECURITY;
ALTER TABLE enrollment_decisions ENABLE ROW LEVEL SECURITY;

CREATE POLICY p_enrollment_policy_member ON enrollment_policy TO svc_membership
  USING (true) WITH CHECK (true);
CREATE POLICY p_enrollment_decisions_member ON enrollment_decisions TO svc_membership
  USING (true) WITH CHECK (true);

GRANT CREATE ON SCHEMA public TO svc_membership;

ALTER FUNCTION fn_enrollment_snapshot(enrollment_policy, timestamptz) OWNER TO svc_membership;
ALTER FUNCTION fn_enrollment_view() OWNER TO svc_membership;
ALTER FUNCTION fn_enrollment_change(uuid, text, uuid, integer, text, text, text, integer, timestamptz)
  OWNER TO svc_membership;
ALTER FUNCTION fn_signup_admit(text, boolean, integer) OWNER TO svc_membership;

REVOKE CREATE ON SCHEMA public FROM svc_membership;

GRANT SELECT, UPDATE ON enrollment_policy TO svc_membership;
GRANT SELECT, INSERT ON enrollment_decisions TO svc_membership;

REVOKE ALL ON FUNCTION fn_enrollment_snapshot(enrollment_policy, timestamptz) FROM PUBLIC;
REVOKE ALL ON FUNCTION fn_enrollment_view() FROM PUBLIC;
REVOKE ALL ON FUNCTION fn_enrollment_change(uuid, text, uuid, integer, text, text, text, integer, timestamptz)
  FROM PUBLIC;
REVOKE ALL ON FUNCTION fn_signup_admit(text, boolean, integer) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION fn_enrollment_view() TO svc_ingress;
GRANT EXECUTE ON FUNCTION fn_enrollment_change(uuid, text, uuid, integer, text, text, text, integer, timestamptz)
  TO svc_ingress;
GRANT EXECUTE ON FUNCTION fn_signup_admit(text, boolean, integer) TO svc_ingress;

-- Explicitly reviewed Meta deletion scopes. No case is resolved on installation.
-- runner:postcondition SELECT to_regclass('public.meta_deletion_decisions') IS NOT NULL
-- runner:postcondition SELECT to_regprocedure('public.fn_meta_review(uuid,uuid,text,uuid,uuid)') IS NOT NULL
-- runner:postcondition SELECT NOT has_function_privilege('svc_ingress', 'public.fn_meta_review(uuid,uuid,text,uuid,uuid)', 'EXECUTE')
-- runner:postcondition SELECT count(*) = 1 FROM pg_trigger WHERE tgrelid = 'public.instagram_past_posts_generations'::regclass AND tgname = 'tg_meta_generation_guard'
-- runner:postcondition SELECT count(*) = 1 FROM pg_trigger WHERE tgrelid = 'public.meta_deletion_receipt_scopes'::regclass AND tgname = 'tg_meta_undated_hold'

SET LOCAL search_path = public, pg_temp;
ALTER TABLE meta_deletion_receipt_scopes ADD COLUMN scope_id uuid NOT NULL DEFAULT gen_random_uuid(),
  ADD CONSTRAINT uq_meta_scope_id UNIQUE(scope_id);
CREATE INDEX ix_meta_scope_authorization ON meta_deletion_receipt_scopes(workspace_id,credential_id,authorization_id);

-- Fence untouched undated work. Do not undo cleanup already underway.
WITH held AS (
  UPDATE meta_deletion_receipt_scopes s SET state='held', disposition='held'
    FROM meta_deletion_receipts r
    WHERE s.receipt_id=r.id AND r.issued_at IS NULL AND s.state='pending'
      AND r.app_identity ~ '^instagram:[0-9]{1,32}$'
    RETURNING s.receipt_id
)
UPDATE meta_deletion_receipts SET state='needs_review',review_reason='ordering_ambiguous',completed_at=NULL
 WHERE id IN (SELECT receipt_id FROM held);

-- Take CREATE TRIGGER's lock before the backfill. The next statement
-- sees earlier writers commit, and later inserts must pass the guard.
LOCK TABLE instagram_past_posts_generations IN SHARE ROW EXCLUSIVE MODE;

-- Before the insert guard, reconciliation could create a generation after
-- intake. Let the regular hold worker fence any missing imports for the
-- exact authorization. Do not expand the scope to a later grant.
INSERT INTO meta_deletion_receipt_generations
  (receipt_id,workspace_id,credential_id,authorization_id,source_id,generation_id)
SELECT s.receipt_id,s.workspace_id,s.credential_id,s.authorization_id,g.source_id,g.id
  FROM meta_deletion_receipt_scopes s
  JOIN instagram_past_posts_generations g
    ON g.workspace_id=s.workspace_id AND g.origin_ig_account_id=s.ig_account_id
   AND g.credential_id=s.credential_id AND g.authorization_id=s.authorization_id
 WHERE s.state='held' AND g.lifecycle <> 'deleted'
ON CONFLICT DO NOTHING;

CREATE TABLE meta_deletion_decisions (
 receipt_id uuid NOT NULL REFERENCES meta_deletion_receipts(id) ON DELETE RESTRICT,
 target_id uuid NOT NULL, stage text NOT NULL, decision text NOT NULL, case_id uuid NOT NULL,
 fulfilled_by uuid, actor text NOT NULL DEFAULT session_user, decided_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(target_id,stage),
 CONSTRAINT ck_meta_decision CHECK (
   (stage='order' AND decision IN ('include','exclude_newer'))
   OR (stage='purge' AND decision='purged')
   OR (stage='identity' AND decision IN ('no_match','fulfilled'))
   OR (stage='retention' AND decision IN ('erased_current','erased_past')))
);
CREATE INDEX ix_meta_decision_receipt ON meta_deletion_decisions(receipt_id);
ALTER TABLE meta_deletion_decisions ENABLE ROW LEVEL SECURITY;

-- Erasure can remove evidence of an earlier grant. Never treat the
-- only remaining mapping as proof of the order of an undated request.
CREATE OR REPLACE FUNCTION fn_meta_deletion_receive(p_app_identity text, p_fingerprints text[], p_key_version int,
  p_subject text, p_issued_at timestamptz, p_capability_hash text, p_skew_seconds int)
RETURNS TABLE (o_receipt_id uuid, o_replay boolean, o_state text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  v_receipt uuid;
  v_state text;
  v_reason text;
  v_issued timestamptz;
  v_skew interval;
  v_ws uuid;
  v_disposition text;
  m record;
BEGIN
  IF p_app_identity IS NULL OR p_app_identity !~ '^(instagram:[0-9]{1,32}|instagram:unconfigured|facebook:legacy)$'
     OR p_fingerprints IS NULL OR array_ndims(p_fingerprints) IS DISTINCT FROM 1
     OR array_lower(p_fingerprints, 1) <> 1 OR cardinality(p_fingerprints) > 16
     OR array_position(p_fingerprints, NULL) IS NOT NULL
     OR EXISTS (SELECT 1 FROM unnest(p_fingerprints) f WHERE f !~ '^[0-9a-f]{64}$')
     OR p_key_version IS NULL OR p_key_version < 1
     OR p_subject IS NULL OR p_subject !~ '^[0-9]{1,64}$'
     OR p_capability_hash IS NULL OR p_capability_hash !~ '^[0-9a-f]{64}$'
     OR p_skew_seconds IS NULL OR p_skew_seconds NOT BETWEEN 0 AND 3600 THEN
    RAISE EXCEPTION 'meta receipt refused: invalid input' USING ERRCODE = 'P0001';
  END IF;
  v_skew := make_interval(secs => p_skew_seconds);
  v_issued := CASE WHEN p_issued_at <= now() + v_skew THEN p_issued_at END;
  PERFORM pg_advisory_xact_lock(hashtextextended('meta_receipt:' || p_app_identity || ':' || p_fingerprints[1], 0));
  SELECT r.id, r.state INTO v_receipt, v_state FROM meta_deletion_receipts r
   WHERE r.app_identity = p_app_identity AND r.request_fingerprint = ANY (p_fingerprints)
   ORDER BY r.received_at, r.id LIMIT 1;
  IF FOUND THEN
    INSERT INTO meta_deletion_receipt_capabilities (capability_hash, receipt_id) VALUES (p_capability_hash, v_receipt);
    RETURN QUERY SELECT v_receipt, true, v_state;
    RETURN;
  END IF;
  INSERT INTO meta_deletion_receipts (app_identity, request_fingerprint, fingerprint_key_version, issued_at)
  VALUES (p_app_identity, p_fingerprints[1], p_key_version, v_issued)
  RETURNING id INTO v_receipt;
  FOR v_ws IN SELECT DISTINCT workspace_id FROM meta_identity_mappings
               WHERE app_identity = p_app_identity AND subject_ref = p_subject ORDER BY workspace_id LOOP
    PERFORM pg_advisory_xact_lock(hashtextextended('sources:' || v_ws, 0));
    FOR m IN SELECT * FROM meta_identity_mappings
              WHERE workspace_id = v_ws AND app_identity = p_app_identity AND subject_ref = p_subject
              ORDER BY ig_account_id, verified_at, authorization_id LOOP
      IF v_issued IS NULL THEN
        v_disposition := 'held';
      ELSIF COALESCE(m.authorized_at, m.verified_at) <= v_issued - v_skew THEN
        v_disposition := 'in_scope';
      ELSIF m.authorized_at >= v_issued + v_skew THEN
        v_disposition := 'excluded';
      ELSE
        v_disposition := 'held';
      END IF;
      CONTINUE WHEN v_disposition = 'excluded';
      INSERT INTO meta_deletion_receipt_scopes (receipt_id, workspace_id, ig_account_id, credential_id,
        authorization_id, disposition, state)
      VALUES (v_receipt, v_ws, m.ig_account_id, m.credential_id, m.authorization_id, v_disposition,
        CASE WHEN v_disposition = 'held' THEN 'held' ELSE 'pending' END);
      INSERT INTO meta_deletion_receipt_generations (receipt_id, workspace_id, credential_id,
        authorization_id, source_id, generation_id)
      SELECT v_receipt, v_ws, m.credential_id, m.authorization_id, g.source_id, g.id
        FROM instagram_past_posts_generations g
        JOIN media_sources s ON s.workspace_id = g.workspace_id AND s.id = g.source_id
       WHERE g.workspace_id = v_ws AND g.authorization_id = m.authorization_id
         AND g.credential_id = m.credential_id AND g.origin_ig_account_id = m.ig_account_id
         AND s.provider = 'instagram_past_posts' AND s.origin_ig_account_id = m.ig_account_id
         AND g.lifecycle <> 'deleted';
    END LOOP;
  END LOOP;
  v_reason := CASE
    WHEN p_app_identity !~ '^instagram:[0-9]{1,32}$' THEN 'app_unrecognized'
    WHEN EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes
                  WHERE receipt_id = v_receipt AND disposition = 'held') THEN 'ordering_ambiguous'
  END;
  v_state := CASE
    WHEN v_reason IS NOT NULL THEN 'needs_review'
    WHEN NOT EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes WHERE receipt_id = v_receipt) THEN 'completed'
    ELSE 'pending'
  END;
  UPDATE meta_deletion_receipts
     SET state = v_state, review_reason = v_reason,
         completed_at = CASE WHEN v_state = 'completed' THEN now() END
   WHERE id = v_receipt;
  INSERT INTO meta_deletion_receipt_capabilities (capability_hash, receipt_id) VALUES (p_capability_hash, v_receipt);
  RETURN QUERY SELECT v_receipt, false, v_state;
END $$;

-- An intake already executing the previous function can outlive its
-- replacement. Never let it enqueue a grant without a dated request.
CREATE FUNCTION trg_meta_undated_hold() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM meta_deletion_receipts
             WHERE id = NEW.receipt_id AND issued_at IS NULL) THEN
    NEW.disposition := 'held';
    NEW.state := 'held';
  END IF;
  RETURN NEW;
END $$;

-- A grant with no history can acquire a generation during reconciliation.
-- Serialize with receipt intake, including when no generation existed yet.
CREATE FUNCTION trg_meta_generation_guard() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtextextended('sources:' || NEW.workspace_id, 0));
  IF EXISTS (
    SELECT 1 FROM meta_deletion_receipt_scopes s
     WHERE s.workspace_id = NEW.workspace_id AND s.ig_account_id = NEW.origin_ig_account_id
       AND s.credential_id = NEW.credential_id AND s.authorization_id = NEW.authorization_id
  ) THEN
    RAISE EXCEPTION 'authorization under deletion review' USING ERRCODE = '23514',
      CONSTRAINT = 'ck_meta_generation_review';
  END IF;
  RETURN NEW;
END $$;

-- Operator functions are invokers with no runtime grants. Only opaque
-- references and ordering evidence appear in the bounded review list.
-- Before ordering review, the first undated request could start cleanup without
-- a decision. Finish that work, then review before erasing a grant.
CREATE FUNCTION fn_meta_review_queue(p_after uuid DEFAULT NULL, p_limit int DEFAULT 25)
RETURNS TABLE(receipt_id uuid, target_id uuid, reason text, received_at timestamptz,
              issued_at timestamptz, authorized_at timestamptz, verified_at timestamptz,
              current_grant boolean)
LANGUAGE sql STABLE SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT r.id, COALESCE(s.scope_id, r.id),
    CASE WHEN s.state = 'workspace_purged' OR (s.state = 'completed' AND NOT EXISTS
           (SELECT 1 FROM workspaces WHERE id = s.workspace_id)) THEN 'purged'
         WHEN s.state = 'held' OR (s.state = 'completed' AND r.issued_at IS NULL AND NOT EXISTS
           (SELECT 1 FROM meta_deletion_decisions d WHERE d.target_id = s.scope_id
              AND d.receipt_id = r.id AND d.stage = 'order' AND d.decision = 'include'))
           THEN 'ordering_ambiguous'
         WHEN s.state = 'completed' THEN 'retained_data'
         ELSE r.review_reason END,
    r.received_at, r.issued_at, m.authorized_at, m.verified_at, m.is_current
  FROM meta_deletion_receipts r
  LEFT JOIN meta_deletion_receipt_scopes s ON s.receipt_id = r.id
  LEFT JOIN meta_identity_mappings m ON m.workspace_id = s.workspace_id
    AND m.credential_id = s.credential_id AND m.authorization_id = s.authorization_id
  WHERE (s.state IN ('held','completed','workspace_purged')
         OR r.review_reason IN ('app_unrecognized','mapping_incomplete','transit_unresolved'))
    AND (p_after IS NULL OR COALESCE(s.scope_id,r.id) > p_after)
  ORDER BY COALESCE(s.scope_id,r.id)
  LIMIT LEAST(GREATEST(COALESCE(p_limit,25),1),100)
$$;

-- Removing a scope is part of a reviewed exclusion, purge or erasure.
-- The coded case record survives. The original receipt and every status
-- link survive too. Never infer completion from a single workspace.
CREATE FUNCTION fn_meta_finish_review(p_receipt uuid)
RETURNS void LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes
                  WHERE receipt_id = p_receipt AND state NOT IN ('completed','workspace_purged'))
     AND EXISTS (SELECT 1 FROM meta_deletion_decisions WHERE receipt_id = p_receipt) THEN
    UPDATE meta_deletion_receipts SET state = 'completed', review_reason = NULL,
           completed_at = COALESCE(completed_at,now()) WHERE id = p_receipt;
  ELSIF NOT EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes
                    WHERE receipt_id = p_receipt AND disposition = 'held') THEN
    UPDATE meta_deletion_receipts SET state = 'pending', review_reason = NULL, completed_at = NULL
     WHERE id = p_receipt AND review_reason = 'ordering_ambiguous'
       AND EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes WHERE receipt_id = p_receipt);
  END IF;
END $$;

-- Never restart legacy import cleanup that already finished.
-- A legacy scope can predate the generation. The final exclusion must
-- release the exact grant even if a sibling originally froze its import.
-- Same transition as source_state.apply_past_posts_transition.
-- Restore only the current active grant. The read authority checks token
-- expiry separately, including while a refresh is still in flight.
CREATE FUNCTION fn_meta_review(p_receipt uuid, p_target uuid, p_action text, p_case uuid,
                               p_fulfilled_by uuid DEFAULT NULL)
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  v_ws uuid;
  s meta_deletion_receipt_scopes%ROWTYPE;
  r meta_deletion_receipts%ROWTYPE;
  v_stage text;
  v_prev meta_deletion_decisions%ROWTYPE;
  v_source uuid;
  v_epoch bigint;
BEGIN
  IF p_case IS NULL OR p_case = '00000000-0000-0000-0000-000000000000'
     OR p_target IS NULL OR p_receipt IS NULL OR p_action IS NULL
     OR (p_action = 'fulfilled') <> (p_fulfilled_by IS NOT NULL) THEN
    RAISE EXCEPTION 'invalid review input';
  END IF;
  v_stage := CASE WHEN p_receipt = p_target THEN 'identity'
                  WHEN p_action = 'purged' THEN 'purge' ELSE 'order' END;
  IF v_stage <> 'identity' THEN
    SELECT workspace_id INTO v_ws FROM meta_deletion_receipt_scopes
     WHERE scope_id = p_target AND receipt_id = p_receipt;
    IF FOUND THEN
      PERFORM fn_lock_source_read_prefix(v_ws);
      SELECT * INTO s FROM meta_deletion_receipt_scopes
       WHERE scope_id = p_target AND receipt_id = p_receipt FOR UPDATE;
    END IF;
  END IF;
  SELECT * INTO STRICT r FROM meta_deletion_receipts WHERE id = p_receipt FOR UPDATE;
  SELECT * INTO v_prev FROM meta_deletion_decisions
   WHERE target_id = p_target AND stage = v_stage;
  IF FOUND THEN
    IF (v_prev.receipt_id,v_prev.case_id,v_prev.decision,v_prev.fulfilled_by)
       IS NOT DISTINCT FROM (p_receipt,p_case,p_action,p_fulfilled_by) THEN
      RETURN 'replay';
    END IF;
    RAISE EXCEPTION 'review decision conflict';
  END IF;

  IF v_stage = 'identity' THEN
    IF r.review_reason IS NULL OR r.review_reason NOT IN ('app_unrecognized','mapping_incomplete')
       OR EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes WHERE receipt_id = p_receipt)
       OR p_action NOT IN ('no_match','fulfilled') THEN
      RAISE EXCEPTION 'identity review unavailable';
    END IF;
    IF p_action = 'fulfilled' AND NOT EXISTS (
      SELECT 1 FROM meta_deletion_decisions d JOIN meta_deletion_receipts x ON x.id = d.receipt_id
       WHERE d.receipt_id = p_fulfilled_by AND d.case_id = p_case AND d.stage = 'retention'
         AND x.received_at > r.received_at AND x.state = 'completed' AND NOT EXISTS
           (SELECT 1 FROM meta_deletion_receipt_scopes WHERE receipt_id = x.id)
    ) THEN
      RAISE EXCEPTION 'independent erasure evidence required';
    END IF;
  ELSIF s.scope_id IS NULL THEN
    RAISE EXCEPTION 'scope unavailable';
  ELSIF p_action = 'purged' AND s.state IN ('workspace_purged','completed')
        AND NOT EXISTS (SELECT 1 FROM workspaces WHERE id = v_ws) THEN
    NULL;
  ELSIF p_action NOT IN ('include','exclude_newer')
        OR NOT EXISTS (SELECT 1 FROM workspaces WHERE id = v_ws) THEN
    RAISE EXCEPTION 'ordering review unavailable';
  ELSIF NOT (s.state = 'completed' AND r.issued_at IS NULL)
        AND (s.state <> 'held' OR r.review_reason IS DISTINCT FROM 'ordering_ambiguous') THEN
    RAISE EXCEPTION 'ordering review unavailable';
  ELSIF p_action = 'include' THEN
    UPDATE meta_deletion_receipt_scopes
       SET state = 'pending', disposition = 'in_scope', next_attempt_at = now()
     WHERE scope_id = p_target AND state = 'held';
  ELSE
    FOR v_source IN
      WITH released AS (
      UPDATE instagram_past_posts_generations g SET lifecycle = CASE WHEN EXISTS (
        SELECT 1 FROM media_sources src
        JOIN meta_identity_mappings m ON m.workspace_id = src.workspace_id
          AND m.credential_id = g.credential_id AND m.authorization_id = g.authorization_id
          AND m.ig_account_id = g.origin_ig_account_id AND m.is_current
        JOIN oauth_credentials c ON c.id = m.credential_id AND c.workspace_id = m.workspace_id
        JOIN ig_accounts a ON a.id = m.ig_account_id AND a.workspace_id = m.workspace_id
        WHERE src.id = g.source_id AND src.workspace_id = v_ws
          AND src.current_authorization_generation_id = g.id AND c.state = 'active'
          AND c.provider = 'ig_login' AND c.ig_account_id = a.id
          AND a.state = 'active' AND NOT COALESCE((src.config->>'removed')::boolean,false)
      ) THEN 'active' ELSE 'superseded' END
      WHERE g.workspace_id = v_ws AND g.credential_id = s.credential_id
        AND g.authorization_id = s.authorization_id AND g.lifecycle = 'review_hold'
        AND g.origin_ig_account_id = s.ig_account_id
        AND NOT EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes other
          WHERE other.workspace_id = v_ws AND other.credential_id = s.credential_id
            AND other.authorization_id = s.authorization_id AND other.scope_id <> p_target)
      RETURNING source_id,lifecycle
      ) SELECT source_id FROM released WHERE lifecycle = 'active'
    LOOP
      UPDATE media_sources SET source_use_epoch = source_use_epoch + 1,
        source_epoch_transaction_id = txid_current()
       WHERE workspace_id = v_ws AND id = v_source
         AND source_epoch_transaction_id IS DISTINCT FROM txid_current()
       RETURNING source_use_epoch INTO v_epoch;
      IF FOUND THEN
        INSERT INTO audit_events(workspace_id,entity_kind,entity_id,actor_kind,detail)
          VALUES (v_ws,'instagram_source',v_source,'migration',
                  jsonb_build_object('reason','review_released','source_use_epoch',v_epoch));
      END IF;
      UPDATE media_sources SET next_sync_at = clock_timestamp(), alerted_at = NULL,
        state = CASE WHEN state = 'error' THEN 'active' ELSE state END
       WHERE workspace_id = v_ws AND id = v_source
         AND EXISTS (SELECT 1 FROM category_post_case_mix x WHERE x.workspace_id = v_ws
                      AND x.source_id = v_source AND x.effective_to IS NULL AND x.ratio > 0)
         AND EXISTS (SELECT 1 FROM media_source_destinations d WHERE d.workspace_id = v_ws
                      AND d.source_id = v_source AND d.ig_account_id = s.ig_account_id AND d.state = 'active');
    END LOOP;
  END IF;
  IF v_stage <> 'identity' AND p_action <> 'include' THEN
    DELETE FROM meta_deletion_receipt_generations WHERE receipt_id = p_receipt
      AND workspace_id = v_ws AND authorization_id = s.authorization_id AND credential_id = s.credential_id;
    DELETE FROM meta_deletion_receipt_scopes WHERE scope_id = p_target;
  END IF;
  INSERT INTO meta_deletion_decisions(receipt_id,target_id,stage,decision,case_id,fulfilled_by)
    VALUES (p_receipt,p_target,v_stage,p_action,p_case,p_fulfilled_by);
  PERFORM fn_meta_finish_review(p_receipt);
  RETURN 'recorded';
END $$;

CREATE TRIGGER tg_meta_undated_hold BEFORE INSERT ON meta_deletion_receipt_scopes
FOR EACH ROW WHEN (NEW.disposition = 'in_scope') EXECUTE FUNCTION trg_meta_undated_hold();

CREATE TRIGGER tg_meta_generation_guard BEFORE INSERT ON instagram_past_posts_generations
FOR EACH ROW EXECUTE FUNCTION trg_meta_generation_guard();

GRANT CREATE ON SCHEMA public TO svc_maintenance;
ALTER FUNCTION trg_meta_generation_guard() OWNER TO svc_maintenance;
REVOKE CREATE ON SCHEMA public FROM svc_maintenance;
REVOKE ALL ON FUNCTION trg_meta_undated_hold() FROM PUBLIC;
REVOKE ALL ON FUNCTION trg_meta_generation_guard() FROM PUBLIC;
REVOKE ALL ON FUNCTION fn_meta_review_queue(uuid, integer) FROM PUBLIC;
REVOKE ALL ON FUNCTION fn_meta_finish_review(uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION fn_meta_review(uuid, uuid, text, uuid, uuid) FROM PUBLIC;

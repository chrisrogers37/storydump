-- Reviewed local erasure. Installation changes status projection, never user data.
-- runner:postcondition SELECT to_regprocedure('public.fn_meta_erase(uuid,uuid,uuid,uuid[])') IS NOT NULL
-- runner:postcondition SELECT NOT has_function_privilege('svc_ingress', 'public.fn_meta_erase(uuid,uuid,uuid,uuid[])', 'EXECUTE')
-- runner:postcondition SELECT NOT has_function_privilege('svc_worker', 'public.fn_meta_erase(uuid,uuid,uuid,uuid[])', 'EXECUTE')

SET LOCAL search_path = public, pg_temp;

-- Owner-only, one-way minimization after the account is erased.
-- Keep all state, timestamps, caps and repeat history untouched.
CREATE OR REPLACE FUNCTION trg_intent_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.state IN ('posted','skipped','rejected','expired','failed','cancelled') THEN
    IF current_user = pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = TG_RELID))
       AND NEW.provider_account_ref = 'erased:' || OLD.ig_account_id
       AND NEW.ig_container_id IS NOT DISTINCT FROM
           (CASE WHEN OLD.ig_container_id IS NOT NULL THEN 'erased' END)
       AND NEW.ig_media_id IS NULL AND NEW.ig_permalink IS NULL AND NEW.last_error IS NULL
       AND to_jsonb(NEW) - ARRAY['provider_account_ref','ig_container_id','ig_media_id','ig_permalink','last_error']
         = to_jsonb(OLD) - ARRAY['provider_account_ref','ig_container_id','ig_media_id','ig_permalink','last_error']
       AND EXISTS (SELECT 1 FROM public.ig_accounts a WHERE a.workspace_id = OLD.workspace_id
         AND a.id = OLD.ig_account_id AND a.state = 'moved' AND a.provider_account_ref = NEW.provider_account_ref) THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'post_intent % is terminal (%) and immutable', OLD.id, OLD.state
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.state IS DISTINCT FROM OLD.state AND NOT EXISTS (
       SELECT 1 FROM post_intent_transitions t
       WHERE t.from_state = OLD.state AND t.to_state = NEW.state) THEN
    RAISE EXCEPTION 'illegal transition % -> % on post_intent %', OLD.state, NEW.state, OLD.id
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.state IS DISTINCT FROM OLD.state THEN NEW.entered_state_at := now(); END IF;
  RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION trg_past_posts_generation_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.workspace_id, NEW.source_id, NEW.id, NEW.origin_ig_account_id, NEW.credential_id, NEW.authorization_id, NEW.app_id, NEW.subject_id, NEW.authorized_at)
     IS DISTINCT FROM (OLD.workspace_id, OLD.source_id, OLD.id, OLD.origin_ig_account_id, OLD.credential_id, OLD.authorization_id, OLD.app_id, OLD.subject_id, OLD.authorized_at) THEN
    IF OLD.lifecycle = 'deleted' AND NEW.subject_id = 'erased'
       AND current_user = pg_get_userbyid((SELECT relowner FROM pg_class WHERE oid = TG_RELID))
       AND to_jsonb(NEW) - 'subject_id' = to_jsonb(OLD) - 'subject_id' THEN
      RETURN NEW;
    END IF;
    RAISE EXCEPTION 'past-posts generation identity is immutable' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END; $$;

-- A worker can attest to import cleanup only. Owner review compacts the
-- last scope after retained-data cleanup or verified workspace removal.
CREATE OR REPLACE FUNCTION fn_meta_deletion_status(p_capability_hash text)
RETURNS TABLE (o_state text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
  SELECT CASE WHEN r.state = 'completed' AND NOT EXISTS
    (SELECT 1 FROM meta_deletion_receipt_scopes s WHERE s.receipt_id = r.id)
    THEN 'completed' ELSE 'in_progress' END
    FROM meta_deletion_receipt_capabilities c
    JOIN meta_deletion_receipts r ON r.id = c.receipt_id
   WHERE c.capability_hash = p_capability_hash
$$;

-- Retained data review. Consume only the exact, already-cleaned authorization.
-- Operator executes as schema owner. No service role, provider call or bulk sweep.
-- The same authorization may be evidence for multiple receipts. All of
-- them must agree. Lock receipts in a stable order across workspaces.
-- A dated sibling cannot stand in for a legacy undated scope's decision.
-- Before the insertion guard a publish-only receipt could miss a later
-- import. Hand it back to the real cleanup path, never mark it deleted.
-- The account lock fences new intents via their foreign key. Refuse
-- outstanding work. Never cancel, settle, schedule or retry a story.
-- Historical reauthorization notifications were emitted without an intent.
-- Match only the generated template, never a substring of customer text.
CREATE FUNCTION fn_meta_erase(p_receipt uuid, p_target uuid, p_case uuid, p_reviewed_scopes uuid[])
RETURNS text LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
  s meta_deletion_receipt_scopes%ROWTYPE;
  m meta_identity_mappings%ROWTYPE;
  v_ws uuid;
  v_receipts uuid[];
  v_scopes uuid[];
  v_generations uuid[];
  v_outbox uuid[];
  v_digest text;
  v_rid uuid;
  v_decision text;
BEGIN
  IF p_receipt IS NULL OR p_target IS NULL OR p_case IS NULL
     OR p_case = '00000000-0000-0000-0000-000000000000' THEN
    RAISE EXCEPTION 'invalid erasure input';
  END IF;
  SELECT workspace_id INTO v_ws FROM meta_deletion_receipt_scopes
    WHERE scope_id = p_target AND receipt_id = p_receipt;
  IF FOUND THEN
    PERFORM fn_lock_source_read_prefix(v_ws);
    SELECT * INTO s FROM meta_deletion_receipt_scopes
     WHERE scope_id = p_target AND receipt_id = p_receipt FOR UPDATE;
  END IF;
  IF s.scope_id IS NULL THEN
    IF EXISTS (SELECT 1 FROM meta_deletion_decisions WHERE target_id = p_target
       AND receipt_id = p_receipt AND case_id = p_case AND stage = 'retention') THEN
      RETURN 'replay';
    END IF;
    RAISE EXCEPTION 'erasure scope unavailable';
  END IF;

  PERFORM scope_id FROM meta_deletion_receipt_scopes
    WHERE workspace_id = v_ws AND credential_id = s.credential_id
      AND authorization_id = s.authorization_id ORDER BY scope_id FOR UPDATE;
  SELECT array_agg(receipt_id ORDER BY receipt_id), array_agg(scope_id ORDER BY scope_id)
    INTO v_receipts, v_scopes FROM meta_deletion_receipt_scopes
    WHERE workspace_id = v_ws AND credential_id = s.credential_id AND authorization_id = s.authorization_id;
  PERFORM id FROM meta_deletion_receipts WHERE id = ANY(v_receipts) ORDER BY id FOR UPDATE;
  IF EXISTS (SELECT 1 FROM meta_deletion_receipt_scopes
      WHERE workspace_id = v_ws AND credential_id = s.credential_id AND authorization_id = s.authorization_id
        AND (ig_account_id <> s.ig_account_id OR state <> 'completed' OR disposition <> 'in_scope')) THEN
    RAISE EXCEPTION 'authorization still under review or cleanup';
  END IF;
  IF EXISTS (
    SELECT 1 FROM meta_deletion_receipt_scopes x
    JOIN meta_deletion_receipts r ON r.id = x.receipt_id
    WHERE x.workspace_id = v_ws AND x.credential_id = s.credential_id
      AND x.authorization_id = s.authorization_id AND r.issued_at IS NULL
      AND NOT EXISTS (SELECT 1 FROM meta_deletion_decisions d WHERE d.target_id = x.scope_id
        AND d.receipt_id = r.id AND d.stage = 'order' AND d.decision = 'include')
  ) THEN
    RAISE EXCEPTION 'authorization requires an ordering decision';
  END IF;
  -- A second request may have completed since the operator reviewed the
  -- evidence. Never assign it the first case without a new comparison.
  IF v_scopes IS DISTINCT FROM ARRAY(SELECT unnest(p_reviewed_scopes) ORDER BY 1) THEN
    RAISE EXCEPTION 'reviewed scopes changed';
  END IF;

  SELECT * INTO m FROM meta_identity_mappings
   WHERE workspace_id = v_ws AND ig_account_id = s.ig_account_id AND credential_id = s.credential_id
     AND authorization_id = s.authorization_id FOR UPDATE;
  IF NOT FOUND OR EXISTS (SELECT 1 FROM meta_deletion_receipts WHERE id = ANY(v_receipts)
                          AND app_identity <> m.app_identity)
     OR NOT EXISTS (SELECT 1 FROM oauth_credentials c JOIN ig_accounts a
        ON a.workspace_id = c.workspace_id AND a.id = c.ig_account_id
        WHERE c.workspace_id = v_ws AND c.id = s.credential_id AND c.ig_account_id = s.ig_account_id
          AND c.provider = 'ig_login' AND (NOT m.is_current OR a.provider_account_ref = m.account_ref)) THEN
    RAISE EXCEPTION 'authorization evidence unavailable';
  END IF;
  SELECT COALESCE(array_agg(id),'{}') INTO v_generations FROM instagram_past_posts_generations
    WHERE workspace_id = v_ws AND credential_id = s.credential_id AND authorization_id = s.authorization_id;
  IF EXISTS (SELECT 1 FROM instagram_past_posts_generations WHERE id = ANY(v_generations)
      AND (origin_ig_account_id <> s.ig_account_id OR subject_id <> m.account_ref
           OR 'instagram:' || app_id <> m.app_identity))
     OR EXISTS (SELECT 1 FROM meta_deletion_receipt_generations WHERE workspace_id = v_ws
       AND credential_id = s.credential_id AND authorization_id = s.authorization_id
       AND generation_id <> ALL(v_generations)) THEN
    RAISE EXCEPTION 'generation evidence inconsistent';
  END IF;
  IF EXISTS (SELECT 1 FROM instagram_past_posts_generations
             WHERE id = ANY(v_generations) AND lifecycle <> 'deleted') THEN
    INSERT INTO meta_deletion_receipt_generations(receipt_id,workspace_id,credential_id,
                                                 authorization_id,source_id,generation_id)
      SELECT p_receipt,v_ws,s.credential_id,s.authorization_id,source_id,id
      FROM instagram_past_posts_generations WHERE id = ANY(v_generations) AND lifecycle <> 'deleted'
      ON CONFLICT DO NOTHING;
    UPDATE meta_deletion_receipt_scopes SET state = 'pending', next_attempt_at = now()
      WHERE scope_id = p_target;
    UPDATE meta_deletion_receipts SET state = 'pending', completed_at = NULL
      WHERE id = p_receipt AND state = 'completed';
    RETURN 'requeued';
  END IF;
  IF EXISTS (SELECT 1 FROM instagram_artifacts WHERE workspace_id = v_ws AND data_generation_id = ANY(v_generations))
     OR EXISTS (SELECT 1 FROM instagram_media_index WHERE workspace_id = v_ws AND data_generation_id = ANY(v_generations))
     OR EXISTS (SELECT 1 FROM instagram_media_assets WHERE workspace_id = v_ws AND data_generation_id = ANY(v_generations))
     OR EXISTS (SELECT 1 FROM media_sources WHERE workspace_id = v_ws AND sync_checkpoint->>'generation_id' = ANY(v_generations::text[]))
     OR EXISTS (SELECT 1 FROM media_items WHERE workspace_id = v_ws AND source_data_generation_id = ANY(v_generations))
     OR EXISTS (SELECT 1 FROM instagram_operation_provenance WHERE workspace_id = v_ws AND data_generation_id = ANY(v_generations))
     OR EXISTS (SELECT 1 FROM instagram_intent_provenance WHERE workspace_id = v_ws
              AND (capture_generation_id = ANY(v_generations) OR staged_generation_id = ANY(v_generations))) THEN
    RAISE EXCEPTION 'import cleanup evidence incomplete';
  END IF;

  IF m.is_current AND EXISTS (SELECT 1 FROM media_sources WHERE workspace_id = v_ws
     AND origin_ig_account_id = s.ig_account_id AND provider = 'instagram_past_posts'
     AND NOT COALESCE((config->>'removed')::boolean,false)) THEN
    RETURN 'retire_source';
  END IF;
  IF EXISTS (SELECT 1 FROM jobs WHERE workspace_id = v_ws
      AND payload #>> '{source_read_capture,generation_id}' = ANY(v_generations::text[])
      AND state IN ('ready','leased')) THEN
    RAISE EXCEPTION 'source has unresolved work';
  END IF;
  UPDATE jobs SET payload = payload #- '{source_read_capture,account_ref}'
    WHERE workspace_id = v_ws AND payload #>> '{source_read_capture,generation_id}' = ANY(v_generations::text[])
      AND state IN ('succeeded','failed','cancelled','review_required');

  IF m.is_current THEN
    PERFORM id FROM post_intents WHERE workspace_id = v_ws AND ig_account_id = s.ig_account_id ORDER BY id FOR UPDATE;
    SELECT array_agg(id) INTO v_outbox FROM (
      SELECT o.id FROM channel_outbox o WHERE o.workspace_id = v_ws
        AND (EXISTS (SELECT 1 FROM post_intents i WHERE i.workspace_id = v_ws
               AND i.id = o.intent_id AND i.ig_account_id = s.ig_account_id)
          OR (o.intent_id IS NULL AND o.kind = 'notification' AND (
            o.payload->>'ig_account_id' = s.ig_account_id::text
            OR (NOT (o.payload ? 'ig_account_id') AND
              o.payload->>'text' = '⚠️ Instagram connection for ' || m.account_ref ||
              ' needs re-authorization. Posting for this account is paused until you reconnect it from the dashboard.'))))
        ORDER BY o.id FOR UPDATE
    ) AS notices;
    IF EXISTS (SELECT 1 FROM post_intents WHERE workspace_id = v_ws AND ig_account_id = s.ig_account_id
                AND (state NOT IN ('posted','skipped','rejected','expired','failed','cancelled')
                     OR (provider_account_ref <> m.account_ref AND provider_account_ref NOT LIKE 'manual:%')))
       OR EXISTS (SELECT 1 FROM provider_operations o JOIN post_intents i ON i.id = o.intent_id AND o.workspace_id = i.workspace_id
                  WHERE i.workspace_id = v_ws AND i.ig_account_id = s.ig_account_id AND o.state IN ('permitted','ambiguous'))
       OR EXISTS (SELECT 1 FROM channel_outbox WHERE id = ANY(v_outbox) AND state IN ('sending','pending','ambiguous'))
       OR EXISTS (SELECT 1 FROM jobs j WHERE j.workspace_id = v_ws
                  AND (j.serialization_key IN ('ig:' || m.account_ref, 'acct:' || s.ig_account_id, 'cred:' || s.credential_id)
                       OR EXISTS (SELECT 1 FROM post_intents i WHERE i.workspace_id = v_ws
                         AND i.ig_account_id = s.ig_account_id AND i.id::text = j.payload->>'intent_id'))
                  AND j.state IN ('ready','leased')) THEN
      RAISE EXCEPTION 'account has unresolved work';
    END IF;
    SELECT encode(sha256(convert_to(encrypted_payload, 'UTF8')), 'hex') INTO v_digest
      FROM oauth_credentials WHERE id = s.credential_id;
    -- Neither Add nor a typed handle proves the Instagram identity.
    -- Expire all first connects, including exchanges in flight, and
    -- reconnects for this account. Other accounts can still reconnect.
    UPDATE oauth_states SET consumed_at = COALESCE(consumed_at, now()), expires_at = clock_timestamp()
      WHERE workspace_id = v_ws AND provider = 'ig_login'
        AND (purpose = 'connect' OR reconnect_target IS NULL OR reconnect_target = s.ig_account_id)
        AND expires_at > clock_timestamp();
    UPDATE oauth_credentials SET state = 'revoked', encrypted_payload = '', expires_at = NULL, next_refresh_at = NULL
      WHERE workspace_id = v_ws AND id = s.credential_id;
    INSERT INTO audit_events(workspace_id,entity_kind,entity_id,from_state,to_state,actor_kind,detail)
      VALUES (v_ws,'oauth_credential',s.credential_id,'revoked','revoked','migration',
              jsonb_build_object('event','manual_withdrawal_required','provider','ig_login','grant_digest',v_digest));
    UPDATE ig_accounts SET state = 'moved', provider_account_ref = 'erased:' || id,
      handle = NULL, display_name = NULL, next_slot_at = NULL
      WHERE workspace_id = v_ws AND id = s.ig_account_id;
    DELETE FROM oauth_connection_results WHERE workspace_id = v_ws AND ig_account_id = s.ig_account_id;
    UPDATE provider_operations o SET response_ref = NULL FROM post_intents i
      WHERE i.id = o.intent_id AND o.workspace_id = i.workspace_id AND i.workspace_id = v_ws AND i.ig_account_id = s.ig_account_id
        AND o.state IN ('succeeded','failed') AND o.response_ref IS NOT NULL;
    UPDATE channel_outbox SET payload = jsonb_build_object('v',1,'redacted',true,'kind',kind)
      WHERE workspace_id = v_ws AND id = ANY(v_outbox) AND state IN ('sent','failed','superseded')
        AND payload->>'redacted' IS DISTINCT FROM 'true';
    UPDATE category_post_case_mix x SET category = 'Removed Instagram source' FROM media_sources src
      WHERE x.workspace_id = v_ws AND src.workspace_id = v_ws AND x.source_id = src.id
        AND src.origin_ig_account_id = s.ig_account_id AND src.provider = 'instagram_past_posts';
    UPDATE jobs j SET serialization_key = 'erased:' || j.id
      WHERE j.workspace_id = v_ws AND j.state IN ('succeeded','failed','cancelled','review_required')
        AND ((j.payload->>'ig_account_id' = s.ig_account_id::text AND j.serialization_key = 'ig:' || m.account_ref) OR EXISTS
          (SELECT 1 FROM post_intents i WHERE i.workspace_id = v_ws AND i.ig_account_id = s.ig_account_id
            AND j.payload->>'intent_id' = i.id::text AND j.serialization_key = 'ig:' || i.provider_account_ref));
    UPDATE post_intents SET provider_account_ref = 'erased:' || ig_account_id,
      ig_container_id = CASE WHEN ig_container_id IS NOT NULL THEN 'erased' END,
      ig_media_id = NULL, ig_permalink = NULL, last_error = NULL
      WHERE workspace_id = v_ws AND ig_account_id = s.ig_account_id;
    v_decision := 'erased_current';
  ELSE
    v_decision := 'erased_past';
  END IF;
  UPDATE instagram_past_posts_generations SET subject_id = 'erased' WHERE id = ANY(v_generations);
  DELETE FROM meta_identity_mappings WHERE workspace_id = v_ws AND credential_id = s.credential_id
    AND authorization_id = s.authorization_id;
  INSERT INTO meta_deletion_decisions(receipt_id,target_id,stage,decision,case_id)
    SELECT receipt_id,scope_id,'retention',v_decision,p_case FROM meta_deletion_receipt_scopes
    WHERE workspace_id = v_ws AND credential_id = s.credential_id AND authorization_id = s.authorization_id;
  DELETE FROM meta_deletion_receipt_generations WHERE workspace_id = v_ws
    AND credential_id = s.credential_id AND authorization_id = s.authorization_id;
  DELETE FROM meta_deletion_receipt_scopes WHERE workspace_id = v_ws
    AND credential_id = s.credential_id AND authorization_id = s.authorization_id;
  FOREACH v_rid IN ARRAY v_receipts LOOP
    PERFORM fn_meta_finish_review(v_rid);
  END LOOP;
  RETURN v_decision;
END $$;

REVOKE ALL ON FUNCTION fn_meta_erase(uuid, uuid, uuid, uuid[]) FROM PUBLIC;

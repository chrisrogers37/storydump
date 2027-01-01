-- The existing tenant-scoped intent owns the review for exactly its live lifetime.
-- runner:postcondition SELECT count(*)=1 FROM pg_attribute WHERE attrelid='public.post_intents'::regclass AND attname='owner_publication' AND atttypid='jsonb'::regtype AND NOT attnotnull AND NOT attisdropped
-- runner:postcondition SELECT count(*)=1 FROM pg_trigger WHERE tgrelid='public.post_intents'::regclass AND tgname='tg_owner_publication' AND tgfoid='public.trg_owner_publication()'::regprocedure AND tgenabled='O' AND NOT tgisinternal
-- runner:postcondition SELECT NOT has_function_privilege('svc_ingress','public.trg_owner_publication()','EXECUTE') AND NOT has_function_privilege('svc_worker','public.trg_owner_publication()','EXECUTE')

-- runner:postcondition SELECT has_function_privilege('svc_worker','public.fn_claim_job(text,text,interval,integer,boolean,integer)','EXECUTE') AND NOT has_function_privilege('svc_ingress','public.fn_claim_job(text,text,interval,integer,boolean,integer)','EXECUTE') AND position('p_publication_protocol' in pg_get_functiondef('public.fn_claim_job(text,text,interval,integer,boolean,integer)'::regprocedure)) > 0
-- runner:postcondition SELECT count(*)=1 FROM pg_trigger WHERE tgrelid='public.jobs'::regclass AND tgname='tg_reviewed_job' AND tgfoid='public.trg_reviewed_job()'::regprocedure AND tgenabled='O' AND NOT tgisinternal
SET LOCAL search_path = public, pg_temp;

ALTER TABLE post_intents ADD COLUMN owner_publication jsonb;

-- A retry can abandon an upload or a container, never the decision that
-- authorized it. The terminal write is the last chance to clear the hashes.
CREATE FUNCTION trg_owner_publication() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF NEW.state IN ('posted','skipped','rejected','expired','failed','cancelled') THEN
    NEW.owner_publication := NULL;
  ELSIF OLD.owner_publication IS NOT NULL THEN
    IF (NEW.owner_publication - 'transit' - 'container') IS DISTINCT FROM
       (OLD.owner_publication - 'transit' - 'container') THEN
      RAISE EXCEPTION 'reviewed publication is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.transit_asset_ref IS NULL THEN
      NEW.owner_publication := NEW.owner_publication - 'transit';
    END IF;
    IF NEW.ig_container_id IS NULL THEN
      NEW.owner_publication := NEW.owner_publication - 'container';
    END IF;
  ELSIF NEW.owner_publication IS NOT NULL AND (
    NEW.state <> 'approved' OR NEW.publish_step <> 'none'
    OR NEW.transit_asset_ref IS NOT NULL OR NEW.ig_container_id IS NOT NULL
    OR jsonb_typeof(NEW.owner_publication) <> 'object'
    OR NEW.owner_publication->'v' IS DISTINCT FROM '1'::jsonb
    OR coalesce(NEW.owner_publication->>'target','') !~ '^[0-9a-f]{64}$'
    OR coalesce(NEW.owner_publication->>'image','') !~ '^[0-9a-f]{64}$'
    OR NEW.owner_publication - ARRAY['v','target','image'] <> '{}'::jsonb
  ) THEN
    RAISE EXCEPTION 'invalid reviewed publication' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER tg_owner_publication
  BEFORE UPDATE OF state, owner_publication, transit_asset_ref, ig_container_id ON post_intents
  FOR EACH ROW WHEN (OLD.owner_publication IS NOT NULL OR NEW.owner_publication IS NOT NULL)
  EXECUTE FUNCTION trg_owner_publication();

REVOKE ALL ON FUNCTION trg_owner_publication() FROM PUBLIC;

CREATE FUNCTION fn_claim_job(p_lane text,p_worker text,p_lease interval,p_ws_lane_cap int,p_past_posts_enabled boolean,p_publication_protocol integer)
RETURNS SETOF jobs LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
DECLARE candidate record; selected jobs; refusal text; source_prefix_applied boolean;
BEGIN
 FOR candidate IN SELECT j.id,j.workspace_id,j.kind FROM jobs j
  WHERE j.state='ready' AND j.lane=p_lane AND j.run_at<=now()
  ORDER BY j.run_at,j.id
 LOOP
  BEGIN
   source_prefix_applied:=false;
   IF candidate.workspace_id IS NOT NULL AND candidate.kind IN ('sync_media_source','first_ingest_chunk','convert_source_mix') THEN
    IF NOT pg_try_advisory_xact_lock(hashtextextended('sources:'||candidate.workspace_id,0)) THEN
     RAISE SQLSTATE 'P0002';
    END IF;
    PERFORM fn_lock_source_read_prefix(candidate.workspace_id);
    source_prefix_applied:=true;
   END IF;
   SELECT j.* INTO selected FROM jobs j WHERE j.id=candidate.id AND j.state='ready' AND j.run_at<=now()
    AND NOT EXISTS(SELECT 1 FROM jobs h WHERE h.serialization_key=j.serialization_key AND h.state='leased')
    AND NOT EXISTS(SELECT 1 FROM provider_quarantine q WHERE q.workspace_id=j.workspace_id
     AND q.scope_ref=j.serialization_key AND q.quarantined_until>now())
    AND (j.workspace_id IS NULL OR (SELECT count(*) FROM jobs w WHERE w.state='leased' AND w.lane=j.lane
     AND w.workspace_id=j.workspace_id)<p_ws_lane_cap)
    FOR UPDATE OF j SKIP LOCKED;
   IF NOT FOUND THEN RAISE SQLSTATE 'P0002'; END IF;
   -- Legacy workers cannot enforce a reviewed file or destination. Skip
   -- that Story, including any replacement job, without leasing it.
   IF selected.kind='publish_pipeline' AND p_publication_protocol IS DISTINCT FROM 1
     AND selected.payload ? 'publication_protocol' THEN
    RAISE SQLSTATE 'P0002';
   END IF;
   IF selected.kind IN ('sync_media_source','first_ingest_chunk','convert_source_mix') AND
    (NOT source_prefix_applied OR selected.workspace_id IS DISTINCT FROM candidate.workspace_id) THEN
    RAISE SQLSTATE 'P0002';
   END IF;
   refusal:=NULL;
   IF selected.kind IN ('sync_media_source','first_ingest_chunk') THEN
    refusal:=fn_source_job_read_reason(selected.workspace_id,selected.payload,p_past_posts_enabled);
   END IF;
   IF refusal IS NOT NULL THEN
    UPDATE jobs SET state='failed',payload=payload||jsonb_build_object('source_read_refusal',refusal)
     WHERE id=selected.id AND state='ready';
    CONTINUE;
   END IF;
   RETURN QUERY UPDATE jobs SET state='leased',locked_by=p_worker,lease_token=gen_random_uuid(),
    locked_until=now()+p_lease,attempts=attempts+1 WHERE id=selected.id AND state='ready' RETURNING jobs.*;
   RETURN;
  EXCEPTION WHEN no_data_found THEN NULL;
  END;
 END LOOP;
END $$;

CREATE OR REPLACE FUNCTION fn_claim_job(p_lane text,p_worker text,p_lease interval,p_ws_lane_cap int,p_past_posts_enabled boolean)
RETURNS SETOF jobs LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,public,pg_temp AS $$
 SELECT * FROM fn_claim_job(p_lane,p_worker,p_lease,p_ws_lane_cap,p_past_posts_enabled,0)
$$;


GRANT CREATE ON SCHEMA public TO svc_claim;
ALTER FUNCTION fn_claim_job(text,text,interval,integer,boolean,integer) OWNER TO svc_claim;
REVOKE CREATE ON SCHEMA public FROM svc_claim;
REVOKE ALL ON FUNCTION fn_claim_job(text,text,interval,integer,boolean,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION fn_claim_job(text,text,interval,integer,boolean,integer) TO svc_worker;

-- Jobs minted on a retry, including by an earlier API, must use the same
-- publication protocol. Run under the inserting tenant's own authority.
CREATE FUNCTION trg_reviewed_job() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public,pg_temp AS $$
BEGIN
  IF EXISTS(SELECT 1 FROM post_intents i WHERE i.workspace_id=NEW.workspace_id
            AND i.id=CASE WHEN NEW.payload->>'intent_id' ~* '^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'
                          THEN (NEW.payload->>'intent_id')::uuid END
            AND i.owner_publication IS NOT NULL) THEN
    NEW.payload:=NEW.payload||'{"publication_protocol":1}'::jsonb;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER tg_reviewed_job BEFORE INSERT ON jobs
FOR EACH ROW WHEN (NEW.kind='publish_pipeline') EXECUTE FUNCTION trg_reviewed_job();

REVOKE ALL ON FUNCTION trg_reviewed_job() FROM PUBLIC;

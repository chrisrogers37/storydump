-- Reference rows: the post-intent state transitions the ledger allows.

INSERT INTO post_intent_transitions (from_state, to_state) VALUES
  ('scheduled', 'prompt_pending'),
  ('scheduled', 'expired'),
  ('scheduled', 'cancelled'),
  ('prompt_pending', 'awaiting_approval'),
  ('prompt_pending', 'failed'),
  ('prompt_pending', 'expired'),
  ('prompt_pending', 'cancelled'),
  ('awaiting_approval', 'approved'),
  ('awaiting_approval', 'posted'),
  ('awaiting_approval', 'skipped'),
  ('awaiting_approval', 'rejected'),
  ('awaiting_approval', 'expired'),
  ('awaiting_approval', 'cancelled'),
  ('approved', 'publishing'),
  ('approved', 'expired'),
  ('approved', 'cancelled'),
  ('publishing', 'posted'),
  ('publishing', 'publishing_ambiguous'),
  ('publishing', 'failed'),
  ('publishing', 'review_required'),
  ('publishing_ambiguous', 'posted'),
  ('publishing_ambiguous', 'failed'),
  ('publishing_ambiguous', 'review_required'),
  ('review_required', 'posted'),
  ('review_required', 'approved'),
  ('review_required', 'failed'),
  ('review_required', 'cancelled'),
  ('publishing', 'approved'),
  ('approved', 'review_required'),
  ('scheduled', 'review_required'),
  ('prompt_pending', 'review_required'),
  ('awaiting_approval', 'review_required')
ON CONFLICT DO NOTHING;

INSERT INTO enrollment_policy (singleton, revision, mode, used, effective_at)
  VALUES (true, 1, 'compatibility', 0, CURRENT_TIMESTAMP);

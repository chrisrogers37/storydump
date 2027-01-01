### Tests

- **The tenancy gate runs on the built schema.** A test builds the schema from the migrations and from the code and runs `scripts/tenancy_gate.py` on both: every table that belongs to a workspace has RLS on, a policy and the same owner posture.

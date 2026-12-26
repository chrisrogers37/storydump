### Tests

- **Each test shard now flags unexplained skips (#113).** The suite checks heartbeat recovery and chat pacing limits and restores the exact job constraint after testing it.
- **Production provider policies must keep every guard enabled (#116).** The helper for disabling guards now lives in test fixtures. Tests check the default policy and the named policies for email and Instagram.
- **Video size checks now use the readiness probe's own observation in tests (#119).** The cases cover the exact limit and one byte over it.

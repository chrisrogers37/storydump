"""The fallbacks the target tier reads for the three TTL columns that may be NULL.

A workspace's product settings are columns on `workspaces`
(`workspaces.SETTINGS_COLUMNS`), an account's overrides columns on
`ig_accounts`, and both move only through the command port. The values a
workspace STARTS with are the DDL's defaults (`identity_and_tenancy.py`), but for its schedule
and `tz`, which `workspaces._create_workspace` names, never a constant here. What
this module has is the fallback for the three columns `identity_and_tenancy.py` declares NULL:
`command_executors.py` reads `DEFAULT_SKIP_TTL_DAYS` for a skip on a
workspace with no `skip_ttl_days`, `intent_ledger.py` reads
`DEFAULT_REPOST_TTL_DAYS` for a repost lock with no `repost_ttl_days`, and
`DEFAULT_APPROVAL_TTL_MINUTES`, for a workspace with no `approval_ttl_minutes`,
is read by the reaper that expires a waiting story and by the reads that say
until when it waits. Once a setting is saved the column has a value and the
constant is not consulted. There is no environment-variable override for a product
setting. `tests/src/config/test_defaults.py` keeps this file at
what is read.
"""

# Lock TTLs (days): the fallback for a NULL column
DEFAULT_REPOST_TTL_DAYS = 30
DEFAULT_SKIP_TTL_DAYS = 45

# How long a story waits for a decision (minutes): the fallback for a NULL column
DEFAULT_APPROVAL_TTL_MINUTES = 24 * 60

### Tests

- **CI runs the database tests of the workspace read connections.** One test shard runs `tests/owner_reads/postgres.py` with the documented options and the PostgreSQL 17 server programs. The tests of "Sign out of all devices" call the functions the product uses, and two functions nothing calls are removed. One test counts its time limit from the last check before the reply and also sends a reply in time.

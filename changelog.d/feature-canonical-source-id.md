### Fixed

- **Sync now queues no second sync of a source, however its id is written (#91).** An id in upper case, without hyphens or in braces now names the same waiting sync, so the answer is that one is already queued, and the job carries the id as the database writes it. Syncing a source, removing a member and removing an account refuse a value that is not an id as `invalid_args`, by the argument's name.

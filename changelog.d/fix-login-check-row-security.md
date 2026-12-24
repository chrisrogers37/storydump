### Changed

- **The database login check covers table owners and superusers everywhere (#94).** `bypassrls` is true for every login that row-level security does not bind, in the worker's log at start, the API's operating details and `storydump posture`. The API and the worker log a warning when they start with such a login.

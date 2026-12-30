### Fixed

- **Idle health probes could exhaust worker connections (#115).** The worker now closes idle and excess probes and supports a configurable health bind address.
- **Release tracking could drift between the API and worker (#109).** Both now read the same commit setting for source mix conversion and past-posts runs.

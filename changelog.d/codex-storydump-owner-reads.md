### Tests

- **Try two read-only workspace operations with synthetic data.** An isolated Settings preview and local CLI and MCP fixtures demonstrate workspace selection, limited results and access withdrawal. The deployed app and installed CLI are unchanged.
- **Check revocation against an isolated PostgreSQL database.** Synthetic connections exercise individual revocation, personal stop across workspaces, and reads already in progress. No migration or live connector is enabled.

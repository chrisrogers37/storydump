### Fixed

- **Stop a pending connection in the offline Settings preview.** “Stop all my connections” now works during first-time setup, even with no active connections.
- **Reject malformed request IDs in the MCP fixture.** A request ID with an unpaired Unicode surrogate now returns a JSON-RPC invalid request error before any read runs.

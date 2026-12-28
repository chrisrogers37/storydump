### Security

- **Signing out everywhere reports how many sessions and personal API tokens ended (#90).** The counts exclude workspace service identities. Signing out also stops a pending token request from using an ended session.
- **Production requires a verified database login before serving traffic or starting work (#94).** Temporary database outages retry while the service stays unready. An unsafe login or missing protection stops startup with a specific diagnostic.

### Changed

- **Workspace read connections can be rehearsed with the hosted client profiles.** Settings, the CLI and two MCP clients share the same read operations. Enrollment remains disabled.

### Fixed

- **Drive connections require an active workspace when sign-in finishes (#258).** A workspace closing during sign-in cannot gain a new Drive connection.
- **Slow response bodies respect the original request deadline (#258).** A lost answer to a one-time request still requires reconciliation.

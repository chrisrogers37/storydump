### Security

- **Expired sign-in and connection data now ages out in the hourly cleanup (#103).** The worker keeps OAuth states for a 30-minute grace period and ended sessions for 30 days. It preserves command replay records and live connections.
- **CLI storage errors keep keychain details private (#258).** The CLI checks the OS store separately from the credential it reads. A workspace read with an invalid stored issue time stops before using either credential.

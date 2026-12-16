### Tests

- **Cover the rendered waitlist and sign-in controls (#142).** Verify that a typo hint waits for the next press, failed submissions can retry immediately, visitors can correct an address without storing it in the browser, and sign-in still links to the waitlist.

### Security

- **Update the version parser used by the web image library (#158).** Pin the patched semver release for Sharp within its existing dependency range.

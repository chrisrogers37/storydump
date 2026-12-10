### Security

- **The web app's development tooling takes cross-spawn 7.1.2.** It was 7.0.6, which GHSA-ghv9-86vm-4v8m, GHSA-m6qr-m48x-3xhh and GHSA-w3gc-668g-rf8f affect; 7.1.2 carries the fixes for all three. eslint and shadcn bring it in, and every range that asks for it already admits 7.1.2, so only the lockfile changes.

### Security

- **The web app takes dompurify 3.5.1.** It was 3.4.17, which GHSA-hrxw-jjj6-2g2j and GHSA-qm7q-q8h9-jg8q affect; 3.5.1 carries the fixes for both. It comes in through posthog-js, whose range already admits it.

### Changed

- **Five development dependencies of the web app move within their ranges.** body-parser goes from 2.3.0 to 2.4.0 and, with it, iconv-lite from 0.7.2 to 0.7.3; ip-address from 10.7.2 to 10.7.4; the top-level zod from 4.3.6 to 4.6.6, while shadcn's zod 3.25.76 stays; and brace-expansion from 5.0.12 to 5.0.13 under `@ts-morph/common` and from 1.1.21 to 1.1.22 at the top level. Only the lockfile changes.

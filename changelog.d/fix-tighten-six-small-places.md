### Changed

- **Campaign tags with an `@` or a control character are left out (#144).** That goes for a `utm_source`, `utm_medium` or `utm_campaign` value in a page's address, for the site's analytics and for the waitlist. An encoded `@` counts too. Of any other value the first 100 characters are kept.
- **The waitlist takes a visitor's address only from `x-real-ip` (#144).** Without that header the site names no visitor to the API, and such calls share one limit.
- **An unreadable answer to an Instagram token refresh is tried again (#144).** That is a 200 that is not a JSON object, or whose expiry is not a number, as well as one without a token.
- **Two of the tools that CI installs are pinned to the versions it runs today (#144).** So is `pip` in the test shards. The nixpkgs archive with ffmpeg is checked against its hash, and the changelog check reads the base branch from a variable.

### Documentation

- **The CI guide lists the one secret CI uses (#144).** It is `PRIVATE_IDENTIFIERS`.

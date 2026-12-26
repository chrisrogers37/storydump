### Security

- **API access logs hide admission tokens in misdirected claim links (#258).** The log filter masks everything after `/claim/`.
- **The CLI checks the API host before using a token saved with `--insecure-storage` (#258).** Older files have no host recorded. Check the API address and run `storydump login --insecure-storage` again to replace one.

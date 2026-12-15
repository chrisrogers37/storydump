### Added

- **The API's host serves a robots.txt that disallows all crawling.** `GET /robots.txt` on the API answers with two plain text lines, `User-agent: *` and `Disallow: /`, which ask every crawler to stay off every path on that host. Like `/health`, it needs no sign-in and opens no database connection.

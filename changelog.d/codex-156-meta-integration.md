### Changed

- **See how Storydump uses Instagram history before connecting an account (#156).** The connection dialog and privacy policy explain optional past posts, saved feed details, temporary copies and deletion requests.
- **Instagram deletion requests stay open through review of retained data (#156).** A verified request can remove imported history and a matching connection. If the request date is uncertain, an owner must check which connections it covers. Older status links can show review in progress again.

### Fixed

- **Instagram connections check both permissions before saving (#156).** If Storydump cannot verify account access and publishing, the previous connection stays unchanged. The sign-in screen explains how to check access.
- **The CLI points to Queue when Telegram notifications are unavailable (#156).** You can still review Stories waiting for a decision on the web.

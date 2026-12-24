### Changed

- **See how Storydump uses Instagram history before connecting an account (#156).** The connection dialog and privacy policy explain optional past posts, saved feed details, temporary copies and deletion requests.
- **Instagram deletion requests stay open through review of retained data (#156).** A verified request can remove imported history and a matching connection. The account stays connected and can keep posting until a person has reviewed the request, and the privacy policy says so. If the request date is uncertain, an owner must check which connections it covers. Older status links can show review in progress again.

### Fixed

- **Instagram connections check both permissions before saving (#156).** If Storydump cannot verify account access and publishing, it leaves the previous saved connection unchanged. The connection error screen explains why earlier Instagram access may still need attention. A delayed return from Instagram can no longer replace a newer connection.
- **Connecting Instagram sends its one-time code once (#111).** When Instagram's answer is lost, or is a redirect, the code is not sent again and the page asks to check the saved account first. A connection that never opened is still tried again.
- **Protect reviewed Instagram deletion requests from overlapping changes (#156).** The upgrade holds undated requests for review before cleanup starts. Cleanup already underway can finish. Erasure stops if the reviewed list changes. Erasing a current connection expires unfinished first connections in that workspace and reconnects for the erased account.
- **The CLI points to Queue when Telegram notifications are unavailable (#156).** You can still review Stories waiting for a decision on the web.

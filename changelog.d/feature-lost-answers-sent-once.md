### Fixed

- **A Story whose publish was answered by a redirect the app refuses is not published again on its own (#111).** The publish may have gone through, so the Story is parked and checked with Instagram, as after a lost answer. A call that was refused before it was sent is still retried.
- **Google sign-in and the Drive connect send their one-time code once (#111).** When Google's answer is lost, or is a redirect, the code is not sent again and the page asks to try again. A connection that never opened is still tried again.

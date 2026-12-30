### Changed

- **The web app's types say what the API sends (#107).** An item's `auto_approve`, a folder's `removed` and `approval_mode`, and the fields of `/me` are no longer optional, and a Story's `published_via` is one of its three values. The session no longer has a state for a membership list the API could not read, because `/me` has no such answer, and the schedule editor's unknown role goes with it. Code that nothing used is gone. The sample workspace has the API's 45 days for a skipped item. A test reads the names of `/me`'s fields from the API's source. Nothing looks different.

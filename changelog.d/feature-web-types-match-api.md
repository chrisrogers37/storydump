### Changed

- **The web app's types say what the API sends (#107).** Fields the API always sends are no longer optional, a Story's `published_via` is one of its three values, and the states for answers `/me` never gives are gone, as is code that nothing used. The sample workspace has the API's 45 days for a skipped item. A test reads the names of `/me`'s fields from the API's source. Nothing looks different.

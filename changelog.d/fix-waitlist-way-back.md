### Added

- **A Use another address button on the waitlist form (#156).** In a browser that has joined, the form says "You're already on the list!", and the button under it brings the form back, on the home page and the use-case pages. The browser still stores only that it signed up, never an address.

### Changed

- **A waitlist signup without a clear answer says it is safe to try again (#156).** When the service is slow, cannot be reached or answers with an error, the form says "We couldn't confirm your signup. It's safe to try again." and no longer marks the address as invalid. The list keeps one entry per address, so a repeat adds no second entry.
- **A visitor over their own signup limit is asked to wait a minute (#156).** The form says "Please try again in a minute." and no longer marks the address as invalid. People behind one network address share this limit.

### Added

- **The Schedule dialog says why an item can't be scheduled (#157).** When an item stops qualifying after the page loaded, for example because its source was turned off, the dialog gives the reason and the next step, such as the part of Settings where an owner or admin can change it. When the item already has a Story on that account, the dialog gives that Story's time and links to its day on the Calendar, or to the Queue once the time has passed.

### Fixed

- **A Schedule request that gets no answer no longer reads as a failure (#157).** The dialog says that it couldn't confirm whether the Story was planned. Press the button again with nothing changed and it asks about the same request: a Story that was already planned shows as planned, and it is not planned twice.

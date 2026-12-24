### Fixed

- **Storydump works on PostgreSQL 17.12 (#97).** Adding the bot to a Telegram group that belongs to another workspace gets its answer again instead of an error, and the calendar's month and day read only their part of the stories again. The schema comparison leaves out the version mark 17.12 puts on each column. CI uses `postgres:17` again.

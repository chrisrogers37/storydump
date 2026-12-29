### Changed

- **The scheduling monitor and `storydump health` no longer need the count of finished system jobs.** Both checked `worker.succeeded_ever` in the answer of `/health/scheduling` only for being a number and never judged by it. The age beside it says it all: `worker.last_success_age_seconds` is null when no system job has ever finished, and `0` when one finished just now. Every verdict stays as it was, and an answer with or without the count reads the same.

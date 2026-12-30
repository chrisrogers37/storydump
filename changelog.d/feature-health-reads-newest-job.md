### Fixed

- **The scheduling health check stays quick however many jobs have finished.** `/health/scheduling` counted every system job that ever finished, so it took longer each month and would in time have answered 503 for a healthy worker. It now reads the newest finished job and the overdue ones. The count, `worker.succeeded_ever`, is gone from its answer and from what `storydump health` prints. A `storydump health` from a checkout that still reads the count calls the new answer unreachable: update the checkout.

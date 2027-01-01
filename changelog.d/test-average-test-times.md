### Tests

- **The test shards divide the suite by the mean of six runs.** `.test_durations` came from one run, whose times also carry the speed of the machines it ran on. It is now each test's mean time over the six green runs, or over those that have the test, so the five shards get more even shares. `documentation/guides/ci-cd-pipeline.md` has the commands that refresh it.

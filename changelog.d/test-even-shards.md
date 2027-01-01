### Tests

- **The test shards divide the suite by current times (#314).** `.test_durations` is the merged record of a green run on `main`, so the five shards get about the same share. The 2,000-post onboarding cases run on request, together with the 10,000-post ones: `RUN_ONBOARDING_10K=1`. The 100 and 500-post cases run on every pull request.

### Tests

- **Three tests count a renewed token's expiry from now.** It was a fixed date. Once that had passed, the publish pipeline rightly refused the token, and the test that publishes failed.

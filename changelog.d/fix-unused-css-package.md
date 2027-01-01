### Removed

- **The web app no longer installs the `shadcn` package, which it doesn't use.** Of its stylesheet only the two accordion animations reached the site, and `tw-animate-css` has both. `landing/package-lock.json` goes from 927 to 678 packages, and everything else in it stays as it was.

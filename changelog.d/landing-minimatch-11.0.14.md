### Changed

- **The web app's development tools take newer minimatch, postcss-selector-parser, semver and flatted.** minimatch goes from 11.0.9 to 11.0.14 under `@typescript-eslint/typescript-estree` and `@ts-morph/common` and, with it, `@isaacs/nonrecursive-glob-match` from 1.1.0 to 1.1.4; postcss-selector-parser from 7.1.6 to 7.1.8; semver from 6.3.1 to 6.3.2 at the top level and from 7.7.4 to 7.8.6 under is-bun-module; and flatted from 3.4.4 to 3.6.1. cssesc, which nothing asks for any more, goes. Only the lockfile changes.

### Changed

- **Checking which files an Instagram account can use reads its locks and unfinished stories once.** The database function behind it, `fn_source_asset_suitability`, looked both up again for every file it judged. It now reads each once, grouped by file, and every answer is the same. Scheduling and approving a story ask it, and so do slot planning and the days of content left on the Overview for a workspace on the source-keyed posting mix. Migration `014_suitability_reads_once.sql` replaces the function in place.

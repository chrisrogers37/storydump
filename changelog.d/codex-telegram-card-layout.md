### Changed

- **Telegram approval cards now show Post now in every workspace.** If direct publishing is off, tapping Post now explains how to enable it and leaves the Story waiting. After an owner or admin turns it on, the same card works on the next tap.

### Security

- **CI checks that Storydump avoids Pillow’s ImageMath code.** The audit exempts only CVE-2026-137940 on Pillow 13.0.0 while tracked Python files reference neither ImageMath nor its native module.

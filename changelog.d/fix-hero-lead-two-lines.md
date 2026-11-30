### Fixed

- **On short laptop screens the hero's lead stays on two lines, so the waitlist form shows without scrolling on 1366×768 screens (#139).** On screens at least 1024 px wide and under 832 px tall, the hero's text column is a little wider (1.2 parts of the row to the demo's 1, from 1.1) and the lead uses the column's full width, so the lead keeps two lines beside the 6.5rem heading and the form ends 638 px down the page. That is inside the first screen on 1366×768, 1280×800, 1440×900 and 1536×864 screens. On a 1280×720 screen the form still ends below the first screen.

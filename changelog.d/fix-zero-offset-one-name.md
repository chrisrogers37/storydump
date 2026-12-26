### Fixed

- **London's winter time reads the same from the server and in Chrome.** The server wrote "9:00 AM GMT" and Chrome "9:00 AM GMT+0". React met two texts for one time and drew the Queue again while the page started. Both now say "GMT".

### Tests

- **The pictures on a pull request wait until the page answers a click.** A button shows before the page runs, and a click on it was lost until then. The function that opens each page now waits until React has taken over every button on it. The time limits stay as they are.

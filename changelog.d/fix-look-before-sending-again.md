### Changed

- **Storydump checks whether a story went out before it sends it again.** Instagram can answer the call that publishes a story with an error that doesn't say whether the story went out, such as a server error. Storydump then reads the story's container on Instagram first. If it is published, the story is posted. If it is ready, Storydump may try again. If it can't be read before the tries are used up, nothing more is sent: the story goes to Needs review, and its card says that Instagram's answer did not say whether it posted the story.

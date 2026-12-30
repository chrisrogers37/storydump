### Fixed

- **Messages no longer wait for a Telegram chat that is gone (#156).** When the bot is removed from a group or the group is deleted, the first message that fails ends the link to it, and the other messages for that chat now end too. They no longer count as waiting, and the deletion of Instagram past posts no longer waits for them. A group that became a supergroup keeps the messages still waiting.

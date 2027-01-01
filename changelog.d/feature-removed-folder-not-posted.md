### Fixed

- **An approved Story isn't posted once its Drive folder is removed (#312).** Right before it posts a Story, the worker looks whether its item is still in the library. If the item's folder was removed after the approval, the Story goes to review and says so, in the Queue and in Telegram. Post again is refused for such an item, and the Queue no longer offers it. "I posted it myself" and Give up stay. A Story is still posted when the folder is picked again in time or another connected folder has the item, and a folder that is only disconnected is tried again as before.

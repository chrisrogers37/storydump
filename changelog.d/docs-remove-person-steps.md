### Documentation

- **More steps in the guide for deleting a user.** Both blocks delete the invitations sent to the person, their waitlist entry, the emails to them on the job queue and the bindings of their private chat. The erase block also empties the verified email.

### Tests

- **The test of those steps reads every table.** It gives an invented person an email, a Telegram ID and a name that exist nowhere else, runs each block as the guide has it, and looks for all three in the whole database. Every text column whose name says it is an email address has to be one the test fills.

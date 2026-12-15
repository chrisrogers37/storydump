### Security

- **A web session stays on the site that issued it.** Existing sessions end at cutover, and users sign in again. In production the web relay authenticates the visitor address used for sign-in rate limits.
- **An admission link lasts seven days and each admission grants one signup.** Google accounts using a third-party mailbox prove control of that address before it grants access. Verification emails go only to eligible sign-ins. A changed mailbox invalidates its earlier code, and setup reminders require current proof of the recipient address.
- **Production waitlist intake requires the site credential.** Accepted signups share an aggregate limit in every environment.
- **Provider credentials travel over HTTPS within one origin.** Instagram profile lookups carry the credential in the authorization header.
- **Instagram connections retain their grant identity across refresh, removal and Meta callbacks.** Local removal stops use in that workspace, and the operator can distinguish a pending provider withdrawal.
- **The latest connection request wins for a specific Instagram destination or workspace Drive grant.** An earlier callback that finishes later cannot replace the newer connection.
- **Disconnecting Google Drive stops access and cancels pending connections in that workspace.** A manual withdrawal record shows when the account owner can withdraw provider access, which can affect other workspaces using the same Google account.

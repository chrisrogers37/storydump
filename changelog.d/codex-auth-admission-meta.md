### Security

- **A web session stays on the site that issued it.** Existing sessions end at cutover, and users sign in again. In production the web relay authenticates the visitor address used for sign-in rate limits.
- **An admission link lasts seven days and each admission grants one signup.** Google accounts using a third-party mailbox prove control of that address before it grants access. Verification emails go only to eligible sign-ins.
- **Production waitlist intake requires the site credential.** Accepted signups share an aggregate limit in every environment.
- **Provider credentials travel over HTTPS within one origin.** Instagram profile lookups carry the credential in the authorization header.
- **Instagram connections retain their grant identity across refresh, removal and Meta callbacks.** Local removal stops use in that workspace, and the operator can distinguish a pending provider withdrawal.

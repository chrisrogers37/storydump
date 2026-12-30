### Changed

- **A workspace has at most ten pending invitations.** One more is refused, and Settings › Team says to revoke one or wait until one is accepted. Sending again to an address that has one replaces it.
- **A workspace can invite while Storydump is taking new people.** During a pause, or once a wave is full or closed, Settings › Team says in place of the form that invitations are off. The ones already sent still work, and can be revoked. Both rules are named values in `src/services/target/invitations.py`: `MAX_PENDING_PER_WORKSPACE` and `INVITING_STATES`.

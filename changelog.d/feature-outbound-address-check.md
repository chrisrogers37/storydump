### Security

- **A provider call refuses every address that is not globally reachable (#93).** The shared address space (`100.64.0.0/10`) and the retired IPv6 site-local range (`fec0::/10`) are now refused beside the private, loopback, link-local, reserved, multicast and unspecified addresses.
- **The CLI sends its token over plain http to this machine only (#93).** It reads the host of `--api` or `STORYDUMP_API` as an address: `localhost` and a loopback address pass, and a name that starts with `127.` is refused like any other name, unless `STORYDUMP_INSECURE_HTTP` allows it. A short form such as `127.1` is refused now: write the address in full.

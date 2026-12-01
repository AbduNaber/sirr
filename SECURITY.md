# Security policy

## Supported versions

Security fixes are made for the latest release. Please update to it before
reporting a problem.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's private
reporting instead: on https://github.com/zdlys/sirr, open **Security** →
**Report a vulnerability**. Include the SIRR version (`sirr --version`), the
operating system, and the steps to reproduce.

You will get an answer as soon as possible. When a fix is released, the
release notes credit the reporter unless you ask not to be named.

## What SIRR exposes

- `sirr run` listens for UDP datagrams on the address and port you give. It
  only reads them; a malformed datagram is recorded and reported, and does not
  stop the program.
- `sirr report` serves the recording viewer and the control API on
  `127.0.0.1` only, with a random token for each run. It is not reachable from
  other computers.
- Everything SIRR writes stays in its data folder: protocols, rules, saved runs
  and recordings. Apart from the datagrams you send with `sirr send` and
  `sirr replay`, SIRR sends nothing over the network.

## Your data

Recordings contain every received datagram, the decoded field names and
values, and a copy of the protocol's parser. Treat a data folder, an exported
file or a shared session as carefully as the protocol definition itself.

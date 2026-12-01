# Changelog

## Unreleased

Initial release as a Salt Extension. The driver was removed from Salt core
in 3008 (saltstack/salt#65970); Salt 3006 and 3007 still ship it built in.

### Fixed

- `create()` no longer raises `TypeError` when writing the Vagrant private key.
  The `vagrant` execution module returns the key as text, but the driver
  wrote it to a binary-mode temporary file (broken since Python 2 support
  was dropped).
- The documented `target_network` profile option is now honored. The driver
  previously only read the undocumented `network_mask`; both are accepted,
  `target_network` taking precedence.

- The temporary private-key file is closed before bootstrapping (so ssh can
  open it on every platform) and removed afterwards.

### Changed

- Uses the standard-library `ipaddress` module instead of `salt._compat`.

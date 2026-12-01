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

- `create()` stops with a clear error naming the host when `vagrant.init`
  fails or `get_ssh_config` returns no SSH details, instead of crashing later
  with `'str' object has no attribute 'get'`.
- With more than one vagrant provider configured, each provider listed every
  vagrant minion, so `salt-cloud -d` destroyed the VM once per provider and
  then crashed (`string indices must be integers`) before removing the
  minion key. `list_nodes` now only returns minions created by the active
  provider, and skips minions that do not answer.
- `destroy()` and `reboot()` handle a minion that is already gone.
- `list_nodes_full()` no longer deletes from the dict it is iterating over,
  and strips each noisy grain independently.

### Changed

- Uses the standard-library `ipaddress` module instead of `salt._compat`.

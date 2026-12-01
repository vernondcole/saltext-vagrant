# saltext-vagrant

A `salt-cloud` driver that runs `vagrant up` on an existing Salt minion and
bootstraps the new virtual machine as a Salt minion. It used to ship in
Salt core as `salt.cloud.clouds.vagrant` and was removed in Salt 3008.

| Salt version | Where the driver lives |
|---|---|
| 3006.x, 3007.x | Built into Salt (don't install this extension) |
| 3008+ | This extension |

## Installation

On the salt-cloud controller (usually the Salt master):

```bash
salt-pip install saltext.vagrant   # onedir packages
# or
pip install saltext.vagrant
```

## Requirements

- The machine hosting the VM must already be a minion of the controller's
  master, with [Vagrant](https://www.vagrantup.com/) and a Vagrant-compatible
  hypervisor (for example VirtualBox) installed.
- That host minion uses the `vagrant` execution module (part of Salt core),
  which stores the mapping between Salt node names and Vagrant machines in an
  `sdb` database named `vagrant_sdb_data` (see below).
- **Salt 3008+ removed the `sqlite3` sdb driver from core.** Install it on the
  Vagrant host with `salt-pip install saltext.sqlite3`, or `vagrant.init`
  fails with `KeyError: 'sqlite3.set'`.
- Don't use the `vagrant-vbguest` plugin with Vagrant 2.4.9 or later. Its last
  release (0.32.0) calls `File.exists?`, which Ruby 3.3 removed, and it
  crashes `vagrant up`. The plugin is no longer maintained.
- The controller must be able to reach the VM over SSH, usually through a
  bridged network adapter.

## Configuration

### Host minion: sdb database

```yaml
# /etc/salt/minion.d/vagrant_sdb.conf on the Vagrant host
vagrant_sdb_data:          # must have this name
  driver: sqlite3
  database: /var/cache/salt/vagrant.sqlite
  table: sdb
  create_table: True
```

Restart the host minion after changing its configuration.

### Provider

```yaml
# /etc/salt/cloud.providers.d/vagrant.conf
my-vagrant-config:
  driver: vagrant
  minion:
    master: 10.124.30.7
```

### Profile

```yaml
# /etc/salt/cloud.profiles.d/vagrant.conf
q1:
  provider: my-vagrant-config
  host: my_laptop            # Salt id of the Vagrant host minion
  cwd: /home/my_username     # directory holding the Vagrantfile (on the host)
  machine: quail1            # machine name, for multi-machine Vagrantfiles
  vagrant_runas: my_username # owner of the Vagrant box files on the host
  target_network: 10.0.0.0/8 # CIDR range the bridged adapter appears on
  # vagrant_up_timeout: 300  # seconds allowed for "vagrant up"
  # vagrant_provider: ''     # e.g. "vmware_fusion"
  # ssh_host: ...            # skip address discovery (then set ssh_username too)
  # deploy: False            # let the Vagrantfile provision Salt instead
```

How the SSH address is chosen:

1. `ssh_host`, if set.
2. Otherwise, if `target_network` is set, the address on the VM that falls in
   that range. (`network_mask` is accepted as an older alias.)
3. Otherwise, the address Vagrant reports, which only works when the
   controller runs on the Vagrant host itself.

## Usage

```bash
salt-cloud -p q1 v1          # create, bootstrap and accept the key
salt v1 test.version
salt-cloud -a reboot v1
salt-cloud -d v1             # vagrant destroy
salt-cloud -Q                # list nodes created by this driver
```

## Development

```bash
python -m venv .venv
.venv/bin/pip install -e ".[salt]" pytest
.venv/bin/pytest
```

## License

Apache-2.0

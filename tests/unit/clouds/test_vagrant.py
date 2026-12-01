# The fake LocalClient.cmd responders mirror its signature and ignore some arguments.
# pylint: disable=unused-argument
import os
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
import salt.config
import salt.loader
from salt.exceptions import SaltCloudException
from salt.exceptions import SaltCloudSystemExit

from saltext.vagrant.clouds import vagrant

HOST = "my_laptop"
KEY_TEXT = "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n-----END OPENSSH PRIVATE KEY-----\n"


@pytest.fixture
def opts():
    return {
        "sock_dir": "/tmp",
        "transport": "zeromq",
        "profiles": {"q1": {"host": HOST}},
        "providers": {"my-vagrant": {"vagrant": {"driver": "vagrant"}}},
    }


@pytest.fixture
def utils():
    return {
        "cloud.bootstrap": MagicMock(return_value={"Bootstrapped": True}),
        "cloud.fire_event": MagicMock(),
        "cloud.delete_minion_cachedir": MagicMock(),
    }


@pytest.fixture(autouse=True)
def dunders(monkeypatch, opts, utils):
    monkeypatch.setattr(vagrant, "__opts__", opts, raising=False)
    monkeypatch.setattr(vagrant, "__utils__", utils, raising=False)
    monkeypatch.setattr(vagrant, "__active_provider_name__", "my-vagrant:vagrant", raising=False)


def _local_client(responder):
    """Patch salt.client.LocalClient; ``responder(tgt, fun, arg, **kw)`` supplies cmd results."""
    client = MagicMock()
    client.cmd.side_effect = responder
    ctx = MagicMock()
    ctx.__enter__.return_value = client
    ctx.__exit__.return_value = False
    return patch("salt.client.LocalClient", return_value=ctx), client


def test_virtual():
    assert vagrant.__virtual__() == "vagrant"


def test_build_required_items_classifies_addresses():
    grains = {
        "v1": {
            "id": "v1",
            "ipv4": ["127.0.0.1", "10.1.2.3", "8.8.8.8"],
            "ipv6": ["::1"],
            "salt-cloud": {"profile": "q1"},
        },
        "dead": None,
    }
    ret = vagrant._build_required_items(grains)
    assert list(ret) == ["v1"]
    assert ret["v1"]["private_ips"] == ["10.1.2.3"]
    assert ret["v1"]["public_ips"] == ["8.8.8.8"]
    assert ret["v1"]["image"] == "q1"


def _create_responder(seen):
    def responder(tgt, fun, arg=None, **kwargs):
        seen.append((tgt, fun, arg, kwargs))
        if fun == "vagrant.init":
            return {tgt: "Name v1 defined"}
        if fun == "vagrant.get_ssh_config":
            return {
                tgt: {
                    "ssh_username": "vagrant",
                    "ip_address": "10.1.2.3",
                    "private_key": KEY_TEXT,  # text, as the execution module returns it
                }
            }
        raise AssertionError(f"unexpected call {fun}")

    return responder


@pytest.mark.parametrize("option", ["target_network", "network_mask"])
def test_create_writes_text_key_and_uses_network_option(utils, option):
    seen = []
    written = {}

    def bootstrap(vm_, _opts):
        written["path"] = vm_["key_filename"]
        with open(vm_["key_filename"], encoding="utf-8") as fh:
            written["key"] = fh.read()
        return {"Bootstrapped": True}

    utils["cloud.bootstrap"].side_effect = bootstrap
    vm_ = {
        "name": "v1",
        "profile": "q1",
        "driver": "my-vagrant:vagrant",
        "host": HOST,
        option: "10.0.0.0/8",
    }

    patcher, _ = _local_client(_create_responder(seen))
    with patcher:
        assert vagrant.create(vm_) == {"Bootstrapped": True}

    assert written["key"] == KEY_TEXT
    assert not os.path.exists(written["path"]), "temporary key file was not removed"
    assert vm_["ssh_host"] == "10.1.2.3"
    assert vm_["ssh_username"] == "vagrant"
    ssh_call = next(c for c in seen if c[1] == "vagrant.get_ssh_config")
    assert ssh_call[3]["kwarg"]["network_mask"] == "10.0.0.0/8"


def test_create_target_network_wins_over_network_mask():
    seen = []
    vm_ = {
        "name": "v1",
        "profile": "q1",
        "driver": "my-vagrant:vagrant",
        "host": HOST,
        "target_network": "192.168.0.0/16",
        "network_mask": "10.0.0.0/8",
    }
    patcher, _ = _local_client(_create_responder(seen))
    with patcher:
        vagrant.create(vm_)
    ssh_call = next(c for c in seen if c[1] == "vagrant.get_ssh_config")
    assert ssh_call[3]["kwarg"]["network_mask"] == "192.168.0.0/16"


def test_destroy_calls_vagrant_destroy_on_host(utils):
    def responder(tgt, fun, arg=None, **_kwargs):
        if fun == "grains.get":
            return {"v1": {"profile": "q1"}}
        if fun == "vagrant.destroy":
            assert tgt == HOST and arg == ["v1"]
            return {HOST: True}
        raise AssertionError(fun)

    patcher, _ = _local_client(responder)
    with patcher:
        assert vagrant.destroy("v1") == {"Destroyed": "v1 was destroyed."}
    assert utils["cloud.fire_event"].call_count == 2


def test_destroy_rejects_function_call():
    with pytest.raises(SaltCloudSystemExit):
        vagrant.destroy("v1", call="function")


def test_reboot_requires_action():
    with pytest.raises(SaltCloudException):
        vagrant.reboot("v1", call="function")


def test_loader_finds_driver_via_entry_point(tmp_path):
    """The installed package's salt.loader entry point exposes the cloud driver."""
    opts = salt.config.cloud_config(str(tmp_path / "cloud"))
    opts["cachedir"] = str(tmp_path)
    opts["extension_modules"] = str(tmp_path / "extmods")
    funcs = salt.loader.clouds(opts)
    assert "vagrant.create" in funcs


@pytest.mark.parametrize(
    "init_response",
    [
        None,  # host minion did not answer
        False,  # vagrant.init reported failure
        "The minion function caused an exception: Traceback ... KeyError: 'sqlite3.set'",
    ],
)
def test_create_reports_host_failure(init_response):
    """A failed vagrant.init stops create() with a clear error (seen end-to-end
    when the host's sdb driver was missing)."""

    def responder(tgt, fun, arg=None, **_kwargs):
        if fun == "vagrant.init":
            return {} if init_response is None else {tgt: init_response}
        raise AssertionError(f"create() should stop before calling {fun}")

    vm_ = {"name": "v1", "profile": "q1", "driver": "my-vagrant:vagrant", "host": HOST}
    patcher, _ = _local_client(responder)
    with patcher, pytest.raises(SaltCloudException, match="vagrant.init|No response"):
        vagrant.create(vm_)


def test_create_rejects_non_dict_ssh_config():
    def responder(tgt, fun, arg=None, **_kwargs):
        if fun == "vagrant.init":
            return {tgt: 'Started "v1" using Vagrant machine "sxvtest".'}
        return {tgt: "ERROR: something went wrong"}

    vm_ = {"name": "v1", "profile": "q1", "driver": "my-vagrant:vagrant", "host": HOST}
    patcher, _ = _local_client(responder)
    with patcher, pytest.raises(SaltCloudException, match="get_ssh_config"):
        vagrant.create(vm_)


def _grains(name, provider, ipv4="10.1.2.3"):
    return {
        "id": name,
        "ipv4": [ipv4],
        "ipv6": [],
        "salt-cloud": {"driver": "vagrant", "profile": "q1", "provider": provider},
    }


def test_list_nodes_only_claims_own_provider_and_skips_non_answers():
    """Seen end-to-end: with two vagrant providers configured, each listed every
    vagrant minion, so salt-cloud destroyed the same VM twice."""

    def responder(tgt, fun, arg=None, **_kwargs):
        assert fun == "grains.items"
        return {
            "mine": _grains("mine", "my-vagrant:vagrant"),
            "theirs": _grains("theirs", "other-vagrant:vagrant"),
            "gone": "Minion did not return. [Not connected]",
        }

    patcher, _ = _local_client(responder)
    with patcher:
        assert list(vagrant.list_nodes()) == ["mine"]


def test_destroy_when_minion_already_gone():
    """A second destroy of a vanished minion must not raise
    "string indices must be integers"."""

    def responder(tgt, fun, arg=None, **_kwargs):
        if fun == "grains.get":
            return {"v1": "Minion did not return. [Not connected]"}
        raise AssertionError(f"should not call {fun}")

    patcher, _ = _local_client(responder)
    with patcher:
        assert vagrant.destroy("v1") == {"Error": "No response from v1. Cannot destroy."}


def test_reboot_when_minion_gone():
    def responder(tgt, fun, arg=None, **_kwargs):
        return {}

    patcher, _ = _local_client(responder)
    with patcher, pytest.raises(SaltCloudException, match="No response"):
        vagrant.reboot("v1", call="action")


def test_list_nodes_full_strips_noisy_grains_and_adds_required_items():
    def responder(tgt, fun, arg=None, **_kwargs):
        full = _grains("mine", "my-vagrant:vagrant")
        full.update(cpu_flags=["sse"], gpus=[], dns={})  # some noisy grains, not all
        return {"mine": full, "gone": None}

    patcher, _ = _local_client(responder)
    with patcher:
        ret = vagrant.list_nodes_full()
    assert list(ret) == ["mine"]
    assert not {"cpu_flags", "gpus", "dns"} & set(ret["mine"])
    assert ret["mine"]["private_ips"] == ["10.1.2.3"]

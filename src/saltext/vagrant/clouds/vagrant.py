"""
Vagrant Cloud Driver
====================

The Vagrant cloud is designed to "vagrant up" a virtual machine as a
Salt minion.

Use of this module requires some configuration in cloud profile and provider
files, and an ``sdb`` database on the Vagrant host minion, as described in
this project's README.

The host minion must have the ``vagrant`` execution module available
(it ships with Salt core).

.. versionadded:: 2018.3.0
    in Salt core; moved to ``saltext.vagrant`` for Salt 3008+.
"""

# salt-cloud calls every driver function with a ``call`` argument, used or not.
# pylint: disable=unused-argument

import ipaddress
import logging
import os
import tempfile

import salt.client
import salt.utils.cloud
from salt import config
from salt.exceptions import SaltCloudException
from salt.exceptions import SaltCloudSystemExit
from salt.exceptions import SaltInvocationError

log = logging.getLogger(__name__)

__virtualname__ = "vagrant"


def __virtual__():
    """
    Needs no special configuration
    """
    return __virtualname__


def _get_active_provider_name():
    try:
        return __active_provider_name__.value()
    except AttributeError:
        return __active_provider_name__


def avail_locations(call=None):
    r"""
    This function returns a list of locations available.

    CLI Example:

    .. code-block:: bash

        salt-cloud --list-locations my-cloud-provider

        # \[ vagrant will always returns an empty dictionary \]

    """

    return {}


def avail_images(call=None):
    """This function returns a list of images available for this cloud provider.
    vagrant will return a list of profiles.
    salt-cloud --list-images my-cloud-provider
    """
    vm_ = get_configured_provider()
    return {"Profiles": list(vm_["profiles"])}


def avail_sizes(call=None):
    r"""
    This function returns a list of sizes available for this cloud provider.

    CLI Example:

    .. code-block:: bash

        salt-cloud --list-sizes my-cloud-provider

        # \[ vagrant always returns an empty dictionary \]

    """
    return {}


def list_nodes(call=None):
    """
    List the nodes which have salt-cloud:driver:vagrant grains.

    CLI Example:

    .. code-block:: bash

        salt-cloud -Q
    """
    nodes = _list_nodes(call)
    return _build_required_items(nodes)


def _build_required_items(nodes):
    ret = {}
    for name, grains in nodes.items():
        if grains:
            private_ips = []
            public_ips = []
            ips = grains["ipv4"] + grains["ipv6"]
            for adrs in ips:
                ip_ = ipaddress.ip_address(adrs)
                if not ip_.is_loopback:
                    if ip_.is_private:
                        private_ips.append(adrs)
                    else:
                        public_ips.append(adrs)

            ret[name] = {
                "id": grains["id"],
                "image": grains["salt-cloud"]["profile"],
                "private_ips": private_ips,
                "public_ips": public_ips,
                "size": "",
                "state": "running",
            }

    return ret


def list_nodes_full(call=None):
    """
    List the nodes, ask all 'vagrant' minions, return dict of grains (enhanced).

    CLI Example:

    .. code-block:: bash

        salt-cloud -F
    """
    # _list_nodes only returns minions that answered with a grains dict.
    ret = _list_nodes(call)
    for grains in ret.values():
        # Drop some hyperverbose grains -- everything is too much.
        for noisy in ("cpu_flags", "disks", "pythonpath", "dns", "gpus"):
            grains.pop(noisy, None)

    reqs = _build_required_items(ret)
    for name, grains in ret.items():
        grains.update(reqs[name])
    return ret


def _list_nodes(call=None):
    """
    List the nodes, ask all 'vagrant' minions, return dict of grains.

    Only minions created through the active provider are returned. Every
    vagrant minion carries the same ``salt-cloud:driver`` grain, so without
    this filter each configured vagrant provider would claim all of them and
    salt-cloud would, for example, destroy the same VM once per provider.
    Minions that did not answer with grains (offline, timed out) are skipped.
    """
    with salt.client.LocalClient() as local:
        ret = local.cmd("salt-cloud:driver:vagrant", "grains.items", "", tgt_type="grain")
    active = _get_active_provider_name()
    nodes = {}
    for name, grains in ret.items():
        if not isinstance(grains, dict):
            continue
        provider = (grains.get("salt-cloud") or {}).get("provider")
        if active and provider and provider != active:
            continue
        nodes[name] = grains
    return nodes


def list_nodes_select(call=None):
    """
    Return a list of the minions that have salt-cloud grains, with
    select fields.
    """
    return salt.utils.cloud.list_nodes_select(
        list_nodes_full("function"),
        __opts__["query.selection"],
        call,
    )


def show_instance(name, call=None):
    """
    List the a single node, return dict of grains.
    """
    with salt.client.LocalClient() as local:
        ret = local.cmd(name, "grains.items", "")
        reqs = _build_required_items(ret)
        ret[name].update(reqs[name])
        return ret


def _get_my_info(name):
    """
    Return the minion's ``salt-cloud`` grain as ``{name: {...}}``, or ``{}``
    when the minion is gone or answers with something other than the grain
    (for example a "Minion did not return" string).
    """
    with salt.client.LocalClient() as local:
        ret = local.cmd(name, "grains.get", ["salt-cloud"])
    info = ret.get(name) if isinstance(ret, dict) else None
    if isinstance(info, dict) and info.get("profile"):
        return {name: info}
    return {}


def _check_host_response(host, fun, response, name):
    """
    Raise a clear error when the Vagrant host minion did not run ``fun``
    successfully. ``vagrant.init`` returns a success message string, ``False``
    on failure, and the minion returns a traceback string if the function raised.
    """
    if response is None:
        raise SaltCloudException(
            f"No response from Vagrant host minion {host!r} to {fun} for {name}. "
            "Is it connected to this master?"
        )
    if response is False or (
        isinstance(response, str) and "The minion function caused an exception" in response
    ):
        raise SaltCloudException(f"{fun} failed on Vagrant host {host!r} for {name}: {response}")


def create(vm_):
    """
    Provision a single machine

    CLI Example:

    .. code-block:: bash

        salt-cloud -p my_profile new_node_1

    """
    name = vm_["name"]
    machine = config.get_cloud_config_value("machine", vm_, __opts__, default="")
    vm_["machine"] = machine
    host = config.get_cloud_config_value("host", vm_, __opts__, default=NotImplemented)
    vm_["cwd"] = config.get_cloud_config_value("cwd", vm_, __opts__, default="/")
    vm_["runas"] = config.get_cloud_config_value(
        "vagrant_runas", vm_, __opts__, default=os.getenv("SUDO_USER")
    )
    vm_["timeout"] = config.get_cloud_config_value("vagrant_up_timeout", vm_, __opts__, default=300)
    vm_["vagrant_provider"] = config.get_cloud_config_value(
        "vagrant_provider", vm_, __opts__, default=""
    )
    vm_["grains"] = {"salt-cloud:vagrant": {"host": host, "machine": machine}}

    log.info("sending 'vagrant.init %s machine=%s' command to %s", name, machine, host)

    with salt.client.LocalClient() as local:
        init_ret = local.cmd(host, "vagrant.init", [name], kwarg={"vm": vm_, "start": True})
        response = init_ret.get(host)
        log.info("response ==> %s", response)
        _check_host_response(host, "vagrant.init", response, name)

        # ``target_network`` is the documented name; ``network_mask`` is what
        # older versions of this driver actually read. Accept either.
        network_mask = config.get_cloud_config_value(
            "target_network", vm_, __opts__, default=""
        ) or config.get_cloud_config_value("network_mask", vm_, __opts__, default="")
        ret = {}
        if "ssh_host" not in vm_:
            ret = local.cmd(
                host,
                "vagrant.get_ssh_config",
                [name],
                kwarg={"network_mask": network_mask, "get_private_key": True},
            ).get(host)
            if not isinstance(ret, dict):
                raise SaltCloudException(
                    f"vagrant.get_ssh_config on host {host!r} did not return SSH details "
                    f"for {name}: {ret!r}"
                )
    key_path = None
    try:
        if "private_key" not in vm_ and ret and ret.get("private_key", False):
            # The vagrant execution module returns the key as text. Close the
            # file before bootstrapping so ssh can open it on every platform;
            # mkstemp creates it readable by the owner only.
            fd, key_path = tempfile.mkstemp(prefix="saltext-vagrant-")
            with os.fdopen(fd, "w", encoding="utf-8") as pks:
                pks.write(ret["private_key"])
            log.debug("wrote private key to %s", key_path)
            vm_["key_filename"] = key_path
        if "ssh_host" not in vm_:
            try:
                vm_.setdefault("ssh_username", ret["ssh_username"])
                if ret.get("ip_address"):
                    vm_["ssh_host"] = ret["ip_address"]
                else:  # if probe failed or not used, use Vagrant's reported ssh info
                    vm_["ssh_host"] = ret["ssh_host"]
                    vm_.setdefault("ssh_port", ret["ssh_port"])
            except (KeyError, TypeError) as exc:
                raise SaltInvocationError(
                    f"Insufficient SSH addressing information for {name}"
                ) from exc

        log.info(
            "Provisioning machine %s as node %s using ssh %s",
            machine,
            name,
            vm_["ssh_host"],
        )
        return __utils__["cloud.bootstrap"](vm_, __opts__)
    finally:
        if key_path:
            try:
                os.remove(key_path)
            except OSError:
                log.warning("could not remove temporary key file %s", key_path)


def get_configured_provider():
    """
    Return the first configured instance.
    """
    ret = config.is_provider_configured(__opts__, _get_active_provider_name() or "vagrant", "")
    return ret


# noinspection PyTypeChecker
def destroy(name, call=None):
    """
    Destroy a node.

    CLI Example:

    .. code-block:: bash

        salt-cloud --destroy mymachine
    """
    if call == "function":
        raise SaltCloudSystemExit(
            "The destroy action must be called with -d, --destroy, -a, or --action."
        )

    opts = __opts__

    __utils__["cloud.fire_event"](
        "event",
        "destroying instance",
        f"salt/cloud/{name}/destroying",
        args={"name": name},
        sock_dir=opts["sock_dir"],
        transport=opts["transport"],
    )
    my_info = _get_my_info(name)
    if my_info:
        profile_name = my_info[name]["profile"]
        profile = opts["profiles"][profile_name]
        host = profile["host"]
        with salt.client.LocalClient() as local:
            ret = local.cmd(host, "vagrant.destroy", [name])

        if ret[host]:
            __utils__["cloud.fire_event"](
                "event",
                "destroyed instance",
                f"salt/cloud/{name}/destroyed",
                args={"name": name},
                sock_dir=opts["sock_dir"],
                transport=opts["transport"],
            )

            if opts.get("update_cachedir", False) is True:
                __utils__["cloud.delete_minion_cachedir"](
                    name, _get_active_provider_name().split(":")[0], opts
                )

            return {"Destroyed": f"{name} was destroyed."}
        return {"Error": f"Error destroying {name}"}
    return {"Error": f"No response from {name}. Cannot destroy."}


# noinspection PyTypeChecker
def reboot(name, call=None):
    """
    Reboot a vagrant minion.

    name
        The name of the VM to reboot.

    CLI Example:

    .. code-block:: bash

        salt-cloud -a reboot vm_name
    """
    if call != "action":
        raise SaltCloudException("The reboot action must be called with -a or --action.")
    my_info = _get_my_info(name)
    if not my_info:
        raise SaltCloudException(f"No response from {name}. Cannot find its Vagrant host.")
    profile_name = my_info[name]["profile"]
    profile = __opts__["profiles"][profile_name]
    host = profile["host"]
    with salt.client.LocalClient() as local:
        return local.cmd(host, "vagrant.reboot", [name])

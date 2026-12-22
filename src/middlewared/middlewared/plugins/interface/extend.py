from __future__ import annotations

from typing import Any

from middlewared.service import ServiceContext

from .interface_types import InterfaceType, interface_type


def ignore_usb_nics(ctx: ServiceContext, ha_hardware: bool) -> bool:
    """Return whether `interface.query` hides USB NICs.

    No platform that we sell qualifies a USB NIC. On HA hardware it comes from IPMI.
    """
    if ha_hardware:
        return True

    platform = ctx.call_sync2(ctx.s.truenas.get_chassis_hardware)
    if platform == "TRUENAS-UNKNOWN" or "MINI" in platform:
        return False

    return True


def missing_interface_state(name: str, description: str) -> dict[str, Any]:
    """Return the state of an interface that is in the database but not on the system."""
    return {
        "name": name,
        "orig_name": name,
        "description": description,
        "aliases": [],
        "link_address": "",
        "permanent_link_address": None,
        "hardware_link_address": "",
        "cloned": True,
        "mtu": 1500,
        "flags": [],
        "nd6_flags": [],
        "capabilities": [],
        "link_state": "",
        "media_type": "",
        "media_subtype": "",
        "active_media_type": "",
        "active_media_subtype": "",
        "supported_media": [],
        "media_options": [],
        "vrrp_config": [],
    }


def extend_interface(
    ctx: ServiceContext,
    iface_state: dict[str, Any],
    configs: dict[str, dict[str, Any]],
    ha_hardware: bool,
    fake: bool = False,
) -> dict[str, Any]:
    """Return the `interface.query` row for an interface state and the database configs."""
    itype = interface_type(iface_state)
    iface: dict[str, Any] = {
        "id": iface_state["name"],
        "name": iface_state["name"],
        "fake": fake,
        "type": itype.value,
        "state": iface_state,
        "aliases": [],
        "ipv4_dhcp": not configs,
        "ipv6_auto": not configs,
        "description": "",
        "mtu": None,
        "fec_mode": None,
        "bridge_members": [],
        "enable_learning": None,
        "stp": None,
        "lag_ports": [],
        "lag_protocol": None,
        "xmit_hash_policy": None,
        "lacpdu_rate": None,
        "vlan_parent_interface": None,
        "vlan_tag": None,
        "vlan_pcp": None,
        "failover_critical": False,
        "failover_vhid": None,
        "failover_group": None,
        "failover_aliases": [],
        "failover_virtual_aliases": [],
    }
    if ha_hardware:
        iface["state"]["vrrp_config"] = []

    config = configs.get(iface["name"])
    if not config:
        return iface

    iface.update(
        {
            "ipv4_dhcp": config["int_dhcp"],
            "ipv6_auto": config["int_ipv6auto"],
            "description": config["int_name"],
            "mtu": config["int_mtu"],
        }
    )
    if itype == InterfaceType.PHYSICAL:
        iface["fec_mode"] = config.get("int_fec_mode") or None

    if ha_hardware:
        if config["int_version"] == 4:
            info = ("INET", 32)
        else:
            info = ("INET6", 128)
        iface.update(
            {
                "failover_critical": config["int_critical"],
                "failover_vhid": config["int_vhid"],
                "failover_group": config["int_group"],
            }
        )
        if config["int_address_b"]:
            iface["failover_aliases"].append(
                {
                    "type": info[0],
                    "address": config["int_address_b"],
                    "netmask": config["int_netmask"],
                }
            )
        if config["int_vip"]:
            iface["failover_virtual_aliases"].append(
                {"type": info[0], "address": config["int_vip"], "netmask": info[1]}
            )
            for i in filter(lambda x: x["type"] != "LINK", iface["state"]["aliases"]):
                if i["address"] == config["int_vip"]:
                    iface["state"]["vrrp_config"].append({"address": config["int_vip"], "state": "MASTER"})
                    break
            else:
                iface["state"]["vrrp_config"].append({"state": "BACKUP"})

    if itype == InterfaceType.BRIDGE:
        filters = [("interface", "=", config["id"])]
        if br := ctx.middleware.call_sync("datastore.query", "network.bridge", filters):
            iface.update(
                {"bridge_members": br[0]["members"], "stp": br[0]["stp"], "enable_learning": br[0]["enable_learning"]}
            )
        else:
            iface.update({"bridge_members": [], "stp": True, "enable_learning": True})

    elif itype == InterfaceType.LINK_AGGREGATION:
        lag = ctx.middleware.call_sync(
            "datastore.query", "network.lagginterface", [("interface", "=", config["id"])], {"prefix": "lagg_"}
        )
        if lag:
            lag = lag[0]
            if lag["protocol"] in ("lacp", "loadbalance"):
                iface.update({"xmit_hash_policy": (lag.get("xmit_hash_policy") or "layer2+3").upper()})
                if lag["protocol"] == "lacp":
                    iface.update({"lacpdu_rate": (lag.get("lacpdu_rate") or "slow").upper()})

            iface.update({"lag_protocol": lag["protocol"].upper(), "lag_ports": []})
            for port in ctx.middleware.call_sync(
                "datastore.query",
                "network.lagginterfacemembers",
                [("interfacegroup", "=", lag["id"])],
                {"prefix": "lagg_"},
            ):
                iface["lag_ports"].append(port["physnic"])
        else:
            iface["lag_ports"] = []
    elif itype == InterfaceType.VLAN:
        vlan = ctx.middleware.call_sync(
            "datastore.query", "network.vlan", [("vint", "=", iface["name"])], {"prefix": "vlan_"}
        )
        if vlan:
            vlan = vlan[0]
            iface.update(
                {
                    "vlan_parent_interface": vlan["pint"],
                    "vlan_tag": vlan["tag"],
                    "vlan_pcp": vlan["pcp"],
                }
            )
        else:
            iface.update(
                {
                    "vlan_parent_interface": None,
                    "vlan_tag": None,
                    "vlan_pcp": None,
                }
            )

    if (not config["int_dhcp"] or not config["int_ipv6auto"]) and config["int_address"]:
        if config["int_version"] == 4:
            address_type = "INET"
        else:
            address_type = "INET6"
        iface["aliases"].append(
            {
                "type": address_type,
                "address": config["int_address"],
                "netmask": config["int_netmask"],
            }
        )

    filters = [("alias_interface", "=", config["id"])]
    for alias in ctx.middleware.call_sync("datastore.query", "network.alias", filters):
        if alias["alias_version"] == 4:
            _type = "INET"
        else:
            _type = "INET6"
        if alias["alias_address"]:
            iface["aliases"].append(
                {
                    "type": _type,
                    "address": alias["alias_address"],
                    "netmask": alias["alias_netmask"],
                }
            )
        if ha_hardware:
            if alias["alias_address_b"]:
                iface["failover_aliases"].append(
                    {
                        "type": _type,
                        "address": alias["alias_address_b"],
                        "netmask": alias["alias_netmask"],
                    }
                )
            if alias["alias_vip"]:
                if _type == "INET":
                    vip_netmask = 32
                else:
                    vip_netmask = 128
                iface["failover_virtual_aliases"].append(
                    {
                        "type": _type,
                        "address": alias["alias_vip"],
                        "netmask": vip_netmask,
                    }
                )
            for i in filter(lambda x: x["type"] != "LINK", iface["state"]["aliases"]):
                if i["address"] == alias["alias_vip"]:
                    iface["state"]["vrrp_config"].append({"address": alias["alias_vip"], "state": "MASTER"})
                    break
            else:
                iface["state"]["vrrp_config"].append({"state": "BACKUP"})

    return iface

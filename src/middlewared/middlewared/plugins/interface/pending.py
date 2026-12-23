from __future__ import annotations

from typing import Any

from middlewared.service import ServiceContext


async def get_datastores(ctx: ServiceContext) -> dict[str, Any]:
    datastores: dict[str, Any] = {}
    datastores["interfaces"] = await ctx.middleware.call("datastore.query", "network.interfaces")
    datastores["alias"] = []
    for i in await ctx.middleware.call("datastore.query", "network.alias"):
        i["alias_interface"] = i["alias_interface"]["id"]
        datastores["alias"].append(i)

    datastores["bridge"] = []
    for i in await ctx.middleware.call("datastore.query", "network.bridge"):
        if i["interface"]:
            i["interface"] = i["interface"]["id"]
        else:
            i["interface"] = None
        datastores["bridge"].append(i)

    datastores["vlan"] = await ctx.middleware.call("datastore.query", "network.vlan")

    datastores["lagg"] = []
    for i in await ctx.middleware.call("datastore.query", "network.lagginterface"):
        i["lagg_interface"] = i["lagg_interface"]["id"]
        datastores["lagg"].append(i)

    datastores["laggmembers"] = []
    for i in await ctx.middleware.call("datastore.query", "network.lagginterfacemembers"):
        i["lagg_interfacegroup"] = i["lagg_interfacegroup"]["id"]
        datastores["laggmembers"].append(i)

    datastores["ipv4gateway"] = {
        "gc_ipv4gateway": (
            await ctx.middleware.call("datastore.query", "network.globalconfiguration", [], {"get": True})
        )["gc_ipv4gateway"]
    }

    return datastores


async def restore_datastores(ctx: ServiceContext, original: dict[str, Any]) -> None:
    # Deleting network.lagginterface because deleting network.interfaces won't cascade
    # (but network.lagginterface will cascade to network.lagginterfacemembers)
    await ctx.middleware.call("datastore.delete", "network.lagginterface", [])
    # Deleting interfaces should cascade to network.alias and network.bridge
    await ctx.middleware.call("datastore.delete", "network.interfaces", [])
    await ctx.middleware.call("datastore.delete", "network.vlan", [])
    await ctx.middleware.call("datastore.update", "network.globalconfiguration", 1, {"gc_ipv4gateway": ""})

    for i in original["interfaces"]:
        await ctx.middleware.call("datastore.insert", "network.interfaces", i)

    for i in original["alias"]:
        await ctx.middleware.call("datastore.insert", "network.alias", i)

    for i in original["bridge"]:
        await ctx.middleware.call("datastore.insert", "network.bridge", i)

    for i in original["vlan"]:
        await ctx.middleware.call("datastore.insert", "network.vlan", i)

    for i in original["lagg"]:
        await ctx.middleware.call("datastore.insert", "network.lagginterface", i)

    for i in original["laggmembers"]:
        await ctx.middleware.call("datastore.insert", "network.lagginterfacemembers", i)

    await ctx.middleware.call("datastore.update", "network.globalconfiguration", 1, original["ipv4gateway"])

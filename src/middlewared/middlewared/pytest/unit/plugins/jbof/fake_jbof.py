"""``jbof.*`` with a mocked middleware, for JBOFs whose shelves are fake ES24Ns."""

from http.client import HTTPSConnection
from unittest.mock import AsyncMock, Mock

from middlewared.plugins.jbof import crud, wiring
from middlewared.pytest.unit.middleware import Middleware
from middlewared.utils.filter_list import filter_list

# Not the fake's default, so that a config reset changes it.
SITE_PASSWORD = "set-at-install"


def connect_to_fake(address, port, **kwargs):
    """Stand in for the connection of truenas_pyenclosure, which always uses port 443. The fake has another port."""
    host, _, fake_port = address.partition(":")
    return HTTPSConnection(host, int(fake_port), **kwargs)


def row_for(fake, id_=1, **changes):
    """A JBOF row for the shelf served by ``fake``, as ``jbof.create`` would have stored it."""
    ip1, ip2 = fake.mgmt_ips
    return {
        "id": id_,
        "index": id_ - 1,
        "description": f"shelf {id_}",
        "uuid": fake.shelf.uuid,
        "mgmt_ip1": ip1,
        "mgmt_ip2": ip2,
        "mgmt_username": "Admin",
        "mgmt_password": fake.shelf.password,
    } | changes


class Jbofs:
    """The ``jbof`` service with ``rows`` in the database.

    Only the hosts' side of the connection is mocked. ``self.links`` are the RDMA interfaces that ``rdma.interface.*``
    knows, and each link of a host reaches the shelf port in ``self.cables``, as {(node, link): shelf IP}.
    """

    def __init__(self, *rows):
        self.rows = {row["id"]: row for row in rows}
        self.links = []
        self.cables = {}
        self.middleware = Middleware()
        self.service = crud.JBOFService(self.middleware)
        self.service.get_instance = AsyncMock(side_effect=self.get_instance)
        self.service.call2 = AsyncMock()
        self.wiring = wiring.JBOFService(self.middleware)
        for part in (self.service, self.wiring):
            part.logger = Mock()
            for name in vars(type(part)):
                if not name.startswith("_") and callable(getattr(part, name)):
                    self.middleware[f"jbof.{name}"] = getattr(part, name)
        self.middleware |= {
            "datastore.delete": Mock(side_effect=self.delete),
            "datastore.insert": Mock(side_effect=self.insert),
            "datastore.update": Mock(side_effect=self.store),
            "enclosure.label.move": Mock(),
            "jbof.find_missing_drives": Mock(return_value=[]),
            "jbof.licensed": Mock(return_value=2),
            "jbof.nvme_connect": Mock(),
            "jbof.nvme_disconnect": Mock(),
            "jbof.query": Mock(side_effect=self.query),
            "rdma.get_link_choices": Mock(side_effect=self.free_links),
            "rdma.interface.create": Mock(side_effect=self.create_link),
            "rdma.interface.delete": Mock(side_effect=self.delete_link),
            "rdma.interface.ping": Mock(side_effect=self.ping),
            "rdma.interface.query": Mock(side_effect=self.query_links),
        }

    @property
    def row(self):
        """The first JBOF."""
        return self.rows[1]

    def query(self, filters=(), options=None):
        return filter_list([dict(row) for row in self.rows.values()], list(filters), options or {})

    async def get_instance(self, id_):
        return dict(self.rows[id_])

    def insert(self, datastore, row, options):
        id_ = max(self.rows, default=0) + 1
        self.rows[id_] = row | {"id": id_}
        return id_

    def store(self, datastore, id_, row, options):
        self.rows[id_] = dict(row)

    def delete(self, datastore, id_):
        del self.rows[id_]
        return True

    def free_links(self, include_all=False):
        return [{"rdma": link} for node, link in self.cables if node == ""]

    def query_links(self, filters=()):
        return filter_list([dict(link) for link in self.links], list(filters), {})

    def ping(self, node, ifname, ip, mac):
        return self.cables.get((node, ifname)) == ip

    def create_link(self, link):
        node = link.get("node", "")
        if not self.ping(node, link["ifname"], **{key[5:]: value for key, value in link["check"].items()}):
            return None
        self.links.append({"id": len(self.links) + 1, "node": node} | link)
        return self.links[-1]

    def delete_link(self, id_):
        self.links = [link for link in self.links if link["id"] != id_]

    # The API methods without their wrapper, which rejects the host:port addresses of the fake.

    async def create(self, fake, **changes):
        data = {key: value for key, value in row_for(fake).items() if key not in ("id", "index", "uuid", "mgmt_ip2")}
        return await crud.JBOFService.do_create.__wrapped__(self.service, data | changes)

    async def update(self, id_, **changes):
        return await crud.JBOFService.do_update.__wrapped__(self.service, id_, changes)

    async def remove(self, id_, force=False):
        return await crud.JBOFService.do_delete.__wrapped__(self.service, id_, force)

    async def reapply_config(self):
        return await crud.JBOFService.reapply_config.__wrapped__(self.service)

"""A fake ES24N NVMe-oF expansion shelf for JBOF tests: a Python model of the shelf behind a Redfish service.

- ``model.Shelf``: the shelf; tests change it through its methods.
- ``redfish.RedfishService``: renders the Redfish resources middleware uses from the model.
- ``server.FakeES24N``: serves it over HTTPS, one listener per IOM.
- ``guest``: runs it inside a VM, backed by the guest's network and NVMe-oF target.
- ``control.ControlServer``: lets tests change the shelf over HTTP, for when the model is in another process.

See README.md for how the pieces fit together.
"""

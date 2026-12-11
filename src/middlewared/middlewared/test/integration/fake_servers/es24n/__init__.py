"""A fake ES24N NVMe-oF expansion shelf for JBOF tests: a Python model of the shelf behind a Redfish service.

- ``model.Shelf``: the shelf; tests change it through its methods.
- ``redfish.RedfishService``: renders the Redfish resources middleware uses from the model.
- ``server.FakeES24N``: serves it over HTTPS, one listener per IOM.
"""

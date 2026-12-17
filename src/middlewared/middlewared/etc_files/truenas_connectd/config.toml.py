from middlewared.plugins.etc import FileShouldNotExist


async def render(service, middleware):
    # Without TrueNAS Connect configured, the daemon does not run and its credential leaves the disk.
    if (config := await middleware.call2(middleware.services.tn_connect.connectd_config)) is None:
        raise FileShouldNotExist()

    return config

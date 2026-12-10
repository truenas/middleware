async def migrate(middleware):
    config = await middleware.call2(middleware.services.system.general.config)
    if config.kbdmap not in await middleware.call2(middleware.services.system.general.kbdmap_choices):
        await middleware.call(
            'datastore.update',
            'system.settings',
            config.id,
            {'stg_kbdmap': 'us'},
        )
        await middleware.call2(middleware.services.system.general.set_kbdlayout)

async def migrate(middleware):
    # This is required because earlier middleware was running considering openssl security level to be 1
    # but with moving to debian, the default now is 2 which enforces security standards. It means that potentially
    # user might have configured cert for system which might not comply with security level 2 and UI becoming
    # inaccessible in this regard because of that
    system_cert_id = (
        await middleware.call2(middleware.services.system.general.config)
    ).ui_certificate.get_secret_value()
    if not system_cert_id or await middleware.call2(
        middleware.services.certificate.cert_services_validation, system_cert_id, 'certificate', False
    ):
        await middleware.call2(middleware.services.certificate.setup_self_signed_cert_for_ui)
        await (await middleware.call2(middleware.services.service.control, 'RESTART', 'http')).wait(raise_error=True)

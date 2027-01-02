from __future__ import annotations

from typing import TYPE_CHECKING, Any

from truenas_crypto_utils.csr import generate_certificate_signing_request
from truenas_crypto_utils.key import export_private_key

from middlewared.api.base import dump, validate
from middlewared.api.base.fields import specs
from middlewared.api.current import CertificateCreate
from middlewared.service import ServiceContext, ValidationErrors

from .private_models import (
    CertificateCreateACMEPayload,
    CertificateCreateCSRPayload,
    CertificateCreateImportedCertificatePayload,
    CertificateCreateImportedCSRPayload,
)
from .utils import CERT_TYPE_CSR, CERT_TYPE_EXISTING, get_cert_info_from_data

if TYPE_CHECKING:
    from middlewared.job import Job


__all__ = (
    "create_imported_certificate",
    "create_imported_csr",
    "create_csr",
    "create_acme_certificate",
)


def _payload[T](type_: type[T], data: CertificateCreate) -> T:
    """The fields of `data` that this type of certificate needs."""
    raw = dump(data, secrets=True)
    try:
        return validate(type_, {spec.key: raw[spec.key] for spec in specs(type_)})
    except ValidationErrors as e:
        verrors = ValidationErrors()
        verrors.add_child("certificate_create", e)
        raise verrors


def create_imported_certificate(
    context: ServiceContext,
    job: Job,
    data: CertificateCreate,
) -> dict[str, Any]:
    payload = _payload(CertificateCreateImportedCertificatePayload, data)

    job.set_progress(90, "Finalizing changes")
    return {
        "certificate": payload.certificate,
        "privatekey": export_private_key(payload.privatekey, payload.passphrase) if payload.privatekey else None,
        "type": CERT_TYPE_EXISTING,
    }


def create_imported_csr(
    context: ServiceContext,
    job: Job,
    data: CertificateCreate,
) -> dict[str, Any]:
    payload = _payload(CertificateCreateImportedCSRPayload, data)

    # FIXME: Validate private key matches CSR
    job.set_progress(90, "Finalizing changes")
    return {
        "CSR": payload.CSR,
        "privatekey": export_private_key(payload.privatekey, payload.passphrase),
        "type": CERT_TYPE_CSR,
    }


def create_csr(
    context: ServiceContext,
    job: Job,
    data: CertificateCreate,
) -> dict[str, Any]:
    payload = _payload(CertificateCreateCSRPayload, data)

    cert_info = get_cert_info_from_data(dump(payload))
    cert_info["cert_extensions"] = payload.cert_extensions
    req, key = generate_certificate_signing_request(cert_info)
    job.set_progress(90, "Finalizing changes")
    return {
        "CSR": req,
        "privatekey": key,
        "type": CERT_TYPE_CSR,
    }


def create_acme_certificate(
    context: ServiceContext,
    job: Job,
    data: CertificateCreate,
) -> dict[str, Any]:
    payload = _payload(CertificateCreateACMEPayload, data)

    csr_data = context.call_sync2(context.s.certificate.get_instance, payload.csr_id)
    directory_uri = payload.acme_directory_uri
    if not directory_uri.endswith("/"):
        directory_uri = directory_uri + "/"

    final_order = context.call_sync2(
        context.s.acme.protocol.issue_certificate,
        job,
        25,
        {
            "tos": payload.tos,
            "csr_id": payload.csr_id,
            "acme_directory_uri": directory_uri,
            "dns_mapping": payload.dns_mapping,
        },
        dump(csr_data, secrets=True),
    )
    job.set_progress(95, "Final order received from ACME server")

    registration = context.call_sync2(
        context.s.acme.registration.query,
        [["directory", "=", directory_uri]],
    )
    return {
        "acme": registration[0].id,
        "acme_uri": final_order.uri,
        "certificate": final_order.fullchain_pem,
        "CSR": csr_data.CSR,
        "privatekey": csr_data.privatekey,
        "name": payload.name,
        "type": CERT_TYPE_EXISTING,
        "domains_authenticators": payload.dns_mapping,
        "renew_days": payload.renew_days,
    }

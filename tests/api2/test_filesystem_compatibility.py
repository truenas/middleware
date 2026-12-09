import pytest
from truenas_api_client import ValidationErrors

from middlewared.service_exception import ValidationErrors as ServiceValidationErrors
from middlewared.test.integration.assets.account import user
from middlewared.test.integration.assets.apps import app, rewind_installed_version
from middlewared.test.integration.assets.cloud_sync import local_ftp_credential, task
from middlewared.test.integration.assets.container import (
    UBUNTU_IMAGE_NAME,
    configure_bridge,
    container,
    filesystem_device,
    resolve_image,
)
from middlewared.test.integration.assets.docker import docker
from middlewared.test.integration.assets.entitlements import entitled
from middlewared.test.integration.assets.nfs import nfs_share
from middlewared.test.integration.assets.pool import another_pool, dataset
from middlewared.test.integration.assets.smb import smb_share
from middlewared.test.integration.utils import call
from middlewared.test.integration.utils.alert import get_alerts_by_class, run_alerts

COMPOSE = """\
services:
  nginx:
    image: nginx:1.27-alpine
    volumes:
      - {path}:/data
      - {path}:/data-again:ro
      - {private}:/private
      - named:/named
volumes:
  named: {{}}
"""

LONG_SYNTAX_COMPOSE = """\
services:
  nginx:
    image: nginx:1.27-alpine
    volumes:
      - type: bind
        source: {path}
        target: /data
"""

BOUND_VOLUME_COMPOSE = """\
services:
  nginx:
    image: nginx:1.27-alpine
    volumes:
      - bound:/data
volumes:
  bound:
    driver: local
    driver_opts:
      type: none
      o: bind
      device: {path}
"""

POOLS_ROOT_COMPOSE = """\
services:
  nginx:
    image: nginx:1.27-alpine
    volumes:
      - /mnt:/pools:ro
"""


@pytest.fixture(scope="module")
def ubuntu_image():
    configure_bridge()
    return resolve_image(UBUNTU_IMAGE_NAME)


@pytest.fixture(scope="module")
def workload(ubuntu_image):
    with container(ubuntu_image) as c:
        yield c


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_shares_on_a_workload_path_require_force(workload):
    with dataset("compat") as parent, dataset("compat/shared") as ds:
        path = f"/mnt/{ds}"
        with filesystem_device(workload["id"], path, "/shared"):
            container_consumer = {"service": "container", "id": workload["id"], "name": workload["name"], "path": path}
            with pytest.raises(ServiceValidationErrors) as ve:
                call("sharing.smb.create", {"path": path, "name": "compat_shared"})
            assert ve.value.errors[0].attribute == "options.force_path_conflicts"
            assert ve.value.errors[0].errmsg == (
                f"{path} is also used by Container {workload['name']!r}. "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            smb = call("sharing.smb.create", {"path": path, "name": "compat_shared"}, {"force_path_conflicts": True})
            try:
                smb_consumer = {"service": "sharing.smb", "id": smb["id"], "name": "compat_shared", "path": path}
                # A read-only share is a sharer like any other, and the SMB share is not its conflict
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("sharing.nfs.create", {"path": path, "ro": True})
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by Container {workload['name']!r}. "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )
                nfs = call("sharing.nfs.create", {"path": path, "ro": True}, {"force_path_conflicts": True})
                try:
                    nfs_consumer = {"service": "sharing.nfs", "id": nfs["id"], "name": path, "path": path}
                    assert call("container.device.path_compatibility_checks", [path])[path] == [
                        smb_consumer,
                        nfs_consumer,
                    ]
                    # An app would conflict with the container too
                    assert call(
                        "app.path_compatibility_checks",
                        {
                            "app_name": "compat",
                            "custom_app": True,
                            "custom_compose_config_string": LONG_SYNTAX_COMPOSE.format(path=path),
                        },
                    )[path] == [smb_consumer, nfs_consumer, container_consumer]
                    assert call("sharing.smb.path_compatibility_checks", [path])[path] == [container_consumer]
                    assert call("sharing.nfs.path_compatibility_checks", [path])[path] == [container_consumer]
                    # A child of the path and a parent of it overlap it too
                    assert call("sharing.webshare.path_compatibility_checks", [f"{path}/sub"])[f"{path}/sub"] == [
                        container_consumer
                    ]
                    assert call("cloudsync.path_compatibility_checks", [f"/mnt/{parent}"])[f"/mnt/{parent}"] == [
                        container_consumer
                    ]
                    assert (
                        call("sharing.smb.path_compatibility_checks", [f"/mnt/{parent}/other"])[f"/mnt/{parent}/other"]
                        == []
                    )
                    # A consumer change clears the checker's last run, so the next alert run reports it without
                    # waiting a day
                    run_alerts()
                    assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == [
                        {
                            "path": path,
                            "consumers": (
                                f"Container {workload['name']!r}, NFS share {path!r}, SMB share 'compat_shared'"
                            ),
                        }
                    ]

                    # Editing a share needs the acknowledgment again while the workload remains
                    with pytest.raises(ServiceValidationErrors) as ve:
                        call("sharing.smb.update", smb["id"], {"comment": "edited"})
                    assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                    call("sharing.smb.update", smb["id"], {"comment": "edited"}, {"force_path_conflicts": True})
                    with pytest.raises(ServiceValidationErrors) as ve:
                        call("sharing.nfs.update", nfs["id"], {"comment": "edited"})
                    assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                    call("sharing.nfs.update", nfs["id"], {"comment": "edited"}, {"force_path_conflicts": True})

                    # Disabling a share needs none, and a disabled share is no sharer
                    call("sharing.nfs.update", nfs["id"], {"enabled": False})
                    assert call("container.device.path_compatibility_checks", [path])[path] == [smb_consumer]
                    assert [alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")] == [
                        {
                            "path": path,
                            "consumers": f"Container {workload['name']!r}, SMB share 'compat_shared'",
                        }
                    ]
                finally:
                    call("sharing.nfs.delete", nfs["id"])
            finally:
                call("sharing.smb.delete", smb["id"])
            run_alerts()
            assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == []

            # An external SMB share has no path
            external = {"purpose": "EXTERNAL_SHARE", "options": {"remote_path": ["SERVER\\share"]}}
            with smb_share("EXTERNAL", "compat_external", external):
                assert call("container.device.path_compatibility_checks", [path])[path] == []


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_webshare_on_a_workload_path_requires_force(workload):
    with entitled("WEBSHARE"), dataset("compat_webshare") as ds:
        path = f"/mnt/{ds}"
        with filesystem_device(workload["id"], path, "/webshare"):
            with pytest.raises(ServiceValidationErrors) as ve:
                call("sharing.webshare.create", {"name": "compat", "path": path})
            assert ve.value.errors[0].attribute == "options.force_path_conflicts"
            assert ve.value.errors[0].errmsg == (
                f"{path} is also used by Container {workload['name']!r}. "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            share = call("sharing.webshare.create", {"name": "compat", "path": path}, {"force_path_conflicts": True})
            try:
                assert call("container.device.path_compatibility_checks", [path])[path] == [
                    {"service": "sharing.webshare", "id": share["id"], "name": "compat", "path": path}
                ]
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("sharing.webshare.update", share["id"], {"readonly": True})
                assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                call("sharing.webshare.update", share["id"], {"readonly": True}, {"force_path_conflicts": True})
            finally:
                call("sharing.webshare.delete", share["id"])


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_s3_bucket_on_a_workload_path_requires_force(workload):
    with user({"username": "compat_s3", "full_name": "compat", "group_create": True, "password": "test1234"}):
        with dataset("compat_s3") as ds:
            path = f"/mnt/{ds}"
            with filesystem_device(workload["id"], path, "/s3"):
                payload = {"name": "compat-bucket", "dataset": ds, "layout": "DATASET", "owner": "compat_s3"}
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("sharing.s3.create", payload)
                assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by Container {workload['name']!r}. "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )

                bucket = call("sharing.s3.create", payload, {"force_path_conflicts": True})
                try:
                    assert call("container.device.path_compatibility_checks", [path])[path] == [
                        {"service": "sharing.s3", "id": bucket["id"], "name": "compat-bucket", "path": path}
                    ]
                    with pytest.raises(ServiceValidationErrors) as ve:
                        call("sharing.s3.update", bucket["id"], {"enabled": True})
                    assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                    call("sharing.s3.update", bucket["id"], {"enabled": True}, {"force_path_conflicts": True})
                finally:
                    call("sharing.s3.delete", bucket["id"])


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_cloud_sync_pull_task_on_a_workload_path_requires_force(workload):
    with dataset("compat_cloudsync") as ds, local_ftp_credential() as credential:
        path = f"/mnt/{ds}"
        payload = {
            "path": path,
            "credentials": credential["id"],
            "direction": "PULL",
            "transfer_mode": "COPY",
            "attributes": {"folder": ""},
        }
        with filesystem_device(workload["id"], path, "/cloudsync"):
            # A task that only reads the path is no sharer and needs no acknowledgment
            with task(payload | {"direction": "PUSH"}):
                assert call("container.device.path_compatibility_checks", [path])[path] == []

            with pytest.raises(ServiceValidationErrors) as ve:
                with task(payload):
                    pass
            assert ve.value.errors[0].attribute == "options.force_path_conflicts"
            assert ve.value.errors[0].errmsg == (
                f"{path} is also used by Container {workload['name']!r}. "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            with task(payload, {"force_path_conflicts": True}) as pull:
                assert call("container.device.path_compatibility_checks", [path])[path] == [
                    {"service": "cloudsync", "id": pull["id"], "name": "Test", "path": path}
                ]
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("cloudsync.update", pull["id"], {"description": "edited"})
                assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                call("cloudsync.update", pull["id"], {"description": "edited"}, {"force_path_conflicts": True})

            # Its description names the task, however many lines it has
            with task(payload | {"description": "line one\nline two"}, {"force_path_conflicts": True}) as pull:
                assert call("container.device.path_compatibility_checks", [path])[path] == [
                    {"service": "cloudsync", "id": pull["id"], "name": "line one\nline two", "path": path}
                ]


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_rsync_pull_task_on_a_workload_path_requires_force(workload):
    with dataset("compat_rsync") as ds:
        path = f"/mnt/{ds}"
        payload = {
            "path": path,
            "user": "root",
            "mode": "MODULE",
            "remotehost": "127.0.0.1",
            "remotemodule": "test",
            "direction": "PULL",
        }
        with filesystem_device(workload["id"], path, "/rsync"):
            push = call("rsynctask.create", payload | {"direction": "PUSH"})
            try:
                assert call("container.device.path_compatibility_checks", [path])[path] == []
            finally:
                call("rsynctask.delete", push["id"])

            with pytest.raises(ServiceValidationErrors) as ve:
                call("rsynctask.create", payload)
            assert ve.value.errors[0].attribute == "options.force_path_conflicts"
            assert ve.value.errors[0].errmsg == (
                f"{path} is also used by Container {workload['name']!r}. "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            pull = call("rsynctask.create", payload, {"force_path_conflicts": True})
            try:
                # A task without a description is named by its path
                assert call("container.device.path_compatibility_checks", [path])[path] == [
                    {"service": "rsynctask", "id": pull["id"], "name": path, "path": path}
                ]
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("rsynctask.update", pull["id"], {"desc": "edited"})
                assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                call("rsynctask.update", pull["id"], {"desc": "edited"}, {"force_path_conflicts": True})
            finally:
                call("rsynctask.delete", pull["id"])


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_container_filesystem_device_on_a_shared_path_requires_force(workload):
    with dataset("compat_container") as ds:
        path = f"/mnt/{ds}"
        source = f"{path}/sub"
        call("filesystem.mkdir", {"path": source})
        with smb_share(path, "compat_container") as share:
            device = {
                "container": workload["id"],
                "attributes": {"dtype": "FILESYSTEM", "source": source, "target": "/sub"},
            }
            # A plain call raises the server's exception class, a job the client's. The share's own path is named
            # because it differs from the source
            with pytest.raises(ServiceValidationErrors) as ve:
                call("container.device.create", device)
            assert ve.value.errors[0].attribute == "options.force_path_conflicts"
            assert ve.value.errors[0].errmsg == (
                f"{source} is also used by SMB share 'compat_container' ({path}). "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            device_id = call("container.device.create", device, {"force_path_conflicts": True})["id"]
            try:
                smb_consumer = {"service": "sharing.smb", "id": share["id"], "name": "compat_container", "path": path}
                # Another container on the path would not be its conflict: only the share is
                assert call("container.device.path_compatibility_checks", [source])[source] == [smb_consumer]
                assert call("sharing.smb.path_compatibility_checks", [path])[path] == [
                    {"service": "container", "id": workload["id"], "name": workload["name"], "path": source}
                ]
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("container.device.update", device_id, {"attributes": {"target": "/other"}})
                assert ve.value.errors[0].errmsg == (
                    f"{source} is also used by SMB share 'compat_container' ({path}). "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )
                call(
                    "container.device.update",
                    device_id,
                    {"attributes": {"target": "/other"}},
                    {"force_path_conflicts": True},
                )

                run_alerts()
                assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == [
                    {
                        "path": source,
                        "consumers": f"Container {workload['name']!r}, SMB share 'compat_container' ({path})",
                    }
                ]
            finally:
                call("container.device.delete", device_id)

            run_alerts()
            assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == []


def test_deleting_a_container_clears_the_alert(ubuntu_image):
    with dataset("compat_deleted") as ds:
        path = f"/mnt/{ds}"
        with smb_share(path, "compat_deleted"):
            with container(ubuntu_image, name="compat-deleted") as c:
                attributes = {"dtype": "FILESYSTEM", "source": path, "target": "/shared"}
                call(
                    "container.device.create",
                    {"container": c["id"], "attributes": attributes},
                    {"force_path_conflicts": True},
                )
                run_alerts()
                assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == [
                    {"path": path, "consumers": "Container 'compat-deleted', SMB share 'compat_deleted'"}
                ]

                # Deleting the container takes its devices with it, without a device deletion of its own
                call("container.delete", c["id"], job=True)
                run_alerts()
                assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == []


@pytest.fixture(scope="module")
def docker_pool():
    with another_pool() as pool:
        with docker(pool):
            yield pool


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_custom_app_on_a_shared_path_requires_force(docker_pool, workload):
    with dataset("compat_custom_app") as ds, dataset("compat_private") as private:
        path = f"/mnt/{ds}"
        with nfs_share(ds) as share:
            # Only the shared bind is a conflict, once however many times the compose mounts it: the private bind
            # and the named volume are not
            compose = {"custom_compose_config_string": COMPOSE.format(path=path, private=f"/mnt/{private}")}
            payload = compose | {"custom_app": True}
            with pytest.raises(ValidationErrors) as ve:
                with app("compat-nginx", payload, {"remove_images": False}):
                    pass
            assert [e.attribute for e in ve.value.errors] == ["options.force_path_conflicts"]
            assert ve.value.errors[0].errmsg == (
                f"{path} is also used by NFS share {path!r}. "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            with app("compat-nginx", payload, {"remove_images": False}, {"force_path_conflicts": True}):
                app_consumer = {"service": "app", "id": "compat-nginx", "name": "compat-nginx", "path": path}
                nfs_consumer = {"service": "sharing.nfs", "id": share["id"], "name": path, "path": path}
                assert call("sharing.nfs.path_compatibility_checks", [path])[path] == [app_consumer]
                assert call(
                    "app.path_compatibility_checks",
                    {
                        "app_name": "compat",
                        "custom_app": True,
                        "custom_compose_config_string": LONG_SYNTAX_COMPOSE.format(path=path),
                    },
                )[path] == [nfs_consumer]
                assert [alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")] == [
                    {"path": path, "consumers": f"App 'compat-nginx', NFS share {path!r}"}
                ]

                # A container is another environment, so it conflicts with the app as well as with the share
                device = {
                    "container": workload["id"],
                    "attributes": {"dtype": "FILESYSTEM", "source": path, "target": "/app"},
                }
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("container.device.create", device)
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by NFS share {path!r}, App 'compat-nginx'. "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )
                device_id = call("container.device.create", device, {"force_path_conflicts": True})["id"]
                try:
                    container_consumer = {
                        "service": "container",
                        "id": workload["id"],
                        "name": workload["name"],
                        "path": path,
                    }
                    assert call(
                        "app.path_compatibility_checks",
                        {
                            "app_name": "compat",
                            "custom_app": True,
                            "custom_compose_config_string": LONG_SYNTAX_COMPOSE.format(path=path),
                        },
                    )[path] == [nfs_consumer, container_consumer]
                    assert [alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")] == [
                        {
                            "path": path,
                            "consumers": f"App 'compat-nginx', Container {workload['name']!r}, NFS share {path!r}",
                        }
                    ]
                finally:
                    call("container.device.delete", device_id)
                assert [alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")] == [
                    {"path": path, "consumers": f"App 'compat-nginx', NFS share {path!r}"}
                ]

                long_syntax = {"custom_compose_config_string": LONG_SYNTAX_COMPOSE.format(path=path)}
                with pytest.raises(ValidationErrors) as ve:
                    call("app.update", "compat-nginx", long_syntax, job=True)
                assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by NFS share {path!r}. "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )
                call("app.update", "compat-nginx", long_syntax, {"force_path_conflicts": True}, job=True)

                assert [alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")] == [
                    {"path": path, "consumers": f"App 'compat-nginx', NFS share {path!r}"}
                ]

                # A top-level volume that binds a host directory is a bind too
                bound_volume = {"custom_compose_config_string": BOUND_VOLUME_COMPOSE.format(path=path)}
                with pytest.raises(ValidationErrors) as ve:
                    call("app.update", "compat-nginx", bound_volume, job=True)
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by NFS share {path!r}. "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )
                call("app.update", "compat-nginx", bound_volume, {"force_path_conflicts": True}, job=True)
                assert call("sharing.nfs.path_compatibility_checks", [path])[path] == [app_consumer]

                # A stopped app keeps the paths its compose declares
                call("app.stop", "compat-nginx", job=True)
                assert call("app.get_instance", "compat-nginx")["state"] == "STOPPED"
                assert call("sharing.nfs.path_compatibility_checks", [path])[path] == [app_consumer]
                assert [alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")] == [
                    {"path": path, "consumers": f"App 'compat-nginx', NFS share {path!r}"}
                ]
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("sharing.smb.create", {"path": path, "name": "compat_stopped"})
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by App 'compat-nginx'. "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )

            assert [alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")] == []


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_app_binding_the_pools_root_is_a_consumer(docker_pool):
    with dataset("compat_pools_root") as ds:
        path = f"/mnt/{ds}"
        with smb_share(path, "compat_pools_root"):
            payload = {"custom_compose_config_string": POOLS_ROOT_COMPOSE, "custom_app": True}
            with pytest.raises(ValidationErrors) as ve:
                with app("compat-mnt", payload, {"remove_images": False}):
                    pass
            assert ve.value.errors[0].attribute == "options.force_path_conflicts"
            assert ve.value.errors[0].errmsg == (
                f"/mnt is also used by SMB share 'compat_pools_root' ({path}). "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            with app("compat-mnt", payload, {"remove_images": False}, {"force_path_conflicts": True}):
                # The app binds /mnt, so it also uses every path under /mnt
                assert call("sharing.nfs.path_compatibility_checks", [path])[path] == [
                    {"service": "app", "id": "compat-mnt", "name": "compat-mnt", "path": "/mnt"}
                ]
                assert {"path": "/mnt", "consumers": f"App 'compat-mnt', SMB share 'compat_pools_root' ({path})"} in [
                    alert["args"] for alert in call("alert.run_source", "PathUsedByMultipleServices")
                ]
                with pytest.raises(ServiceValidationErrors) as ve:
                    call("sharing.nfs.create", {"path": path})
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by App 'compat-mnt' (/mnt). "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )

        assert call("sharing.nfs.path_compatibility_checks", [path])[path] == []


@pytest.mark.skip(reason="FIXME: Remove this when UI part is ready")
def test_catalog_app_on_a_shared_path_requires_force(docker_pool):
    with dataset("compat_catalog_app") as ds:
        path = f"/mnt/{ds}"
        with smb_share(path, "compat_catalog_app") as smb:
            payload = {
                "train": "community",
                "catalog_app": "actual-budget",
                "values": {
                    "storage": {"data": {"type": "host_path", "host_path_config": {"acl_enable": False, "path": path}}}
                },
            }
            smb_consumer = {"service": "sharing.smb", "id": smb["id"], "name": "compat_catalog_app", "path": path}
            assert call("app.path_compatibility_checks", payload | {"app_name": "compat-budget"}) == {
                path: [smb_consumer]
            }
            with pytest.raises(ValidationErrors) as ve:
                with app("compat-budget", payload, {"remove_images": False}):
                    pass
            assert ve.value.errors[0].attribute == "options.force_path_conflicts"
            assert ve.value.errors[0].errmsg == (
                f"{path} is also used by SMB share 'compat_catalog_app'. "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            # With the ACL enabled, the host path is the `path` of the ACL, reported once
            acl = {"path": path, "entries": [{"id_type": "USER", "id": 568, "access": "FULL_CONTROL"}]}
            acl_values = {
                "storage": {"data": {"type": "host_path", "host_path_config": {"acl_enable": True, "acl": acl}}},
            }
            with pytest.raises(ValidationErrors) as ve:
                with app("compat-budget", payload | {"values": acl_values}, {"remove_images": False}):
                    pass
            assert [e.attribute for e in ve.value.errors] == ["options.force_path_conflicts"]
            assert ve.value.errors[0].errmsg == (
                f"{path} is also used by SMB share 'compat_catalog_app'. "
                "Exposing the same data to another operating-system environment can cause inconsistent data, "
                "application failures, permission changes, or data corruption."
            )

            with app("compat-budget", payload, {"remove_images": False}, {"force_path_conflicts": True}):
                # The app's own ix volumes are not consumers
                assert call("sharing.smb.path_compatibility_checks", [path])[path] == [
                    {"service": "app", "id": "compat-budget", "name": "compat-budget", "path": path}
                ]
                update = {"values": payload["values"]}
                assert call("app.path_compatibility_checks", update, "compat-budget") == {path: [smb_consumer]}
                with pytest.raises(ValidationErrors) as ve:
                    call("app.update", "compat-budget", update, job=True)
                assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                call("app.update", "compat-budget", update, {"force_path_conflicts": True}, job=True)

                # An upgrade without values keeps the acknowledged path
                rewind_installed_version("compat-budget")
                call("app.upgrade", "compat-budget", job=True)

                # An upgrade with values checks the paths again, like an update does
                rewind_installed_version("compat-budget")
                with pytest.raises(ValidationErrors) as ve:
                    call("app.upgrade", "compat-budget", update, job=True)
                assert ve.value.errors[0].attribute == "options.force_path_conflicts"
                assert ve.value.errors[0].errmsg == (
                    f"{path} is also used by SMB share 'compat_catalog_app'. "
                    "Exposing the same data to another operating-system environment can cause inconsistent data, "
                    "application failures, permission changes, or data corruption."
                )
                assert call("app.get_instance", "compat-budget")["state"] != "STOPPED"
                call("app.upgrade", "compat-budget", update | {"force_path_conflicts": True}, job=True)
                assert call("app.get_instance", "compat-budget")["upgrade_available"] is False

                # The app keeps its paths when it is converted to a custom app
                call("app.convert_to_custom", "compat-budget", job=True)
                assert call("app.get_instance", "compat-budget")["custom_app"] is True
                update = {"custom_compose_config_string": LONG_SYNTAX_COMPOSE.format(path=path)}
                assert call("app.path_compatibility_checks", update, "compat-budget") == {path: [smb_consumer]}


def test_app_upgrade_and_rollback_refresh_the_alert(docker_pool):
    with dataset("compat_catalog_upgrade") as ds:
        path = f"/mnt/{ds}"
        with smb_share(path, "compat_catalog_upgrade"):
            payload = {"train": "community", "catalog_app": "actual-budget"}
            with app("compat-budget", payload, {"remove_images": False}):
                run_alerts()
                assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == []

                # Neither an upgrade nor a rollback is a CRUD action, so each clears the checker's last run itself
                rewound = rewind_installed_version("compat-budget")
                values = {
                    "storage": {"data": {"type": "host_path", "host_path_config": {"acl_enable": False, "path": path}}}
                }
                call("app.upgrade", "compat-budget", {"values": values, "force_path_conflicts": True}, job=True)
                run_alerts()
                assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == [
                    {"path": path, "consumers": "App 'compat-budget', SMB share 'compat_catalog_upgrade'"}
                ]

                call("app.rollback", "compat-budget", {"app_version": rewound}, job=True)
                run_alerts()
                assert [alert["args"] for alert in get_alerts_by_class("PathUsedByMultipleServices")] == []

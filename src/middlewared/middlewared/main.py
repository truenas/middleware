from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
import concurrent.futures
import concurrent.futures.thread
import contextlib
from dataclasses import asdict, dataclass, field
import errno
import functools
import inspect
import itertools
import os
import pathlib
import re
import shutil
import signal
import sys
import syslog
import textwrap
import threading
import time
import traceback
import types
import typing
import uuid

from aiohttp import web
from aiohttp.http_websocket import WSCloseCode
from aiohttp.web_exceptions import HTTPPermanentRedirect
from aiohttp.web_middlewares import normalize_path_middleware
from truenas_api_client import json

import middlewared.service

from .api.aliases import aliases as api_versions_aliases
from .api.base.handler.dump_params import dump_params
from .api.base.handler.model_provider import LazyModuleModelProvider, ModuleModelProvider, ProxyModelProvider
from .api.base.handler.result import serialize_result
from .api.base.handler.version import APIVersion, APIVersionsAdapter
from .api.base.model import BaseModel
from .api.base.server.api import API
from .api.base.server.doc import APIDumper
from .api.base.server.event import Event, event_source_models
from .api.base.server.legacy_api_method import LegacyAPIMethod
from .api.base.server.method import Method
from .api.base.server.ws_handler.base import BaseWebSocketHandler
from .api.base.server.ws_handler.rpc import RpcWebSocketHandler
from .apps import FileApplication, ShellApplication, WebSocketApplication
from .common.event_source.manager import EventSourceManager
from .event import Events
from .job import Job, JobsQueue, State
from .logger import Logger, setup_audit_logging, setup_logging
from .pipe import Pipe
from .pylibvirt import create_pylibvirt_domains_manager
from .role import ROLES, RoleManager
from .service_container import BaseServiceContainer
from .service_exception import CallError, ErrnoMixin
from .utils import (
    CONNECTD_USERNAME,
    MIDDLEWARE_CONNECTD_SOCK,
    MIDDLEWARE_NGINX_SOCK,
    MIDDLEWARE_RUN_DIR,
    MIDDLEWARE_STARTED_SENTINEL_PATH,
    sw_version,
)
from .utils.audit import audit_username_from_session
from .utils.debug import get_threads_stacks
from .utils.lang import undefined
from .utils.limits import MsgSizeError, MsgSizeLimit, parse_message
from .utils.mock import coerce_mock_result, get_mock_return_model, mock_args_match
from .utils.nss.nss_common import NssModule
from .utils.nss.pwd import getpwnam
from .utils.plugins import LoadPluginsMixin
from .utils.prctl import set_cmdline, set_name
from .utils.privilege import app_can_see_secrets
from .utils.profile import profile_wrap
from .utils.rate_limit.cache import RateLimitCache
from .utils.service.call import ServiceCallMixin
from .utils.service.call_mixin import CallMixin
from .utils.service.crud import real_crud_method
from .utils.systemd import SystemdNotifier
from .utils.threading import (
    IoThreadPoolExecutor,
    io_thread_pool_executor,
    run_coro_threadsafe,
    set_thread_name,
    thread_local_storage,
)
from .utils.time_utils import utc_now
from .utils.type import copy_function_metadata
from .utils.types import AuditCallback, JobProgressCallback
from .utils.web_app import SiteManager

if typing.TYPE_CHECKING:
    from collections.abc import Coroutine
    from concurrent.futures import Future
    from types import MethodType, ModuleType

    from aiohttp.web_request import Request

    from .api.base.server.app import App
    from .api.base.server.ws_handler.rpc import RpcWebSocketApp
    from .pipe import Pipes
    from .service import Service
    from .utils.origin import ConnectionOrigin
    from .utils.types import EventType

from middlewared.plugins.account.group import GroupService
from middlewared.plugins.account.privilege import PrivilegeService
from middlewared.plugins.account.user import UserService
from middlewared.plugins.acme_dns_authenticator import DNSAuthenticatorService as ACMEDNSAuthenticatorService
from middlewared.plugins.acme_protocol import ACMEProtocolService
from middlewared.plugins.acme_registration import ACMERegistrationService
from middlewared.plugins.alert import AlertService
from middlewared.plugins.alert.alertclasses import AlertClassesService
from middlewared.plugins.alert.alertservice import AlertServiceService
from middlewared.plugins.api_key import ApiKeyService
from middlewared.plugins.apps import AppService
from middlewared.plugins.auth import AuthService
from middlewared.plugins.block_storage import BlockStorageService
from middlewared.plugins.boot import BootService
from middlewared.plugins.catalog import CatalogService
from middlewared.plugins.certificate import CertificateService
from middlewared.plugins.cloud_backup import CloudBackupService
from middlewared.plugins.cloud_sync import CloudSyncService
from middlewared.plugins.container import ContainerService
from middlewared.plugins.container.lxc import LXCConfigService
from middlewared.plugins.cron import CronJobService
from middlewared.plugins.device import DeviceService
from middlewared.plugins.disk import DiskService
from middlewared.plugins.dns_client import DNSClientService
from middlewared.plugins.docker import DockerService
from middlewared.plugins.filesystem_.compatibility import FilesystemCompatibilityService
from middlewared.plugins.ftp import FTPService
from middlewared.plugins.hardware import (
    HardwareMemoryService,
    HardwareVirtualization,
    MseriesBiosService,
    MseriesNvdimmService,
)
from middlewared.plugins.init_shutdown_script import InitShutdownScriptService
from middlewared.plugins.interface import InterfaceService
from middlewared.plugins.keychain import KeychainCredentialService
from middlewared.plugins.keyvalue import KeyValueService
from middlewared.plugins.kmip import KMIPService
from middlewared.plugins.mail import MailService
from middlewared.plugins.metrics import MetricsService
from middlewared.plugins.network_configuration import NetworkConfigurationService
from middlewared.plugins.network_general import NetworkGeneralService
from middlewared.plugins.network_routes import RouteService, StaticRouteService
from middlewared.plugins.nfs_ import NFSService
from middlewared.plugins.nfs_.share import SharingNFSService
from middlewared.plugins.ntp import NTPServerService
from middlewared.plugins.pool.resilver import PoolResilverService
from middlewared.plugins.ports import PortService
from middlewared.plugins.post_install import PostInstallService
from middlewared.plugins.pwenc import PWEncService
from middlewared.plugins.rate_limit import RateLimitService
from middlewared.plugins.replication import ReplicationService
from middlewared.plugins.reporting import ReportingService
from middlewared.plugins.rsync import RsyncTaskService
from middlewared.plugins.security import SystemSecurityService
from middlewared.plugins.service import ServiceService
from middlewared.plugins.snapshot import PeriodicSnapshotTaskService
from middlewared.plugins.snmp import SNMPService
from middlewared.plugins.ssh import SSHService
from middlewared.plugins.support import SupportService
from middlewared.plugins.sysctl import SysctlService
from middlewared.plugins.system_advanced import SystemAdvancedService
from middlewared.plugins.system_general import SystemGeneralService
from middlewared.plugins.system_vendor import VendorService
from middlewared.plugins.truecommand import TruecommandService
from middlewared.plugins.truenas import TrueNASService
from middlewared.plugins.truenas_connect import TrueNASConnectService
from middlewared.plugins.truenas_s3 import S3Service, SharingS3Service
from middlewared.plugins.truesearch import TruesearchService
from middlewared.plugins.tunable import TunableService
from middlewared.plugins.update_ import UpdateService
from middlewared.plugins.ups import UPSService
from middlewared.plugins.usage import UsageService
from middlewared.plugins.vm import VMService
from middlewared.plugins.webshare import WebshareService
from middlewared.plugins.webshare.sharing import SharingWebshareService
from middlewared.plugins.zettarepl import ZettareplService
from middlewared.plugins.zfs.resource import ZFSResourceService
from middlewared.plugins.zfs.tier import ZfsTierService
from middlewared.plugins.zpool.zpool import ZpoolService
from middlewared.utils.vendor import is_vendored

_SubHandler = typing.Callable[['Middleware', 'EventType', dict], typing.Awaitable[None]]
SYSTEMD_EXTEND_USECS = 240000000  # 4mins in microseconds


@dataclass
class LoopMonitorIgnoreFrame:
    regex: typing.Pattern
    substitute: str | None = None
    cut_below: bool = False


@dataclass(slots=True, frozen=True, kw_only=True)
class PreparedCall:
    args: list = field(default_factory=list)
    kwargs: dict = field(default_factory=dict)
    executor: typing.Any | None = None
    job: Job | None = None
    is_coroutine: bool = False


def get_methods(container: BaseServiceContainer, prefix="") -> dict[str, types.MethodType]:
    result = {}
    for name, value in container.__dict__.items():
        if isinstance(value, BaseServiceContainer):
            result.update(**get_methods(value, f"{prefix}{name}."))
        elif isinstance(value, middlewared.service.Service):
            result.update(**get_service_methods(value, f"{prefix}{name}."))

    return result


def get_service_methods(service: middlewared.service.Service, prefix: str) -> dict[str, types.MethodType]:
    result = {}
    for attr in dir(service):
        if attr.startswith("_") or attr in {"call2", "call_sync2", "s"}:
            continue

        attr_value = getattr(service, attr)
        if isinstance(attr_value, middlewared.service.Service):
            result.update(**get_service_methods(attr_value, f"{prefix}{attr}."))
        elif inspect.ismethod(attr_value):
            result[f"{prefix}{attr}"] = attr_value

    return result


class AcmeDnsServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.authenticator = ACMEDNSAuthenticatorService(middleware)


class AcmeServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.protocol = ACMEProtocolService(middleware)
        self.registration = ACMERegistrationService(middleware)
        self.dns = AcmeDnsServicesContainer(middleware)


class FilesystemServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.compatibility = FilesystemCompatibilityService(middleware)


class HardwareServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.memory = HardwareMemoryService(middleware)
        self.virtualization = HardwareVirtualization(middleware)


class MseriesServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.bios = MseriesBiosService(middleware)
        self.nvdimm = MseriesNvdimmService(middleware)


class NetworkServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.configuration = NetworkConfigurationService(middleware)
        self.general = NetworkGeneralService(middleware)


class PoolServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.resilver = PoolResilverService(middleware)
        self.snapshottask = PeriodicSnapshotTaskService(middleware)


class RateServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.limit = RateLimitService(middleware)


class SharingServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.nfs = SharingNFSService(middleware)
        self.s3 = SharingS3Service(middleware)
        self.webshare = SharingWebshareService(middleware)


class SystemServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.advanced = SystemAdvancedService(middleware)
        self.general = SystemGeneralService(middleware)
        self.ntpserver = NTPServerService(middleware)
        self.security = SystemSecurityService(middleware)
        self.vendor = VendorService(middleware)


class ZfsServicesContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super().__init__(middleware)
        self.resource = ZFSResourceService(middleware)
        self.tier = ZfsTierService(middleware)


class ServiceContainer(BaseServiceContainer):
    def __init__(self, middleware: "Middleware"):
        super(ServiceContainer, self).__init__(middleware)

        self.acme = AcmeServicesContainer(middleware)
        self.alert = AlertService(middleware)
        self.alertclasses = AlertClassesService(middleware)
        self.alertservice = AlertServiceService(middleware)
        self.api_key = ApiKeyService(middleware)
        self.app = AppService(middleware)
        self.auth = AuthService(middleware)
        self.blockstorage = BlockStorageService(middleware)
        self.boot = BootService(middleware)
        self.catalog = CatalogService(middleware)
        self.certificate = CertificateService(middleware)
        self.cloud_backup = CloudBackupService(middleware)
        self.cloudsync = CloudSyncService(middleware)
        self.container = ContainerService(middleware)
        self.cronjob = CronJobService(middleware)
        self.device = DeviceService(middleware)
        self.disk = DiskService(middleware)
        self.dnsclient = DNSClientService(middleware)
        self.docker = DockerService(middleware)
        self.filesystem = FilesystemServicesContainer(middleware)
        self.ftp = FTPService(middleware)
        self.group = GroupService(middleware)
        self.hardware = HardwareServicesContainer(middleware)
        self.initshutdownscript = InitShutdownScriptService(middleware)
        self.interface = InterfaceService(middleware)
        self.keyvalue = KeyValueService(middleware)
        self.keychaincredential = KeychainCredentialService(middleware)
        self.kmip = KMIPService(middleware)
        self.lxc = LXCConfigService(middleware)
        self.mail = MailService(middleware)
        self.metrics = MetricsService(middleware)
        self.mseries = MseriesServicesContainer(middleware)
        self.network = NetworkServicesContainer(middleware)
        self.nfs = NFSService(middleware)
        self.pool = PoolServicesContainer(middleware)
        self.port = PortService(middleware)
        self.postinstall = PostInstallService(middleware)
        self.privilege = PrivilegeService(middleware)
        self.pwenc = PWEncService(middleware)
        self.rate = RateServicesContainer(middleware)
        self.replication = ReplicationService(middleware)
        self.reporting = ReportingService(middleware)
        self.route = RouteService(middleware)
        self.rsynctask = RsyncTaskService(middleware)
        self.s3 = S3Service(middleware)
        self.service = ServiceService(middleware)
        self.sharing = SharingServicesContainer(middleware)
        self.snmp = SNMPService(middleware)
        self.ssh = SSHService(middleware)
        self.staticroute = StaticRouteService(middleware)
        self.support = SupportService(middleware)
        self.sysctl = SysctlService(middleware)
        self.system = SystemServicesContainer(middleware)
        self.tn_connect = TrueNASConnectService(middleware)
        self.truecommand = TruecommandService(middleware)
        self.truenas = TrueNASService(middleware)
        self.truesearch = TruesearchService(middleware)
        self.tunable = TunableService(middleware)
        self.update = UpdateService(middleware)
        self.ups = UPSService(middleware)
        self.usage = UsageService(middleware)
        self.user = UserService(middleware)
        self.vm = VMService(middleware)
        self.webshare = WebshareService(middleware)
        self.zettarepl = ZettareplService(middleware)
        self.zfs = ZfsServicesContainer(middleware)
        self.zpool = ZpoolService(middleware)

        self.methods = get_methods(self)
        for method_name, method in self.methods.items():
            method.__func__.__method_name__ = method_name


_AuditEvent = typing.Literal[
    'METHOD_CALL', 'AUTHENTICATION', 'REBOOT', 'SHUTDOWN', 'LOGOUT',
    'WEBSHELL_AUTHENTICATION', 'WEBSHELL_LOGOUT',
]


class Middleware(LoadPluginsMixin, ServiceCallMixin, CallMixin):

    CONSOLE_ONCE_PATH = f'{MIDDLEWARE_RUN_DIR}/.middlewared-console-once'

    def __init__(
        self,
        loop_debug: bool = False,
        loop_monitor: bool = True,
        debug_level: typing.Literal['TRACE', 'DEBUG', 'INFO', 'WARN', 'ERROR'] = 'DEBUG',
        log_handler: typing.Literal['console', 'file'] = 'file',
        log_format: str = '[%(asctime)s] (%(levelname)s) %(name)s.%(funcName)s():%(lineno)d - %(message)s',
        print_version: bool = True,
    ):
        # Initialized in self.run()
        self.app: web.Application
        self.loop: asyncio.AbstractEventLoop
        self.runner: web.AppRunner
        self.site_manager = SiteManager()
        self.api_versions: list[APIVersion]
        self.api_versions_adapter: APIVersionsAdapter

        super().__init__()
        self.logger = Logger('middlewared', debug_level, log_format).getLogger()
        if print_version:
            self.logger.info('Starting %s middleware', sw_version())
        self.loop_debug = loop_debug
        self.loop_monitor = loop_monitor
        self.debug_level = debug_level
        self.log_handler = log_handler
        self.log_format = log_format
        self.__thread_id = threading.get_ident()
        self.__wsclients: dict[str, 'RpcWebSocketApp'] = {}
        self.role_manager = RoleManager(ROLES)
        self.events = Events(self.role_manager)
        self.event_source_manager = EventSourceManager(self)
        self.__event_subs: defaultdict[str, list[_SubHandler]] = defaultdict(list)
        self.__hooks: defaultdict[str, list[dict]] = defaultdict(list)
        self.__blocked_hooks: defaultdict[str, int] = defaultdict(int)  # int() -> 0
        self.__blocked_hooks_lock = threading.Lock()
        self.__init_services()
        self.__console_io: typing.TextIO | typing.Literal[False, None] = (
            False if os.path.exists(self.CONSOLE_ONCE_PATH) else None
        )
        self.__terminate_task: asyncio.Task | None = None
        self.jobs = JobsQueue(self)
        self.mocks: defaultdict[str, list[tuple[list, typing.Callable]]] = defaultdict(list)
        self.tasks: set[asyncio.Task] = set()
        self.__audit_logger = setup_audit_logging()
        self.external_method_calls = defaultdict(int)  # Track external API method calls
        self.libvirt_domains_manager = create_pylibvirt_domains_manager(self)
        self.dump_result_allow_fallback = True
        self.services = ServiceContainer(self)
        self._systemd_notifier: SystemdNotifier | None = None

    @typing.overload
    def get_method(
        self, name: str, *, mocks: typing.Literal[True], params: typing.Iterable
    ) -> tuple[Service, typing.Callable]: ...

    @typing.overload
    def get_method(
        self, name: str, *, mocks: typing.Literal[False] = False, params: None = None
    ) -> tuple[Service, MethodType]: ...

    def get_method(
        self, name: str, *, mocks: bool = False, params: typing.Iterable | None = None
    ) -> tuple[Service, typing.Callable]:
        serviceobj, methodobj = super().get_method(name)

        if mocks:
            if mock := self._mock_method(name, params):
                methodobj = mock

        return serviceobj, methodobj

    def create_task[T](self, coro: Coroutine[typing.Any, typing.Any, T], *, name: str | None = None) -> asyncio.Task[T]:
        if threading.get_ident() != self.__thread_id:
            raise RuntimeError("You can only use create_task from main thread")

        task = self.loop.create_task(coro, name=name)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def create_task_threadsafe[T](self, coro: Coroutine[typing.Any, typing.Any, T], *, name: str | None = None) -> None:
        self.loop.call_soon_threadsafe(lambda: self.create_task(coro, name=name))

    def _load_apis(self) -> dict[str, API]:
        api_versions = self._load_api_versions()
        api_versions_adapter = APIVersionsAdapter(api_versions)
        self.api_versions = api_versions
        self.api_versions_adapter = api_versions_adapter  # FIXME: Only necessary as a class member for legacy WS API
        self._check_removed_in(api_versions)
        apis = self._create_apis(api_versions, api_versions_adapter)
        for service in self.get_services().values():
            for current_api_model, model_factory, arg_model_name in getattr(service, '_register_models', []):
                for api_version in self.api_versions:
                    api_version.register_model(current_api_model, model_factory, arg_model_name)
        return apis

    def _load_api_versions(self) -> list[APIVersion]:
        versions = []

        api_dir = os.path.join(os.path.dirname(__file__), 'api')
        api_versions_with_module = {
            version_dir.name.replace('_', '.'): f'middlewared.api.{version_dir.name}'
            for version_dir in sorted(pathlib.Path(api_dir).iterdir())
            if version_dir.name.startswith('v') and version_dir.is_dir() and (version_dir / '__init__.py').exists()
        }
        model_providers = {}
        for i, (version, module_name) in enumerate(api_versions_with_module.items()):
            if i == len(api_versions_with_module) - 1:
                model_provider = ModuleModelProvider(module_name)
            else:
                model_provider = LazyModuleModelProvider(io_thread_pool_executor, module_name)

            model_providers[version] = model_provider

        for api_version, alias in api_versions_aliases.items():
            if api_version in model_providers:
                raise RuntimeError(f"Both API module and API alias exist for API version {api_version!r}")

            if (model_provider := model_providers.get(alias)) is None:
                raise RuntimeError(f"API version {alias!r} (API version {api_version!r} is its alias) does not exist")

            model_providers[api_version] = ProxyModelProvider(model_provider)

        for api_version in sorted(set(api_versions_with_module.keys()) | set(api_versions_aliases.keys())):
            versions.append(APIVersion(api_version, model_providers[api_version]))

        return versions

    def _check_removed_in(self, api_versions: list[APIVersion]):
        min_version = min([version.version for version in api_versions])
        marks = itertools.chain(
            ((f"Method {name}", getattr(method, "_removed_in", None)) for name, method in self._get_methods()),
            ((f"Service {name}", service._config.removed_in) for name, service in self.get_services().items()),
            ((f"Event {name}", source.removed_in) for name, source in self.event_source_manager.event_sources.items()),
        )
        for name, removed_in in marks:
            if removed_in and removed_in < min_version:
                raise ValueError(
                    f"{name} was scheduled to be removed in API version {removed_in}. "
                    "This API version is no longer present. Please, either remove it, or make it private."
                )

    def _create_apis(
        self,
        api_versions: list[APIVersion],
        api_versions_adapter: APIVersionsAdapter
    ) -> dict[str, API]:
        current_api = self._create_api(api_versions[-1].version, Method)

        apis = {
            "current": current_api,
            api_versions[-1].version: current_api,
        }

        for version in api_versions[:-1]:
            apis[version.version] = self._create_api(version.version, lambda middleware, method_name: LegacyAPIMethod(
                middleware,
                method_name,
                version.version,
                api_versions_adapter,
            ))

        return apis

    def _create_api(self, version: str, method_factory: typing.Callable[[Middleware, str], Method]) -> API:
        methods = []
        for method_name, _ in self._get_methods():
            method = method_factory(self, method_name)

            if method.removed_in and version >= method.removed_in:
                method.private = True

            methods.append(method)

        events = []

        for name, event in self.events:
            if event['removed_in'] and version >= event['removed_in']:
                event['private'] = True

            events.append(Event(self, name, event))

        for name, event_source in self.event_source_manager.event_sources.items():
            description = ''
            if event_source.__doc__:
                description += f'{textwrap.dedent(event_source.__doc__).strip()}\n\n'
            description += (
                'This event is generated by a dynamic source. If you want to specify subscription params, subscribe to '
                f'it using the name in the following format `{name}:{{"param": "value"}}`'
            )

            events.append(Event(self, name, {
                'description': description,
                'models': event_source_models(event_source),
                'roles': self.role_manager.roles_for_event(name),
                'private': bool(event_source.removed_in and version >= event_source.removed_in),
                'removed_in': event_source.removed_in,
            }))

        events = sorted(events, key=lambda e: e.name)

        return API(version, methods, events)

    def _get_methods(self) -> list[tuple[str, typing.Callable]]:
        methods = []
        for service_name, service in self.get_services().items():
            for attribute in dir(service):
                if attribute.startswith("_"):
                    continue

                method = getattr(service, attribute)
                if not callable(method):
                    continue

                method_name = f"{service_name}.{attribute}"

                methods.append((method_name, method))

        return methods

    def _add_api_route(self, version: str, api: API):
        self.app.router.add_route('GET', f'/api/{version}', RpcWebSocketHandler(self, api.methods))

    def __init_services(self):
        from middlewared.service.core_service import CoreService
        self.add_service(CoreService(self))
        self.event_register('core.environ', 'Send on middleware process environment changes.', private=True)

    def __plugins_load(self):
        setup_funcs = []

        def on_module_begin(mod: ModuleType):
            self._console_write(f'loaded plugin {mod.__name__}')
            self.__notify_startup_progress()

        def on_module_end(mod: ModuleType):
            if not hasattr(mod, 'setup'):
                return

            mod_name = mod.__name__.split('.')
            setup_plugin = '.'.join(mod_name[mod_name.index('plugins') + 1:])

            setup_funcs.append((setup_plugin, mod.setup))

        def on_modules_loaded():
            self._console_write('resolving plugins schemas')

        self._load_plugins(
            on_module_begin=on_module_begin,
            on_module_end=on_module_end,
            on_modules_loaded=on_modules_loaded,
            service_container=self.services,
        )

        implicit_methods = ('config', 'get_instance', 'query')
        role_manager = self.role_manager
        for namespace, service in self.get_services().items():
            for method in implicit_methods:
                role_manager.register_method(f'{namespace}.{method}', [])

            config = service._config
            role_prefix = config.role_prefix
            if role_prefix:
                for method in implicit_methods:
                    role_manager.add_roles_to_method(f'{namespace}.{method}', [f'{role_prefix}_READ'])

                for method, role in (
                    ('create', 'WRITE'),
                    ('update', 'WRITE'),
                    ('delete', 'DELETE' if config.role_separate_delete else 'WRITE'),
                ):
                    role_manager.register_method(f'{namespace}.{method}', [f'{role_prefix}_{role}'])

            for method_name in dir(service):
                if method_name.startswith('_'):
                    continue

                method = getattr(service, method_name)
                if not inspect.ismethod(method):
                    continue

                roles = getattr(method, 'roles', None) or []

                if method_name in {'do_create', 'do_update', 'do_delete'}:
                    method_name = method_name.removeprefix('do_')

                if method_name.endswith('_choices'):
                    roles.append('READONLY_ADMIN')

                    if role_prefix:
                        roles.append(f'{role_prefix}_READ')

                if roles:
                    role_manager.register_method(f'{namespace}.{method_name}', roles, exist_ok=True)

        return setup_funcs

    async def __plugins_setup(self, setup_funcs):

        # TODO: Rework it when we have order defined for setup functions
        def sort_key(plugin__function):
            plugin, function = plugin__function

            beginning = [
                # Move uploaded config files to their appropriate locations
                'config',
                # Connect to the database
                'datastore',
                # Allow internal UNIX socket authentication for plugins that run in separate pools
                'auth',
                # We need to register all services because pseudo-services can still be used by plugins setup functions
                'service',
                # We need to run pwenc first to ensure we have secret setup to work for encrypted fields which
                # might be used in the setup functions.
                'pwenc',
                # We run boot plugin first to ensure we are able to retrieve
                # BOOT POOL during system plugin initialization
                'boot',
                # We need to run system plugin setup's function first because when system boots, the right
                # timezone is not configured. See #72131
                'system',
                # Initialize mail before other plugins try to send e-mail messages
                'mail',
                # We also need to load alerts first because other plugins can issue one-shot alerts during their
                # initialization
                'alert',
                # Migrate users and groups ASAP
                'account',
                # Invalid cloud credentials need to be deleted before invalid cloud tasks
                'cloud_credentials',
                'cloud_backup',
                'cloud_sync',
                # Replication plugin needs to be initialized before zettarepl in order to register network activity
                'replication',
                # Migrate network interfaces ASAP
                'network',
                # catalog needs to be initialized before docker setup funcs are executed
                # TODO: Remove this when we have upgrade alerts in place
                'catalog',
            ]
            try:
                return beginning.index(plugin.split('.')[0])
            except ValueError:
                return len(beginning)
        setup_funcs = sorted(setup_funcs, key=sort_key)

        # Only call setup after all schemas have been resolved because
        # they can call methods with schemas defined.
        setup_total = len(setup_funcs)
        for i, setup_func in enumerate(setup_funcs):
            name, f = setup_func
            self._console_write(f'setting up plugins ({name}) [{i + 1}/{setup_total}]')
            self.__notify_startup_progress()
            result = f(self)
            # Allow setup to be a coroutine
            if inspect.isawaitable(result):
                await result

        self.logger.debug('All plugins loaded')

    def _setup_periodic_tasks(self):
        for service_name, service_obj in self.get_services().items():
            for task_name in dir(service_obj):
                method = getattr(service_obj, task_name)
                if callable(method) and hasattr(method, "_periodic"):
                    if method._periodic.run_on_start:
                        delay = 0
                    else:
                        delay = method._periodic.interval

                    method_name = f'{service_name}.{task_name}'
                    self.logger.trace(
                        f"Setting up periodic task {method_name} to run every {method._periodic.interval} seconds"
                    )

                    self.loop.call_soon_threadsafe(
                        self.loop.call_later,
                        delay,
                        functools.partial(
                            self.__call_periodic_task,
                            method, service_name, service_obj, method_name, method._periodic.interval
                        )
                    )

    def __call_periodic_task(self, method, service_name, service_obj, method_name, interval):
        self.create_task(self.__periodic_task_wrapper(method, service_name, service_obj, method_name, interval))

    async def __periodic_task_wrapper(self, method, service_name, service_obj, method_name, interval):
        self.logger.trace("Calling periodic task %s", method_name)
        try:
            await self._call(method_name, service_obj, method, [])
        except Exception:
            self.logger.warning("Exception while calling periodic task", exc_info=True)

        self.loop.call_later(
            interval,
            functools.partial(
                self.__call_periodic_task,
                method, service_name, service_obj, method_name, interval
            )
        )

    console_error_counter = 0

    def _console_write(self, text, fill_blank=True, append=False):
        """
        Helper method to write the progress of middlewared loading to the
        system console.

        There are some cases where loading will take a considerable amount of time,
        giving user at least some basic feedback is fundamental.
        """
        console_error_log_max = 3
        if self.console_error_counter == console_error_log_max:
            # sigh, truenas is installed on "gamer" hardware which
            # is miserable. The amount of quirks seen on this style
            # of hardware is astounding really. If we continually
            # fail to log to console, there is no reason to spam
            # our log file with it.
            return

        # False means we are running in a terminal, no console needed
        self.logger.trace('_console_write %r', text)
        if self.__console_io is False:
            return
        elif self.__console_io is None:
            if sys.stdin and sys.stdin.isatty():
                self.__console_io = False
                return
            try:
                self.__console_io = open('/dev/console', 'w')
            except Exception as e:
                self.logger.debug('Failed to open console: %r', e)
                self.console_error_counter += 1
                return
            try:
                # We need to make sure we only try to write to console one time
                # in case middlewared crashes and keep writing to console in a loop.
                with open(self.CONSOLE_ONCE_PATH, 'w'):
                    pass
            except Exception:
                pass
        try:
            if append:
                self.__console_io.write(text)
            else:
                prefix = 'middlewared: '
                maxlen = 60
                text = text[:maxlen - len(prefix)]
                # new line needs to go after all the blanks
                if text.endswith('\n'):
                    newline = '\n'
                    text = text[:-1]
                else:
                    newline = ''
                if fill_blank:
                    blank = ' ' * (maxlen - (len(prefix) + len(text)))
                else:
                    blank = ''
                self.__console_io.write(f'\r{prefix}{text}{blank}{newline}')
            self.__console_io.flush()
            # be sure and reset error counter after we successfully log
            # to the console
            self.console_error_counter = 0
        except Exception as e:
            self.logger.debug('Failed to write to console: %r', e)
            self.console_error_counter += 1

    def __notify_startup_progress(self):
        if self._systemd_notifier:
            self._systemd_notifier.notify(f'EXTEND_TIMEOUT_USEC={SYSTEMD_EXTEND_USECS}')

    def __notify_startup_complete(self):
        with open(MIDDLEWARE_STARTED_SENTINEL_PATH, 'w'):
            pass

        if self._systemd_notifier:
            self._systemd_notifier.notify('READY=1')
            self.loop.create_task(self.__watchdog(), name="watchdog")

    async def __watchdog(self):
        while True:
            self._systemd_notifier.notify("WATCHDOG=1")
            await asyncio.sleep(60)

    def register_wsclient(self, client: RpcWebSocketApp):
        self.__wsclients[client.session_id] = client

    def unregister_wsclient(self, client: RpcWebSocketApp):
        self.__wsclients.pop(client.session_id)

    def get_wsclients(self) -> list[RpcWebSocketApp]:
        return list(self.__wsclients.values())

    def register_hook(
        self,
        name: str,
        method: typing.Callable,
        *,
        blockable: bool = False,
        inline: bool = False,
        order: int = 0,
        raise_error: bool = False,
        sync: bool = True
    ):
        """
        Register a hook under `name`.

        The given `method` will be called whenever using call_hook.
        Args:
            name(str): name of the hook, e.g. service.hook_name
            method(callable): method to be called
            blockable(bool): whether the hook can be blocked (using `block_hooks` context manager)
            inline(bool): whether the method should be called in executor's context synchronously
            order(int): hook execution order
            raise_error(bool): whether an exception should be raised if a sync hook call fails
            sync(bool): whether the method should be called in a sync way
        """
        for hook in self.__hooks[name]:
            if hook['blockable'] != blockable:
                qualname = hook['method'].__qualname__
                method_qualname = method.__qualname__
                raise RuntimeError(
                    f'Hook {name!r}: {qualname!r} has blockable={hook["blockable"]!r}, but {method_qualname!r} has '
                    f'blockable={blockable!r}'
                )

        if inline:
            if asyncio.iscoroutinefunction(method):
                raise RuntimeError("You can't register coroutine function as inline hook")

            if not sync:
                raise RuntimeError('Inline hooks are always called in a sync way')

        if raise_error:
            if not sync:
                raise RuntimeError('Hooks that raise error must be called in a sync way')

        self.__hooks[name].append({
            'method': method,
            'blockable': blockable,
            'inline': inline,
            'order': order,
            'raise_error': raise_error,
            'sync': sync,
        })
        self.__hooks[name] = sorted(self.__hooks[name], key=lambda hook: hook['order'])

    @contextlib.contextmanager
    def block_hooks(self, *names):
        for name in names:
            if not self.__hooks[name]:
                raise RuntimeError(f'Hook {name!r} does not exist')

            if not self.__hooks[name][0]['blockable']:
                raise RuntimeError(f'Hook {name!r} is not blockable')

        with self.__blocked_hooks_lock:
            for name in names:
                self.__blocked_hooks[name] += 1

        try:
            yield
        finally:
            with self.__blocked_hooks_lock:
                for name in names:
                    self.__blocked_hooks[name] -= 1

    def _call_hook_base(self, name, *args, **kwargs):
        if self.__blocked_hooks[name] > 0:
            return

        for hook in self.__hooks[name]:
            try:
                if asyncio.iscoroutinefunction(hook['method']) or hook['inline']:
                    fut = hook['method'](self, *args, **kwargs)
                else:
                    fut = self.run_in_thread(hook['method'], self, *args, **kwargs)

                yield hook, fut
            except Exception:
                if hook['raise_error']:
                    raise

                self.logger.error(
                    'Failed to run hook %s:%s(*%s, **%s)', name, hook['method'], args, kwargs, exc_info=True
                )

    async def call_hook(self, name: str, *args, **kwargs) -> None:
        """
        Call all hooks registered under `name` passing *args and **kwargs.
        Args:
            name(str): name of the hook, e.g. service.hook_name
        """
        for hook, fut in self._call_hook_base(name, *args, **kwargs):
            try:
                if hook['inline']:
                    raise RuntimeError('Inline hooks should be called with call_hook_inline')
                elif hook['sync']:
                    await fut
                else:
                    self.create_task(fut)
            except Exception:
                if hook['raise_error']:
                    raise

                self.logger.error(
                    'Failed to run hook %s:%s(*%s, **%s)', name, hook['method'], args, kwargs, exc_info=True
                )

    def call_hook_sync(self, name: str, *args, **kwargs) -> None:
        self.run_coroutine(self.call_hook(name, *args, **kwargs))

    def call_hook_inline(self, name: str, *args, **kwargs) -> None:
        for hook, fut in self._call_hook_base(name, *args, **kwargs):
            if not hook['inline']:
                raise RuntimeError('Only inline hooks can be called with call_hook_inline')

    async def run_in_executor(self, pool, method, *args, **kwargs):
        """
        Runs method in a native thread using concurrent.futures.Pool.
        This prevents a CPU intensive or non-asyncio friendly method
        to block the event loop indefinitely.
        """
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(pool, functools.partial(method, *args, **kwargs))

    async def run_in_thread[**P, T](self, method: typing.Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        return await self.run_in_executor(io_thread_pool_executor, method, *args, **kwargs)

    def pipe(self, buffered: bool = False) -> Pipe:
        """
        :param buffered: Please see :class:`middlewared.pipe.Pipe` documentation for information on unbuffered and
            buffered pipes.
        """
        return Pipe(self, buffered)

    def _call_prepare(
        self,
        name: str,
        serviceobj: Service,
        methodobj: typing.Callable,
        params: typing.Sequence,
        kwargs: dict | None = None,
        *,
        app: App | None = None,
        audit_callback: AuditCallback | None = None,
        job_on_progress_cb: JobProgressCallback = None,
        job_silent: bool = False,
        message_id: str | None = None,
        pipes: Pipes | None = None,
        in_event_loop: bool = True,
    ) -> PreparedCall:
        """
        :param in_event_loop: Whether we are in the event loop thread.
        :return:
        """
        kwargs = kwargs or {}
        audit_callback = audit_callback or (lambda message: None)

        params = list(params)

        args = []
        if hasattr(methodobj, '_pass_app'):
            if methodobj._pass_app['require'] and app is None:
                raise CallError('`app` is required')

            args.append(app)

        is_coroutine = asyncio.iscoroutinefunction(methodobj)

        if getattr(methodobj, 'audit_callback', None):
            args.append(audit_callback)

        if hasattr(methodobj, '_pass_thread_local_storage'):
            if is_coroutine:
                raise RuntimeError("Thread local storage is invalid for coroutines")
            args.append(thread_local_storage)

        if hasattr(methodobj, '_pass_app'):
            if methodobj._pass_app['message_id']:
                args.append(message_id)

        args.extend(params)

        # If the method is marked as a @job we need to create a new
        # entry to keep track of its state.
        job_options = getattr(methodobj, '_job', None)
        if job_options:
            # Create a job instance with required args
            job = Job(self, name, serviceobj, methodobj, params, job_options, pipes, job_on_progress_cb, job_silent,
                      app, message_id, audit_callback)
            # Add the job to the queue.
            # At this point an `id` is assigned to the job.
            # Job might be replaced with an already existing job if `lock_queue_size` is used.
            if in_event_loop:
                job = self.jobs.add(job)
            else:
                event = threading.Event()

                def cb():
                    nonlocal job
                    job = self.jobs.add(job)
                    event.set()

                self.loop.call_soon_threadsafe(cb)
                event.wait()
            return PreparedCall(job=job, is_coroutine=is_coroutine)

        if hasattr(methodobj, '_thread_pool'):
            executor = methodobj._thread_pool
        elif serviceobj._config.thread_pool:
            executor = serviceobj._config.thread_pool
        else:
            executor = io_thread_pool_executor

        return PreparedCall(args=args, kwargs=kwargs, executor=executor, is_coroutine=is_coroutine)

    async def _call(
        self,
        name: str,
        serviceobj: Service,
        methodobj: typing.Callable,
        params: typing.Sequence,
        kwargs: dict | None = None,
        *,
        app: App | None = None,
        audit_callback: AuditCallback | None = None,
        job_on_progress_cb: JobProgressCallback = None,
        job_silent: bool = False,
        message_id: str | None = None,
        pipes: Pipes | None = None,
        in_event_loop: bool = True,
    ) -> typing.Any:
        prepared_call = self._call_prepare(
            name, serviceobj, methodobj, params, kwargs, app=app, audit_callback=audit_callback,
            job_on_progress_cb=job_on_progress_cb, job_silent=job_silent, message_id=message_id, pipes=pipes,
            in_event_loop=in_event_loop
        )

        if prepared_call.job:
            return prepared_call.job

        if prepared_call.is_coroutine:
            self.logger.trace('Calling %r in current IO loop', name)
            return await methodobj(*prepared_call.args, **prepared_call.kwargs)

        self.logger.trace('Calling %r in executor %r', name, prepared_call.executor)
        return await self.run_in_executor(
            prepared_call.executor,
            methodobj,
            *prepared_call.args,
            **prepared_call.kwargs,
        )

    def dump_args(
        self,
        args: list[typing.Any],
        method: typing.Any = None,
        method_name: str | None = None,
    ) -> list[typing.Any]:
        if method is None:
            if method_name is not None:
                try:
                    method = self.get_method(method_name, mocks=True, params=args)[1]
                except Exception:
                    return args

        if crud_method := real_crud_method(method):
            method = crud_method

        if hasattr(method, 'new_style_accepts'):
            return dump_params(method.new_style_accepts, args, False)

        return args

    def dump_result(
        self,
        serviceobj: Service,
        methodobj: typing.Callable,
        app: App | None,
        result: typing.Any,
        *,
        new_style_returns_model: type[BaseModel] | None = None,
        expose_secrets: bool = True,
    ):
        """
        Serialize and redact `result` based on authenticated credential and schema.  This method is used when
        preparing middleware call results for external consumption (either as a call return, or as a value
        that is logged somewhere). The goal is to ensure that secret / private fields are redacted, i.e.
        replaced with "********" when appropriate.

        Params:
            serviceobj: middleware service object
            methodobj: middleware method object
            app: websocket app. None if this is an internal method call (full admin privileges)
            result: result data to be normalized / redacted
        Keyword-only params:
            new_style_returns_model:
            expose secrets: when set to False, Secret/Private fields will _always_
            be redacted. This is used when generating the results info for core.get_jobs output when
            the raw_result option is set to False (which is how we call it when generating debugs).

        Raises:
            pydantic.ValidationError: The result contains values that are not permitted according
            to the pydantic model. This means the return value or the model is wrong.
        """
        if not app_can_see_secrets(app, serviceobj._config.role_prefix):
            expose_secrets = False

        if isinstance(result, Job):
            return result

        if (
            (method_self := getattr(methodobj, "__self__", None))
            and methodobj.__name__ in {"create", "update", "delete"}
            and (do_method := getattr(method_self, f"do_{methodobj.__name__}", None))
        ):
            # FIXME: Get rid of `create`/`do_create` duality
            methodobj = do_method

        if new_style_returns_model is None:
            if hasattr(methodobj, "new_style_returns"):
                new_style_returns_model = methodobj.new_style_returns

        if new_style_returns_model:
            return serialize_result(new_style_returns_model, result, expose_secrets, self.dump_result_allow_fallback)
        else:
            return result

    async def authorize_method_call(
        self,
        app: RpcWebSocketApp,
        method_name: str,
        methodobj: typing.Any,
        params: list[typing.Any],
    ) -> None:
        if hasattr(methodobj, '_no_auth_required'):
            if app.authenticated:
                # Do not rate limit authenticated users
                return

            if not getattr(methodobj, 'rate_limit', True):
                # The method is not subjected to rate limit.
                return

            ip_added = await RateLimitCache.add(method_name, app.origin)
            if ip_added is None:
                # the origin of the request for the unauthenticated method is an
                # internal call or comes from the other controller on an HA system
                return

            if any((
                RateLimitCache.max_entries_reached,
                RateLimitCache.rate_limit_exceeded(method_name, ip_added),
            )):
                # 1 of 2 things happened:
                #   1. we've hit maximum amount of entries for global rate limit
                #       cache (this is an edge-case and something bad is going on)
                #   2. OR this endpoint has been hit too many times by the same
                #       origin IP address
                #   In either scenario, sleep a random delay and send an error
                await self.log_audit_message_for_method(method_name, methodobj, params, app, False, False, False)
                await RateLimitCache.random_sleep()
                raise CallError('Rate Limit Exceeded', errno.EBUSY)

            # was added to rate limit cache but rate limit thresholds haven't
            # been met so no error
            return

        if not app.authenticated:
            await self.log_audit_message_for_method(method_name, methodobj, params, app, False, False, False)
            raise CallError('Not authenticated', ErrnoMixin.ENOTAUTHENTICATED)

        # Some methods require authentication to the NAS (a valid account)
        # but not explicit authorization. In this case the authorization
        # check is bypassed as long as it is a user session. API keys
        # explicitly whitelist particular methods and are used for targeted
        # purposes, and so authorization is _always_ enforced.
        if app.authenticated_credentials.is_user_session and hasattr(methodobj, '_no_authz_required'):
            return

        if not app.authenticated_credentials.authorize('CALL', method_name):
            await self.log_audit_message_for_method(method_name, methodobj, params, app, True, False, False)
            if app.authenticated_credentials.is_user_session and not app.authenticated_credentials.is_valid():
                raise CallError('Session is expired', errno.EACCES)

            raise CallError('Not authorized', errno.EACCES)

    def can_subscribe(self, app, name):
        short_name = name.split(':')[0]
        if event := self.events.get_event(short_name):
            if event['no_auth_required']:
                return True

        if not app.authenticated:
            return False

        if event:
            if event['no_authz_required']:
                return True

        return app.authenticated_credentials.authorize('SUBSCRIBE', short_name)

    async def call_with_audit(
        self, method: str, serviceobj: Service, methodobj: typing.Callable, params: typing.Iterable, app: App, **kwargs
    ) -> typing.Any:
        audit_callback_messages = []

        async def log_audit_message_for_method(success):
            await self.log_audit_message_for_method(method, methodobj, params, app, True, True, success,
                                                    audit_callback_messages)

        async def job_on_finish_cb(job):
            await log_audit_message_for_method(job.state == State.SUCCESS)

        success = False
        job = None
        try:
            result = await self._call(method, serviceobj, methodobj, params, app=app,
                                      audit_callback=audit_callback_messages.append, **kwargs)
            success = True
            if isinstance(result, Job):
                job = result
                await job.set_on_finish_cb(job_on_finish_cb)

            return result
        finally:
            # If the method is a job, audit message will be logged by `job_on_finish_cb`
            if job is None:
                await log_audit_message_for_method(success)

    async def log_audit_message_for_method(
        self,
        method,
        methodobj,
        params: typing.Iterable,
        app: App,
        authenticated: bool,
        authorized: bool,
        success: bool,
        callback_messages: typing.Iterable | None = None,
    ) -> None:
        callback_messages = callback_messages or []

        audit = getattr(methodobj, 'audit', None)
        audit_extended = getattr(methodobj, 'audit_extended', None)
        if audit is None:
            if crud_method := real_crud_method(methodobj):
                audit = getattr(crud_method, 'audit', None)
                audit_extended = getattr(crud_method, 'audit_extended', None)
        if audit:
            audits = [audit]

            if callback_messages:
                audits = [f'{audit} {callback_message}' for callback_message in callback_messages]
            elif audit_extended:
                try:
                    audits[0] = f'{audit} {audit_extended(*params)}'
                except Exception:
                    pass

            for description in audits:
                await self.log_audit_message(app, 'METHOD_CALL', {
                    'method': method,
                    'params': self.dump_args(params, methodobj),
                    'description': description,
                    'authenticated': authenticated,
                    'authorized': authorized,
                }, success)

    def _build_audit_message_sync(
        self,
        app: App,
        event: _AuditEvent,
        event_data: dict,
        success: bool,
    ) -> str:
        """
        Synchronous helper to build audit message with all JSON serialization.

        This method performs all CPU-bound JSON serialization in a single call,
        which can then be offloaded to a thread pool to prevent blocking the event loop.
        """
        remote_addr, origin = "127.0.0.1", None
        if app is not None and app.origin is not None:
            if app.origin.tn_connectd is not None and app.origin.rem_addr is None:
                # truenas-connectd doesn't always know the client's address, but an audit entry must have one
                remote_addr = "0.0.0.0"
            else:
                origin = app.origin.repr
                if app.origin.is_tcp_ip_family:
                    remote_addr = origin

        credentials = None
        if app.authenticated_credentials:
            credentials = {
                "credentials": app.authenticated_credentials.class_name(),
                "credentials_data": app.authenticated_credentials.dump(),
            }

        vers = {"major": 0, "minor": 1}
        svc_data_dict = {
            "vers": vers,
            "origin": origin,
            "protocol": "WEBSOCKET" if app.websocket else "REST",
            "credentials": credentials,
        }
        if app.origin is not None and app.origin.tn_connectd is not None:
            svc_data_dict["tn_connectd"] = asdict(app.origin.tn_connectd)

        audit_dict = {
            "TNAUDIT": {
                "aid": str(uuid.uuid4()),
                "vers": vers,
                "addr": remote_addr,
                "user": audit_username_from_session(app.authenticated_credentials),
                "sess": app.session_id,
                "time": utc_now().strftime('%Y-%m-%d %H:%M:%S.%f'),
                "svc": "MIDDLEWARE",
                "svc_data": json.dumps(svc_data_dict),
                "event": event,
                "event_data": json.dumps(event_data),
                "success": success,
            }
        }
        return f"@cee:{json.dumps(audit_dict)}"

    def log_audit_message_sync(
        self,
        app: App,
        event: _AuditEvent,
        event_data: dict,
        success: bool,
    ) -> None:
        message = self._build_audit_message_sync(
            app,
            event,
            event_data,
            success,
        )

        self.__audit_logger.info(message)

    async def log_audit_message(
        self,
        app: App,
        event: _AuditEvent,
        event_data: dict,
        success: bool,
    ) -> None:
        await asyncio.to_thread(
            self.log_audit_message_sync,
            app,
            event,
            event_data,
            success,
        )

    async def call(
        self,
        name: str,
        *params,
        app: App | None = None,
        audit_callback: AuditCallback | None = None,
        job_on_progress_cb: JobProgressCallback = None,
        job_silent: bool = False,
        pipes: Pipes | None = None,
        profile: bool = False,
    ) -> typing.Any:
        serviceobj, methodobj = self.get_method(name, mocks=True, params=params)

        if profile:
            methodobj = profile_wrap(methodobj)

        return await self._call(
            name, serviceobj, methodobj, params,
            app=app, audit_callback=audit_callback, job_on_progress_cb=job_on_progress_cb, job_silent=job_silent,
            pipes=pipes,
        )

    def call_sync(
        self,
        name: str,
        *params,
        job_on_progress_cb: JobProgressCallback = None,
        job_silent: bool = False,
        app: App | None = None,
        audit_callback: AuditCallback | None = None,
        background: bool = False,
    ) -> typing.Any:
        if threading.get_ident() == self.__thread_id:
            raise RuntimeError('You cannot use call_sync from main thread')

        if background:
            return self.loop.call_soon_threadsafe(lambda: self.create_task(self.call(name, *params, app=app)))

        serviceobj, methodobj = self.get_method(name, mocks=True, params=params)

        prepared_call = self._call_prepare(name, serviceobj, methodobj, params, app=app, audit_callback=audit_callback,
                                           job_on_progress_cb=job_on_progress_cb, job_silent=job_silent,
                                           in_event_loop=False)

        if prepared_call.job:
            return prepared_call.job

        if prepared_call.is_coroutine:
            self.logger.trace('Calling %r in main IO loop', name)
            return self.run_coroutine(methodobj(*prepared_call.args))

        if not self._in_executor(prepared_call.executor):
            self.logger.trace('Calling %r in executor %r', name, prepared_call.executor)
            return self.run_coroutine(self.run_in_executor(prepared_call.executor, methodobj, *prepared_call.args))

        self.logger.trace('Calling %r in current thread', name)
        return methodobj(*prepared_call.args)

    # Signature is provided per call site by the `mypy_call2` plugin.
    async def call2(
        self,
        f: typing.Callable[..., typing.Any],
        *args: typing.Any,
        app: App | None = None,
        audit_callback: AuditCallback | None = None,
        job_on_progress_cb: JobProgressCallback = None,
        job_silent: bool = False,
        pipes: Pipes | None = None,
        profile: bool = False,
        **kwargs: typing.Any,
    ) -> typing.Any:
        if threading.get_ident() != self.__thread_id:
            raise RuntimeError("You can only use call from main thread")

        name, serviceobj, methodobj = self.get_method_by_callable(f, args)

        if profile:
            methodobj = profile_wrap(methodobj)

        return await self._call(
            name, serviceobj, methodobj, args, kwargs,
            app=app, audit_callback=audit_callback, job_on_progress_cb=job_on_progress_cb, pipes=pipes,
        )

    def call_sync2(
        self,
        f: typing.Callable[..., typing.Any],
        *args: typing.Any,
        app: App | None = None,
        audit_callback: AuditCallback | None = None,
        background: bool = False,
        job_on_progress_cb: JobProgressCallback = None,
        job_silent: bool = False,
        **kwargs: typing.Any,
    ) -> typing.Any:
        if threading.get_ident() == self.__thread_id:
            raise RuntimeError("You cannot use call_sync from main thread")

        call_kwargs = {
            **kwargs,
            "app": app,
            "audit_callback": audit_callback,
            "job_on_progress_cb": job_on_progress_cb,
        }

        if background:
            return self.loop.call_soon_threadsafe(lambda: self.create_task(self.call2(f, *args, **call_kwargs)))

        if asyncio.iscoroutinefunction(f):
            return asyncio.run_coroutine_threadsafe(self.call2(f, *args, **call_kwargs), self.loop).result()

        name, serviceobj, methodobj = self.get_method_by_callable(f, args)
        prepared_call = self._call_prepare(name, serviceobj, methodobj, args, kwargs, app=app,
                                           audit_callback=audit_callback, job_on_progress_cb=job_on_progress_cb,
                                           job_silent=job_silent, in_event_loop=False)

        if prepared_call.job:
            return prepared_call.job

        if prepared_call.is_coroutine:
            self.logger.trace("Calling %r in main IO loop", name)
            return self.run_coroutine(methodobj(*prepared_call.args, **prepared_call.kwargs))

        if not self._in_executor(prepared_call.executor):
            self.logger.trace("Calling %r in executor %r", name, prepared_call.executor)
            return self.run_coroutine(self.run_in_executor(prepared_call.executor, methodobj, *prepared_call.args,
                                                           **prepared_call.kwargs))

        self.logger.trace("Calling %r in current thread", name)
        return methodobj(*prepared_call.args, **prepared_call.kwargs)

    def get_method_by_callable(self, f: typing.Callable, args: typing.Sequence) -> tuple[str, Service, typing.Callable]:
        if not inspect.ismethod(f):
            raise RuntimeError(f"{f!r} is not a method")

        name = getattr(f, "__method_name__", None)
        if name is None:
            raise RuntimeError(f"{f!r} is not a member of `self.middleware.services` hierarchy")

        serviceobj = f.__self__
        methodobj = f

        if mock := self._mock_method(name, args):
            methodobj = mock

        return name, serviceobj, methodobj

    def _in_executor(self, executor):
        if isinstance(executor, concurrent.futures.thread.ThreadPoolExecutor):
            return threading.current_thread() in executor._threads
        elif isinstance(executor, IoThreadPoolExecutor):
            return threading.current_thread().name.startswith(("IoThread", "ExtraIoThread"))
        else:
            raise RuntimeError(f"Unknown executor: {executor!r}")

    @typing.overload
    def run_coroutine[T](
        self,
        coro: Coroutine[typing.Any, typing.Any, T],
        wait: typing.Literal[True] = True,
    ) -> T: ...

    @typing.overload
    def run_coroutine[T](
        self,
        coro: Coroutine[typing.Any, typing.Any, T],
        wait: typing.Literal[False] = False,
    ) -> Future[T]: ...

    def run_coroutine[T](
        self,
        coro: Coroutine[typing.Any, typing.Any, T],
        wait: bool = True,
    ) -> T | Future[T]:
        if threading.get_ident() == self.__thread_id:
            raise RuntimeError('You cannot use run_coroutine from main thread')

        fut = asyncio.run_coroutine_threadsafe(coro, self.loop)
        if not wait:
            return fut

        event = threading.Event()

        def done(_):
            event.set()

        fut.add_done_callback(done)

        # In case middleware dies while we are waiting for a `call_sync` result
        while not event.wait(1):
            if not self.loop.is_running():
                raise RuntimeError('Middleware is terminating')

        return fut.result()

    def event_subscribe(self, name: str, handler: _SubHandler):
        """
        Internal way for middleware/plugins to subscribe to events.
        """
        self.__event_subs[name].append(handler)

    def event_register(
        self,
        name: str,
        description: str,
        *,
        private: bool = False,
        models: dict[EventType, type[BaseModel]] | None = None,
        no_auth_required: bool = False,
        no_authz_required: bool = False,
        roles: typing.Iterable[str] | None = None,
        removed_in: str | None = None,
    ):
        """
        All middleware events should be registered, so they are properly documented
        and can be browsed in the API documentation without having to inspect source code.
        """
        roles = roles or []
        self.events.register(
            name, description, private, models, no_auth_required, no_authz_required, roles, removed_in
        )

    def send_event(self, name: str, event_type: EventType, **kwargs):
        """
        Send the `name` event to every subscriber of it.

        Any keyword argument other than the ones below becomes part of the event payload: `id`
        identifies the object the event is about, and anything else reaches the subscriber as `extra`.

        :param name: name of the event.
        :param event_type: one of `ADDED`, `CHANGED` or `REMOVED`.
        :param should_send_event: called with each subscribed app, which receives the event only if
            the call returns true. Every subscriber receives the event when this is omitted.
        :param fields: the new value of the object, identical for every recipient. Mutually exclusive
            with `fields_factory`.
        :param fields_factory: builds the new value of the object for a single recipient. Called with
            the app that receives the event, or with `None` for an internally subscribed plugin, once
            per recipient. Mutually exclusive with `fields`.
        """
        should_send_event = kwargs.pop('should_send_event', None)
        fields = kwargs.pop('fields', undefined)
        fields_factory = kwargs.pop('fields_factory', None)
        if fields is not undefined and fields_factory is not None:
            raise ValueError('Specify either `fields` or `fields_factory`, not both.')

        if name not in self.events:
            # We should eventually deny events that are not registered to ensure every event is
            # documented but for backward-compatibility and safety just log it for now.
            self.logger.warning('Event %r not registered.', name)

        assert event_type in ('ADDED', 'CHANGED', 'REMOVED')

        def payload(app: App | None) -> dict[str, typing.Any]:
            if fields_factory is not None:
                return dict(kwargs, fields=fields_factory(app))

            if fields is not undefined:
                return dict(kwargs, fields=fields)

            return kwargs

        internal_payload = payload(None)

        self.logger.trace('Sending event %r:%r:%r', name, event_type, internal_payload)

        for session_id, wsclient in list(self.__wsclients.items()):
            try:
                if should_send_event is None or should_send_event(wsclient):
                    wsclient.send_event(name, event_type, **payload(wsclient))
            except Exception:
                self.logger.warning('Failed to send event %s to %s', name, session_id, exc_info=True)

        async def wrap(handler: _SubHandler):
            try:
                await handler(self, event_type, internal_payload)
            except Exception:
                self.logger.error('%s: Unhandled exception in event handler', name, exc_info=True)

        # Send event also for internally subscribed plugins
        for handler in self.__event_subs.get(name, []):
            run_coro_threadsafe(wrap(handler), loop=self.loop, log_exceptions=True)

    def log_threads_stacks(self):
        for thread_id, stack in get_threads_stacks().items():
            self.logger.debug('Thread %d stack:\n%s', thread_id, ''.join(stack))

    def set_mock(self, name: str, args: list, mock: typing.Callable):
        for _args, _mock in self.mocks[name]:
            if args == _args:
                raise ValueError(f'{name!r} is already mocked with {args!r}')

        serviceobj, methodobj = self.get_method(name)
        mock_return_model = get_mock_return_model(serviceobj, methodobj)

        if inspect.iscoroutinefunction(mock):
            async def f(*args, **kwargs):
                result = await mock(serviceobj, *args, **kwargs)
                return coerce_mock_result(result, mock_return_model)
        else:
            def f(*args, **kwargs):
                result = mock(serviceobj, *args, **kwargs)
                return coerce_mock_result(result, mock_return_model)

        if hasattr(methodobj, '_job'):
            f._job = methodobj._job
        copy_function_metadata(mock, f)

        self.mocks[name].append((args, f))

    def remove_mock(self, name, args):
        for i, (_args, _mock) in enumerate(self.mocks[name]):
            if args == _args:
                del self.mocks[name][i]
                break

    def _mock_method(self, name: str, params: typing.Iterable) -> typing.Callable | None:
        if mocks := self.mocks.get(name):
            for args, mock in mocks:
                if mock_args_match(args, list(params)):
                    return mock
            for args, mock in mocks:
                if args is None:
                    return mock

    async def create_and_prepare_ws(self, request: 'Request') -> tuple[web.WebSocketResponse, bool]:
        ws = web.WebSocketResponse()
        prepared = False
        try:
            await ws.prepare(request)
            prepared = True
        except ConnectionResetError:
            # happens when we're preparing a new session
            # and during the time we prepare, the server
            # is stopped/killed/restarted etc. Ignore these
            # to prevent log spam
            pass

        return ws, prepared

    async def ws_handler(self, request: 'Request') -> web.WebSocketResponse:
        ws, prepared = await self.create_and_prepare_ws(request)
        if not prepared:
            return ws

        handler = BaseWebSocketHandler(self)
        origin = await handler.get_origin(request)
        if not await self.ws_can_access(ws, origin):
            return ws

        connection = WebSocketApplication(self, origin, self.loop, request, ws)
        connection.on_open()

        try:
            async for msg in ws:
                if msg.type == web.WSMsgType.ERROR:
                    self.logger.error('Websocket error: %r', msg.data)
                    break

                if msg.type != web.WSMsgType.TEXT:
                    await ws.close(
                        code=WSCloseCode.UNSUPPORTED_DATA,
                        message=f'Invalid websocket message type: {msg.type!r}'.encode('utf-8'),
                    )
                    break

                try:
                    message = parse_message(connection.authenticated, msg.data)
                except MsgSizeError as err:
                    if err.limit is not MsgSizeLimit.UNAUTHENTICATED:
                        origin = connection.origin.repr if connection.origin else None
                        if connection.authenticated_credentials:
                            creds = connection.authenticated_credentials.dump()
                        else:
                            creds = None

                        self.logger.error(
                            'Client using credentials [%s] at [%s] sent message with payload size [%d bytes] '
                            'exceeding limit of %d for method %s',
                            creds, origin, err.datalen, err.limit, err.method_name
                        )

                    await ws.close(
                        code=err.ws_close_code,
                        message=err.ws_errmsg.encode('utf-8'),
                    )
                    break
                except ValueError as f:
                    await ws.close(
                        code=WSCloseCode.INVALID_TEXT,
                        message=f'{f}'.encode('utf-8'),
                    )
                    break

                try:
                    await connection.on_message(message)
                except Exception as e:
                    self.logger.error('Connection closed unexpectedly', exc_info=True)
                    await ws.close(
                        code=WSCloseCode.INTERNAL_ERROR,
                        message=str(e).encode('utf-8'),
                    )
                    break
        finally:
            await connection.on_close()

        return ws

    async def ws_can_access(self, ws: web.WebSocketResponse, origin: 'ConnectionOrigin | None') -> bool:
        if await BaseWebSocketHandler(self).can_access(origin):
            return True

        await ws.close(
            code=WSCloseCode.POLICY_VIOLATION,
            message='You are not allowed to access this resource'.encode('utf-8'),
        )
        return False

    async def boot_id_handler(self, request):
        return web.Response(
            body=json.dumps(await self.call("system.boot_id")),
            content_type="application/json",
        )

    async def api_versions_handler(self, request):
        return web.Response(
            body=json.dumps([version.version for version in self.api_versions]),
            content_type="application/json",
        )

    _loop_monitor_ignore_frames = (
        LoopMonitorIgnoreFrame(
            re.compile(r'\s+File ".+/middlewared/main\.py", line [0-9]+, in run_in_thread\s+'
                       'return await self.loop.run_in_executor'),
            'run_in_thread',
        ),
        LoopMonitorIgnoreFrame(
            re.compile(r'\s+File ".+/asyncio/subprocess\.py", line [0-9]+, in create_subprocess_(exec|shell)'),
            cut_below=True,
        ),
    )

    def _loop_monitor_thread(self):
        """
        Thread responsible for checking current tasks that are taking too long
        to finish and printing the stack.

        DISCLAIMER/TODO: This is not free of race condition so it may show
        false positives.
        """
        set_thread_name('loop_monitor')
        last = None
        while True:
            time.sleep(2)
            current = asyncio.current_task(loop=self.loop)
            if current is None:
                last = None
                continue
            if last == current:
                frame = sys._current_frames()[self.__thread_id]
                stack = traceback.format_stack(frame, limit=10)
                skip = False
                for ignore in self._loop_monitor_ignore_frames:
                    for i, s in enumerate(stack):
                        if ignore.regex.match(s):
                            break
                    else:
                        continue

                    if ignore.substitute:
                        self.logger.warning('%s seems to be blocking event loop', ignore.substitute)
                        skip = True
                    elif ignore.cut_below:
                        stack = stack[:i + 1] + [f'  ... + {len(stack)} lines below ...']

                    break

                if not skip:
                    self.logger.warning(''.join(['Task seems blocked:\n'] + stack))

            last = current

    async def dump_api(self, stream: typing.TextIO, keep_refs: bool = False):
        self.__plugins_load()

        apis = self._load_apis()
        current_api = apis.pop("current")

        result = {"versions": []}
        for version, api in apis.items():
            version_title = version
            if api.version == current_api.version:
                version_title += " (current)"

            dumper = APIDumper(version, version_title, api, self.role_manager, keep_refs=keep_refs)
            dumped_api = await dumper.dump()
            result["versions"].append(dumped_api.model_dump())

        # Use async-safe json.dump to prevent blocking on file I/O
        await asyncio.to_thread(json.dump, result, stream)

    async def dump_methods(self, stream: typing.TextIO):
        self.__plugins_load()

        # Access the core service directly and call the private method
        core_service = self.get_services()['core']
        methods = core_service._get_all_methods()

        json.dump(methods, stream)

    def _save_coverage(self) -> None:
        # os._exit() skips coverage.py's atexit save, so flush explicitly.
        if middlewared._coverage is not None:
            middlewared._coverage.stop()
            middlewared._coverage.save()

    def run(
        self,
        single_task: typing.Callable[[], typing.Coroutine[typing.Any, typing.Any, int]] | None = None,
    ) -> None:
        """
        Run the middleware event loop.

        Args:
            single_task: Optional coroutine factory that returns a single task to execute.
                        The task should return an integer exit code. If provided, middleware
                        will initialize, run this single task, and exit with the returned code.
                        If None (default), middleware will run indefinitely in normal daemon mode.

        The method initializes the middleware, sets up the event loop, and either:
        - Runs forever as a daemon (when single_task is None), or
        - Executes the provided single task and exits with its return code
        """
        self._console_write('starting')
        self.loop = asyncio.get_event_loop()
        self.loop.set_default_executor(io_thread_pool_executor.executor)
        if self.loop_debug:
            self.loop.set_debug(True)
            self.loop.slow_callback_duration = 0.2

        self.loop.run_until_complete(self.__initialize())

        if single_task is not None:
            exit_code = self.loop.run_until_complete(single_task())

            # Kill everyone else in my process group
            pgid = os.getpgid(0)
            pid = os.getpid()
            with os.scandir("/proc") as entries:
                for entry in entries:
                    if entry.name.isdigit():
                        p = int(entry.name)
                        try:
                            if p != pid and os.getpgid(p) == pgid:
                                os.kill(p, signal.SIGKILL)
                        except Exception:
                            pass

            self._save_coverage()
            os._exit(exit_code)

        exitcode = 0
        try:
            self.loop.run_forever()
        except BaseException as e:
            if not (isinstance(e, RuntimeError) and e.args[0] == "Event loop is closed"):
                sys.stderr.write("Unhandled exception in event loop:\n")
                traceback.print_exc(file=sys.stderr)
                exitcode = 1

        self._save_coverage()

        # Use os._exit rather than sys.exit to avoid Python-level cleanup (atexit handlers, thread joins, etc.)
        # that could block in this abnormal shutdown path.
        os._exit(exitcode)

    async def __initialize(self):
        self._systemd_notifier = SystemdNotifier()
        self.app = app = web.Application(middlewares=[
            normalize_path_middleware(redirect_class=HTTPPermanentRedirect)
        ], loop=self.loop)
        self.app['middleware'] = self

        # Needs to happen after setting debug or may cause race condition
        # http://bugs.python.org/issue30805
        setup_funcs = self.__plugins_load()

        apis = self._load_apis()

        self._console_write('registering services')

        if self.loop_monitor:
            # Start monitor thread after plugins have been loaded
            # because of the time spent doing I/O
            t = threading.Thread(target=self._loop_monitor_thread)
            t.daemon = True
            t.start()

        self.loop.add_signal_handler(signal.SIGINT, self.terminate)
        self.loop.add_signal_handler(signal.SIGTERM, self.terminate)
        self.loop.add_signal_handler(signal.SIGUSR2, self.log_threads_stacks)

        for version, api in apis.items():
            self._add_api_route(version, api)

        # Used by UI team
        app.router.add_route('GET', '/api/boot_id', self.boot_id_handler)
        app.router.add_route('GET', '/api/versions', self.api_versions_handler)

        app.router.add_route('GET', '/websocket', self.ws_handler)

        self.fileapp = FileApplication(self, self.loop)
        app.router.add_route('*', '/_download{path_info:.*}', self.fileapp.download)
        app.router.add_route('*', '/_upload{path_info:.*}', self.fileapp.upload)

        shellapp = ShellApplication(self)
        app.router.add_route('*', '/_shell{path_info:.*}', shellapp.ws_handler)

        self.create_task(self.jobs.run())

        self.runner = web.AppRunner(app, handle_signals=False, access_log=None)
        await self.runner.setup()
        await web.UnixSite(self.runner, os.path.join(MIDDLEWARE_RUN_DIR, 'middlewared-internal.sock')).start()

        await self.__plugins_setup(setup_funcs)

        if await self.call('system.state') == 'READY':
            self._setup_periodic_tasks()

        # Private socket that nginx reverse-proxies all external API/UI traffic
        # over. It is owned by the nginx worker uid (www-data) with 0o600 perms.
        # Connections arriving here are classified as TCP/IP origins from the X-Real-Remote-*
        # headers (see middlewared.utils.origin.ConnectionOrigin.create).
        await self.site_manager.add_site(web.UnixSite, MIDDLEWARE_NGINX_SOCK)

        # Public local socket used by midclt and other local clients.
        unix_socket_path = os.path.join(MIDDLEWARE_RUN_DIR, 'middlewared.sock')
        await self.site_manager.add_site(web.UnixSite, unix_socket_path)

        # The loopback TCP listener is only consumed by the vendor (HexOS)
        # websocat tunnel (scripts/vendor_service.py). On non-vendored systems
        # nothing connects to it (HA binds its own :6000 site on the heartbeat
        # IP), so we avoid exposing loopback TCP at all.
        if is_vendored():
            await self.add_tcp_site('127.0.0.1')

        await self.site_manager.start_sites(self.runner)

        os.chmod(unix_socket_path, 0o666)

        # Restrict the nginx socket to the nginx worker uid now that the site
        # has been started and the socket file exists. root (middleware) can
        # still connect regardless of these perms.
        www_data = getpwnam('www-data')
        os.chown(MIDDLEWARE_NGINX_SOCK, www_data.pw_uid, www_data.pw_gid)
        os.chmod(MIDDLEWARE_NGINX_SOCK, 0o600)

        # Private socket that truenas-connectd bridges remote access sessions over. Its connections are remote clients
        # too, described by the X-Connectd-* headers.
        try:
            connectd = getpwnam(CONNECTD_USERNAME, NssModule.FILES.name)
        except KeyError:
            self.logger.error('%s user does not exist, remote access will not work', CONNECTD_USERNAME)
        else:
            await self.site_manager.add_site(web.UnixSite, MIDDLEWARE_CONNECTD_SOCK)
            os.chown(MIDDLEWARE_CONNECTD_SOCK, connectd.pw_uid, connectd.pw_gid)
            os.chmod(MIDDLEWARE_CONNECTD_SOCK, 0o600)

        self.logger.debug('Accepting connections')
        self._console_write('loading completed\n')

        self.__notify_startup_complete()

    async def add_tcp_site(self, host):
        await self.site_manager.add_site(web.TCPSite, host, 6000, reuse_address=True, reuse_port=True)

    def terminate(self):
        self.logger.info('Terminating')
        self.__terminate_task = self.create_task(self.__terminate())

    async def __terminate(self):
        for service_name, service in self.get_services().items():
            # We're using this instead of having no-op `terminate`
            # in base class to reduce number of awaits
            if hasattr(service, "terminate"):
                self.logger.trace("Terminating %r", service)
                timeout = None
                if hasattr(service, 'terminate_timeout'):
                    try:
                        timeout = await asyncio.wait_for(
                            self.create_task(self.call(f'{service_name}.terminate_timeout')), 5
                        )
                    except Exception:
                        self.logger.error(
                            'Failed to retrieve terminate timeout value for %s', service_name, exc_info=True
                        )

                # This is to ensure if some service returns 0 as a timeout value meaning it is probably not being
                # used, we still give it the standard default 10 seconds timeout to ensure a clean exit
                timeout = timeout or 10
                try:
                    await asyncio.wait_for(self.create_task(service.terminate()), timeout)
                except Exception:
                    self.logger.error('Failed to terminate %s', service_name, exc_info=True)

        for task in asyncio.all_tasks(loop=self.loop):
            if task != self.__terminate_task:
                self.logger.trace("Canceling %r", task)
                task.cancel()

        self.loop.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--pidfile', '-P', action='store_true')
    parser.add_argument('--disable-loop-monitor', '-L', action='store_true')
    parser.add_argument('--loop-debug', action='store_true')
    parser.add_argument('--debug-level', choices=[
        'TRACE',
        'DEBUG',
        'INFO',
        'WARN',
        'ERROR',
    ], default='DEBUG')
    parser.add_argument('--log-handler', choices=[
        'console',
        'file',
    ], default='console')
    # Hidden argument for dumping API models to JSON
    # This generates a complete JSON representation of all API versions, methods, and models
    # that is consumed by the middlewared_docs package builder to generate API documentation.
    parser.add_argument('--dump-api', action='store_true', help=argparse.SUPPRESS)
    # Hidden modifier for --dump-api: emit each method/event schema as pydantic's native output,
    # retaining the `$defs` table with named model definitions and resolvable discriminator mappings
    # instead of inlining every definition at its use site. Consumed by client code generators that
    # need model identities; the documentation builder uses the default (inlined) output.
    parser.add_argument('--keep-refs', action='store_true', help=argparse.SUPPRESS)
    # Hidden argument for dumping all methods metadata to JSON
    # This generates the complete output of CoreService.get_methods() without any filtering.
    parser.add_argument('--dump-methods', action='store_true', help=argparse.SUPPRESS)
    # Hidden argument for running test commands with a fully initialized middleware
    # Usage: middlewared --test -- python3 runtest.py --ip localhost --password testpass --test test_zfs_snapshot.py
    # This allows running test commands (like pytest) with access to a running middleware instance.
    # The middleware will fully initialize (plugins loaded, services available), then execute
    # the specified command, and exit with the command's exit code.
    # This is particularly useful for LLM-driven development workflows where rapid feedback
    # is needed - the LLM can make code changes, then immediately test them by running
    # pytest or other validation tools in the context of a fully initialized middleware.
    parser.add_argument('--test', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--coverage', nargs='?', const='middlewared', default=None,
                        metavar='PACKAGES',
                        help='Collect coverage.py data for a comma-separated list of packages, '
                             'written to .coverage in the working directory on exit')
    args, test_command = parser.parse_known_args()

    # If --test was specified, everything after it is the test command
    if args.test:
        # Remove the '--' separator if present
        if test_command and test_command[0] == '--':
            test_command = test_command[1:]
        # Remove mako template cache before it gets used
        shutil.rmtree("/run/mako", ignore_errors=True)
    else:
        # If --test wasn't specified but there are unknown args, it's an error
        if test_command:
            parser.error(f"unrecognized arguments: {' '.join(test_command)}")

    if args.keep_refs and not args.dump_api:
        parser.error('--keep-refs requires --dump-api')

    os.makedirs(MIDDLEWARE_RUN_DIR, exist_ok=True)
    pidpath = os.path.join(MIDDLEWARE_RUN_DIR, 'middlewared.pid')

    setup_logging('middleware', args.debug_level, args.log_handler)

    middleware = Middleware(
        loop_debug=args.loop_debug,
        loop_monitor=not args.disable_loop_monitor,
        debug_level=args.debug_level,
        log_handler=args.log_handler,
        # Otherwise will crash since `/data/manifest.json` does not exist at that build stage
        print_version=not (args.dump_api or args.dump_methods),
    )

    if args.dump_api:
        asyncio.get_event_loop().run_until_complete(middleware.dump_api(sys.stdout, keep_refs=args.keep_refs))
        return

    if args.dump_methods:
        asyncio.get_event_loop().run_until_complete(middleware.dump_methods(sys.stdout))
        return

    set_name('middlewared')
    set_cmdline('middlewared')
    # In-process PAM modules log through libc syslog(); set_cmdline() broke its default tag.
    syslog.openlog('middlewared', syslog.LOG_PID)

    if args.pidfile:
        with open(pidpath, "w") as _pidfile:
            _pidfile.write(f"{str(os.getpid())}\n")

    single_task = None
    if args.test:
        async def run_test_command() -> int:
            try:
                process = await asyncio.create_subprocess_exec(
                    *test_command,
                    stdin=sys.stdin,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await process.communicate()
                # Write these after the test is complete to avoid interfering with the middleware’s output.
                await asyncio.to_thread(sys.stdout.buffer.write, stdout)
                await asyncio.to_thread(sys.stderr.buffer.write, stderr)
                await asyncio.to_thread(sys.stdout.buffer.flush)
                await asyncio.to_thread(sys.stderr.buffer.flush)
                return process.returncode
            except Exception as e:
                await asyncio.to_thread(sys.stderr.write, f"Failed to run test: {e}\n")
                return 1

        single_task = run_test_command

    middleware.run(single_task)


if __name__ == '__main__':
    main()

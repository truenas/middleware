from .cifs import CIFSService
from .discovery import DiscoveryService
from .docker import DockerService
from .ftp import FTPService
from .idmap import IdmapService
from .iscsitarget import ISCSITargetService
from .keepalived import KeepalivedService
from .netdata import NetdataService
from .nfs import NFSService
from .nscd import NSCDService
from .pseudo.libvirtd import LibvirtdService, LibvirtGuestService
from .pseudo.misc import (
    CronService,
    HostnameService,
    HttpService,
    KmipService,
    LoaderService,
    NetworkGeneralService,
    NetworkService,
    NfsMountdService,
    NtpdService,
    NVMETargetService,
    NVMfService,
    OpenVmToolsService,
    PowerdService,
    RcService,
    ResolvConfService,
    RoutingService,
    RpcGssService,
    SslService,
    SyslogdService,
    TimeservicesService,
    UserService,
)
from .s3 import TrueNASS3Service
from .snmp import SNMPService
from .ssh import SSHService
from .sssd import SSSDService
from .truecommand import TruecommandService
from .truenas_connectd import TruenasConnectdService
from .truenas_metrics import TruenasMetricsService
from .truenas_smbhad import TruenasSmbhadService
from .truenas_zfstierd import TruenasZfstierdService
from .truesearch import TruesearchService
from .ups import UPSService
from .webshare import WebShareService
from .zettarepl import ZettareplService

all_services = [
    CIFSService,
    DiscoveryService,
    DockerService,
    FTPService,
    ISCSITargetService,
    NFSService,
    NSCDService,
    SNMPService,
    SSHService,
    SSSDService,
    UPSService,
    NetdataService,
    TruenasMetricsService,
    IdmapService,
    KeepalivedService,
    OpenVmToolsService,
    LibvirtdService,
    LibvirtGuestService,
    CronService,
    KmipService,
    LoaderService,
    HostnameService,
    HttpService,
    NetworkService,
    NetworkGeneralService,
    NfsMountdService,
    NtpdService,
    NVMETargetService,
    NVMfService,
    PowerdService,
    RcService,
    ResolvConfService,
    RoutingService,
    RpcGssService,
    SslService,
    SyslogdService,
    TimeservicesService,
    TruecommandService,
    TruesearchService,
    TruenasConnectdService,
    TruenasSmbhadService,
    TruenasZfstierdService,
    UserService,
    TrueNASS3Service,
    WebShareService,
    ZettareplService,
]

"""
A stand-in for the docker SDK that apps libraries up to 2.3.22 import.

These libraries call only `docker.from_env().networks.list()` and read `name` of each network.
"""

from dataclasses import dataclass

from middlewared.utils.docker import docker_request


@dataclass(frozen=True)
class Network:
    name: str


class Networks:
    def list(self) -> list[Network]:
        return [Network(network["Name"]) for network in docker_request("GET", "/networks")]


class DockerClient:
    def __init__(self) -> None:
        self.networks = Networks()


def from_env() -> DockerClient:
    return DockerClient()

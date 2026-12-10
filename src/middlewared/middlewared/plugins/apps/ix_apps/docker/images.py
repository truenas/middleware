import base64
import json
import typing
from typing import Any
from urllib.parse import quote

from middlewared.service import CallError
from middlewared.utils.docker import DockerError, DockerStream, docker_connection, docker_request

from .casing import convert_case_for_dict_or_list


def list_images() -> list[dict[str, Any]]:
    with docker_connection() as conn:
        return [
            convert_case_for_dict_or_list(docker_request('GET', f'/images/{image["Id"]}/json', conn=conn))
            for image in docker_request('GET', '/images/json', conn=conn)
        ]


def parse_repository_tag(image: str) -> tuple[str, str | None]:
    # This is how the docker SDK splits an image reference. A digest comes after "@". A tag comes after the
    # last ":" unless that ":" is part of the registry address, such as "localhost:5000/image".
    repository, separator, digest = image.rpartition('@')
    if separator:
        return repository, digest

    repository, separator, tag = image.rpartition(':')
    if separator and '/' not in tag:
        return repository, tag

    return image, None


def pull_image(
    image_tag: str, callback: typing.Callable[..., typing.Any] | None = None,
    username: str | None = None, password: str | None = None,
    registry_uri: str | None = None,
) -> None:
    if username and not password:
        raise CallError('Password is required when username is provided')

    if password and not username:
        raise CallError('Username is required when password is provided')

    headers = None
    if username:
        auth_config = {'username': username, 'password': password, 'registry': registry_uri}
        headers = {'X-Registry-Auth': base64.urlsafe_b64encode(json.dumps(auth_config).encode()).decode()}

    repository, tag = parse_repository_tag(image_tag)
    # Docker pulls every tag of the image when the tag is empty, so use "latest" as the docker SDK does
    query = {'fromImage': repository, 'tag': tag or 'latest'}
    try:
        with DockerStream('POST', '/images/create', query, headers) as stream:
            for line in stream.json_lines():
                if callback:
                    callback(line)
    except DockerError as e:
        raise CallError(f'Failed to pull {image_tag!r} image: {e.errmsg}')


def delete_image(image_id: str, force: bool = False) -> None:
    try:
        docker_request('DELETE', f'/images/{quote(image_id, safe="/:")}', {'force': int(force)})
    except DockerError as e:
        if e.status == 404:
            raise CallError(f'{image_id!r} image not found')
        raise CallError(f'Failed to delete {image_id!r} image: {e.errmsg}')

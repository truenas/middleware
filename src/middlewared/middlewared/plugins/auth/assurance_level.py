from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from middlewared.service import CallError
from middlewared.utils.auth import AA_LEVEL1, AA_LEVEL2, AA_LEVEL3, CURRENT_AAL, AuthMech

if TYPE_CHECKING:
    from middlewared.api.base.server.app import App


AssuranceLevel = Literal["LEVEL_1", "LEVEL_2", "LEVEL_3"]


def set_authenticator_assurance_level(level: str) -> None:
    match level:
        case "LEVEL_1":
            aal_level = AA_LEVEL1
        case "LEVEL_2":
            aal_level = AA_LEVEL2
        case "LEVEL_3":
            aal_level = AA_LEVEL3
        case _:
            raise CallError(f"{level}: unknown authenticator assurance level")

    CURRENT_AAL.level = aal_level


def get_authenticator_assurance_level() -> AssuranceLevel:
    if CURRENT_AAL.level is AA_LEVEL1:
        return "LEVEL_1"
    elif CURRENT_AAL.level is AA_LEVEL2:
        return "LEVEL_2"
    elif CURRENT_AAL.level is AA_LEVEL3:
        return "LEVEL_3"

    raise CallError(f"{CURRENT_AAL.level}: unknown authenticator assurance level")


def mechanism_choices(app: App | None) -> list[str]:
    choices = [mech.name for mech in CURRENT_AAL.level.mechanisms]

    # The currently authenticated credential may actually restrict whether it can
    # generate authentication tokens. This is used by UI as a hint that it shouldn't
    # try to generate tokens for this user.
    credentials = None
    if app is not None:
        credentials = app.authenticated_credentials

    if credentials is not None and not credentials.may_create_auth_token and AuthMech.TOKEN_PLAIN in choices:
        choices.remove(AuthMech.TOKEN_PLAIN.value)

    return choices

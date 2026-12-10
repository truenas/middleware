from typing import Any

from middlewared.api.current import QueryOptions
from middlewared.plugins.account.privilege_compose import GroupsKey
from middlewared.service import ServiceContext
from middlewared.service_exception import MatchNotFound
from middlewared.utils.account.authenticator import UserPamAuthenticatorPasswdDict


async def authenticate_user(
    context: ServiceContext,
    user: UserPamAuthenticatorPasswdDict | None,
) -> dict[str, Any] | None:
    if user is None:
        return None

    try:
        # Grab extended information about the user account from our database. This
        # includes whether account has 2FA enabled
        user_info = await context.call2(
            context.s.user.query,
            [["username", "=", user["pw_name"]]],
            QueryOptions(get=True),
        )
    except MatchNotFound:
        # This can happen if there were manual edits to the /etc/passwd file to add a local user unexpectedly
        context.logger.error("%s: user.query failed for username. Denying access", user["pw_name"])
        return None

    if user_info.uid != user["pw_uid"]:
        # For some reason there's a mismatch between the passwd file
        # and what is stored in the TrueNAS configuration.
        context.logger.error(
            "%s: rejecting access for local user due to uid [%d] not matching expected value [%d]",
            user["pw_name"],
            user["pw_uid"],
            user_info.uid,
        )
        return None

    if user["local"] != user_info.local:
        # There is a disagreement between our expectation of user account source
        # based on our database and what NSS _actually_ returned.
        expected_source = "non-local"
        if user_info.local:
            expected_source = "local"

        context.logger.error(
            "%d: Rejecting access by user id due to potential collision between "
            "local and directory service user account. TrueNAS configuration "
            "expected a %s user account but received an account provided by %s.",
            user["pw_uid"],
            expected_source,
            user["source"],
        )
        return None

    groups_key: GroupsKey = "ds_groups"
    if user["local"]:
        groups_key = "local_groups"

    groups = set(user["grouplist"])
    privileges = await context.call2(context.s.privilege.privileges_for_groups, groups_key, groups)
    if not privileges:
        if not user["local"]:
            # Directory services issues can be particularly difficult to pin down and
            # so catching additional logging here is useful.
            context.logger.info(
                "%s: authenticated directory services user matched no privilege granting API "
                "access; evaluated group list: %s.",
                user["pw_name"],
                sorted(groups),
            )
        return None

    return {
        "username": user["pw_name"],
        "account_attributes": user["account_attributes"],
        "privilege": await context.call2(context.s.privilege.compose_privilege, privileges),
    }


async def authenticate_root(context: ServiceContext) -> dict[str, Any]:
    return {
        "username": "root",
        "account_attributes": ["LOCAL", "SYS_ADMIN"],
        "privilege": await context.call2(context.s.privilege.full_privilege),
    }

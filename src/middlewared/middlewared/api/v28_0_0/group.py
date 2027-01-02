from typing import Literal

from middlewared.api.base import (
    ContainerXID,
    Field,
    GroupName,
    LocalUID,
    NonEmptyString,
    model,
)

__all__ = [
    "GroupEntry",
    "GroupCreate",
    "GroupUpdate",
    "GroupCreateArgs",
    "GroupCreateResult",
    "GroupUpdateArgs",
    "GroupUpdateResult",
    "GroupDeleteArgs",
    "GroupDeleteOptions",
    "GroupDeleteResult",
    "GroupGetNextGidArgs",
    "GroupGetNextGidResult",
    "GroupGetGroupObj",
    "GroupGetGroupObjArgs",
    "GroupGetGroupObjData",
    "GroupGetGroupObjResult",
    "GroupHasPasswordEnabledUserArgs",
    "GroupHasPasswordEnabledUserResult",
]


@model
class GroupEntry:
    id: int = Field(
        description=(
            "This is the API identifier for the group. Use this ID for `group.update` and `group.delete` API calls. "
            "This ID also appears in the `groups` array for each user entry in `user.query` results.\n"
            "\n"
            "NOTE: For groups from a directory service, the `id` is calculated by adding 100000000 to the `gid`. This "
            "ensures consistent API results. You cannot change directory service accounts through TrueNAS."
        ),
    )
    gid: int = Field(
        description=(
            "A non-negative integer used to identify a group. TrueNAS uses this value for permission checks and many "
            "other system purposes."
        ),
    )
    name: NonEmptyString = Field(description="A string used to identify a group.")
    builtin: bool = Field(
        description=(
            "If `True`, the group is an internal system account for the TrueNAS server. Typically, one should create "
            "dedicated groups for access to the TrueNAS server webui and shares."
        ),
    )
    sudo_commands: list[NonEmptyString] = Field(
        default=[],
        description=(
            "A list of commands that group members may execute with elevated privileges. User is prompted for password "
            "when executing any command from the list."
        ),
    )
    sudo_commands_nopasswd: list[NonEmptyString] = Field(
        default=[],
        description=(
            "A list of commands that group members may execute with elevated privileges. User is not prompted for "
            "password when executing any command from the list."
        ),
    )
    smb: bool = Field(
        default=True,
        description=(
            "If set to `True`, the group can be used for SMB share ACL entries. The group is mapped to an NT group "
            "account on the TrueNAS SMB server and has a `sid` value."
        ),
    )
    userns_idmap: Literal["DIRECT"] | ContainerXID | None = Field(
        default=None,
        description=(
            "Specifies the subgid mapping for this group. If DIRECT then the GID will be directly mapped to all "
            "containers. Alternatively, the target GID may be explicitly specified. If null, then the GID will not be "
            "mapped.\n"
            "\n"
            "**NOTE: This field will be ignored for groups that have been assigned TrueNAS roles.**"
        ),
    )
    group: NonEmptyString = Field(description="A string used to identify a group. Identical to the `name` key.")
    local: bool = Field(
        description=(
            "If `True`, the group is local to the TrueNAS server. If `False`, the group is provided by a directory "
            "service."
        ),
    )
    sid: str | None = Field(
        description=(
            "The Security Identifier (SID) of the user if the account an `smb` account. The SMB server uses this value "
            "to check share access and for other purposes."
        ),
    )
    roles: list[str] = Field(
        description=(
            "List of roles assigned to this groups. Roles control administrative access to TrueNAS through the web UI "
            "and API. You can change group roles by using `privilege.create`, `privilege.update`, and "
            "`privilege.delete`."
        ),
    )
    users: list[int] = Field(
        default=[],
        description=(
            "A list a API user identifiers for local users who are members of this group. These IDs match the `id` "
            "field from `user.query`.\n"
            "\n"
            "NOTE: This field is empty for groups that come from directory services (`local` is `False`)."
        ),
    )
    immutable: bool = Field(
        description=(
            "This is a read-only field showing if the group entry can be changed. If `True`, the group is immutable and"
            " cannot be changed. If `False`, the group can be changed."
        ),
    )


@model(omit=("id", "builtin", "immutable", "group", "local", "sid", "roles"))
class GroupCreate(GroupEntry):
    gid: LocalUID | None = Field(
        default=None,
        description="If `null`, it is automatically filled with the next one available.",
    )
    name: GroupName


@model
class GroupCreateArgs:
    group_create: GroupCreate = Field(description="Group configuration data for the new group.")


@model
class GroupCreateResult:
    result: int = Field(description="The API identifier of the newly created group.")


@model(update=True, omit=("gid",))
class GroupUpdate(GroupCreate):
    pass


@model
class GroupUpdateArgs:
    id: int = Field(description="The API identifier of the group to update.")
    group_update: GroupUpdate = Field(description="Updated group configuration data.")


@model
class GroupUpdateResult:
    result: int = Field(description="The API identifier of the updated group.")


@model
class GroupDeleteOptions:
    delete_users: bool = Field(
        default=False,
        description="Deletes all users that have this group as their primary group.",
    )


@model
class GroupDeleteArgs:
    id: int = Field(description="API identifier of the group to delete.")
    options: GroupDeleteOptions = Field(
        default=GroupDeleteOptions(),
        description="Options controlling group deletion behavior.",
    )


@model
class GroupDeleteResult:
    result: int = Field(description="The API identifier of the deleted group.")


@model
class GroupGetNextGidArgs:
    pass


@model
class GroupGetNextGidResult:
    result: int = Field(description="The next available group ID number.")


@model
class GroupGetGroupObj:
    groupname: str | None = Field(default=None, description="Name of the group to look up or `null`.")
    gid: int | None = Field(default=None, description="Group ID to look up or `null`.")
    sid_info: bool = Field(default=False, description="Whether to include SID information in the response.")


@model
class GroupGetGroupObjArgs:
    get_group_obj: GroupGetGroupObj = Field(
        default_factory=GroupGetGroupObj,
        description="GroupGetGroupObj parameters.",
    )


@model
class GroupGetGroupObjData:
    gr_name: str = Field(description="Name of the group.")
    gr_gid: int = Field(description="Group ID of the group.")
    gr_mem: list[str] = Field(description="List of group names that are members of the group.")
    sid: str | None = Field(
        default=None,
        description="Optional SID value for the account that is present if `sid_info` is specified in payload.",
    )
    source: Literal["LOCAL", "ACTIVEDIRECTORY", "LDAP"] = Field(
        description=(
            "The name server switch module that provided the user. Options are:\n"
            "\n"
            "* FILES: Local user in passwd file of server.\n"
            "* WINBIND: User provided by winbindd.\n"
            "* SSS: User provided by SSSD."
        ),
    )
    local: bool = Field(description="This group is local to the NAS or provided by a directory service.")


@model
class GroupGetGroupObjResult:
    result: GroupGetGroupObjData = Field(description="Group information from the name service switch.")


@model
class GroupHasPasswordEnabledUserArgs:
    gids: list[int] = Field(description="Array of group IDs to check for password-enabled users.")
    exclude_user_ids: list[int] = Field(default=[], description="Array of user IDs to exclude from the check.")


@model
class GroupHasPasswordEnabledUserResult:
    result: bool = Field(description="Returns `true` if any of the groups contain password-enabled users.")

from typing import Literal

from middlewared.api.base import (
    EmailString,
    Field,
    LongString,
    Multiline,
    NotRequired,
    Secret,
    model,
)

__all__ = [
    "SupportEntry",
    "SupportUpdate",
    "SupportAttachTicket",
    "SupportAttachTicketArgs",
    "SupportAttachTicketResult",
    "SupportAttachTicketMaxSizeArgs",
    "SupportAttachTicketMaxSizeResult",
    "SupportFieldsArgs",
    "SupportFieldsResult",
    "SupportIsAvailableArgs",
    "SupportIsAvailableResult",
    "SupportIsAvailableAndEnabledArgs",
    "SupportIsAvailableAndEnabledResult",
    "SupportNewTicketArgs",
    "SupportNewTicketResult",
    "SupportNewTicket",
    "SupportNewTicketCommunity",
    "SupportNewTicketEnterprise",
    "SupportSimilarIssuesArgs",
    "SupportSimilarIssuesResult",
    "SupportSimilarIssue",
    "SupportUpdateArgs",
    "SupportUpdateResult",
]


@model
class SupportEntry:
    id: int = Field(description="Unique identifier for the support configuration.")
    enabled: bool | None = Field(description="Whether support is enabled. `null` if not available.")
    name: str = Field(description="Primary contact name for support.")
    title: str = Field(description="Primary contact title or role.")
    email: str = Field(description="Primary contact email address.")
    phone: str = Field(description="Primary contact phone number.")
    secondary_name: str = Field(description="Secondary contact name for support.")
    secondary_title: str = Field(description="Secondary contact title or role.")
    secondary_email: str = Field(description="Secondary contact email address.")
    secondary_phone: str = Field(description="Secondary contact phone number.")


@model
class SupportNewTicketCommunity:
    title: str = Field(max_length=200, description="Title of the support ticket.")
    body: Multiline[str] = Field(max_length=20000, description="Detailed description of the issue or request.")
    attach_debug: bool = Field(default=False, description="Whether to attach debug information to the ticket.")
    token: Secret[str] = Field(description="Authentication token for creating community tickets.")
    type: Literal["BUG", "FEATURE"] = Field(description="Type of ticket being created.")
    cc: list[EmailString] = Field(default=[], description="Array of email addresses to copy on the ticket.")


@model
class SupportNewTicketEnterprise:
    title: str = Field(max_length=200, description="Title of the support ticket.")
    body: Multiline[str] = Field(max_length=20000, description="Detailed description of the issue or request.")
    category: str = Field(description="Category or classification of the support issue.")
    attach_debug: bool = Field(default=False, description="Whether to attach debug information to the ticket.")
    criticality: str = Field(description="Priority or criticality level of the issue.")
    environment: Multiline[LongString] = Field(description="Description of the environment where the issue occurs.")
    phone: str = Field(description="Contact phone number for this ticket.")
    name: str = Field(description="Contact name for this ticket.")
    email: EmailString = Field(description="Contact email address for this ticket.")
    cc: list[EmailString] = Field(default=[], description="Array of email addresses to copy on the ticket.")


@model(unknown="keep")
class SupportSimilarIssue:
    url: str = Field(default=NotRequired, description="URL link to the similar issue or knowledge base article.")
    summary: Multiline[str] = Field(default=NotRequired, description="Brief summary of the similar issue.")


@model(update=True)
class SupportUpdate(SupportEntry):
    pass


@model
class SupportAttachTicket:
    ticket: int = Field(description="Ticket number to attach the file to.")
    filename: LongString = Field(description="Path to the file to attach to the ticket.")
    token: Secret[str] = Field(default=NotRequired, description="Authentication token for attaching files.")


@model
class SupportAttachTicketArgs:
    data: SupportAttachTicket = Field(description="File attachment details for an existing ticket.")


@model
class SupportAttachTicketResult:
    result: None = Field(description="Returns `null` on successful file attachment.")


@model
class SupportAttachTicketMaxSizeArgs:
    pass


@model
class SupportAttachTicketMaxSizeResult:
    result: int = Field(description="Maximum file size in bytes allowed for ticket attachments.")


@model
class SupportFieldsArgs:
    pass


@model
class SupportFieldsResult:
    result: list[list[str]] = Field(description="Pairs of field names and their titles for Proactive Support.")


@model
class SupportIsAvailableArgs:
    pass


@model
class SupportIsAvailableResult:
    result: bool = Field(description="Whether support functionality is available on this system.")


@model
class SupportIsAvailableAndEnabledArgs:
    pass


@model
class SupportIsAvailableAndEnabledResult:
    result: bool = Field(description="Whether support functionality is both available and enabled.")


@model
class SupportNewTicketArgs:
    data: SupportNewTicketEnterprise | SupportNewTicketCommunity = Field(
        description=(
            "Support ticket data for either Enterprise or Community Edition. Community Edition tickets do "
            "not require `criticality`, `environment`, `phone`, `name`, or `email`; Enterprise tickets do "
            "not require `token` or `type`."
        ),
    )


@model
class SupportNewTicket:
    ticket: int | None = Field(description="Ticket number if successfully created. `null` if creation failed.")
    url: str | None = Field(description="URL to view the created ticket. `null` if not available.")
    has_debug: bool = Field(description="Whether debug information was attached to the ticket.")
    debug_attach_error: Multiline[str] | None = Field(
        description="If attaching debug information failed, the error message will appear here.",
    )


@model
class SupportNewTicketResult:
    result: SupportNewTicket = Field(description="Created support ticket details.")


@model
class SupportSimilarIssuesArgs:
    query: str = Field(description="Search query to find similar issues or knowledge base articles.")


@model
class SupportSimilarIssuesResult:
    result: list[SupportSimilarIssue] = Field(description="Array of similar issues found based on the search query.")


@model
class SupportUpdateArgs:
    data: SupportUpdate = Field(description="Updated support configuration data.")


@model
class SupportUpdateResult:
    result: SupportEntry = Field(description="The updated support configuration.")

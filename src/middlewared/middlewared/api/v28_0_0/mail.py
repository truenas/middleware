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
    "MailEntry",
    "MailUpdate",
    "MailUpdateArgs",
    "MailUpdateResult",
    "MailSendMessage",
    "MailSendArgs",
    "MailSendResult",
    "MailLocalAdministratorEmailArgs",
    "MailLocalAdministratorEmailResult",
]


@model
class MailEntryOAuth:
    provider: str = Field(description='An email provider, e.g. "gmail", "outlook".')
    client_id: str = Field(description="OAuth client ID provided by the email provider.")
    client_secret: str = Field(description="OAuth client secret provided by the email provider.")
    refresh_token: Multiline[LongString] = Field(
        description="OAuth refresh token used to obtain new access tokens for email authentication.",
    )


@model
class MailEntry:
    fromemail: EmailString = Field(description="The sending address that the mail server will use for sending emails.")
    fromname: str = Field(description="Display name that will appear as the sender name in outgoing emails.")
    outgoingserver: str = Field(description="Hostname or IP address of the SMTP server used for sending emails.")
    port: int = Field(description="TCP port number for the SMTP server connection.")
    security: Literal["PLAIN", "SSL", "TLS"] = Field(description="Type of encryption.")
    validate_certificate: bool = Field(description="Validate the SMTP server certificate.")
    smtp: bool = Field(description="Whether SMTP authentication is enabled and `user`, `pass` are required.")
    user: str | None = Field(description="SMTP username.")
    pass_: Secret[str | None] = Field(api_name="pass", description="SMTP password.")
    oauth: Secret[MailEntryOAuth | None] = Field(
        description="OAuth configuration for email providers that support it or `null` for basic authentication.",
    )
    id: int = Field(description="Unique identifier for this mail configuration.")


@model(update=True, omit=("id",))
class MailUpdate(MailEntry):
    pass


@model
class MailSendMessage:
    subject: str = Field(description="Subject line for the email message.")
    text: Multiline[LongString] = Field(
        default=NotRequired,
        description="Formatted to HTML using Markdown and rendered using default email template.",
    )
    html: Multiline[LongString] | None = Field(
        default=NotRequired,
        description="Custom HTML (overrides `text`). If null, no HTML MIME part will be added to the email.",
    )
    to: list[str] = Field(default=NotRequired, description="Email recipients. Defaults to all local administrators.")
    cc: list[str] = Field(default=NotRequired, description="Email CC recipients, if any.")
    timeout: int = Field(default=300, description="Time limit for connecting to the SMTP server in seconds.")
    attachments: bool = Field(
        default=False,
        description=(
            "If set to true, an array compromised of the following object is required via HTTP upload:\n"
            "\n"
            "* headers *(array)*\n"
            "    * name *(string)*\n"
            "    * value *(string)*\n"
            "    * params *(object)*\n"
            "\n"
            "* content *(string)*\n"
            "\n"
            "Example:\n"
            "[\n"
            "  {\n"
            '    "headers": [\n'
            "      {\n"
            '        "name": "Content-Transfer-Encoding",\n'
            '        "value": "base64"\n'
            "      },\n"
            "      {\n"
            '        "name": "Content-Type",\n'
            '        "value": "application/octet-stream",\n'
            '        "params": {\n'
            '          "name": "test.txt"\n'
            "        }\n"
            "      }\n"
            "    ],\n"
            '    "content": "dGVzdAo="\n'
            "  }\n"
            "]"
        ),
    )
    queue: bool = Field(default=True, description="Queue the message to be sent later if it fails to send.")
    extra_headers: dict = Field(
        default=NotRequired,
        description="Any additional headers to include in the email message.",
    )


@model
class MailUpdateArgs:
    data: MailUpdate = Field(description="Mail configuration fields to update.")


@model
class MailUpdateResult:
    result: MailEntry = Field(description="The resulting mail configuration.")


@model
class MailSendArgs:
    message: MailSendMessage = Field(description="Email message content and configuration.")
    config: MailUpdate = Field(
        default_factory=MailUpdate,
        description="Optional mail configuration overrides for this message.",
    )


@model
class MailSendResult:
    result: None = Field(description="The message was sent successfully.")


@model
class MailLocalAdministratorEmailArgs:
    pass


@model
class MailLocalAdministratorEmailResult:
    result: str | None = Field(description="Email address of the local administrator or `null` if not configured.")

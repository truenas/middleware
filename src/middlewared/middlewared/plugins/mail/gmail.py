import base64
import dataclasses
from email.mime.base import MIMEBase
import time

import requests

from middlewared.alert.base import AlertCategory, AlertClassConfig, AlertLevel, OneShotAlertClass
from middlewared.api.current import MailEntry
from middlewared.service import ServiceContext
from middlewared.utils.network import INTERNET_TIMEOUT

TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages/send"


class GMailConfigurationDiscardedAlert(OneShotAlertClass):
    config = AlertClassConfig(
        category=AlertCategory.SYSTEM,
        level=AlertLevel.WARNING,
        title="GMail OAuth Configuration Discarded",
        text=(
            "Your Gmail OAuth configuration was discarded due to a token refresh error. "
            'Please go to the system email configuration and click the "Log In to Gmail" button again.'
        ),
        deleted_automatically=False,
        keys=[],
    )


@dataclasses.dataclass(slots=True)
class GMail:
    # Refresh token, access token and its monotonic expiry time
    cached_token: tuple[str, str, float] = ("", "", 0.0)

    def send(self, context: ServiceContext, message: MIMEBase, config: MailEntry) -> None:
        context.middleware.call_sync("network.general.will_perform_activity", "mail")

        r = requests.post(
            SEND_URL,
            headers={"Authorization": f"Bearer {self.access_token(context, config)}"},
            json={"raw": base64.urlsafe_b64encode(message.as_string().encode("ascii")).decode("ascii")},
            timeout=INTERNET_TIMEOUT,
        )
        r.raise_for_status()

    def access_token(self, context: ServiceContext, config: MailEntry) -> str:
        oauth = config.oauth.get_secret_value()
        if oauth is None:
            raise RuntimeError("GMail OAuth is not configured")

        refresh_token, token, expires_at = self.cached_token
        if refresh_token == oauth.refresh_token and time.monotonic() < expires_at:
            return token

        r = requests.post(
            TOKEN_URL,
            data={
                "grant_type": "refresh_token",
                "client_id": oauth.client_id,
                "client_secret": oauth.client_secret,
                "refresh_token": oauth.refresh_token,
            },
            timeout=INTERNET_TIMEOUT,
        )
        if r.status_code == 400 and "invalid_grant" in r.text:
            self.discard_config(context, config)

        r.raise_for_status()
        data = r.json()
        # Refresh a minute early so that a token never expires during a send
        self.cached_token = (oauth.refresh_token, data["access_token"], time.monotonic() + data["expires_in"] - 60)
        return str(data["access_token"])

    def discard_config(self, context: ServiceContext, config: MailEntry) -> None:
        # Only discard the saved credentials, not new ones that the caller is testing
        saved = context.call_sync2(context.s.mail.config)
        if saved.oauth.get_secret_value() != config.oauth.get_secret_value():
            return

        context.middleware.logger.warning("GMail refresh token was rejected. Discarding GMail OAuth")
        existing = context.middleware.call_sync("datastore.config", "system.email")
        context.middleware.call_sync("datastore.update", "system.email", existing["id"], {"em_oauth": None})
        context.call_sync2(context.s.alert.oneshot_create, GMailConfigurationDiscardedAlert())


gmail = GMail()

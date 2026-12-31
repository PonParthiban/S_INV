"""Vendor-neutral email delivery boundary for household invitations.

No external email provider is bundled in this phase. By default,
`UnconfiguredInvitationEmailProvider` returns `status="not_configured"` and never
logs raw invitation tokens or claims an email was sent.

To integrate a real provider (SMTP, SES, Postmark, Resend, etc.) later, implement
`InvitationEmailProvider` and wire it in `get_invitation_email_provider()`.
"""
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Protocol

from app.core.config import get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InvitationEmailMessage:
    recipient_email: str
    household_name: str
    inviter_name: str
    expires_at: datetime
    accept_url: str | None
    raw_token: str


@dataclass(frozen=True)
class InvitationDeliveryResult:
    status: str  # not_configured | misconfigured | sent | failed
    provider: str | None = None
    detail: str | None = None


class InvitationEmailProvider(Protocol):
    def send_invitation(self, message: InvitationEmailMessage) -> InvitationDeliveryResult:
        ...


class UnconfiguredInvitationEmailProvider:
    """Safe default when no invitation email provider is configured."""

    def send_invitation(self, message: InvitationEmailMessage) -> InvitationDeliveryResult:
        # Intentionally never logs message.raw_token or claims delivery occurred.
        return InvitationDeliveryResult(
            status="not_configured",
            provider=None,
            detail="Invitation email delivery is not configured.",
        )


class MisconfiguredInvitationEmailProvider:
    """Returned when INVITATION_EMAIL_PROVIDER is set but incomplete or unsupported."""

    def __init__(self, provider_name: str, reason: str) -> None:
        self._provider_name = provider_name
        self._reason = reason

    def send_invitation(self, message: InvitationEmailMessage) -> InvitationDeliveryResult:
        logger.warning(
            "Invitation email provider '%s' is misconfigured: %s",
            self._provider_name,
            self._reason,
        )
        return InvitationDeliveryResult(
            status="misconfigured",
            provider=self._provider_name,
            detail=self._reason,
        )


def build_invitation_accept_url(raw_token: str) -> str | None:
    base = get_settings().invitation_app_base_url.strip().rstrip("/")
    if not base:
        return None
    return f"{base}/households?invite_token={raw_token}"


def get_invitation_email_provider() -> InvitationEmailProvider:
    settings = get_settings()
    provider_name = settings.invitation_email_provider.strip().lower()
    if not provider_name:
        return UnconfiguredInvitationEmailProvider()
    if not settings.invitation_email_from.strip() or not settings.invitation_email_api_key.strip():
        return MisconfiguredInvitationEmailProvider(
            provider_name,
            "INVITATION_EMAIL_FROM and INVITATION_EMAIL_API_KEY are required when a provider is set.",
        )
    return MisconfiguredInvitationEmailProvider(
        provider_name,
        f"Provider '{provider_name}' is not installed in this build.",
    )

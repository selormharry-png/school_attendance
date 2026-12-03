"""Optional email delivery of new account details.

If SMTP is not configured nothing is sent: the admin sees the temporary password
on screen once and hands it over themselves.
"""

import logging
import smtplib
from email.message import EmailMessage

from .config import get_settings

log = logging.getLogger(__name__)


def smtp_enabled() -> bool:
    return bool(get_settings().smtp_host)


def send_credentials(to_email: str, full_name: str, temporary_password: str) -> None:
    settings = get_settings()
    if not settings.smtp_host:
        return
    msg = EmailMessage()
    msg["Subject"] = "Your school portal account"
    msg["From"] = settings.smtp_from
    msg["To"] = to_email
    msg.set_content(
        f"Hello {full_name},\n\n"
        f"An account has been created for you on the school portal.\n\n"
        f"Portal: {settings.portal_url}\n"
        f"Email: {to_email}\n"
        f"Temporary password: {temporary_password}\n\n"
        f"You will be asked to choose a new password the first time you sign in.\n"
    )
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
    except Exception:  # never let a mail problem break account creation
        log.exception("Could not send credentials email to %s", to_email)

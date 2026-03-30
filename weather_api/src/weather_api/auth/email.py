import os
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart


SMTP_HOST: str = os.environ.get("SMTP_HOST", "")
SMTP_PORT: int = int(os.environ.get("SMTP_PORT", 25))
SMTP_FROM: str = os.environ.get("SMTP_FROM", "info@weatherapi.wisc.edu")
BASE_URL: str = os.environ.get("BASE_URL", "http://localhost:80")


def send_registration_email(to_email: str, token: str) -> None:
    """Send a registration confirmation email with a one-time link."""
    confirmation_url = f"{BASE_URL}/admin/confirm-registration?token={token}"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = "Confirm your HRRR Data API registration"
    msg["From"] = SMTP_FROM
    msg["To"] = to_email

    plain_body = (
        f"Welcome to the HRRR Data API!\n\n"
        f"Click the link below to confirm your registration and activate your account.\n"
        f"This link expires in 24 hours.\n\n"
        f"{confirmation_url}\n\n"
        f"If you did not request this, you can ignore this email."
    )
    html_body = (
        f"<p>Welcome to the <strong>HRRR Data API</strong>!</p>"
        f"<p>Click the button below to confirm your registration and activate your account. "
        f"This link expires in <strong>24 hours</strong>.</p>"
        f'<p><a href="{confirmation_url}" style="'
        f"background:#0066cc;color:white;padding:10px 20px;"
        f'text-decoration:none;border-radius:4px;">Confirm Registration</a></p>'
        f"<p>Or copy this link into your browser:<br><code>{confirmation_url}</code></p>"
        f"<p><small>If you did not request this, you can ignore this email.</small></p>"
    )

    msg.attach(MIMEText(plain_body, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
        server.sendmail(SMTP_FROM, to_email, msg.as_string())


def send_password_reset_email(to_email: str, token: str) -> None:
    """Send a password reset email with a one-time link."""
    reset_url = f"{BASE_URL}/admin/confirm-password-reset?token={token}"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = "Reset your HRRR Data API password"
    msg["From"] = SMTP_FROM
    msg["To"] = to_email

    plain_body = (
        f"A password reset was requested for your HRRR Data API account.\n\n"
        f"Click the link below to set a new password. This link expires in 1 hour.\n\n"
        f"{reset_url}\n\n"
        f"If you did not request this, you can safely ignore this email."
    )
    html_body = (
        f"<p>A password reset was requested for your <strong>HRRR Data API</strong> account.</p>"
        f"<p>Click the button below to set a new password. "
        f"This link expires in <strong>1 hour</strong>.</p>"
        f'<p><a href="{reset_url}" style="'
        f"background:#0066cc;color:white;padding:10px 20px;"
        f'text-decoration:none;border-radius:4px;">Reset Password</a></p>'
        f"<p>Or copy this link into your browser:<br><code>{reset_url}</code></p>"
        f"<p><small>If you did not request this, you can safely ignore this email.</small></p>"
    )

    msg.attach(MIMEText(plain_body, "plain"))
    msg.attach(MIMEText(html_body, "html"))

    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
        server.sendmail(SMTP_FROM, to_email, msg.as_string())

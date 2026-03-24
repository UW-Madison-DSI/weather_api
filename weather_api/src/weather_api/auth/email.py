import os
import ssl
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

SMTP_HOST: str = os.environ.get("SMTP_HOST", "")
SMTP_PORT: int = int(os.environ.get("SMTP_PORT", 587))
SMTP_USER: str = os.environ.get("SMTP_USER", "")
SMTP_PASSWORD: str = os.environ.get("SMTP_PASSWORD", "")
SMTP_FROM: str = os.environ.get("SMTP_FROM", SMTP_USER)
SMTP_USE_TLS: bool = os.environ.get("SMTP_USE_TLS", "true").lower() == "true"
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

    context = ssl.create_default_context()
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=30) as server:
        if SMTP_USE_TLS:
            server.starttls(context=context)
        if SMTP_PASSWORD:
            server.login(SMTP_USER, SMTP_PASSWORD)
        server.sendmail(SMTP_FROM, to_email, msg.as_string())

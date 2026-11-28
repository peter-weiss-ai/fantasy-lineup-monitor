"""Where alerts go. Standard output by default; SMTP only when configured through environment variables."""
from __future__ import annotations

import os
import smtplib
import ssl
import sys
from email.message import EmailMessage
from typing import Callable, Mapping, Optional, TextIO

from .config import ConfigError

SMTP_ENV = ("LINEUP_SMTP_HOST", "LINEUP_SMTP_USER", "LINEUP_SMTP_PASSWORD", "LINEUP_SMTP_TO")


class StdoutNotifier:
    def __init__(self, stream: Optional[TextIO] = None):
        self.stream = stream

    def send(self, subject: str, body: str) -> None:
        stream = self.stream or sys.stdout
        stream.write(f"{subject}\n\n{body}")
        stream.flush()


class SmtpNotifier:
    """Plain-text email over STARTTLS. The password is read from the environment at send time only."""

    def __init__(self, env: Mapping[str, str], smtp: Callable[..., smtplib.SMTP] = smtplib.SMTP):
        missing = [name for name in SMTP_ENV if not env.get(name)]
        if missing:
            raise ConfigError("SMTP notifier needs these environment variables: " + ", ".join(missing))
        port = env.get("LINEUP_SMTP_PORT", "587")
        if not port.isdigit():
            raise ConfigError(f"LINEUP_SMTP_PORT must be a number, got {port!r}")
        self.env, self.port, self.smtp = env, int(port), smtp

    def send(self, subject: str, body: str) -> None:
        message = EmailMessage()
        message["Subject"], message["To"] = subject, self.env["LINEUP_SMTP_TO"]
        message["From"] = self.env.get("LINEUP_SMTP_FROM") or self.env["LINEUP_SMTP_USER"]
        message.set_content(body)
        with self.smtp(self.env["LINEUP_SMTP_HOST"], self.port, timeout=20) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(self.env["LINEUP_SMTP_USER"], self.env["LINEUP_SMTP_PASSWORD"])
            server.send_message(message)


def make_notifier(kind: str, env: Optional[Mapping[str, str]] = None):
    if kind == "smtp":
        return SmtpNotifier(os.environ if env is None else env)
    return StdoutNotifier()

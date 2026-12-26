"""
E-mails of the secure links (consent, licence request, decisions, render ready), through SMTP
(e.g. Gmail with an app password). Sending never decides a route's success: when SMTP is missing or
fails, the route succeeds anyway and the link is shown to copy or to send by WhatsApp (`mail: false`).
"""

from __future__ import annotations

import asyncio
import html as _html
import logging
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Awaitable, Callable

from .env import env

log = logging.getLogger("sawti.mail")


@dataclass
class Mail:
    to: str
    subject: str
    text: str
    html: str


MailSender = Callable[[Mail], Awaitable[bool]]


def _send_blocking(m: Mail) -> None:
    e = env()
    port = e.SMTP_PORT or 465
    msg = EmailMessage()
    msg["From"] = e.MAIL_FROM or f"Sawti 360 <{e.SMTP_USER}>"
    msg["To"] = m.to
    msg["Subject"] = m.subject
    msg.set_content(m.text)
    msg.add_alternative(m.html, subtype="html")
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(e.SMTP_HOST or "", port, timeout=20, context=ctx) as s:
            s.login(e.SMTP_USER or "", e.SMTP_PASS or "")
            s.send_message(msg)
    else:
        with smtplib.SMTP(e.SMTP_HOST or "", port, timeout=20) as s:
            s.starttls(context=ctx)
            s.login(e.SMTP_USER or "", e.SMTP_PASS or "")
            s.send_message(msg)


async def _smtp_sender(m: Mail) -> bool:
    e = env()
    if not (e.SMTP_HOST and e.SMTP_USER and e.SMTP_PASS):
        return False
    try:
        await asyncio.to_thread(_send_blocking, m)
        return True
    except Exception as err:  # noqa: BLE001 — a mail failure never fails the route
        log.error("[e-mail] %s", err)
        return False


_sender: MailSender = _smtp_sender


async def send_mail(m: Mail) -> bool:
    """True when the e-mail left; False when SMTP is not configured or refused it."""
    return await _sender(m)


def set_mail_sender_for_tests(fn: MailSender | None) -> None:
    global _sender
    _sender = fn or _smtp_sender


# ------------------------------------------------------------------ templates (French)

FOOTER = "Sawti 360 · L’IA propose. L’humain décide. La confiance accompagne chaque export."


def _esc(s: str) -> str:
    return _html.escape(s, quote=True).replace("&#x27;", "&#39;")


def layout(title: str, paragraphs: list[str], action: tuple[str, str] | None = None) -> tuple[str, str]:
    text = "\n".join([title, "", *paragraphs, *(["", f"{action[0]} : {action[1]}"] if action else []), "", FOOTER])
    btn = ""
    if action:
        label, url = action
        btn = (
            f'<p style="margin:20px 0"><a href="{_esc(url)}" style="background:#ff5a1f;color:#fff;padding:10px 16px;'
            f'border-radius:6px;text-decoration:none;display:inline-block">{_esc(label)}</a></p>'
            f'<p style="font-size:12px;color:#666;word-break:break-all">{_esc(url)}</p>'
        )
    paras = "\n".join(f'<p style="margin:0 0 12px">{_esc(p)}</p>' for p in paragraphs)
    html = (
        '<!doctype html><html lang="fr"><body style="font-family:Arial,Helvetica,sans-serif;color:#151515;'
        'line-height:1.5;max-width:560px;margin:0 auto;padding:24px">\n'
        f'<h1 style="font-size:20px;margin:0 0 16px">{_esc(title)}</h1>\n{paras}\n{btn}\n'
        f'<p style="font-size:12px;color:#666;margin-top:24px">{FOOTER}</p>\n</body></html>'
    )
    return text, html


def _mail(to: str, subject: str, body: tuple[str, str]) -> Mail:
    return Mail(to=to, subject=subject, text=body[0], html=body[1])


def consent_mail(to: str, *, creator: str, project: str, character: str, url: str) -> Mail:
    return _mail(
        to,
        f"{creator} demande votre accord pour utiliser votre voix",
        layout(
            "Votre voix dans un doublage : votre accord est demandé",
            [
                f"{creator} prépare la version française de « {project} », où vous apparaissez ({character}).",
                "Rien ne sera fait avec votre voix sans votre accord. Le lien ci-dessous vous permet d’accepter ou de refuser, sans créer de compte.",
            ],
            ("Répondre à la demande", url),
        ),
    )


def licence_request_mail(to: str, *, creator: str, project: str, character: str, price: str, url: str, hours: int) -> Mail:
    return _mail(
        to,
        f"Nouvelle demande de licence de {creator}",
        layout(
            "Demande de licence pour votre voix",
            [
                f"{creator} souhaite utiliser votre voix pour « {project} » ({character}), au tarif que vous avez fixé : {price}.",
                f"Licence permanente pour ce seul projet. Sans réponse sous {hours} heures, la demande expire.",
            ],
            ("Accepter ou refuser", url),
        ),
    )


def decision_mail(to: str, *, who: str, accepted: bool, project: str, detail: str, url: str) -> Mail:
    return _mail(
        to,
        f"{who} a accepté votre demande" if accepted else f"{who} a refusé votre demande",
        layout("Demande acceptée" if accepted else "Demande refusée", [f"{project} · {detail}"], ("Ouvrir le projet", url)),
    )


def render_ready_mail(to: str, *, project: str, url: str) -> Mail:
    return _mail(
        to,
        f"Rendu prêt : {project}",
        layout("Votre version française est prête", [f"{project} : résultat et Passeport 360° disponibles."], ("Voir le résultat", url)),
    )

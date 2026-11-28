"""Notificações do sistema do B&L Barbershop.

1. Painel do admin: registra notificação no banco de dados (sempre funciona).
2. E-mail: via SMTP quando ``MAIL_SMTP_HOST`` etc. estiverem configurados.
3. WhatsApp: via Twilio quando ``TWILIO_*`` estiverem configurados.

Nada é enviado antes de ser configurado: as integrações reais só rodam
quando as variáveis de ambiente estão preenchidas.
"""

from __future__ import annotations

import base64
import logging
import os
import smtplib
import urllib.parse
import urllib.request
from email.message import EmailMessage

from db import Database, agora

log = logging.getLogger("notificacoes")


def criar_notificacao(db: Database, tipo: str, mensagem: str) -> int:
    return db.insert(
        "INSERT INTO notificacoes(tipo, mensagem, lida, criada_em) VALUES(?,?,0,?)",
        (tipo, mensagem, agora().isoformat(timespec="seconds")),
    )


def notificar_novo_agendamento(db: Database, ag: dict, servico_nome: str, barber_nome: str) -> None:
    try:
        mensagem = (
            f"Novo agendamento: {ag['nome']} — {servico_nome} — "
            f"{ag['data']} {ag['hora']} — {barber_nome}"
        )
        criar_notificacao(db, "agendamento", mensagem)
        log.info("notificação de agendamento registrada: %s", mensagem)
    except Exception as exc:  # pragma: no cover
        log.warning("falha ao registrar notificação: %s", exc)
    enviar_email(
        db,
        ag.get("email") or None,
        f"Seu agendamento foi confirmado — {servico_nome} — {ag['data']} {ag['hora']}",
        "Confirmação de agendamento no B&L Barbershop:\n\n"
        f"{ag['nome']}\n{servico_nome} — {ag['data']} {ag['hora']}\n"
        f"Barbeiro: {barber_nome}\n\nApresente este horário no seu atendimento.",
        tipo="confirmacao",
    )
    enviar_whatsapp(
        db,
        ag.get("whatsapp") or ag.get("telefone") or None,
        "*Seu agendamento foi confirmado!*\n"
        f"{ag['nome']} — {servico_nome} — {ag['data']} {ag['hora']}\n"
        f"Barbeiro: {barber_nome}\n\nApresente este horário no seu atendimento.",
    )


def notificar_cliente(db: Database, ag: dict, acao: str) -> None:
    """Confirmação ao cliente por e-mail/WhatsApp quando configurado."""
    if acao != "confirmacao":
        return
    detalhe = f"{ag['nome']} — {ag['servico']} — {ag['data']} {ag['hora']}"
    enviar_email(
        db,
        ag.get("email") or None,
        f"Seu agendamento foi confirmado — {ag['servico']} — {ag['data']} {ag['hora']}",
        "Confirmação de agendamento no B&L Barbershop:\n\n" + detalhe + "\n\nApresente este horário.",
        tipo="confirmacao",
    )
    enviar_whatsapp(
        db,
        ag.get("whatsapp") or ag.get("telefone") or None,
        "*Seu agendamento foi confirmado!*\n" + detalhe + "\n\nApresente este horário.",
    )


def notificar_cancelamento(db: Database, ag: dict) -> None:
    detalhe = f"{ag['nome']} — {ag['servico']} — {ag['data']} {ag['hora']}"
    enviar_email(
        db,
        ag.get("email") or None,
        f"Agendamento cancelado — {ag['servico']} — {ag['data']} {ag['hora']}",
        "Seu agendamento foi cancelado no B&L Barbershop:\n\n" + detalhe,
        tipo="cancelamento",
    )
    enviar_whatsapp(
        db,
        ag.get("whatsapp") or ag.get("telefone") or None,
        "*Agendamento cancelado*\n" + detalhe,
    )


# --------------------------------------------------------------------------- #
# E-mail (SMTP real)
# --------------------------------------------------------------------------- #


def enviar_email(db: Database, to: str | None, assunto: str, corpo: str, tipo: str = "") -> bool:
    host = os.environ.get("MAIL_SMTP_HOST")
    if not host or not to:
        return False
    try:
        port = int(os.environ.get("MAIL_SMTP_PORT", "465"))
    except ValueError:
        port = 465
    user = os.environ.get("MAIL_SMTP_USER")
    password = os.environ.get("MAIL_SMTP_PASSWORD")
    from_addr = os.environ.get("MAIL_FROM", "agendamentos@blbarbershop.local")
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to
    msg["Subject"] = assunto
    msg.set_content(corpo)
    try:
        import ssl

        context = ssl.create_default_context()
        if port == 587:
            with smtplib.SMTP(host, port, timeout=20) as smtp:
                smtp.starttls(context=context)
                if user and password:
                    smtp.login(user, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=context) as smtp:
                if user and password:
                    smtp.login(user, password)
                smtp.send_message(msg)
        log.info("e-mail enviado para %s", to)
        return True
    except Exception as exc:
        log.warning("e-mail não enviado para %s: %s", to, exc)
        return False


# --------------------------------------------------------------------------- #
# WhatsApp (Twilio, API real)
# --------------------------------------------------------------------------- #


def enviar_whatsapp(db: Database, to: str | None, corpo: str) -> bool:
    sid = os.environ.get("TWILIO_ACCOUNT_SID")
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    from_number = os.environ.get("TWILIO_WHATSAPP_FROM")
    digits = "".join(ch for ch in str(to or "") if ch.isdigit())
    if not sid or not token or not from_number or len(digits) not in (10, 11, 12):
        return False
    numero = digits if digits.startswith("55") else f"+55{digits}"
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    data = urllib.parse.urlencode(
        {
            "To": "whatsapp:" + numero,
            "From": from_number,
            "Body": corpo,
        }
    ).encode()
    auth = base64.b64encode(f"{sid}:{token}".encode()).decode()
    req = urllib.request.Request(url, data=data, headers={"Authorization": f"Basic {auth}"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            ok = resp.status in (200, 201)
        if ok:
            log.info("whatsapp enviado para %s", digits)
        return ok
    except Exception as exc:
        log.warning("whatsapp não enviado para %s: %s", digits, exc)
        return False

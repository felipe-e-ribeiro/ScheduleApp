import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlmodel import Session, select

from app import push

from app.auth import generate_telegram_link_code, get_current_user
from app.config import settings
from app.db import get_session
from app.models import PushSubscription, User
from app.schemas import TelegramLinkCodeRead
from app.telegram import get_bot_username

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.post("/telegram/link-code", response_model=TelegramLinkCodeRead)
def create_telegram_link_code(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
):
    """Gera (ou substitui) o codigo pendente de vinculo do Telegram deste
    usuario. So' existe um por vez -- chamar de novo invalida o anterior."""
    code = generate_telegram_link_code()
    expires_at = datetime.utcnow() + timedelta(seconds=settings.telegram_link_code_max_age_seconds)

    user.pending_telegram_code = code
    user.pending_telegram_code_expires_at = expires_at
    session.add(user)
    session.commit()

    return TelegramLinkCodeRead(
        code=code,
        deep_link=f"https://t.me/{get_bot_username()}?start={code}",
        expires_at=expires_at,
    )


# ---------------------------------------------------------------------------
# Web Push: aparelhos do usuario (PWA instalado ou navegador)
# ---------------------------------------------------------------------------

_B64URL = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")


class PushKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscribeIn(BaseModel):
    endpoint: str
    keys: PushKeys
    label: str | None = None


class PushUnsubscribeIn(BaseModel):
    endpoint: str


def _validate(payload: PushSubscribeIn) -> None:
    ok = (
        payload.endpoint.startswith("https://")
        and len(payload.endpoint) <= 1000
        and _B64URL.match(payload.keys.p256dh)
        and len(payload.keys.p256dh) <= 200
        and _B64URL.match(payload.keys.auth)
        and len(payload.keys.auth) <= 100
    )
    if not ok:
        raise HTTPException(status_code=400, detail="Inscrição de notificação inválida.")


@router.get("/push")
def push_status(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    devices = session.exec(
        select(PushSubscription).where(PushSubscription.user_id == user.id).order_by(PushSubscription.created_at.desc())
    ).all()
    return {
        "enabled": push.is_enabled(),
        "public_key": settings.vapid_public_key,
        "devices": [
            {"id": d.id, "label": d.label, "created_at": d.created_at, "last_ok_at": d.last_ok_at}
            for d in devices
        ],
    }


@router.post("/push/subscribe", status_code=201)
def push_subscribe(payload: PushSubscribeIn, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    if not push.is_enabled():
        raise HTTPException(status_code=409, detail="Notificações ainda não estão ligadas no servidor.")
    _validate(payload)
    label = (payload.label or "").strip()[:80] or None
    sub = session.exec(select(PushSubscription).where(PushSubscription.endpoint == payload.endpoint)).first()
    if sub:  # mesmo aparelho (talvez outra conta): passa pra quem ativou agora
        sub.user_id, sub.p256dh, sub.auth, sub.label = user.id, payload.keys.p256dh, payload.keys.auth, label
    else:
        sub = PushSubscription(user_id=user.id, endpoint=payload.endpoint, p256dh=payload.keys.p256dh, auth=payload.keys.auth, label=label)
    session.add(sub)
    session.commit()
    # no maximo DEVICE_LIMIT por usuario: sai o mais antigo
    extra = session.exec(
        select(PushSubscription)
        .where(PushSubscription.user_id == user.id)
        .order_by(PushSubscription.created_at.desc(), PushSubscription.id.desc())
        .offset(push.DEVICE_LIMIT)
    ).all()
    for old in extra:
        session.delete(old)
    session.commit()
    return {"ok": True}


@router.post("/push/unsubscribe")
def push_unsubscribe(payload: PushUnsubscribeIn, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    sub = session.exec(
        select(PushSubscription).where(PushSubscription.user_id == user.id, PushSubscription.endpoint == payload.endpoint)
    ).first()
    if sub:
        session.delete(sub)
        session.commit()
    return {"ok": True}


@router.delete("/push/devices/{device_id}")
def push_remove_device(device_id: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    sub = session.get(PushSubscription, device_id)
    if not sub or sub.user_id != user.id:
        raise HTTPException(status_code=404, detail="Aparelho não encontrado")
    session.delete(sub)
    session.commit()
    return {"ok": True}


@router.post("/push/test")
def push_test(user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    if not push.is_enabled():
        raise HTTPException(status_code=409, detail="Notificações ainda não estão ligadas no servidor.")
    if not push.has_devices(session, user.id):
        raise HTTPException(status_code=409, detail="Nenhum aparelho com notificação ativa.")
    sent = push.send_to_user(session, user.id, {"title": "Pulso", "body": "Notificações funcionando neste aparelho.", "url": "/perfil", "tag": "teste"})
    if not sent:
        raise HTTPException(status_code=409, detail="Nenhum aparelho respondeu. Tente ativar de novo.")
    return {"sent": sent}

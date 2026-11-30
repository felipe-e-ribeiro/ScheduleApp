"""Web Push (VAPID) pros aparelhos de um usuario.

Usado pelo job (`tick.py`, junto com o Telegram) e pelo "Enviar teste" do
Perfil. Aparelho que nao existe mais (404/410 do servico de push) e'
apagado na hora. Falha de um aparelho nunca derruba o envio dos outros.
"""

import json
from datetime import datetime

from pywebpush import WebPushException, webpush
from sqlmodel import Session, select

from app.config import settings
from app.models import PushSubscription

DEVICE_LIMIT = 10


def is_enabled() -> bool:
    return bool(settings.vapid_public_key and settings.vapid_private_key)


def _subject() -> str:
    if settings.vapid_subject:
        return settings.vapid_subject
    base = settings.frontend_base_url.rstrip("/")
    return base if base.startswith("https://") else "https://example.com"


def _send(sub: PushSubscription, payload: dict) -> None:
    """Separado pra os testes trocarem por um fake (monkeypatch)."""
    webpush(
        subscription_info={"endpoint": sub.endpoint, "keys": {"p256dh": sub.p256dh, "auth": sub.auth}},
        data=json.dumps(payload),
        vapid_private_key=settings.vapid_private_key,
        vapid_claims={"sub": _subject()},
        ttl=4 * 3600,
        headers={"Urgency": "high"},
        timeout=10,
    )


def send_to_user(session: Session, user_id: int, payload: dict) -> int:
    """Envia pra todos os aparelhos do usuario. Devolve quantos aceitaram."""
    if not is_enabled():
        return 0
    ok = 0
    subs = session.exec(select(PushSubscription).where(PushSubscription.user_id == user_id)).all()
    for sub in subs:
        try:
            _send(sub, payload)
        except WebPushException as exc:
            status = getattr(exc.response, "status_code", None)
            if status in (404, 410):
                print(f"[push] aparelho id={sub.id} (user_id={user_id}) nao existe mais, removido")
                session.delete(sub)
            else:
                print(f"[push] falha user_id={user_id} sub_id={sub.id}: {exc}")
            continue
        except Exception as exc:  # rede/timeout: tenta de novo no proximo aviso
            print(f"[push] falha user_id={user_id} sub_id={sub.id}: {exc}")
            continue
        sub.last_ok_at = datetime.utcnow()
        session.add(sub)
        ok += 1
    session.commit()
    return ok


def has_devices(session: Session, user_id: int) -> bool:
    return session.exec(select(PushSubscription.id).where(PushSubscription.user_id == user_id)).first() is not None

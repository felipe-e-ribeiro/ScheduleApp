"""Web Push: aparelhos no Perfil, envio junto com o Telegram no tick,
remocao de aparelho morto e cadastro de habito sem Telegram."""

from datetime import timedelta

import pytest
from pywebpush import WebPushException
from sqlmodel import Session, select

from app import push
from app.auth import hash_password, read_confirm_token
from app.config import settings
from app.jobs.tick import _now_naive, notify_and_retry
from app.models import Habit, Occurrence, OccurrenceStatus, PushSubscription, User, UserRole

SUB = {
    "endpoint": "https://fcm.googleapis.com/fcm/send/abc",
    "keys": {"p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8QcYP7DkM", "auth": "tBHItJI5svbpez7KI4CCXg"},
    "label": "Android · Chrome",
}


class _Calls(list):
    """Lista de envios + `fail` (endpoint -> status HTTP a simular)."""

    fail: dict


class _Resp:
    def __init__(self, status_code):
        self.status_code = status_code


@pytest.fixture()
def sent(monkeypatch):
    """Liga o push (chaves fake) e troca o envio real por uma lista."""
    monkeypatch.setattr(settings, "vapid_public_key", "BPUBLIC")
    monkeypatch.setattr(settings, "vapid_private_key", "PRIVATE")
    calls = _Calls()
    fail = calls.fail = {}

    def fake_send(sub, payload):
        if sub.endpoint in fail:
            raise WebPushException("falhou", response=_Resp(fail[sub.endpoint]))
        calls.append((sub.endpoint, payload))

    monkeypatch.setattr(push, "_send", fake_send)
    return calls


def _user(engine, username="u", telegram_chat_id=None, password="senha-123"):
    with Session(engine) as s:
        u = User(username=username, password_hash=hash_password(password), role=UserRole.user, telegram_chat_id=telegram_chat_id)
        s.add(u)
        s.commit()
        s.refresh(u)
        return u.id


def _login(client, username="u", password="senha-123"):
    assert client.post("/api/auth/login", json={"username": username, "password": password}).status_code == 200


def _device(engine, user_id, endpoint):
    with Session(engine) as s:
        s.add(PushSubscription(user_id=user_id, endpoint=endpoint, p256dh="k", auth="a"))
        s.commit()


def _due_occurrence(engine, user_id):
    with Session(engine) as s:
        h = Habit(user_id=user_id, name="Remédio", times=["08:00"], retry_interval_min=30, max_retries=3)
        s.add(h)
        s.commit()
        s.refresh(h)
        occ = Occurrence(habit_id=h.id, scheduled_at=_now_naive() - timedelta(minutes=1))
        s.add(occ)
        s.commit()
        s.refresh(occ)
        return occ.id


def test_tick_envia_push_junto_com_telegram_com_botao_confirmar(engine, sent, monkeypatch):
    tg = []
    monkeypatch.setattr("app.jobs.tick.send_message", lambda chat_id, text: tg.append(chat_id))
    uid = _user(engine, telegram_chat_id="777")
    _device(engine, uid, "https://push.example/1")
    _device(engine, uid, "https://push.example/2")
    occ_id = _due_occurrence(engine, uid)

    with Session(engine) as s:
        notify_and_retry(s)

    assert tg == ["777"]
    assert sorted(e for e, _ in sent) == ["https://push.example/1", "https://push.example/2"]
    payload = sent[0][1]
    assert payload["title"] == "Hora de Remédio"
    assert payload["tag"] == f"occ-{occ_id}"
    assert payload["confirm"]["occurrence"] == occ_id
    assert read_confirm_token(payload["confirm"]["token"]) == occ_id
    assert payload["url"].startswith(f"/confirm?occurrence={occ_id}&token=")


def test_retry_tambem_vai_por_push(engine, sent, monkeypatch):
    monkeypatch.setattr("app.jobs.tick.send_message", lambda chat_id, text: None)
    uid = _user(engine)
    _device(engine, uid, "https://push.example/1")
    occ_id = _due_occurrence(engine, uid)
    with Session(engine) as s:
        notify_and_retry(s)
        occ = s.get(Occurrence, occ_id)
        occ.last_notified_at = _now_naive() - timedelta(minutes=31)
        s.add(occ)
        s.commit()
        notify_and_retry(s)

    assert [p["title"] for _, p in sent] == ["Hora de Remédio", "Ainda pendente: Remédio"]


def test_aparelho_morto_sai_e_falha_nao_derruba_o_job(engine, sent, monkeypatch):
    monkeypatch.setattr("app.jobs.tick.send_message", lambda chat_id, text: None)
    uid = _user(engine)
    _device(engine, uid, "https://push.example/morto")
    _device(engine, uid, "https://push.example/instavel")
    _device(engine, uid, "https://push.example/ok")
    sent.fail["https://push.example/morto"] = 410
    sent.fail["https://push.example/instavel"] = 500
    occ_id = _due_occurrence(engine, uid)

    with Session(engine) as s:
        notify_and_retry(s)
        endpoints = [d.endpoint for d in s.exec(select(PushSubscription)).all()]
        assert s.get(Occurrence, occ_id).status == OccurrenceStatus.notified

    assert [e for e, _ in sent] == ["https://push.example/ok"]
    assert sorted(endpoints) == ["https://push.example/instavel", "https://push.example/ok"]


def test_push_desligado_nao_envia(engine, monkeypatch):
    monkeypatch.setattr(settings, "vapid_private_key", "")
    called = []
    monkeypatch.setattr(push, "_send", lambda sub, payload: called.append(1))
    monkeypatch.setattr("app.jobs.tick.send_message", lambda chat_id, text: None)
    uid = _user(engine)
    _device(engine, uid, "https://push.example/1")
    _due_occurrence(engine, uid)
    with Session(engine) as s:
        notify_and_retry(s)
    assert called == []


def test_perfil_inscreve_lista_testa_e_remove(client, engine, sent):
    uid = _user(engine)
    _login(client)
    assert client.post("/api/profile/push/subscribe", json={**SUB, "endpoint": "http://inseguro"}).status_code == 400
    assert client.post("/api/profile/push/subscribe", json=SUB).status_code == 201
    assert client.post("/api/profile/push/subscribe", json=SUB).status_code == 201  # idempotente

    status = client.get("/api/profile/push").json()
    assert status["enabled"] is True
    assert status["public_key"] == "BPUBLIC"
    assert [d["label"] for d in status["devices"]] == ["Android · Chrome"]
    assert client.get("/api/auth/me").json()["push_devices"] == 1

    assert client.post("/api/profile/push/test").json() == {"sent": 1}
    device_id = status["devices"][0]["id"]
    assert client.delete(f"/api/profile/push/devices/{device_id}").status_code == 200
    assert client.post("/api/profile/push/test").status_code == 409
    with Session(engine) as s:
        assert s.exec(select(PushSubscription).where(PushSubscription.user_id == uid)).all() == []


def test_limite_de_aparelhos_e_troca_de_conta(client, engine, sent):
    _user(engine, "u")
    other = _user(engine, "v")
    _login(client, "u")
    for i in range(push.DEVICE_LIMIT + 2):
        client.post("/api/profile/push/subscribe", json={**SUB, "endpoint": f"https://push.example/{i}"})
    with Session(engine) as s:
        assert len(s.exec(select(PushSubscription)).all()) == push.DEVICE_LIMIT

    _login(client, "v")
    client.post("/api/profile/push/subscribe", json={**SUB, "endpoint": "https://push.example/11"})
    with Session(engine) as s:
        sub = s.exec(select(PushSubscription).where(PushSubscription.endpoint == "https://push.example/11")).one()
        assert sub.user_id == other


def test_nao_remove_aparelho_de_outro(client, engine, sent):
    _user(engine, "u")
    other = _user(engine, "v")
    _device(engine, other, "https://push.example/dele")
    _login(client, "u")
    with Session(engine) as s:
        dev_id = s.exec(select(PushSubscription)).one().id
    assert client.delete(f"/api/profile/push/devices/{dev_id}").status_code == 404


def test_habito_sem_telegram_so_com_push(client, engine, sent):
    uid = _user(engine)
    _login(client)
    body = {"name": "Treino", "type": "gym", "times": ["07:00"]}
    r = client.post("/api/habits", json=body)
    assert r.status_code == 400
    assert "aparelho" in r.json()["detail"]
    _device(engine, uid, "https://push.example/1")
    assert client.post("/api/habits", json=body).status_code == 200

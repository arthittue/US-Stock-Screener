import importlib.util
import asyncio
import pytest


def module():
    assert importlib.util.find_spec('durable_jobs'), 'ต้องกู้ claim และ dedup การส่งหลัง crash ได้'
    import durable_jobs
    return durable_jobs


def test_dead_owner_claim_recovered_but_success_never_replayed(tmp_path):
    d=module();db=tmp_path/'jobs.sqlite3'
    first=d.Ledger(db,owner='old',pid=99999999)
    assert first.claim('scan','2026-09-09')
    second=d.Ledger(db,owner='new')
    assert second.claim('scan','2026-09-09')
    second.complete('scan','2026-09-09')
    assert not first.claim('scan','2026-09-09')


def test_confirmed_notification_is_not_sent_twice_after_retry(tmp_path):
    d=module();calls=[]
    class Bot:
        async def send_message(self,**kw):calls.append(kw)
    ledger=d.Ledger(tmp_path/'jobs.sqlite3')
    async def run():
        proxy=d.DurableBot(Bot(),ledger,'scan:2026-09-09')
        await proxy.send_message(chat_id=1,text='same result')
        await proxy.send_message(chat_id=1,text='same result')
    asyncio.run(run());assert len(calls)==1


def test_crash_at_send_boundary_requires_review_not_duplicate(tmp_path):
    d=module();ledger=d.Ledger(tmp_path/'jobs.sqlite3')
    class Bot:
        async def send_message(self,**kw):raise KeyboardInterrupt()
    async def run():
        proxy=d.DurableBot(Bot(),ledger,'scan:2026-09-09')
        with pytest.raises(KeyboardInterrupt):await proxy.send_message(chat_id=1,text='x')
        with pytest.raises(d.DeliveryReviewRequired):await proxy.send_message(chat_id=1,text='x')
    asyncio.run(run())


def _failing_once(d, tmp_path, cause, wrapper):
    """บอทที่ส่งครั้งแรกล้มแบบที่ PTB ห่อ httpx (raise ... from err) แล้วครั้งต่อไปสำเร็จ"""
    calls=[]
    class Bot:
        async def send_message(self,**kw):
            calls.append(kw)
            if len(calls)==1:raise wrapper from cause
            return 'ok'
    return calls,d.DurableBot(Bot(),d.Ledger(tmp_path/'jobs.sqlite3'),'scan:2026-12-01')


@pytest.mark.parametrize('name',['ConnectError','ConnectTimeout','PoolTimeout'])
def test_connection_never_opened_can_be_retried(tmp_path,name):
    import httpx
    from telegram.error import NetworkError,TimedOut
    d=module();cause=getattr(httpx,name)('offline')
    calls,proxy=_failing_once(d,tmp_path,cause,NetworkError('x') if name=='ConnectError' else TimedOut())
    async def run():
        with pytest.raises(NetworkError):await proxy.send_message(chat_id=1,text='x')
        assert await proxy.send_message(chat_id=1,text='x')=='ok'
        await proxy.send_message(chat_id=1,text='x')          # ส่งแล้ว = ไม่ส่งซ้ำ
    asyncio.run(run());assert len(calls)==2
    assert proxy.ledger.review()==[]


@pytest.mark.parametrize('name',['ReadTimeout','ReadError','WriteError','RemoteProtocolError'])
def test_failure_after_connection_still_requires_review(tmp_path,name):
    import httpx
    from telegram.error import NetworkError
    d=module();calls,proxy=_failing_once(d,tmp_path,getattr(httpx,name)('lost'),NetworkError('x'))
    async def run():
        with pytest.raises(NetworkError):await proxy.send_message(chat_id=1,text='x')
        with pytest.raises(d.DeliveryReviewRequired):await proxy.send_message(chat_id=1,text='x')
    asyncio.run(run());assert len(calls)==1

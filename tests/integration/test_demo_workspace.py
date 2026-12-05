from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime
import sqlite3
from zoneinfo import ZoneInfo
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from src.app.server import create_app
from src.infrastructure.database import runtime
from src.modules.demo import __main__ as demo
from test_jobs import BASE, seed_test_user


def snapshot(connection, account):
    tables = ('company', 'job', 'interview', 'status_history', 'operation_receipt', 'demo_seed_state')
    return [connection.execute(f'SELECT * FROM {table} WHERE owner_id=? ORDER BY rowid', (account,)).fetchall() for table in tables]


def test_targeted_reset_is_idempotent_isolated_and_transactional(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, 'utc_now', lambda: '2026-12-03T19:07:00.000Z')
    runtime.migrate(tmp_path, initialize=True)
    seed_test_user(tmp_path)
    for name in ('demo-alpha', 'demo-bravo'):
        demo.invite(tmp_path, name, 'synthetic demo phrase')
    db = runtime.database_path(tmp_path)
    engine = runtime.make_engine(db)
    app = create_app(tmp_path, 8765)
    with TestClient(app, base_url=BASE, headers={'Origin': BASE}) as first, closing(TestClient(app, base_url=BASE, headers={'Origin': BASE})) as second, closing(TestClient(app, base_url=BASE, headers={'Origin': BASE})) as personal:
        def sign_in(client, name, mode='DEMO'):
            password = 'synthetic demo phrase' if mode == 'DEMO' else 'synthetic suite phrase'
            response = client.post('/api/v1/auth/login', json={'username': name, 'password': password, 'mode': mode})
            assert response.status_code == 200
            client.headers['X-CSRF-Token'] = client.get('/api/v1/auth/session').json()['csrf_token']

        sign_in(first, 'demo-alpha')
        sign_in(second, 'demo-bravo')
        sign_in(personal, 'test-owner', 'PERSONAL')
        for client, label in ((second, '乙方增量'), (personal, '个人增量')):
            response = client.post('/api/v1/jobs', headers={'Idempotency-Key': str(uuid4())},
                                   json={'name': label, 'new_company': {'name': label}, 'initial': {
                                       'status': 'APPLIED', 'application_confirmed': True, 'basis': '合成历史',
                                   }})
            assert response.status_code == 201
        assert first.get('/api/v1/jobs').json()['total'] == 30
        result = first.post('/api/v1/jobs', headers={'Idempotency-Key': str(uuid4())},
                            json={'name':'独立试用记录', 'new_company':{'name':'仅甲方合成公司'}})
        assert result.status_code == 201
        assert second.get('/api/v1/jobs?q=独立试用记录').json()['total'] == 0
        assert personal.get('/api/v1/jobs').json()['total'] == 1
        assert first.get('/api/v1/jobs?q=独立试用记录').json()['total'] == 1
        preview = first.post('/api/v1/jobs-export/preview?time_zone=Asia%2FShanghai', json={}).json()['token']
        with closing(sqlite3.connect(db)) as connection:
            times = connection.execute('SELECT scheduled_at FROM interview WHERE owner_id=2 AND scheduled_at IS NOT NULL').fetchall()
            assert times and all(10 <= datetime.fromisoformat(value).astimezone(ZoneInfo('Asia/Shanghai')).hour <= 14
                                 for (value,) in times)
            assert connection.execute('SELECT count(DISTINCT business_updated_at) FROM job WHERE owner_id=2').fetchone()[0] > 20
            before = snapshot(connection, 2)
            others = [snapshot(connection, account) for account in (1, 3)]
        with pytest.raises(ValueError, match='DEMO'), runtime.write_transaction(engine) as connection:
            demo.seed_account(connection, 1, reset=True)

        def reinstall():
            with runtime.write_transaction(engine) as connection:
                return demo.seed_account(connection, 2)

        with ThreadPoolExecutor(2) as pool:
            assert list(pool.map(lambda _: reinstall(), range(2))) == [False, False]

        def fault(*_args, **_kwargs):
            raise RuntimeError('synthetic seed failure')

        with monkeypatch.context() as changes:
            changes.setattr(demo, 'create_job', fault)
            with pytest.raises(RuntimeError, match='synthetic'), runtime.write_transaction(engine) as connection:
                demo.seed_account(connection, 2, reset=True)
        with closing(sqlite3.connect(db)) as connection:
            assert snapshot(connection, 2) == before
        assert first.get('/api/v1/auth/session').status_code == 200
        with runtime.write_transaction(engine) as connection:
            assert demo.seed_account(connection, 2, reset=True)
        assert first.get('/api/v1/auth/session').status_code == 401
        assert second.get('/api/v1/auth/session').status_code == 200
        sign_in(first, 'demo-alpha')
        assert first.get('/api/v1/jobs').json()['total'] == 30
        assert first.post('/api/v1/jobs-export/download', json={'token': preview}).status_code == 409
        with closing(sqlite3.connect(db)) as connection:
            assert [snapshot(connection, account) for account in (1, 3)] == others
            assert connection.execute('PRAGMA foreign_key_check').fetchall() == []
    engine.dispose()

import argparse
from datetime import datetime, timedelta, timezone
from getpass import getpass
import json
from pathlib import Path
import re
from secrets import token_bytes
from zoneinfo import ZoneInfo

from sqlalchemy import select

from src.infrastructure.database.operations import utc_now
from src.infrastructure.database.runtime import data_directory, database_path, make_engine, migrate, write_transaction
from src.infrastructure.database.tables import job
from src.modules.auth.service import HASHER, now_seconds, revoke_account
from src.modules.interviews.routes import create_interview, edit_interview
from src.modules.jobs.confirmation import DuplicateConfirmation
from src.modules.jobs.service import archive_job, create_job


def seed_account(connection, account, *, reset=False):
    kind = connection.exec_driver_sql('SELECT kind FROM user_account WHERE id=?', (account,)).scalar_one_or_none()
    if kind != 'DEMO':
        raise ValueError('目标账户必须是 DEMO')
    source = json.loads(Path(__file__).with_name('demo_seed.json').read_text(encoding='utf-8'))
    version = source['version']
    installed = connection.exec_driver_sql('SELECT seed_version FROM demo_seed_state WHERE owner_id=?', (account,)).scalars().all()
    if not reset and version in installed:
        return False
    if not reset and (installed or connection.exec_driver_sql('SELECT 1 FROM company WHERE owner_id=? LIMIT 1', (account,)).first()):
        raise ValueError('账户已有演示数据，请由维护者显式确认重置')
    if reset:
        connection.exec_driver_sql('DELETE FROM interview WHERE owner_id=?', (account,))
        connection.exec_driver_sql('DELETE FROM status_history WHERE owner_id=? AND corrects_id IS NOT NULL', (account,))
        for table in ('status_history', 'operation_receipt', 'legacy_operation_receipt', 'job', 'company', 'demo_seed_state'):
            connection.exec_driver_sql(f'DELETE FROM {table} WHERE owner_id=?', (account,))
        revoke_account(connection, account, now_seconds())

    connection.execution_options(owner_id=account)
    now = utc_now()
    baseline = datetime.fromisoformat(now)

    def shifted(days, hours=0):
        return (baseline + timedelta(days=days, hours=hours)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')

    local_baseline = baseline.astimezone(ZoneInfo('Asia/Shanghai'))

    def interview_time(days, hours=0, *, start_hour=10):
        day = local_baseline + timedelta(days=days)
        local = day.replace(hour=start_hour, minute=30, second=0, microsecond=0) + timedelta(hours=hours)
        return local.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')

    confirmation = DuplicateConfirmation(token_bytes(32), 'demo', None, '', False, None)
    ids = []
    companies = {}
    job_times = []
    for index, item in enumerate(source['jobs']):
        company = item['company']
        status = item['status']
        fields = {key: item[key] for key in ('name', 'city', 'jd', 'salary_raw', 'salary') if key in item}
        fields.update(source='演示样本', personal_notes='合成演示数据。')
        if company in companies:
            fields['company_id'] = companies[company]
        else:
            fields['new_company'] = {'name': company, 'industry': '软件与服务'}
        if status != 'SAVED':
            known_time = index % 5 != 0 or index == 0
            fields['initial'] = {'status': status, 'basis': '合成演示进展',
                                 'occurred': {'timestamp': shifted(-2)} if known_time else {},
                                 'application_confirmed': status != 'WITHDRAWN'}
            if status != 'WITHDRAWN':
                fields['initial'].update(applied={'timestamp': shifted(-4)} if known_time else {}, channel='官网')
        job_time = (baseline - timedelta(minutes=index * 17)).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        job_times.append(job_time)
        identifier = create_job(connection, job_time, fields, confirmation)['resource_id']
        ids.append(identifier)
        companies[company] = connection.scalar(select(job.c.company_id).where(job.c.id == identifier))
    archived = create_job(connection, now, {'name': '历史练习岗位', 'company_id': companies['澄川科技'],
                                            'source': '演示样本'}, confirmation)
    archive_job(connection, now, archived['resource_id'], archived['version'], True)
    for position, round_number, options in source['interviews']:
        identifier = ids[position]
        version_number = connection.scalar(select(job.c.version).where(job.c.id == identifier))
        cancel = options.pop('cancel', False)
        if 'scheduled_day' in options:
            options['scheduled_at'] = interview_time(options.pop('scheduled_day'), options.pop('scheduled_hour', 0))
        if 'actual_day' in options:
            options['actual_at'] = interview_time(options.pop('actual_day'), start_hour=14)
        result = create_interview(connection, job_times[position], {'job_id': identifier, 'expected_job_version': version_number,
                                                     'round': round_number, 'execution': 'SCHEDULED', **options})
        if cancel:
            edit_interview(connection, job_times[position], result['resource_id'], result['version'], {'action': 'cancel'})
    actual = connection.exec_driver_sql(
        'SELECT status,count(*) FROM job WHERE owner_id=? AND archived_at IS NULL GROUP BY status', (account,),
    ).all()
    expected = dict(zip(('SAVED','APPLIED','INTERVIEWING','OFFER','ACCEPTED','REJECTED','WITHDRAWN'), (8,7,5,3,1,4,2)))
    counts = tuple(connection.exec_driver_sql(sql, (account,)).scalar_one() for sql in (
        'SELECT count(*) FROM company WHERE owner_id=?', 'SELECT count(*) FROM job WHERE owner_id=? AND archived_at IS NOT NULL',
        'SELECT count(*) FROM interview WHERE owner_id=?',
    ))
    if dict(actual) != expected or counts != (12, 1, 16):
        raise ValueError('合成演示数据规模与批准基线不一致')
    connection.exec_driver_sql('INSERT INTO demo_seed_state VALUES (?,?,?)', (account, version, now))
    return True


def invite(directory, username, password):
    engine = make_engine(database_path(directory))
    try:
        encoded = HASHER.hash(password)
        with write_transaction(engine) as connection:
            now = now_seconds()
            account = connection.exec_driver_sql(
                "INSERT INTO user_account(username_key,password_hash,kind,created_at,updated_at) VALUES (?,?,'DEMO',?,?) RETURNING id",
                (username, encoded, now, now),
            ).scalar_one()
            seed_account(connection, account)
    finally:
        engine.dispose()


def seed(directory, password):
    migrate(directory, initialize=True)
    invite(directory, 'demo', password)


def main():
    parser = argparse.ArgumentParser(description='维护独立 SQLite 演示账户')
    parser.add_argument('action', nargs='?', choices=('new', 'invite', 'seed', 'reset'), default='new')
    parser.add_argument('--data-dir', required=True)
    parser.add_argument('--username', default='demo')
    parser.add_argument('--confirm', action='store_true')
    args = parser.parse_args()
    username = args.username.strip().lower()
    if not re.fullmatch(r'[a-z0-9._-]{3,32}', username):
        parser.error('用户名格式不符')
    if args.action == 'reset' and not args.confirm:
        parser.error('重置须显式使用 --confirm')
    try:
        directory = data_directory(args.data_dir, isolated=True)
        if args.action in ('new', 'invite'):
            password = getpass(f'演示账户 {username} 的密码：')
            if not 12 <= len(password) <= 128 or password != getpass('重复密码：'):
                parser.error('密码长度或重复输入不符')
            if args.action == 'new':
                migrate(directory, initialize=True)
            invite(directory, username, password)
        else:
            engine = make_engine(database_path(directory))
            try:
                with write_transaction(engine) as connection:
                    account = connection.exec_driver_sql('SELECT id FROM user_account WHERE username_key=?', (username,)).scalar_one_or_none()
                    seed_account(connection, account, reset=args.action == 'reset')
            finally:
                engine.dispose()
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f'演示维护失败：{type(error).__name__}\n')
    print('演示维护操作完成')


if __name__ == '__main__':
    main()

"""Account maintenance commands for operators with local database access."""

import argparse
from getpass import getpass
from secrets import token_urlsafe

from src.infrastructure.database.runtime import data_directory, database_path, make_engine, write_transaction
from src.modules.auth import service


def main():
    parser = argparse.ArgumentParser(description="本机账户维护")
    parser.add_argument("action", choices=("issue-bootstrap", "disable", "enable", "reset-password"))
    parser.add_argument("--isolated", required=True, action="store_true")
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--username")
    args = parser.parse_args()
    engine = make_engine(database_path(data_directory(args.data_dir, isolated=True)))
    raw = None
    try:
        encoded = None
        if args.action == "reset-password":
            password = getpass("新密码：")
            if not 12 <= len(password) <= 128 or password != getpass("重复新密码："):
                parser.error("密码长度或重复输入不符")
            encoded = service.HASHER.hash(password)
        with write_transaction(engine) as connection:
            now = service.now_seconds()
            if args.action == "issue-bootstrap":
                if connection.exec_driver_sql("SELECT 1 FROM user_account LIMIT 1").first():
                    parser.error("工作台已初始化")
                raw = token_urlsafe(32)
                connection.exec_driver_sql(
                    "INSERT INTO local_bootstrap(id,digest,expires_at) VALUES (1,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET digest=excluded.digest,expires_at=excluded.expires_at,consumed_at=NULL",
                    (service.digest(raw), now + service.WINDOW),
                )
            else:
                user_id = connection.exec_driver_sql("SELECT id FROM user_account WHERE username_key=?",
                                                     ((args.username or "").strip().lower(),)).scalar_one_or_none()
                if user_id is None:
                    parser.error("没有此账户")
                if encoded is None:
                    connection.exec_driver_sql("UPDATE user_account SET is_active=? WHERE id=?", (args.action == "enable", user_id))
                else:
                    connection.exec_driver_sql("UPDATE user_account SET password_hash=? WHERE id=?", (encoded, user_id))
                service.revoke_account(connection, user_id, now)
        print(raw if raw else "账户维护操作完成")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()

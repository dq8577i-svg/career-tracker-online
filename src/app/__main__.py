import argparse
from getpass import getpass
import re
import sys

import uvicorn

from src.app.server import create_app
from src.infrastructure.database.runtime import data_directory, migrate
from src.modules.auth.service import HASHER, now_seconds


def main():
    parser = argparse.ArgumentParser(description="Career Tracker 本地入口")
    parser.add_argument("action", choices=["init", "migrate", "serve"])
    parser.add_argument("--data-dir")
    parser.add_argument("--isolated", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--published-port", type=int, help="Linux 容器模式的宿主回环发布端口")
    parser.add_argument("--dev", action="store_true")
    parser.add_argument("--legacy-owner", help="仅对明确授权的隔离升级副本指定旧业务数据所属用户名")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("端口必须为 1024–65535")
    if args.published_port is not None:
        if not 1024 <= args.published_port <= 65535:
            parser.error("宿主发布端口必须为 1024–65535")
        if sys.platform != "linux" or args.action != "serve" or not args.isolated or args.dev:
            parser.error("发布端口仅用于 Linux 容器的隔离服务，不能与开发代理并用")
    try:
        directory = data_directory(args.data_dir, args.isolated)
        if args.action != "serve":
            legacy = None
            if args.legacy_owner:
                if args.action != "migrate" or not args.isolated:
                    parser.error("旧数据归属仅可用于隔离副本迁移")
                username = args.legacy_owner.strip().lower()
                if not re.fullmatch(r"[a-z0-9._-]{3,32}", username):
                    parser.error("用户名格式不符")
                password = getpass("个人账户密码：")
                if not 12 <= len(password) <= 128 or password != getpass("重复密码："):
                    parser.error("密码长度或重复输入不符")
                now = now_seconds()
                legacy = (username, HASHER.hash(password), now, now)
            print(migrate(directory, initialize=args.action == "init", legacy_account=legacy))
            return
        uvicorn.run(
            create_app(directory, args.published_port or args.port, args.dev),
            host="0.0.0.0" if args.published_port is not None else "127.0.0.1",
            port=args.port,
            proxy_headers=False,
            access_log=False,
            log_level="info",
        )
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{type(error).__name__}: {error}\n")


if __name__ == "__main__":
    main()

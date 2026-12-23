"""Create the initial administrator and ordinary account once.

Generated passwords are written to a git-ignored file under data/.  Existing
accounts are never changed by a repeat run.
"""
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import auth_store

OUTPUT = Path(__file__).resolve().parents[1] / 'data' / 'auth_initial_credentials.txt'


def main():
    auth_store.init_auth()
    if OUTPUT.exists():
        raise SystemExit(f'凭据文件已存在：{OUTPUT}；请先查看，脚本不会覆盖或重置账号')
    with auth_store.connection() as db:
        existing = auth_store._query(db, 'SELECT username FROM users WHERE username=?', ('admin',), one=True)
        second = auth_store._query(db, 'SELECT username FROM users WHERE username=?', ('user',), one=True)
    if existing or second:
        raise SystemExit('admin 或 user 账号已存在；脚本不会修改现有账号')
    passwords = {name: secrets.token_urlsafe(24) for name in ('admin', 'user')}
    auth_store.create_user('admin', passwords['admin'], 'admin')
    auth_store.create_user('user', passwords['user'], 'user')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open('x', encoding='utf-8') as file:
        file.write('初始登录账号（请妥善保存，登录后建议修改密码）\n')
        file.write(f"管理员：admin / {passwords['admin']}\n")
        file.write(f"普通用户：user / {passwords['user']}\n")
    print(f'已创建 admin 和 user 两个账号；初始密码保存在：{OUTPUT}')


if __name__ == '__main__':
    main()

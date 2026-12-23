"""Create a local account without exposing its password in shell history."""
import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.model_control import create_user

parser = argparse.ArgumentParser()
parser.add_argument('username')
parser.add_argument('--role', choices=('user', 'admin'), default='admin')
args = parser.parse_args()
first = getpass.getpass('密码（至少 12 位）：')
second = getpass.getpass('再次输入密码：')
if first != second:
    raise SystemExit('两次输入不一致')
create_user(args.username, first, args.role)
print(f'已创建 {args.role} 账号：{args.username}')

"""本机账号工作台只记录别名，登录由各自的浏览器会话管理。"""
import errno
from pathlib import Path
import re
import sys
from uuid import uuid4

from workspace_data import read_object, write_object


DEFAULT_ACCOUNT = "default"
DEFAULT_NAME = "默认账号"
ACCOUNT_ID = re.compile(r"[0-9a-f]{32}")


def account_dir(root, account_id):
    root = Path(root).resolve()
    if account_id == DEFAULT_ACCOUNT:
        return root
    if not ACCOUNT_ID.fullmatch(account_id):
        raise ValueError("账号标识无效")
    path = root / "accounts" / account_id
    if path.resolve() != path:
        raise ValueError("账号目录位置无效")
    return path


def list_accounts(root):
    names = {DEFAULT_ACCOUNT: DEFAULT_NAME}
    folder = Path(root).resolve() / "accounts"
    for entry in folder.glob("*/account.json"):
        account_id = entry.parent.name
        if not ACCOUNT_ID.fullmatch(account_id) or entry.parent.resolve() != entry.parent:
            continue
        name = read_object(entry).get("name")
        if isinstance(name, str) and name.strip():
            names[account_id] = name
    return dict(sorted(names.items(), key=lambda pair: (pair[0] != DEFAULT_ACCOUNT, pair[1].casefold())))


def try_lock(path):
    """返回持续持有系统锁的文件。进程退出时系统释放锁。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file = path.open("a+b")
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        file.close()
        if exc.errno in (errno.EACCES, errno.EAGAIN):
            return None
        raise
    return file


def create_account(root, name):
    name = " ".join(name.split())
    if not name or len(name) > 32:
        raise ValueError("请输入 1 到 32 个字符的账号备注")
    lock = try_lock(Path(root) / "accounts" / "create.lock")
    if lock is None:
        raise OSError("另一个窗口正在新建账号，请稍后再试")
    with lock:
        if name.casefold() in {label.casefold() for label in list_accounts(root).values()}:
            raise ValueError("已有同名账号，请换一个备注")
        account_id = uuid4().hex
        write_object(account_dir(root, account_id) / "account.json", {"name": name})
    return account_id

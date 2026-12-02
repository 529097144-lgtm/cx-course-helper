"""Store CXHelper's model credential in the current macOS Keychain."""
import ctypes as C
from functools import lru_cache

from accounts import DEFAULT_ACCOUNT
from edition import EDITION

LEGACY_SERVICE = b"com.cxhelper.desktop"
PREVIOUS_SERVICE = b"com.cxhelper.desktop.v2"
SERVICE = f"com.cxhelper.desktop.v2.{EDITION.lower()}".encode("ascii")
ACCOUNT = b"llm-api-key"
ITEM_NOT_FOUND = -25300
DUPLICATE_ITEM = -25299


def workspace_service(account_id):
    return SERVICE if account_id == DEFAULT_ACCOUNT else SERVICE + b".account." + account_id.encode("ascii")


@lru_cache
def _bindings():
    security = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
    foundation = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, uint, chars = C.c_void_p, C.c_uint32, C.c_char_p
    name = [ptr, uint, chars, uint, chars]
    security.SecKeychainFindGenericPassword.argtypes = name + [
        C.POINTER(uint), C.POINTER(ptr), C.POINTER(ptr)]
    security.SecKeychainAddGenericPassword.argtypes = name + [uint, chars, C.POINTER(ptr)]
    security.SecKeychainItemModifyAttributesAndData.argtypes = [ptr, ptr, uint, chars]
    security.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
    security.SecKeychainItemDelete.argtypes = [ptr]
    foundation.CFRelease.argtypes = [ptr]
    foundation.CFRelease.restype = None
    return security, foundation


def _check(status):
    if status != 0:
        raise OSError(f"无法访问钥匙串（错误 {status}）。请在「钥匙串访问」中确认登录钥匙串已解锁。")


def read_key(*, service=SERVICE):
    security, _ = _bindings()
    length, data = C.c_uint32(), C.c_void_p()
    status = security.SecKeychainFindGenericPassword(
        None, len(service), service, len(ACCOUNT), ACCOUNT,
        C.byref(length), C.byref(data), None)
    if status == ITEM_NOT_FOUND:
        return ""
    _check(status)
    try:
        return C.string_at(data, length.value).decode("utf-8")
    finally:
        if data:
            security.SecKeychainItemFreeContent(None, data)


def write_key(key, *, service=SERVICE):
    security, foundation = _bindings()
    args = (None, len(service), service, len(ACCOUNT), ACCOUNT)
    encoded = key.encode("utf-8")
    if encoded:
        status = security.SecKeychainAddGenericPassword(*args, len(encoded), encoded, None)
        if status != DUPLICATE_ITEM:
            _check(status)
            return

    item = C.c_void_p()
    status = security.SecKeychainFindGenericPassword(*args, None, None, C.byref(item))
    if status == ITEM_NOT_FOUND and not encoded:
        return
    _check(status)
    try:
        if encoded:
            _check(security.SecKeychainItemModifyAttributesAndData(item, None, len(encoded), encoded))
        else:
            _check(security.SecKeychainItemDelete(item))
    finally:
        foundation.CFRelease(item)

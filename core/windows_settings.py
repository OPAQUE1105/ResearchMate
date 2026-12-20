"""Windows 用户级 DPAPI 保护。仅在 Windows 读写模型设置时加载。"""

from base64 import b64decode, b64encode
from contextlib import closing
from pathlib import Path

import ntsecuritycon
import pywintypes
import win32api
import win32con
import win32crypt
import win32security
from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN


def protect(data: bytes) -> str:
    try:
        blob = win32crypt.CryptProtectData(
            data, "ResearchMate", None, None, None, CRYPTPROTECT_UI_FORBIDDEN)
    except pywintypes.error:
        raise ValueError("Windows 无法保护模型设置，未保存。") from None
    return b64encode(blob).decode("ascii")


def unprotect(value: str) -> bytes:
    try:
        blob = b64decode(value, validate=True)
        _, data = win32crypt.CryptUnprotectData(blob, None, None, None, CRYPTPROTECT_UI_FORBIDDEN)
    except (pywintypes.error, TypeError, ValueError):
        raise ValueError("无法解密模型设置，请使用保存设置时的 Windows 账户和电脑。") from None
    return data


def restrict_access(path: Path) -> None:
    """只给当前用户授予访问权，不继承父目录中其他用户的权限。"""
    try:
        with closing(win32security.OpenProcessToken(
                win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)) as token:
            sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        acl = win32security.ACL()
        acl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, sid)
        flags = win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION
        win32security.SetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT,
                                           flags, None, None, acl, None)
    except pywintypes.error:
        raise ValueError("Windows 无法限制模型设置文件的访问权限，未保存。") from None

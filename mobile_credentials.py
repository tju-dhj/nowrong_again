"""Windows credentials for the personal mobile relay. Never copy browser session data."""
import ctypes
from ctypes import wintypes
import hashlib
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

TARGET = "PaperStudy:private-site:v1"
PLAN = Path.home() / "AppData" / "Local" / "PaperStudy"

class Credential(ctypes.Structure):
    _fields_ = [
        ("Flags",wintypes.DWORD),("Type",wintypes.DWORD),("TargetName",wintypes.LPWSTR),
        ("Comment",wintypes.LPWSTR),("LastWritten",wintypes.FILETIME),
        ("CredentialBlobSize",wintypes.DWORD),("CredentialBlob",ctypes.c_void_p),
        ("Persist",wintypes.DWORD),("AttributeCount",wintypes.DWORD),("Attributes",ctypes.c_void_p),
        ("TargetAlias",wintypes.LPWSTR),("UserName",wintypes.LPWSTR)
    ]

def check(site, key):
    u=urlsplit(site)
    if not re.fullmatch(r'https://[a-z0-9-]+(?:\.[a-z0-9-]+)*\.chatgpt\.site',site) or u.port:
        raise ValueError("Invalid personal site")
    if not isinstance(key,str) or not 18<=len(key)<=2400 or not all(32<ord(c)<127 for c in key):
        raise ValueError("Invalid access value")

def load():
    api=ctypes.WinDLL("Advapi32.dll",use_last_error=True)
    item=ctypes.POINTER(Credential)()
    if not api.CredReadW(TARGET,1,0,ctypes.byref(item)):
        return None
    try:
        site=item.contents.UserName
        secret=ctypes.string_at(item.contents.CredentialBlob,item.contents.CredentialBlobSize).decode('ascii')
        check(site,secret)
        return site,secret
    finally:
        api.CredFree(item)

def configure(site, key):
    check(site,key)
    api=ctypes.WinDLL("Advapi32.dll",use_last_error=True)
    raw=key.encode('ascii')
    blob=ctypes.create_string_buffer(raw)
    entry=Credential(Type=1,TargetName=TARGET,Comment="戴博士学情系统手机连接，仅供当前 Windows 用户",
                     UserName=site,CredentialBlob=ctypes.addressof(blob),CredentialBlobSize=len(raw),Persist=2)
    if not api.CredWriteW(ctypes.byref(entry),0):
        raise ctypes.WinError(ctypes.get_last_error())
    if load()!=(site,key):
        raise RuntimeError("Credential check failed")

def clear():
    api=ctypes.WinDLL("Advapi32.dll",use_last_error=True)
    return bool(api.CredDeleteW(TARGET,1,0))

if __name__ == '__main__':
    if sys.argv[1:]==['--connect']:
        import msvcrt
        # getwch uses the Windows console without echo, including under ConPTY.
        print('Awaiting personal site registration (hidden)',flush=True)
        line=[]
        while len(line)<4096:
            c=msvcrt.getwch()
            if c in ('\r','\n'):break
            if c=='\x03':sys.exit(1)
            line.append(c)
        try:
            d=json.loads(''.join(line))
            configure(d['site'],d['access'])
            proof=hashlib.sha256(('zhijuan-relay-auth-v1|'+d['access']).encode()).hexdigest()
            print('Registered',hashlib.sha256(proof.encode('ascii')).hexdigest(),flush=True)
        except Exception:
            print('Unable to store secure setting.')
            sys.exit(1)
    elif sys.argv[1:]==['--disconnect']:
        clear()
        print('Disconnected')
    else:
        print('Connected' if load() else 'Not connected')

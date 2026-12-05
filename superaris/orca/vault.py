"""Protect keys with the current Windows user's DPAPI master key."""

import base64
import ctypes
from ctypes import wintypes
import json
import sys


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.c_void_p)]


crypt = ctypes.WinDLL('crypt32', use_last_error=True)
kernel = ctypes.WinDLL('kernel32', use_last_error=True)
blob_pointer = ctypes.POINTER(Blob)
crypt.CryptProtectData.argtypes = [blob_pointer, wintypes.LPCWSTR, blob_pointer, ctypes.c_void_p,
                                   ctypes.c_void_p, wintypes.DWORD, blob_pointer]
crypt.CryptUnprotectData.argtypes = [blob_pointer, ctypes.c_void_p, blob_pointer, ctypes.c_void_p,
                                     ctypes.c_void_p, wintypes.DWORD, blob_pointer]
for function in (crypt.CryptProtectData, crypt.CryptUnprotectData):
    function.restype = wintypes.BOOL
kernel.LocalFree.argtypes = [ctypes.c_void_p]
kernel.LocalFree.restype = ctypes.c_void_p


def _transform(data: bytes, protect: bool) -> bytes:
    memory = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(memory, ctypes.c_void_p))
    target = Blob()
    function = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    try:
        if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
            raise OSError('Windows 无法读取此 API Key。请在当前 Windows 用户下重新保存。')
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.memset(memory, 0, ctypes.sizeof(memory))
        if target.data:
            ctypes.memset(target.data, 0, target.size)
            kernel.LocalFree(target.data)


def seal(secret: str) -> str:
    return base64.b64encode(_transform(secret.encode('utf-8'), protect=True)).decode('ascii')


def unseal(ciphertext: str) -> str:
    return _transform(base64.b64decode(ciphertext, validate=True), protect=False).decode('utf-8')


if __name__ == '__main__':
    # The Orca launch hook passes ciphertext on stdin and consumes this private stdout pipe.
    try:
        sys.stdout.write(unseal(json.load(sys.stdin)['ciphertext']))
    except (KeyError, ValueError, OSError):
        sys.exit(1)

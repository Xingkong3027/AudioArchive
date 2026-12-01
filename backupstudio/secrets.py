"""Protect optional proxy credentials with Windows user-bound DPAPI."""
import base64
import os


def crypt(value, decrypt=False):
    if os.name != 'nt':
        return value
    import ctypes
    from ctypes import wintypes
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    raw = base64.b64decode(value[6:]) if decrypt else value.encode('utf-8')
    memory = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
    source, target = Blob(len(raw), memory), Blob()
    crypto = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    method = crypto.CryptUnprotectData if decrypt else crypto.CryptProtectData
    method.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    method.restype = wintypes.BOOL
    if not method(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        result = ctypes.string_at(target.data, target.size)
        return result.decode('utf-8') if decrypt else 'dpapi:' + base64.b64encode(result).decode('ascii')
    finally:
        kernel.LocalFree(target.data)


def protect(value):
    return crypt(value) if value else ''


def unprotect(value):
    if value.startswith('dpapi:'):
        try:
            return crypt(value, decrypt=True) if os.name == 'nt' else ''
        except (OSError, ValueError, UnicodeError):
            return ''
    return value

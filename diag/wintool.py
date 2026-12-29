"""purge: 파일 캐시 비우기(갓 켠 PC 흉내) / deadq: Q: 를 응답 없는 네트워크 주소로 연결"""
import ctypes
import sys
from ctypes import wintypes as W


def purge():
    k, a, n = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("ntdll")

    class LA(ctypes.Structure):
        _fields_ = [("n", W.DWORD), ("lo", W.DWORD), ("hi", W.LONG), ("attr", W.DWORD)]

    class LUID(ctypes.Structure):
        _fields_ = [("lo", W.DWORD), ("hi", W.LONG)]
    k.GetCurrentProcess.restype = W.HANDLE
    tok = W.HANDLE()
    a.OpenProcessToken(W.HANDLE(k.GetCurrentProcess()), 0x28, ctypes.byref(tok))
    for name in ("SeProfileSingleProcessPrivilege", "SeIncreaseQuotaPrivilege"):
        u = LUID()
        a.LookupPrivilegeValueW(None, name, ctypes.byref(u))
        tp = LA(1, u.lo, u.hi, 2)
        a.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
    for c in (2, 3, 4):                 # 작업 집합 비우기, 수정 목록 내려쓰기, 대기 목록 비우기
        v = ctypes.c_int(c)
        r = n.NtSetSystemInformation(80, ctypes.byref(v), 4)
        print("purge", c, hex(r & 0xFFFFFFFF), flush=True)


def deadq():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    print("deadq", k.DefineDosDeviceW(1, "Q:", r"\Device\Mup\10.255.255.1\share"), ctypes.get_last_error(), flush=True)


for x in sys.argv[1:]:
    globals()[x]()

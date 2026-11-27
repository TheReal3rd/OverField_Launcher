#!/usr/bin/env python3
"""Inject redir_connect.dll into a Windows process (CreateRemoteThread + LoadLibraryW)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
from pathlib import Path

if sys.platform != "win32":
    raise SystemExit("win_inject is Windows-only")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_ALL_ACCESS = 0x1F0FFF
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
MEM_RELEASE = 0x8000
PAGE_READWRITE = 0x04
INFINITE = 0xFFFFFFFF

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.VirtualAllocEx.argtypes = [
    wt.HANDLE,
    wt.LPVOID,
    ctypes.c_size_t,
    wt.DWORD,
    wt.DWORD,
]
kernel32.VirtualAllocEx.restype = wt.LPVOID
kernel32.WriteProcessMemory.argtypes = [
    wt.HANDLE,
    wt.LPVOID,
    wt.LPCVOID,
    ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.WriteProcessMemory.restype = wt.BOOL
kernel32.CreateRemoteThread.argtypes = [
    wt.HANDLE,
    wt.LPVOID,
    ctypes.c_size_t,
    wt.LPVOID,
    wt.LPVOID,
    wt.DWORD,
    wt.LPDWORD,
]
kernel32.CreateRemoteThread.restype = wt.HANDLE
kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.VirtualFreeEx.argtypes = [wt.HANDLE, wt.LPVOID, ctypes.c_size_t, wt.DWORD]
kernel32.VirtualFreeEx.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.CloseHandle.restype = wt.BOOL
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE
kernel32.GetProcAddress.argtypes = [wt.HMODULE, wt.LPCSTR]
kernel32.GetProcAddress.restype = wt.LPVOID


def inject_dll(pid: int, dll_path: str | Path) -> None:
    dll = str(Path(dll_path).resolve())
    h_process = kernel32.OpenProcess(PROCESS_ALL_ACCESS, False, int(pid))
    if not h_process:
        raise OSError(f"OpenProcess({pid}) failed: {ctypes.get_last_error()}")

    try:
        path_bytes = (dll + "\0").encode("utf-16le")
        remote = kernel32.VirtualAllocEx(
            h_process, None, len(path_bytes), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE
        )
        if not remote:
            raise OSError(f"VirtualAllocEx failed: {ctypes.get_last_error()}")
        written = ctypes.c_size_t(0)
        if not kernel32.WriteProcessMemory(
            h_process, remote, path_bytes, len(path_bytes), ctypes.byref(written)
        ):
            raise OSError(f"WriteProcessMemory failed: {ctypes.get_last_error()}")

        h_k32 = kernel32.GetModuleHandleW("kernel32.dll")
        load_library = kernel32.GetProcAddress(h_k32, b"LoadLibraryW")
        if not load_library:
            raise OSError("GetProcAddress(LoadLibraryW) failed")

        thread_id = wt.DWORD(0)
        h_thread = kernel32.CreateRemoteThread(
            h_process, None, 0, load_library, remote, 0, ctypes.byref(thread_id)
        )
        if not h_thread:
            raise OSError(f"CreateRemoteThread failed: {ctypes.get_last_error()}")
        try:
            kernel32.WaitForSingleObject(h_thread, INFINITE)
        finally:
            kernel32.CloseHandle(h_thread)
        kernel32.VirtualFreeEx(h_process, remote, 0, MEM_RELEASE)
    finally:
        kernel32.CloseHandle(h_process)


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("pid", type=int)
    ap.add_argument("dll")
    args = ap.parse_args()
    inject_dll(args.pid, args.dll)
    print(f"injected {args.dll} into pid {args.pid}")


if __name__ == "__main__":
    main()

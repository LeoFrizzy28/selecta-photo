"""Job Object di Windows per il processo figlio dei RAW (Fase 12).

Su Windows non esistono `PR_SET_PDEATHSIG` né `RLIMIT_AS`: il padre mette il figlio in un Job
Object con
- `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`: quando l'ultimo handle del job si chiude (anche perché
  il server è stato ucciso) il sistema termina il figlio;
- `JOB_OBJECT_LIMIT_PROCESS_MEMORY` = `[raw] max_child_mb`: oltre il limite le allocazioni del
  figlio falliscono (LibRaw risponde «memoria insufficiente», la foto risulta «too large»);
- `JOB_OBJECT_LIMIT_ACTIVE_PROCESS` = 1: il figlio non può avviare altri processi;
- `JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION`: niente finestra di errore che lo tenga in vita.

L'handle del job non è ereditabile e resta solo al padre. Se qualcosa fallisce (per esempio un
job padre che non permette job annidati) `assign` restituisce None: restano il thread di guardia
del figlio, il tempo massimo del padre e la stima della memoria prima dello sviluppo.
Solo ctypes della libreria standard: nessuna dipendenza.
"""

from __future__ import annotations

import ctypes
import sys

JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
PROCESS_TERMINATE = 0x0001
PROCESS_SET_QUOTA = 0x0100


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_uint64)
        for name in (
            "ReadOperationCount",
            "WriteOperationCount",
            "OtherOperationCount",
            "ReadTransferCount",
            "WriteTransferCount",
            "OtherTransferCount",
        )
    ]


class ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def limits_for(max_memory_bytes: int) -> ExtendedLimits:
    """Struttura dei limiti (separata per poterla provare anche fuori da Windows)."""
    info = ExtendedLimits()
    flags = (
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
        | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
    )
    info.BasicLimitInformation.ActiveProcessLimit = 1
    if max_memory_bytes > 0:
        flags |= JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info.ProcessMemoryLimit = max_memory_bytes
    info.BasicLimitInformation.LimitFlags = flags
    return info


def _kernel32():
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    return k


def assign(pid: int, max_memory_bytes: int) -> int | None:
    """Crea il job con i limiti e ci mette il processo `pid`. Handle del job, o None."""
    if sys.platform != "win32":
        return None
    try:
        k = _kernel32()
    except (OSError, AttributeError):
        return None
    job = k.CreateJobObjectW(None, None)  # sicurezza predefinita: handle non ereditabile
    if not job:
        return None
    ok = False
    try:
        info = limits_for(max_memory_bytes)
        if not k.SetInformationJobObject(
            job,
            JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
            ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            return None
        proc = k.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not proc:
            return None
        try:
            ok = bool(k.AssignProcessToJobObject(job, proc))
        finally:
            k.CloseHandle(proc)
        return job if ok else None
    finally:
        if not ok:
            k.CloseHandle(job)


def close(job: int | None) -> None:
    """Chiude l'handle del job: un figlio ancora vivo viene terminato dal sistema."""
    if job is None or sys.platform != "win32":
        return
    try:
        _kernel32().CloseHandle(job)
    except OSError:
        pass

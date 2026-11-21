"""OS worker containment. Commit/address-space limits are not RSS ceilings."""

import os
import signal


def resident_bytes(pid=None):
    pid = os.getpid() if pid is None else pid
    if os.name == "nt":
        import ctypes as c
        from ctypes import wintypes as w
        kernel, psapi = c.WinDLL("kernel32",use_last_error=True), c.WinDLL("psapi",use_last_error=True)
        kernel.OpenProcess.argtypes = (w.DWORD,w.BOOL,w.DWORD); kernel.OpenProcess.restype = w.HANDLE
        kernel.CloseHandle.argtypes = (w.HANDLE,)
        class Counters(c.Structure):
            _fields_ = [("cb",w.DWORD),("faults",w.DWORD)]+[(k,c.c_size_t) for k in
                ("peak","working","peak_paged","paged","peak_nonpaged","nonpaged","pagefile","peak_pagefile")]
        psapi.GetProcessMemoryInfo.argtypes = (w.HANDLE,c.POINTER(Counters),w.DWORD)
        handle = kernel.OpenProcess(0x1010,False,pid)
        if not handle: return None
        try:
            info = Counters(); info.cb = c.sizeof(info)
            return int(info.working) if psapi.GetProcessMemoryInfo(handle,c.byref(info),info.cb) else None
        finally: kernel.CloseHandle(handle)
    try:
        from pathlib import Path
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"): return int(line.split()[1])*1024
    except (OSError,ValueError): pass
    return None


class WindowsJob:
    def __init__(self, memory_bytes):
        import ctypes as c
        from ctypes import wintypes as w
        self.c,self.w = c,w
        self.kernel = k = c.WinDLL("kernel32",use_last_error=True)
        class Basic(c.Structure):
            _fields_ = [("process_time",c.c_longlong),("job_time",c.c_longlong),("flags",w.DWORD),
                ("min_ws",c.c_size_t),("max_ws",c.c_size_t),("active",w.DWORD),
                ("affinity",c.c_size_t),("priority",w.DWORD),("scheduling",w.DWORD)]
        class IO(c.Structure):
            _fields_ = [(str(i),c.c_ulonglong) for i in range(6)]
        class Extended(c.Structure):
            _fields_ = [("basic",Basic),("io",IO),("process_memory",c.c_size_t),
                ("job_memory",c.c_size_t),("peak_process",c.c_size_t),("peak_job",c.c_size_t)]
        class Pids(c.Structure):
            _fields_ = [("assigned",w.DWORD),("count",w.DWORD),("pids",c.c_size_t*16)]
        self.Extended,self.Pids = Extended,Pids
        k.CreateJobObjectW.argtypes = (c.c_void_p,w.LPCWSTR); k.CreateJobObjectW.restype = w.HANDLE
        k.SetInformationJobObject.argtypes = (w.HANDLE,c.c_int,c.c_void_p,w.DWORD)
        k.QueryInformationJobObject.argtypes = (w.HANDLE,c.c_int,c.c_void_p,w.DWORD,c.c_void_p)
        k.AssignProcessToJobObject.argtypes = (w.HANDLE,w.HANDLE)
        k.TerminateJobObject.argtypes = (w.HANDLE,w.UINT)
        k.CloseHandle.argtypes = (w.HANDLE,)
        self.handle = k.CreateJobObjectW(None,None)
        if not self.handle: raise c.WinError(c.get_last_error())
        try: self.tighten(memory_bytes)
        except BaseException:
            self.close(); raise

    def tighten(self, memory_bytes):
        info = self.Extended()
        info.basic.flags = 0x2000 | 0x100 | 0x200 | 0x8
        info.basic.active = 16
        info.process_memory = info.job_memory = memory_bytes
        if not self.kernel.SetInformationJobObject(self.handle,9,self.c.byref(info),self.c.sizeof(info)):
            raise self.c.WinError(self.c.get_last_error())

    def assign(self, process):
        if not self.kernel.AssignProcessToJobObject(self.handle,int(process._handle)):
            raise self.c.WinError(self.c.get_last_error())

    def pids(self):
        data = self.Pids()
        if not self.kernel.QueryInformationJobObject(self.handle,3,self.c.byref(data),self.c.sizeof(data),None): return ()
        return tuple(data.pids[:data.count])

    def peak_commit(self):
        info = self.Extended()
        if self.kernel.QueryInformationJobObject(self.handle,9,self.c.byref(info),self.c.sizeof(info),None):
            return int(info.peak_job)
        return None

    def terminate(self): self.kernel.TerminateJobObject(self.handle,3)

    def close(self):
        if self.handle:
            self.kernel.CloseHandle(self.handle); self.handle = None


def set_posix_memory(memory_bytes):
    if os.name != "nt":
        import resource
        _,hard = resource.getrlimit(resource.RLIMIT_AS)
        limit = memory_bytes if hard == resource.RLIM_INFINITY else min(memory_bytes,hard)
        resource.setrlimit(resource.RLIMIT_AS,(limit,limit))


def terminate_tree(process, job=None):
    if job is not None: job.terminate()
    elif os.name != "nt":
        try: os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError: pass
    elif process.poll() is None: process.kill()


def posix_tree_pids(root):
    """Linux /proc children; other POSIX hosts expose worker-only RSS here."""
    from pathlib import Path
    found, todo = [], [root]
    while todo and len(found)<64:
        pid = todo.pop()
        if pid in found: continue
        found.append(pid)
        try: todo.extend(int(x) for x in Path(f"/proc/{pid}/task/{pid}/children").read_text().split())
        except OSError: pass
    return found

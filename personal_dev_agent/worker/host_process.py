"""Cancellable trusted host commands; generated code never uses this module."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time


class HostCommandError(ValueError):
    pass


class HostCommandStopped(HostCommandError):
    pass


class WindowsProcess:
    """Assign the child at creation to a kill-on-close Windows Job Object."""
    def __init__(self, args, *, cwd, env):
        import ctypes as c
        from ctypes import wintypes as w
        import msvcrt

        class SECURITY(c.Structure):
            _fields_ = [("length", w.DWORD), ("descriptor", w.LPVOID), ("inherit", w.BOOL)]
        class STARTUP(c.Structure):
            _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
                        *[(name, w.DWORD) for name in ("x", "y", "cx", "cy", "charsx", "charsy", "fill", "flags")],
                        ("show", w.WORD), ("reserved_size", w.WORD), ("reserved_bytes", c.POINTER(c.c_byte)),
                        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]
        class STARTUP_EX(c.Structure):
            _fields_ = [("startup", STARTUP), ("attributes", w.LPVOID)]
        class PROCESS(c.Structure):
            _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]
        class BASIC_LIMIT(c.Structure):
            _fields_ = [("process_time", c.c_longlong), ("job_time", c.c_longlong), ("flags", w.DWORD),
                        ("min_working", c.c_size_t), ("max_working", c.c_size_t), ("active", w.DWORD),
                        ("affinity", c.c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD)]
        class IO_COUNTERS(c.Structure):
            _fields_ = [(name, c.c_ulonglong) for name in ("read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes")]
        class EXTENDED_LIMIT(c.Structure):
            _fields_ = [("basic", BASIC_LIMIT), ("io", IO_COUNTERS), ("process_memory", c.c_size_t),
                        ("job_memory", c.c_size_t), ("peak_process_memory", c.c_size_t), ("peak_job_memory", c.c_size_t)]

        kernel = c.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.argtypes = (w.LPVOID, w.LPCWSTR)
        kernel.CreateJobObjectW.restype = w.HANDLE
        kernel.SetInformationJobObject.argtypes = (w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
        kernel.CreatePipe.argtypes = (c.POINTER(w.HANDLE), c.POINTER(w.HANDLE), c.POINTER(SECURITY), w.DWORD)
        kernel.SetHandleInformation.argtypes = (w.HANDLE, w.DWORD, w.DWORD)
        kernel.InitializeProcThreadAttributeList.argtypes = (w.LPVOID, w.DWORD, w.DWORD, c.POINTER(c.c_size_t))
        kernel.UpdateProcThreadAttribute.argtypes = (w.LPVOID, w.DWORD, c.c_size_t, w.LPVOID, c.c_size_t, w.LPVOID, w.LPVOID)
        kernel.DeleteProcThreadAttributeList.argtypes = (w.LPVOID,)
        kernel.CreateProcessW.argtypes = (w.LPCWSTR, w.LPWSTR, w.LPVOID, w.LPVOID, w.BOOL, w.DWORD,
                                         w.LPVOID, w.LPCWSTR, c.POINTER(STARTUP_EX), c.POINTER(PROCESS))
        kernel.CloseHandle.argtypes = (w.HANDLE,)
        kernel.WaitForSingleObject.argtypes = (w.HANDLE, w.DWORD)
        kernel.GetExitCodeProcess.argtypes = (w.HANDLE, c.POINTER(w.DWORD))
        self._kernel, self._ctypes, self._w = kernel, c, w
        self._job = kernel.CreateJobObjectW(None, None)
        self._handle = None
        handles, streams = [], []
        attributes = None
        initialized = False
        try:
            limits = EXTENDED_LIMIT()
            limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not self._job or not kernel.SetInformationJobObject(self._job, 9, c.byref(limits), c.sizeof(limits)):
                raise HostCommandError("host_job_control_unavailable")
            security = SECURITY(c.sizeof(SECURITY), None, True)
            pipes = []
            for _ in range(3):
                read, write = w.HANDLE(), w.HANDLE()
                if not kernel.CreatePipe(c.byref(read), c.byref(write), c.byref(security), 0):
                    raise HostCommandError("host_pipe_unavailable")
                handles.extend((read.value, write.value))
                pipes.append((read.value, write.value))
            child_handles = (w.HANDLE * 3)(pipes[0][0], pipes[1][1], pipes[2][1])
            parent_handles = (pipes[0][1], pipes[1][0], pipes[2][0])
            for handle in parent_handles:
                if not kernel.SetHandleInformation(handle, 1, 0):
                    raise HostCommandError("host_handle_control_failed")
            size = c.c_size_t()
            kernel.InitializeProcThreadAttributeList(None, 2, 0, c.byref(size))
            storage = c.create_string_buffer(size.value)
            attributes = c.cast(storage, w.LPVOID)
            if not kernel.InitializeProcThreadAttributeList(attributes, 2, 0, c.byref(size)):
                raise HostCommandError("host_attribute_control_failed")
            initialized = True
            jobs = (w.HANDLE * 1)(self._job)
            if (not kernel.UpdateProcThreadAttribute(attributes, 0, 0x20002, child_handles, c.sizeof(child_handles), None, None)
                    or not kernel.UpdateProcThreadAttribute(attributes, 0, 0x2000D, jobs, c.sizeof(jobs), None, None)):
                raise HostCommandError("atomic_host_job_assignment_unavailable")
            startup = STARTUP_EX()
            startup.startup.cb = c.sizeof(STARTUP_EX)
            startup.startup.flags = 0x100  # STARTF_USESTDHANDLES
            startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = child_handles
            startup.attributes = attributes
            info = PROCESS()
            executable = shutil.which(args[0])
            if executable is None:
                raise HostCommandError("host_executable_unavailable")
            command = c.create_unicode_buffer(subprocess.list2cmdline([executable, *args[1:]]))
            environment = c.create_unicode_buffer("\0".join(f"{key}={value}" for key, value in sorted(env.items())) + "\0\0")
            if not kernel.CreateProcessW(executable, command, None, None, True, 0x80000 | 0x400 | 0x8000000,
                                          environment, str(cwd), c.byref(startup), c.byref(info)):
                raise HostCommandError("host_process_start_failed")
            self._handle, self.pid = info.process, info.pid
            kernel.CloseHandle(info.thread)
            for handle in child_handles:
                kernel.CloseHandle(handle)
                handles.remove(handle)
            for index, handle in enumerate(parent_handles):
                flags = os.O_BINARY | (os.O_WRONLY if index == 0 else os.O_RDONLY)
                fd = msvcrt.open_osfhandle(handle, flags)
                handles.remove(handle)
                streams.append(os.fdopen(fd, "wb" if index == 0 else "rb", buffering=0))
            self.stdin, self.stdout, self.stderr = streams
        except BaseException:
            self.kill()
            for stream in streams:
                stream.close()
            if self._handle:
                kernel.CloseHandle(self._handle)
                self._handle = None
            raise
        finally:
            if initialized:
                kernel.DeleteProcThreadAttributeList(attributes)
            for handle in handles:
                kernel.CloseHandle(handle)

    def poll(self):
        if self._kernel.WaitForSingleObject(self._handle, 0) == 258:
            return None
        code = self._w.DWORD()
        if not self._kernel.GetExitCodeProcess(self._handle, self._ctypes.byref(code)):
            raise HostCommandError("host_process_status_unconfirmed")
        return code.value

    @property
    def returncode(self):
        return self.poll()

    def wait(self, timeout=5):
        if self._kernel.WaitForSingleObject(self._handle, max(0, int(timeout * 1000))) == 258:
            raise HostCommandError("host_process_stop_unconfirmed")
        return self.poll()

    def kill(self):
        if self._job:
            self._kernel.CloseHandle(self._job)
            self._job = None

    def close(self):
        self.kill()
        if self._handle:
            self.wait()
            self._kernel.CloseHandle(self._handle)
            self._handle = None


class PosixProcess:
    def __init__(self, args, *, cwd, env):
        if not sys.platform.startswith("linux"):
            raise HostCommandError("host_process_guard_unavailable")
        read, self._watch = os.pipe()
        try:
            self.process = subprocess.Popen([sys.executable, "-I", str(Path(__file__).with_name("process_guard.py")), str(read), *args],
                cwd=cwd, env=env, pass_fds=(read,), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except BaseException:
            os.close(self._watch)
            raise
        finally:
            os.close(read)
        self.pid = self.process.pid
        self.stdin, self.stdout, self.stderr = self.process.stdin, self.process.stdout, self.process.stderr

    def poll(self):
        return self.process.poll()

    @property
    def returncode(self):
        return self.process.returncode

    def wait(self, timeout=5):
        return self.process.wait(timeout=timeout)

    def kill(self):
        if self._watch is not None:
            os.close(self._watch)
            self._watch = None

    def close(self):
        self.kill()
        self.wait()


def start_command(args, *, cwd, env):
    return (WindowsProcess if os.name == "nt" else PosixProcess)(args, cwd=cwd, env=env)


def run_command(args, *, cwd, env, input_data=None, timeout=20, cancel=None):
    if cancel is not None and cancel.is_set():
        raise HostCommandStopped("cancelled")
    process = start_command(args, cwd=cwd, env=env)
    output = [bytearray(), bytearray()]
    overflow = threading.Event()
    def drain(stream, index, limit):
        try:
            while chunk := stream.read(8192):
                remaining = limit - len(output[index])
                output[index].extend(chunk[:max(0, remaining)])
                if len(chunk) > remaining:
                    overflow.set()
        except (OSError, ValueError):
            pass
    def send():
        try:
            data = memoryview(input_data or b"")
            while data:
                written = process.stdin.write(data)
                data = data[written:]
        except (OSError, ValueError):
            pass
        finally:
            process.stdin.close()
    threads = [threading.Thread(target=drain, args=(process.stdout, 0, 2_097_152), daemon=True),
               threading.Thread(target=drain, args=(process.stderr, 1, 65536), daemon=True),
               threading.Thread(target=send, daemon=True)]
    try:
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + timeout
        while process.poll() is None:
            if cancel is not None and cancel.is_set():
                raise HostCommandStopped("cancelled")
            if time.monotonic() >= deadline:
                raise HostCommandStopped("timeout")
            if overflow.is_set():
                raise HostCommandError("host_output_limit")
            time.sleep(0.02)
        code = process.wait()
        process.kill()  # Kill descendants even when the direct child exited.
        for thread in threads:
            thread.join(timeout=5)
        if any(thread.is_alive() for thread in threads) or overflow.is_set():
            raise HostCommandError("host_output_incomplete")
        return subprocess.CompletedProcess(args, code, bytes(output[0]), bytes(output[1]))
    finally:
        process.close()
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=5)
        for stream in (process.stdin, process.stdout, process.stderr):
            stream.close()

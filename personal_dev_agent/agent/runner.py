"""Interruptible calls to trusted offline adapters, not an OS security sandbox."""
import multiprocessing
import pickle
import time

from personal_dev_agent.adapters.models.contract import ProviderError, call_model


class CallStopped(Exception):
    def __init__(self, reason):
        self.reason = reason


class CallFailed(Exception):
    def __init__(self, code):
        self.code = code


def _worker(connection, objects):
    try:
        provider, connector = pickle.loads(objects)
        while True:
            operation, payload = connection.recv()
            try:
                if operation == "model":
                    result = call_model(provider, payload)
                elif operation == "tool":
                    name, arguments = payload
                    result = connector.execute(name, arguments)
                else:
                    raise ValueError
                response = ("result", result)
            except ProviderError as error:
                response = ("error", error.code)
            except TimeoutError:
                response = ("error", "timeout")
            except Exception:
                response = ("error", "tool_error" if operation == "tool" else "unavailable")
            try:
                encoded = pickle.dumps(response)
                if len(encoded) > 1_048_576:
                    encoded = pickle.dumps(("error", "invalid_response"))
            except Exception:
                encoded = pickle.dumps(("error", "invalid_response"))
            connection.send_bytes(encoded)
    except Exception:
        # Dependency loading/pipe failures must not print raw child exceptions.
        pass
    finally:
        connection.close()


class OfflineRunner:
    """A persistent spawned child preserves adapter state between calls.

    Only application-controlled Python objects cross this pipe. This process may
    inherit host environment state; never run generated code/live connectors here.
    T12 provides the separate credential-free security boundary.
    """

    def __init__(self, provider, connector, deadline, cancel):
        self.deadline = deadline
        self.cancel = cancel
        # Reject non-picklable dependencies before starting a partially initialized
        # child (notably unittest mocks on Windows).
        try:
            objects = pickle.dumps((provider, connector))
        except Exception:
            raise CallFailed("unavailable") from None
        context = multiprocessing.get_context("spawn")
        self.connection, child = context.Pipe()
        self.process = context.Process(target=_worker, args=(child, objects), daemon=True)
        try:
            self.process.start()
        except Exception:
            self.connection.close()
            if self.process.pid is not None:
                self.close()
            raise CallFailed("unavailable") from None
        finally:
            child.close()

    def check(self):
        if self.cancel is not None and self.cancel.is_set():
            raise CallStopped("cancelled")
        if time.monotonic() >= self.deadline:
            raise CallStopped("timeout")

    def invoke(self, operation, payload, timeout):
        self.check()
        call_deadline = min(self.deadline, time.monotonic() + timeout)
        try:
            self.connection.send((operation, payload))
            while True:
                self.check()
                remaining = call_deadline - time.monotonic()
                if remaining <= 0:
                    raise CallStopped("timeout")
                if self.connection.poll(min(0.02, remaining)):
                    self.check()
                    if time.monotonic() >= call_deadline:
                        raise CallStopped("timeout")
                    kind, value = pickle.loads(self.connection.recv_bytes(1_048_576))
                    if kind == "error":
                        raise CallFailed(value)
                    if kind != "result":
                        raise CallFailed("invalid_response")
                    return value
                if not self.process.is_alive():
                    raise CallFailed("unavailable")
        except (EOFError, OSError, ValueError, pickle.PickleError):
            raise CallFailed("unavailable") from None

    def close(self):
        self.connection.close()
        if self.process.is_alive():
            self.process.terminate()
        self.process.join(timeout=1)
        if self.process.is_alive():
            self.process.kill()
            self.process.join(timeout=1)

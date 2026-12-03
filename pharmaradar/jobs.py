"""Ordered jobs with cooperative cancellation and an atomic publication point."""

from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from uuid import uuid4
import json

from .packages import Problem


class Cancelled(Exception):
    pass


class Job:
    def __init__(self):
        self.lock = Lock()
        self.committed = False
        self.state = dict(id=uuid4().hex, status="queued", progress="Ожидание", result=None, error=None)

    def snapshot(self):
        with self.lock:
            return self.state.copy()

    def preview(self, title, value):
        with self.lock:
            if self.state["status"] == "cancelled":
                raise Cancelled
            self.state["partial"] = {**self.state.get("partial", {}), title: value}

    def progress(self, stage):
        with self.lock:
            if self.state["status"] == "cancelled":
                raise Cancelled
            self.state.update(status="running", progress=stage)

    def commit(self, action):
        with self.lock:
            if self.state["status"] == "cancelled":
                raise Cancelled
            action()
            self.committed = True

    def cancel(self):
        with self.lock:
            if not self.committed and self.state["status"] in ("running", "queued"):
                self.state.update(status="cancelled", progress="Отменено")
        return self.snapshot()

    def run(self, action, cleanup):
        try:
            self.progress("Подготовка")
            result = action(self)
            json.dumps(result, allow_nan=False)
            with self.lock:
                if self.state["status"] != "cancelled":
                    self.state.pop("partial",None)
                    self.state.update(status="done", progress="Готово", result=result)
        except Cancelled:
            pass
        except Exception as exc:
            from .network import reason,SourceError
            message = (
                str(exc)
                if isinstance(exc, (Problem,SourceError))
                else self.state["progress"]+" · "+reason(exc)+". Проверь доступность источника и повтори запрос."
            )
            with self.lock:
                if self.state["status"] != "cancelled":
                    self.state.update(status="failed", error=message)
        finally:
            if cleanup:
                cleanup()


class Queue:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.jobs = {}
        self.lock = Lock()

    def submit(self, action, cleanup=None):
        with self.lock:
            if len(self.jobs) >= 24:
                for ident, (job, future) in list(self.jobs.items()):
                    if future.done():
                        del self.jobs[ident]
                        break
                else:
                    raise Problem("Очередь заполнена. Дождись окончания текущего задания.")
            job = Job()
            self.jobs[job.state["id"]] = (job, self.pool.submit(job.run, action, cleanup))
        return job.snapshot()

    def get(self, ident):
        return self.jobs[ident][0]

    def close(self):
        for job, _ in self.jobs.values():
            job.cancel()
        self.pool.shutdown(wait=False)

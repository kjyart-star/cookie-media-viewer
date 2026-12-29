"""파일을 읽는 작업용 스레드 풀: QThreadPool 대신 데몬 스레드를 쓴다.

QThreadPool 은 없어질 때 도는 작업을 끝까지 기다린다. 그동안 GIL 을 놓지 않아 파이썬 작업과 서로 기다리며 멈추고,
응답 없는 네트워크 폴더를 읽는 중이면 창 닫기·앱 종료가 끝나지 않는다. 여기의 스레드는 종료를 막지 않고,
풀이 없어질 때 아무것도 기다리지 않는다. 쓰는 메서드 이름은 QThreadPool 과 같다."""
import sys
import threading
from collections import deque


class DaemonPool:
    def __init__(self, threads: int):
        self._max = threads
        self._jobs: deque = deque()      # 아직 시작하지 않은 QRunnable
        self._running = 0
        self._cond = threading.Condition()

    def maxThreadCount(self) -> int:
        return self._max

    def setMaxThreadCount(self, n: int):
        self._max = n

    def activeThreadCount(self) -> int:
        return self._running

    def start(self, job):
        with self._cond:
            self._jobs.append(job)
            if self._running >= self._max:
                return
            self._running += 1
        threading.Thread(target=self._work, name="oneview-pool", daemon=True).start()

    def clear(self):
        with self._cond:
            self._jobs.clear()
            self._cond.notify_all()

    def waitForDone(self, ms: int) -> bool:
        """길어도 ms 만 기다린다. 다 끝났으면 True."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._running and not self._jobs, ms / 1000)

    def _work(self):
        while True:
            with self._cond:
                if not self._jobs:
                    self._running -= 1
                    self._cond.notify_all()
                    return
                job = self._jobs.popleft()
            try:
                job.run()
            except Exception:      # noqa: BLE001 — 한 작업의 오류로 자리가 줄지 않게
                sys.excepthook(*sys.exc_info())
            job = None

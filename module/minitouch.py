"""复用 MuMu 实例上已有的 Minitouch 进程发送触控。"""

import re
import subprocess
import threading
import time
from contextlib import contextmanager, suppress
from queue import Empty, SimpleQueue

from module import humanize
from module.task_execution import check_stopped


VIEWPORT = re.compile(
    rb"DisplayViewport\{[^\n]*valid=true, isActive=true, displayId=0, "
    rb"[^\n]*?orientation=([0-3]), logicalFrame=Rect\(0, 0 - (\d+), (\d+)\)"
)


@contextmanager
def touch_session(adb_path, adb_port):
    """预热设备触控会话，无法启动时返回 None。"""
    check_stopped()
    command = "dumpsys display | grep 'DisplayViewport{'; exec /data/local/tmp/minitouch -i"
    try:
        process = subprocess.Popen(
            [adb_path, "-s", adb_port, "shell", "-T", command],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        yield None
        return

    handshake = SimpleQueue()

    def read_handshake():
        viewport = None
        version = None
        ranges = None
        try:
            for line in process.stdout:
                match = VIEWPORT.search(line)
                if match:
                    viewport = tuple(map(int, match.groups()))
                elif line.startswith(b"v "):
                    version = line.strip()
                elif line.startswith(b"^ "):
                    ranges = line.split()[1:]
                elif line.startswith(b"$ ") and version == b"v 1" and viewport and ranges:
                    contacts, max_x, max_y, pressure = map(int, ranges)
                    if contacts > 0 and min(max_x, max_y) > 0 and pressure >= 0 and min(viewport[1:]) > 1:
                        handshake.put((*viewport, max_x, max_y, min(pressure, 50)))
                    else:
                        handshake.put(None)
        except (OSError, ValueError):
            pass
        finally:
            handshake.put(None)

    def wait_for_handshake():
        deadline = time.monotonic() + 3
        while (remaining := deadline - time.monotonic()) > 0:
            check_stopped()
            try:
                return handshake.get(timeout=min(remaining, .05))
            except Empty:
                continue
        return None

    reader = threading.Thread(target=read_handshake, daemon=True)
    reader.start()
    try:
        ready = wait_for_handshake()
        if ready is None:
            yield None
            return
        yield TouchInput(process, *ready)
    finally:
        with suppress(OSError):
            process.stdin.close()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        reader.join()
        process.stdout.close()


class TouchInput:
    def __init__(self, process, orientation, width, height, max_x, max_y, pressure):
        self.process = process
        self.orientation = orientation
        self.width = width
        self.height = height
        self.max_x = max_x
        self.max_y = max_y
        self.pressure = pressure
        self.write_failed = False

    @property
    def alive(self):
        return not self.write_failed and self.process.poll() is None

    def _contains(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    def _coords(self, x, y):
        x, y = x / (self.width - 1), y / (self.height - 1)
        if self.orientation == 1:
            x, y = 1 - y, x
        elif self.orientation == 2:
            x, y = 1 - x, 1 - y
        elif self.orientation == 3:
            x, y = y, 1 - x
        return round(x * self.max_x), round(y * self.max_y)

    def _point(self, command, x, y):
        raw_x, raw_y = self._coords(x, y)
        return f"{command} 0 {raw_x} {raw_y} {self.pressure}\nc\n"

    def _send(self, commands):
        check_stopped()
        if not self.alive:
            return None
        try:
            self.process.stdin.write(commands.encode("ascii"))
            self.process.stdin.flush()
        except OSError:
            self.write_failed = True
            return False  # 写入可能已部分成功，不能直接重发。
        return True

    def tap(self, x, y):
        if not self._contains(x, y):
            return None
        hold_ms = humanize.tap_hold_ms()
        hold = f"w {hold_ms}\n" if hold_ms > 0 else ""
        result = self._send(self._point("d", x, y) + hold + "u 0\nc\n")
        if result and hold_ms > 0:
            # 与 swipe 一致：等触点抬起后再返回，避免后续截图早于点击完成。
            time.sleep(hold_ms / 1000)
        return result

    def swipe(self, x1, y1, x2, y2, duration_ms):
        if not self._contains(x1, y1) or not self._contains(x2, y2):
            return None
        commands = [self._point("d", x1, y1)]
        steps = max(1, duration_ms // 16)
        previous = 0
        for step in range(1, steps + 1):
            fraction = step / steps
            elapsed = round(duration_ms * fraction)
            commands.append(f"w {elapsed - previous}\n")
            commands.append(self._point("m", x1 + (x2 - x1) * fraction, y1 + (y2 - y1) * fraction))
            previous = elapsed
        commands.append("u 0\nc\n")
        result = self._send("".join(commands))
        if result:
            time.sleep(duration_ms / 1000)
        return result

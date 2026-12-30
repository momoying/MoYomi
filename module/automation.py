import ctypes
import importlib.util
import math
import os
import subprocess
import tempfile
import time
import threading
from contextlib import ExitStack, contextmanager, suppress
from contextvars import ContextVar
from ctypes import c_int, c_uint, c_wchar_p, c_char_p, POINTER, c_ubyte
from pathlib import Path
from queue import Empty, SimpleQueue

import cv2
import numpy as np

from module import minitouch
from module.game_restart import GameSession
from module.mumu import discover_running_mumu_instances, resolve_mumu_manager_path
from module.task_execution import ScreenshotUnavailable, check_stopped, in_task_call, record_frame

_NATIVE_OUTPUT_LOCK = threading.RLock()
_TOUCH_RUN = ContextVar("touch_run", default=None)


@contextmanager
def _suppress_native_output():
    with _NATIVE_OUTPUT_LOCK, _suppress_native_output_unlocked():
        yield


@contextmanager
def _suppress_native_output_unlocked():
    if os.name != "nt":
        yield
        return

    import sys

    sys.stdout.flush()
    sys.stderr.flush()

    saved_stdout_fd = os.dup(1)
    saved_stderr_fd = os.dup(2)
    null_fd = os.open(os.devnull, os.O_WRONLY)

    kernel32 = None
    saved_stdout_handle = None
    saved_stderr_handle = None

    try:
        os.dup2(null_fd, 1)
        os.dup2(null_fd, 2)

        # 部分 native DLL 可能绕过 CRT 直接写 Windows 标准句柄，这里也一起重定向。
        try:
            import msvcrt

            kernel32 = ctypes.windll.kernel32
            saved_stdout_handle = kernel32.GetStdHandle(-11)
            saved_stderr_handle = kernel32.GetStdHandle(-12)
            null_handle = msvcrt.get_osfhandle(null_fd)
            kernel32.SetStdHandle(-11, null_handle)
            kernel32.SetStdHandle(-12, null_handle)
        except Exception:
            kernel32 = None

        yield

    finally:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass

        if kernel32 is not None:
            try:
                kernel32.SetStdHandle(-11, saved_stdout_handle)
                kernel32.SetStdHandle(-12, saved_stderr_handle)
            except Exception:
                pass

        try:
            os.dup2(saved_stdout_fd, 1)
            os.dup2(saved_stderr_fd, 2)
        finally:
            os.close(saved_stdout_fd)
            os.close(saved_stderr_fd)
            os.close(null_fd)


def load_config():
    config_data = {
        "adb_path": r"D:\Program Files\Netease\MuMu\nx_main\adb.exe",
        "adb_port": "127.0.0.1:16416",  # 16384 16416
        "screenshot_speed": 0.5,

        # MuMu 快速截图配置
        # mumu_path 是 MuMu 安装根目录，不是 adb.exe 所在目录
        "mumu_path": r"D:\Program Files\Netease\MuMu",
        "mumu_index": "auto",
        # auto: 优先 MuMu IPC，失败回退 ADB；adb: 只用 ADB；mumu: 只用 MuMu IPC
        "screenshot_method": "mumu",
    }

    try:
        with open("cfg.txt", "r", encoding="utf-8") as f:
            for line in f:
                if "=" not in line:
                    continue

                key, val = line.strip().split("=", 1)
                key = key.strip()
                val = val.strip()

                if key == "adb_port":
                    config_data["adb_port"] = val
                elif key == "adb_path":
                    config_data["adb_path"] = val
                elif key == "screenshot_speed":
                    config_data["screenshot_speed"] = float(val)
                elif key == "mumu_path":
                    config_data["mumu_path"] = val
                elif key == "mumu_index":
                    config_data["mumu_index"] = val
                elif key == "screenshot_method":
                    config_data["screenshot_method"] = val.lower()
    except Exception:
        pass

    return config_data


config = load_config()
adb_path = config["adb_path"]
adb_port = config["adb_port"]
screenshot_speed = config["screenshot_speed"]
_adb_connected_key = None
_game_session = None


def _invalidate_adb_connection():
    """清除连接缓存；下一次使用时必须重新执行 adb connect。"""
    global _adb_connected_key
    _adb_connected_key = None


def connect_to_mumu(force=False, *, command_timeout=8, connect_timeout=None, attempts=3):
    """连接当前 MuMu ADB；同一目标成功连接后直接复用。

    各任务仍可独立调用本函数，方便单文件运行。中控模式下所有任务共享
    本模块，因此重复调用不会再创建 ``adb connect`` / ``get-state``
    子进程。ADB 输入或截图真正失败时会清除缓存并强制重连。
    """
    global _adb_connected_key
    connection_key = (str(adb_path), str(adb_port))
    if not force and _adb_connected_key == connection_key:
        return True
    _invalidate_adb_connection()
    run_options = {
        "capture_output": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": command_timeout,
        "creationflags": subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    }
    connect_options = run_options | {"timeout": command_timeout if connect_timeout is None else connect_timeout}
    last_error = "设备未就绪"
    offline_reset = False
    for attempt in range(attempts):
        if attempt:
            time.sleep(0.5)
        try:
            result = subprocess.run([adb_path, "connect", adb_port], **connect_options)
            connect_message = (result.stderr or result.stdout).strip()
            if result.returncode != 0:
                last_error = f"connect：{connect_message or result.returncode}"
                continue
            # connect 可能返回 already connected，但设备实际仍是 offline。
            state = subprocess.run(
                [adb_path, "-s", adb_port, "get-state"], **run_options
            )
            if state.returncode == 0 and state.stdout.strip() == "device":
                _adb_connected_key = connection_key
                return True
            state_message = (state.stderr or state.stdout).strip()
            last_error = f"connect：{connect_message}；get-state：{state_message or state.returncode}"
            if "unauthorized" in state_message.lower():
                break
            if "offline" in state_message.lower() and not offline_reset:
                offline_reset = True
                print(f"MuMu ADB 设备离线，断开并重连当前实例：{adb_port}")
                subprocess.run([adb_path, "disconnect", adb_port], **run_options)
        except (OSError, subprocess.SubprocessError) as exc:
            last_error = str(exc)
    print(f"连接 MuMu ADB 失败（{adb_path}，{adb_port}）：{last_error}")
    return False


def _infer_mumu_index(address: str) -> int:
    """
    从 MuMu ADB 地址推断多开编号。
    常见：
      127.0.0.1:16384 -> 0
      127.0.0.1:16416 -> 1
      emulator-5554    -> 0
      emulator-5556    -> 1
      127.0.0.1:5555  -> 0
      127.0.0.1:5557  -> 1
    """
    try:
        if address.startswith("emulator-"):
            port = int(address.split("-", 1)[1])
            if port >= 5554 and (port - 5554) % 2 == 0:
                return (port - 5554) // 2
            return 0

        port = int(address.rsplit(":", 1)[1])

        if port >= 16384:
            # MuMu 新版端口映射，参考 MAA 的推导逻辑
            k = (port - 16384) // 4
            return ((k & 7) << 5) | (k >> 3)

        if port == 7555:
            return 0

        if port >= 5555:
            return (port - 5555) // 2

    except Exception:
        pass

    return 0


def _get_mumu_index() -> int:
    """
    获取 MuMu 实例编号：
      - mumu_index=auto 时，根据 adb_port 自动推断
      - mumu_index=0/1/2... 时，使用手动指定值
    """
    value = str(config.get("mumu_index", "auto")).strip().lower()

    if value not in {"", "auto", "none", "null"}:
        try:
            return int(value)
        except ValueError:
            print(f"mumu_index 配置无效：{value}，改用 adb_port 自动推断")

    return _infer_mumu_index(adb_port)


class _MuMuIpcCapture:
    """
    MuMu external_renderer_ipc.dll 快速截图封装。
    失败时抛异常，由 take_screenshot() 决定是否回退 ADB。
    """

    def __init__(self, mumu_path: str, instance_index: int):
        self.mumu_path = Path(mumu_path)
        self.instance_index = instance_index
        # 固定使用 default，表示当前 MuMu 前台 tab。
        self.package_name = b"default"

        self.handle = 0
        self.width = 0
        self.height = 0
        self._dll_dir_handle = None

        self.dll_path = self._find_dll()
        # print("MuMu DLL:", self.dll_path)
        # print("MuMu path:", self.mumu_path)
        # print("MuMu index:", self.instance_index)

        # Python 3.8+ 在 Windows 上不会默认搜索 DLL 所在目录，手动加入依赖搜索路径
        if os.name == "nt" and hasattr(os, "add_dll_directory"):
            self._dll_dir_handle = os.add_dll_directory(str(self.dll_path.parent))

        self.dll = ctypes.CDLL(str(self.dll_path))
        self._bind_functions()
        self._connect()
        self._init_size()

    def _find_dll(self) -> Path:
        candidates = [
            self.mumu_path / "nx_device" / "15.0" / "shell" / "sdk" / "external_renderer_ipc.dll",
            self.mumu_path / "nx_device" / "12.0" / "shell" / "sdk" / "external_renderer_ipc.dll",
            self.mumu_path / "shell" / "sdk" / "external_renderer_ipc.dll",
        ]

        for dll_path in candidates:
            if dll_path.exists():
                return dll_path

        raise FileNotFoundError(
            f"找不到 external_renderer_ipc.dll，请检查 mumu_path={self.mumu_path}"
        )

    def _bind_functions(self):
        self.dll.nemu_connect.argtypes = [c_wchar_p, c_int]
        self.dll.nemu_connect.restype = c_int

        self.dll.nemu_disconnect.argtypes = [c_int]
        self.dll.nemu_disconnect.restype = None

        self.dll.nemu_get_display_id.argtypes = [c_int, c_char_p, c_int]
        self.dll.nemu_get_display_id.restype = c_int

        self.dll.nemu_capture_display.argtypes = [
            c_int,
            c_uint,
            c_int,
            POINTER(c_int),
            POINTER(c_int),
            POINTER(c_ubyte),
        ]
        self.dll.nemu_capture_display.restype = c_int

    def _connect(self):
        with _suppress_native_output():
            self.handle = self.dll.nemu_connect(str(self.mumu_path), self.instance_index)
        if self.handle <= 0:
            raise RuntimeError(
                f"nemu_connect 失败：path={self.mumu_path}, index={self.instance_index}"
            )

    def _get_display_id(self) -> int:
        display_id = self.dll.nemu_get_display_id(self.handle, self.package_name, 0)
        if display_id < 0:
            raise RuntimeError(
                f"nemu_get_display_id 失败：package={self.package_name.decode('utf-8', errors='ignore')}"
            )
        return display_id

    def _init_size(self):
        width = c_int(0)
        height = c_int(0)
        display_id = self._get_display_id()

        ret = self.dll.nemu_capture_display(
            self.handle,
            c_uint(display_id),
            0,
            ctypes.byref(width),
            ctypes.byref(height),
            None,
        )

        if ret != 0 or width.value <= 0 or height.value <= 0:
            raise RuntimeError(f"MuMu 初始化截图尺寸失败：ret={ret}, size={width.value}x{height.value}")

        self.width = width.value
        self.height = height.value

    def capture_frame(self) -> np.ndarray:
        """
        通过 MuMu IPC 截图并直接返回 OpenCV BGR 图像数组，不写入磁盘。
        """
        width = c_int(self.width)
        height = c_int(self.height)
        buffer_size = self.width * self.height * 4
        buf = (c_ubyte * buffer_size)()

        display_id = self._get_display_id()
        ret = self.dll.nemu_capture_display(
            self.handle,
            c_uint(display_id),
            buffer_size,
            ctypes.byref(width),
            ctypes.byref(height),
            buf,
        )

        if ret != 0:
            raise RuntimeError(f"MuMu 截图失败：ret={ret}")

        rgba = np.frombuffer(buf, dtype=np.uint8).reshape((height.value, width.value, 4))

        # MuMu IPC 返回 RGBA，方向和 OpenCV 常用图像相反；按 MAA 逻辑转 BGR 并上下翻转。
        bgr = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGR)
        bgr = cv2.flip(bgr, 0)

        return bgr

    def capture_to_file(self, output_path: str = "screenshot.png") -> str:
        """
        兼容旧接口：需要保存截图时才写入磁盘。
        """
        frame = self.capture_frame()
        if not _write_screenshot(output_path, frame):
            raise RuntimeError(f"写入截图失败：{output_path}")
        return output_path

    def close(self):
        if self.handle:
            try:
                self.dll.nemu_disconnect(self.handle)
            finally:
                self.handle = 0

        if self._dll_dir_handle is not None:
            try:
                self._dll_dir_handle.close()
            except Exception:
                pass
            self._dll_dir_handle = None


_mumu_capture = None
_mumu_capture_error = None
_last_screenshot_time = 0.0
_latest_screenshot_frame = None
_template_cache = {}


def reset_screenshot_backend():
    """
    清空缓存的 MuMu IPC 连接。切换多开、修改 cfg.txt、重启 MuMu 后可以手动调用。
    """
    global _mumu_capture, _mumu_capture_error, _last_screenshot_time, _latest_screenshot_frame

    if _mumu_capture is not None:
        try:
            _mumu_capture.close()
        except Exception:
            pass

    _mumu_capture = None
    _mumu_capture_error = None
    _last_screenshot_time = 0.0
    _latest_screenshot_frame = None


def configure_runtime_paths(
    adb_executable: str | None = None,
    mumu_root: str | None = None,
) -> None:
    """更新本次运行使用的 ADB 可执行文件和 MuMu 安装根目录。"""
    global adb_path

    changed = False
    if adb_executable is not None:
        resolved_adb = str(Path(adb_executable).expanduser())
        if not Path(resolved_adb).is_file():
            raise FileNotFoundError(f"ADB 文件不存在：{resolved_adb}")
        if resolved_adb != adb_path:
            adb_path = resolved_adb
            config["adb_path"] = resolved_adb
            changed = True

    if mumu_root is not None:
        resolved_mumu = str(Path(mumu_root).expanduser())
        if not Path(resolved_mumu).is_dir():
            raise NotADirectoryError(f"MuMu 目录不存在：{resolved_mumu}")
        if resolved_mumu != str(config.get("mumu_path", "")):
            config["mumu_path"] = resolved_mumu
            changed = True

    if changed:
        _invalidate_adb_connection()
        reset_screenshot_backend()


def configure_mumu_target(address: str, instance_index="auto") -> bool:
    """同时切换 ADB 输入目标与 MuMu IPC 截图实例。"""
    global adb_port, _game_session
    _game_session = None

    target_address = str(address).strip()
    if not target_address:
        raise ValueError("MuMu ADB 地址不能为空")

    target_index = str(instance_index).strip()
    if not target_index:
        target_index = "auto"

    _invalidate_adb_connection()
    reset_screenshot_backend()
    target_index = _validate_target(target_address, target_index)
    adb_port = target_address
    config["adb_port"] = target_address
    config["mumu_index"] = target_index
    if not connect_to_mumu(force=True, command_timeout=2, connect_timeout=5, attempts=2):
        return False
    _game_session = GameSession(adb_path, adb_port, target_index)
    return True


def _validate_target(target_address, target_index, *, require_manager=False):
    manager = resolve_mumu_manager_path(config["mumu_path"])
    if manager.is_file():
        instances = discover_running_mumu_instances(manager)
        if instances is None:
            raise OSError("无法读取 MuMu 运行实例，请检查模拟器后重试")
        explicit_index = target_index.lower() not in {"auto", "none", "null"}
        target = next((item for item in instances if item["adb_port"] == target_address), None)
        if target is None or (explicit_index and target["index"] != target_index):
            raise OSError(f"MuMu 实例 {target_index} 与地址 {target_address} 的绑定已失效，请重新选择运行实例")
        target_index = target["index"]
    elif require_manager:
        raise OSError("找不到 MuMu 管理程序，无法复核实例绑定")
    return target_index


def _bound_game_session():
    session = _game_session
    target = (str(adb_path), str(adb_port), str(config.get("mumu_index")))
    if session is None or session.target != target or _adb_connected_key != target[:2]:
        return None
    return session


def game_exit_reason():
    """仅在任务失败时立即检查一次，不受持续任务的轮询间隔限制。"""
    session = _bound_game_session()
    return session.exit_reason() if session is not None else None


def probe_game():
    """持续运行且无超时的工具可主动检查游戏是否退出。"""
    session = _bound_game_session()
    if session is not None:
        session.probe()


def restart_game(stop_event=None, *, only_if_exited=False):
    """复核绑定后只重开本次任务所在实例的游戏，不重新绑定或切换设备。"""
    session = _bound_game_session()
    if session is None:
        raise OSError("实例绑定或 ADB 连接已失效，已取消重开")
    _validate_target(session.target[1], session.target[2], require_manager=True)
    session.restart(stop_event, only_if_exited=only_if_exited)
    reset_screenshot_backend()


def _get_mumu_capture():
    """
    懒加载并缓存 MuMu IPC 连接，避免每次截图都重新加载 DLL / 重新 connect。
    mumu_index 默认根据 adb_port 自动推断，不盲扫 0~7，避免 MuMu DLL 输出错误实例日志。
    """
    global _mumu_capture, _mumu_capture_error

    target_index = _get_mumu_index()

    if _mumu_capture is not None:
        # 如果当前缓存连接的 index 正确，直接复用
        if getattr(_mumu_capture, "instance_index", None) == target_index:
            return _mumu_capture

        # 如果 index 变了，关闭旧连接，重新初始化
        try:
            _mumu_capture.close()
        except Exception:
            pass

        _mumu_capture = None
        _mumu_capture_error = None

    try:
        _mumu_capture = _MuMuIpcCapture(
            mumu_path=config.get("mumu_path", r"D:\Program Files\Netease\MuMu"),
            instance_index=target_index,
        )
        _mumu_capture_error = None
        return _mumu_capture

    except Exception as e:
        _mumu_capture_error = str(e)
        raise


def _take_screenshot_by_adb(*, attempts=2, timeout=12) -> np.ndarray | None:
    """
    ADB 兜底截图。直接从 screencap 的 PNG 数据流解码成 OpenCV BGR 图像，不写入磁盘。
    失败时重连并重试一次。
    """
    cmd = [adb_path, "-s", adb_port, "exec-out", "screencap", "-p"]

    for attempt in range(attempts):
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                check=True,
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

            if result.stdout:
                raw = np.frombuffer(result.stdout, dtype=np.uint8)
                frame = cv2.imdecode(raw, cv2.IMREAD_COLOR)
                if frame is not None:
                    return frame
                print("ADB截图失败：PNG 数据解码失败")

            else:
                print("ADB截图失败：stdout 为空")

        except subprocess.CalledProcessError as e:
            stderr = e.stderr.decode("utf-8", errors="ignore") if e.stderr else str(e)
            print(f"ADB截图失败：{stderr}")

        except subprocess.TimeoutExpired:
            print("ADB截图超时")

        except Exception as e:
            print(f"ADB截图发生未知错误：{e}")

        if attempt + 1 < attempts:
            print("尝试重新连接 MuMu ADB...")
            _invalidate_adb_connection()
            connect_to_mumu(force=True)

    return None


def _capture_frame(method, *, managed) -> np.ndarray | None:
    global _mumu_capture, _mumu_capture_error

    if method in {"auto", "mumu"}:
        try:
            return _get_mumu_capture().capture_frame()
        except Exception as exc:
            print(f"MuMu快速截图失败：{exc}")
            if _mumu_capture is not None:
                try:
                    _mumu_capture.close()
                except Exception:
                    pass
                _mumu_capture = None
            _mumu_capture_error = None
            if method == "mumu":
                return None

    if managed:
        return _take_screenshot_by_adb(attempts=1, timeout=2)
    return _take_screenshot_by_adb()


def take_screenshot() -> np.ndarray | None:
    """
      1. screenshot_method=auto：优先 MuMu IPC 快速截图，失败后回退 ADB
      2. screenshot_method=mumu：只使用 MuMu IPC
      3. screenshot_method=adb ：只使用 ADB
    如需保存截图，请调用 save_screenshot(output_path)。
    """
    global _last_screenshot_time, _latest_screenshot_frame

    check_stopped()

    # 可选限速：避免上层循环过快时疯狂截图
    now = time.perf_counter()
    min_interval = float(config.get("screenshot_speed", 0) or 0)
    if min_interval > 0 and _last_screenshot_time > 0:
        elapsed = now - _last_screenshot_time
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)

    method = str(config.get("screenshot_method", "auto")).lower()

    if method not in {"auto", "mumu", "adb"}:
        method = "auto"

    managed = in_task_call()
    attempts = 3 if managed else 1
    for attempt in range(attempts):
        check_stopped()
        frame = _capture_frame(method, managed=managed)
        check_stopped()
        if frame is not None:
            _last_screenshot_time = time.perf_counter()
            _latest_screenshot_frame = frame
            record_frame(frame)
            return frame
        if attempt + 1 < attempts:
            time.sleep(.25)
    if managed:
        _invalidate_adb_connection()
        raise ScreenshotUnavailable(
            f"MuMu 实例 {_get_mumu_index()}（{adb_port}）连续 {attempts} 次无法截图，请检查实例是否正在运行"
        )
    return None


def get_last_screenshot() -> np.ndarray | None:
    """
    返回最近一次 take_screenshot() 缓存的图像帧；不会重新截图。
    """
    return _latest_screenshot_frame


def _write_screenshot(output_path, frame):
    """由 Python 写 Unicode 路径，避免 Windows 下 imwrite 将中文文件名写成乱码。"""
    ok, encoded = cv2.imencode(Path(output_path).suffix or ".png", frame)
    if ok:
        Path(output_path).write_bytes(encoded.tobytes())
    return ok


def save_screenshot(output_path: str = "screenshot.png", frame: np.ndarray | None = None) -> str | None:
    """
    显式保存截图到磁盘。
    - frame 为空：优先保存最近一帧；如果还没有最近一帧，则先截图。
    - frame 不为空：保存传入的 OpenCV BGR 图像数组。
    """
    if frame is None:
        frame = _latest_screenshot_frame
    if frame is None:
        frame = take_screenshot()
    if frame is None:
        print(f"保存截图失败：没有可保存的截图帧，output_path={output_path}")
        return None

    ok = _write_screenshot(output_path, frame)
    if not ok:
        print(f"保存截图失败：{output_path}")
        return None

    return output_path


def capture_screenshots(seconds: float | None = None, *, stop_event=None, single=False) -> Path:
    """按当前间隔截图，支持定时、手动停止或单张，返回 PNG 所在目录。"""
    if seconds is not None and (not math.isfinite(seconds) or seconds <= 0):
        raise ValueError("截图时长必须为正数")
    if seconds is None and stop_event is None and not single:
        raise ValueError("连续截图需要指定时长或停止事件")
    check_stopped()

    root = Path(__file__).resolve().parent / "截图"
    root.mkdir(exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d_%H%M%S_"), dir=root))
    interval = float(config.get("screenshot_speed", 0) or 0)
    deadline = time.monotonic() + seconds if seconds is not None else math.inf
    index = 1
    while time.monotonic() < deadline and not (stop_event is not None and stop_event.is_set()):
        frame = take_screenshot()
        if stop_event is not None and stop_event.is_set():
            break
        if frame is None:
            saved = f"，已保存的截图在 {directory}" if index > 1 else ""
            raise ScreenshotUnavailable(f"无法获取模拟器截图{saved}")
        next_capture = time.monotonic() + interval
        path = directory / f"{index:05d}.png"
        if save_screenshot(str(path), frame=frame) is None:
            raise OSError(f"无法保存截图：{path}")
        if single:
            break
        index += 1
        delay = min(next_capture, deadline) - time.monotonic()
        if delay > 0:
            if stop_event is None:
                time.sleep(delay)
            elif stop_event.wait(delay):
                break
    return directory


def create_session():
    """复用设备实现，给并行实例独立的配置、ADB 连接、IPC 句柄和帧缓存。"""
    spec = importlib.util.spec_from_file_location("moyomi_device_session", __file__)
    session = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(session)
    # native 输出重定向涉及整个进程，仅初始化连接时共用一把锁。
    session._suppress_native_output = _suppress_native_output
    return session


def _load_template(template_path: str) -> np.ndarray:
    """
    缓存模板图，避免每次匹配都反复 imread。
    """
    template = _template_cache.get(template_path)
    if template is not None:
        return template

    try:
        template = cv2.imdecode(
            np.frombuffer(Path(template_path).read_bytes(), dtype=np.uint8),
            cv2.IMREAD_COLOR,
        )
        if template is None:
            raise ValueError("无效的图片数据")
    except (OSError, ValueError, cv2.error) as exc:
        raise RuntimeError(
            f"模板图片缺失或无法读取：{template_path}；请用完整更新包修复程序"
        ) from exc

    _template_cache[template_path] = template
    return template


def crop_and_match(top_left, bottom_right, template_path, screenshot_path=None, frame: np.ndarray | None = None):
    """
    在内存截图上做模板匹配。
    template_path 可传模板路径或已裁剪的 BGR 模板数组。
    默认使用最近一次 take_screenshot() 的缓存帧，不读取 screenshot.png。

    兼容旧调用：
      crop_and_match(..., screenshot_path="xxx.png") 或第 4 个位置参数为字符串时，仍可从磁盘读图。
    推荐新调用：
      frame = take_screenshot()
      crop_and_match(..., frame=frame)
    """
    check_stopped()
    if frame is None:
        # 向后兼容：如果第 4 个参数传了路径，则从磁盘读取该截图。
        if isinstance(screenshot_path, str) and screenshot_path:
            screenshot = cv2.imread(screenshot_path)
        else:
            screenshot = _latest_screenshot_frame
            if screenshot is None:
                screenshot = take_screenshot()
    else:
        screenshot = frame

    if screenshot is None:
        return None, None

    x1, y1 = top_left
    x2, y2 = bottom_right
    crop = screenshot[y1:y2, x1:x2]

    template = template_path if isinstance(template_path, np.ndarray) else _load_template(template_path)

    if crop.size == 0:
        return None, None

    crop_h, crop_w = crop.shape[:2]
    tmpl_h, tmpl_w = template.shape[:2]
    if tmpl_h > crop_h or tmpl_w > crop_w:
        return None, None

    result = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)

    h, w = template.shape[:2]

    match_left = x1 + max_loc[0]
    match_top = y1 + max_loc[1]
    match_right = match_left + w
    match_bottom = match_top + h

    return max_val, (match_left, match_top, match_right, match_bottom)


def _run_adb_device_command(arguments, timeout=8, label="ADB命令", *, retry_on_failure=True):
    """执行设备命令；消费类动作可关闭失败重发，交由任务复核结果。"""
    check_stopped()
    command = [adb_path, "-s", adb_port, *arguments]
    last_error = ""
    for attempt in range(2 if retry_on_failure else 1):
        check_stopped()
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if result.returncode == 0:
                return True
            last_error = (
                result.stderr.strip()
                or result.stdout.strip()
                or f"返回码 {result.returncode}"
            )
        except Exception as exc:
            last_error = str(exc)

        _invalidate_adb_connection()
        if retry_on_failure and attempt == 0 and connect_to_mumu(force=True):
            continue
        break

    print(f"{label}失败：{last_error or '无法连接设备'}")
    return False


class _MinitouchRun:
    def __init__(self, resources):
        self.resources = resources
        self.target = None
        self.device = None

    def get_device(self, target):
        if self.target != target:
            self.resources.close()
            self.device = self.resources.enter_context(minitouch.touch_session(*target))
            self.target = target
            if self.device is None:
                print(f"Minitouch 未就绪，使用 ADB（{target[1]}）")
        if self.device is not None and not self.device.alive:
            self.resources.close()
            self.device = None
            print(f"Minitouch 已断开，使用 ADB（{target[1]}）")
        return self.device


@contextmanager
def touch_session(method):
    """为当前任务线程复用触控连接，并在结束时释放。"""
    with ExitStack() as resources:
        token = _TOUCH_RUN.set(_MinitouchRun(resources) if method == "minitouch" else None)
        try:
            yield
        finally:
            _TOUCH_RUN.reset(token)


def get_minitouch():
    touch_run = _TOUCH_RUN.get()
    return touch_run.get_device((adb_path, adb_port)) if touch_run is not None else None


def adb_click(x, y, *, retry_on_failure=True):
    device = get_minitouch()
    if device is not None:
        result = device.tap(int(x), int(y))
        if result is not None:
            return result
    return _run_adb_device_command(
        ["shell", "input", "tap", str(x), str(y)],
        timeout=8,
        label="ADB点击",
        retry_on_failure=retry_on_failure,
    )


@contextmanager
def adb_tap_shell():
    """预热一个任务专用的 ADB shell。就绪失败时由调用方使用普通点击。"""
    target = (adb_path, adb_port)
    check_stopped()
    try:
        process = subprocess.Popen(
            [target[0], "-s", target[1], "shell", "-T"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        yield None
        return

    replies = SimpleQueue()
    prefix = "moyomi_tap_status:"

    def read_replies():
        try:
            with process.stdout:
                for line in process.stdout:
                    if line.startswith(prefix):
                        replies.put(line.strip())
        finally:
            replies.put(None)

    def execute(command, timeout):
        check_stopped()
        try:
            process.stdin.write(f"{command}; printf '{prefix}%s\\n' \"$?\"\n")
            process.stdin.flush()
        except OSError:
            return False

        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            check_stopped()
            try:
                return replies.get(timeout=min(remaining, .05)) == f"{prefix}0"
            except Empty:
                continue
        return False

    def tap(x, y):
        if target != (adb_path, adb_port):
            return False
        if process.poll() is not None:
            return adb_click(x, y, retry_on_failure=False)
        if execute(f"input tap {int(x)} {int(y)}", timeout=8):
            return True
        # 已经尝试发送，不能确定触控是否落下。不要原坐标重发。
        _invalidate_adb_connection()
        return False

    reader = threading.Thread(target=read_replies, daemon=True)
    reader.start()
    try:
        yield tap if execute(":", timeout=2) else None
    finally:
        process.kill()
        process.wait()
        with suppress(OSError):
            process.stdin.close()
        reader.join()


def click_template_until_disappears(
    top_left,
    bottom_right,
    template_path,
    initial_rect,
    threshold=0.80,
    timeout=10.0,
    label="模板",
    click_callback=None,
    post_click_delay=0.5,
    still_visible_delay=1.0,
    log_callback=None,
):
    """
    点击已命中的模板，并在每次新截图中重新匹配。

    每次点击后先等待 post_click_delay，再截图确认。模板仍存在时按新
    匹配框再次点击；只有模板消失后才返回 True。
    这样上层不会在游戏尚未接受点击时提前进入下一步。
    """
    deadline = time.monotonic() + max(0.0, float(timeout))
    current_rect = initial_rect
    attempts = 0

    def emit(message):
        # 点击确认过程只供调试；正常输出由调用方的动作日志负责。
        if not message.startswith(("[ERROR]", "[WARN]")):
            if log_callback is None:
                return
            message = f"[DEBUG] {message}"
        if log_callback is None:
            print(message)
        else:
            log_callback(message)

    while time.monotonic() < deadline:
        attempts += 1
        if click_callback is None:
            left, top, right, bottom = current_rect
            adb_click((left + right) // 2, (top + bottom) // 2)
        else:
            click_callback(current_rect)

        first_delay = max(0.0, float(post_click_delay))
        if first_delay > 0 and time.monotonic() < deadline:
            time.sleep(min(first_delay, max(0.0, deadline - time.monotonic())))

        frame = None
        while frame is None and time.monotonic() < deadline:
            frame = take_screenshot()
        if frame is None:
            break

        score, matched_rect = crop_and_match(
            top_left,
            bottom_right,
            template_path,
            frame=frame,
        )
        if score is None or matched_rect is None or score < threshold:
            emit(f"{label}模板已消失，点击已生效（共 {attempts} 次）")
            return True

        delay = max(0.0, float(still_visible_delay))
        if delay > 0 and time.monotonic() < deadline:
            emit(
                f"{label}点击后仍可见，匹配分数 {score:.3f}，"
                f"识别阈值 {threshold:.3f}，点击区域 {matched_rect}，"
                f"等待 {delay:g} 秒后重新截图确认"
            )
            time.sleep(min(delay, max(0.0, deadline - time.monotonic())))

            delayed_frame = None
            while delayed_frame is None and time.monotonic() < deadline:
                delayed_frame = take_screenshot()
            if delayed_frame is None:
                break
            delayed_score, delayed_rect = crop_and_match(
                top_left,
                bottom_right,
                template_path,
                frame=delayed_frame,
            )
            if (
                delayed_score is None
                or delayed_rect is None
                or delayed_score < threshold
            ):
                emit(f"{label}模板延迟后已消失，点击已生效（共 {attempts} 次）")
                return True
            emit(
                f"{label}延迟确认后仍可见，匹配分数 {delayed_score:.3f}，"
                f"识别阈值 {threshold:.3f}，点击区域 {delayed_rect}，"
                "继续点击"
            )
            current_rect = delayed_rect
        else:
            emit(
                f"{label}点击后仍可见，匹配分数 {score:.3f}，"
                f"识别阈值 {threshold:.3f}，点击区域 {matched_rect}，"
                "继续点击"
            )
            current_rect = matched_rect

    emit(f"[ERROR] {label}点击后未在 {timeout:g} 秒内消失")
    return False


def adb_swipe(start_x, start_y, end_x, end_y, duration_ms=800, *, retry_on_failure=True):
    """
    通过 ADB 执行可控时长的滑动手势。

    duration_ms 越大滑动越慢；账号列表使用约 1200ms，避免一次跳过整行。
    """
    duration_ms = max(100, int(duration_ms))
    device = get_minitouch()
    if device is not None:
        result = device.swipe(int(start_x), int(start_y), int(end_x), int(end_y), duration_ms)
        if result is not None:
            return result
    return _run_adb_device_command(
        [
            "shell",
            "input",
            "swipe",
            str(int(start_x)),
            str(int(start_y)),
            str(int(end_x)),
            str(int(end_y)),
            str(duration_ms),
        ],
        timeout=max(8, duration_ms / 1000 + 3),
        label="ADB滑动",
        retry_on_failure=retry_on_failure,
    )


def adb_keyevent(keycode):
    """发送 Android 键盘事件；例如 keycode=4 表示返回键。"""
    return _run_adb_device_command(
        ["shell", "input", "keyevent", str(int(keycode))],
        timeout=8,
        label="ADB按键事件",
    )


def adb_back():
    """发送 Android 返回键。"""
    return adb_keyevent(4)


if __name__ == '__main__':
    connect_to_mumu()
    frame = take_screenshot()
    # print('take_screenshot frame:', None if frame is None else frame.shape)
    # 需要保存时再调用：
    save_screenshot("screenshot.png", frame)
    # capture_screenshots(20)

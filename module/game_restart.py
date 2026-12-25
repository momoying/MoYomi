"""仅在已绑定的 Android 实例内检查前台和重开阴阳师。"""

import os
import re
import subprocess
import time

from module.task_execution import TaskCancelled


class GameExited(RuntimeError):
    """游戏已退回模拟器桌面，当前界面流程无法继续。"""


_GAME = re.compile(r"com\.netease\.onmyoji(?:\.[A-Za-z0-9_]+)?")
_COMPONENT = re.compile(r"[\w.]+/[\w.]+", re.ASCII)
_APP_ERROR = re.compile(rf"Application (?:Error|Not Responding): ({_GAME.pattern})")


class GameSession:
    """每个实例独立缓存前台包名。后台服务仍存活时也能识别退桌面。"""

    def __init__(self, adb_path, address, index):
        self.target = (str(adb_path), str(address), str(index))
        self.game = None
        self.home = None
        self.next_probe = time.monotonic() + 8
        self.on_desktop = False

    def _shell(self, *args, timeout=3):
        path, address, _ = self.target
        try:
            result = subprocess.run(
                [path, "-s", address, "shell", *args],
                capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise OSError(f"无法访问实例 {address}：{exc}") from exc
        if result.returncode or re.search(r"^Error(?: type \d+)?:", result.stdout, re.MULTILINE):
            raise OSError((result.stderr or result.stdout).strip() or "ADB 查询失败")
        return result.stdout.strip()

    def _resolve(self, category, *package):
        output = self._shell(
            "cmd", "package", "resolve-activity", "--brief", "-a", "android.intent.action.MAIN",
            "-c", f"android.intent.category.{category}", *package,
        )
        component = output.splitlines()[-1] if output else ""
        if not _COMPONENT.fullmatch(component):
            raise OSError(f"无法确认 {category} 启动入口")
        return component

    def _foreground(self):
        output = self._shell("dumpsys window displays | grep -m1 mCurrentFocus")
        # 只接受系统窗口标题里明确指向游戏主包的错误，不处理 System UI 等组件。
        error = re.search(r"\bu0 (Application [^}]+)\}", output)
        if error and _APP_ERROR.fullmatch(error[1]):
            return error[1]
        match = re.search(r"\bu0 ([\w.]+)/", output, re.ASCII)
        if not match:
            raise OSError("无法确认当前前台应用")
        return match[1]

    def _is_home(self, package):
        if self.home is None:
            self.home = self._resolve("HOME").split("/")[0]
        return package == self.home

    def exit_reason(self, *, confirm_desktop=False):
        """失败时立即判断前台。仅无限等待的工具需要跨帧复核桌面。"""
        try:
            current = self._foreground()
            if _APP_ERROR.fullmatch(current):
                return "安卓系统报告阴阳师已停止运行或无响应"
            if _GAME.fullmatch(current):
                if self.game is None:
                    self.game = current
            elif self._is_home(current):
                if not confirm_desktop or self.on_desktop:
                    return "检测到模拟器桌面，游戏已退出"
                self.on_desktop = True
                return None
        except OSError:
            pass  # 查询失败或临时失焦不能作为闪退依据。
        self.on_desktop = False
        return None

    def probe(self):
        """仅供没有超时出口的持续任务主动调用。"""
        now = time.monotonic()
        if now < self.next_probe:
            return
        reason = self.exit_reason(confirm_desktop=True)
        self.next_probe = now + (1 if self.on_desktop else 8)
        if reason:
            raise GameExited(reason)

    def restart(self, stop_event, *, only_if_exited=False):
        def check_stop():
            if stop_event is not None and stop_event.is_set():
                raise TaskCancelled()

        check_stop()
        current = self._foreground()
        error = _APP_ERROR.fullmatch(current)
        if error:
            package = error[1]
        elif _GAME.fullmatch(current) and not only_if_exited:
            package = current
        elif self._is_home(current):
            installed = {
                line.removeprefix("package:") for line in
                self._shell("pm", "list", "packages", "onmyoji").splitlines()
                if line.startswith("package:") and _GAME.fullmatch(line[8:])
            }
            if self.game in installed:
                package = self.game
            elif len(installed) == 1 and not self.game:
                package = installed.pop()
            else:
                raise OSError("无法唯一确定阴阳师安装包，已取消重开")
        else:
            raise OSError("当前前台不符合重开条件，已取消重开")

        if self.game and self.game != package:
            raise OSError("阴阳师包名已变化，已取消重开")
        component = self._resolve("LAUNCHER", package)
        if component.split("/")[0] != package or self._foreground() != current:
            raise OSError("启动入口或前台应用变化，已取消重开")
        check_stop()
        # 一条命令完成强停和启动，避免在二者之间收到停止请求而把游戏留在桌面。
        self._shell("am", "start", "-S", "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER", "-n", component, timeout=12)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            check_stop()
            try:
                if self._foreground() == package:
                    self.game = package
                    self.on_desktop = False
                    self.next_probe = time.monotonic() + 8
                    return
            except OSError:
                pass  # Android 切换窗口期间可能短暂无焦点。
            time.sleep(0.5)
        raise OSError("已发送启动命令，但未能确认阴阳师回到前台")

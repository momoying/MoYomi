"""截图、识图和设备手势的面向对象入口。"""

from __future__ import annotations

import time
from typing import Any, Optional

from module import humanize
from module.base.assets import ClickAsset, ImageAsset, Rect
from module.task_execution import check_stopped, record_frame


class TaskDevice:
    """把任务使用的截图、识图、点击和滑动收敛到一个对象。

    ``backend`` 保持为可注入依赖，现有测试仍可替换底层函数；同时任务代码
    不再直接散落调用 ADB 和截图函数。
    """

    def __init__(self, backend: Any, logger: Any = None):
        self.backend = backend
        self.logger = logger
        self._last_click_at: Optional[float] = None

    def screenshot(self):
        check_stopped()
        frame = self.backend.take_screenshot()
        record_frame(frame)
        check_stopped()
        return frame

    def last_screenshot(self):
        return self.backend.get_last_screenshot()

    def save_screenshot(self, output_path: str, frame=None):
        return self.backend.save_screenshot(output_path, frame=frame)

    def match(
        self,
        top_left,
        bottom_right,
        template_path,
        screenshot_path=None,
        frame=None,
    ):
        check_stopped()
        return self.backend.crop_and_match(
            top_left,
            bottom_right,
            template_path,
            screenshot_path=screenshot_path,
            frame=frame,
        )

    def match_asset(self, asset: ImageAsset, *, frame=None):
        return self.match(*asset.region, asset.path, frame=frame)

    @staticmethod
    def random_point(rect: Rect, *, inset: int = 5) -> tuple[int, int]:
        left, top, right, bottom = rect
        safe_inset = max(0, int(inset))
        min_x, max_x = left + safe_inset, right - safe_inset
        min_y, max_y = top + safe_inset, bottom - safe_inset
        if min_x > max_x:
            min_x, max_x = left, right
        if min_y > max_y:
            min_y, max_y = top, bottom
        return humanize.normal_int(min_x, max_x), humanize.normal_int(min_y, max_y)

    def click(
        self,
        x: int,
        y: int,
        *,
        label: Optional[str] = None,
        rect: Optional[Rect] = None,
        stage: Optional[str] = None,
        retry_on_failure: bool = True,
        pre_delay: bool = True,
    ):
        check_stopped()
        if pre_delay:
            delay = humanize.pre_click_delay_s(self._last_click_at, time.monotonic())
            if delay > 0:
                time.sleep(delay)
                check_stopped()
        if self.logger is not None and label and rect is not None:
            self.logger.click(stage or label, label, rect, (int(x), int(y)))
        options = {} if retry_on_failure else {"retry_on_failure": False}
        self._last_click_at = time.monotonic()
        result = self.backend.adb_click(int(x), int(y), **options)
        self._last_click_at = time.monotonic()
        return result

    def click_rect(
        self,
        rect: Rect,
        *,
        label: str,
        stage: Optional[str] = None,
        inset: int = 5,
        pre_delay: bool = True,
    ) -> tuple[int, int]:
        point = self.random_point(rect, inset=inset)
        self.click(*point, label=label, rect=rect, stage=stage, pre_delay=pre_delay)
        return point

    def click_asset(
        self,
        asset: ClickAsset,
        *,
        stage: Optional[str] = None,
        inset: int = 5,
        pre_delay: bool = True,
    ) -> tuple[int, int]:
        return self.click_rect(
            asset.area,
            label=asset.name or stage or "固定区域",
            stage=stage,
            inset=inset,
            pre_delay=pre_delay,
        )

    def click_until_disappears(self, *args, **kwargs):
        check_stopped()
        return self.backend.click_template_until_disappears(*args, **kwargs)

    def swipe(self, start_x, start_y, end_x, end_y, duration_ms=800, *, retry_on_failure=True):
        check_stopped()
        options = {} if retry_on_failure else {"retry_on_failure": False}
        return self.backend.adb_swipe(
            start_x,
            start_y,
            end_x,
            end_y,
            duration_ms=duration_ms,
            **options,
        )

    def keyevent(self, keycode):
        check_stopped()
        return self.backend.adb_keyevent(keycode)

    def back(self):
        check_stopped()
        return self.backend.adb_back()

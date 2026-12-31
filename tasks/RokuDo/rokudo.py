"""依照界面提示运行六道之门的茨木路线。"""

import random
import time
from contextlib import ExitStack
from functools import cache, partial

import cv2

from module import automation
from module.assets import StartupAssets
from module.base.device import TaskDevice
from module.task_execution import TaskCancelled, check_stopped, report_failure, set_stage, report_game_stall

from tasks.RokuDo.assets import IMAGES, ISLANDS, NODES, TEMPLATE_LABELS


DEVICE = TaskDevice(automation)
POLL_INTERVAL = .12
MAP_POLL_INTERVAL = .30
ISLAND_RECHECK_INTERVAL = .20
ISLAND_AFTER_CLICK_DELAY = (.40, .60)
ISLAND_RETRY_LIMIT = 5
PAGE_TIMEOUT = 15
BATTLE_TIMEOUT = 60
TRANSITION_RECHECK_DELAY = .5
LEAVE_TRANSITION_DELAY = 1.0
ISLAND_LEAVE_RETRY_DELAY = 5.0
BOUNTY_RECHECK_DELAY = .5
BOUNTY_TIMEOUT = 8.0
RETRY_POINT_OFFSETS = (0, 1, -1)
ISLAND_DOWNSAMPLE = 4
# 1280×720 选岛页右上角小地图，含边缘缓冲。
MINIMAP_LEFT = 1040
MINIMAP_BOTTOM = 270
ISLAND_SCALES = (1, .95, 1.05, .9, 1.1, .85, 1.15, .8, 1.2, .75, .7, .65, .6)
ROUTE_PAGES = ("map", "boss")
START_PAGES = ("start", "confirm", "lineup", "relic", "initial_buff")
REWARD_CHOICE_PAGES = ("normal_buff", "elite_buff_first", "elite_buff_second")
NODE_PAGES = {
    "神秘": ("mystery",),
    "宁息": ("shop",),
    "鏖战": ("normal_monster", "normal_challenge"),
    "混沌": ("treasure", "elite_monster", "elite_challenge"),
    "淬炼之域": ("hub",),
}
PAGE_NODES = {
    page: node for node, pages in NODE_PAGES.items() for page in pages
} | {
    "normal_buff": "鏖战",
    "elite_buff_first": "混沌",
    "elite_buff_second": "混沌",
    "combat_reward": "战斗奖励",
    "boss": "首领挑战",
    "blessing": "首领挑战",
    "final_reward": "首领挑战",
    "results": "首领挑战",
}
ENTRY_PAGES = (
    "blessing", "final_reward", "results", "combat_reward", *ROUTE_PAGES,
    *(page for pages in NODE_PAGES.values() for page in pages),
    "normal_buff", "elite_buff_first", "elite_buff_second", "resume", *START_PAGES,
)
NEXT_PAGES = {
    "start": ("confirm",),
    "resume": ROUTE_PAGES,
    "confirm": ("lineup",),
    "lineup": ("relic",),
    "relic": ("initial_buff",),
    "initial_buff": ROUTE_PAGES,
    "mystery": ROUTE_PAGES,
    "shop": ROUTE_PAGES,
    "hub": ROUTE_PAGES,
    "treasure": ROUTE_PAGES,
    "normal_monster": ("normal_challenge",),
    "elite_monster": ("elite_challenge",),
    "normal_challenge": ("normal_buff",),
    "elite_challenge": ("elite_buff_first",),
    "normal_buff": ("combat_reward",),
    "elite_buff_first": ("elite_buff_second",),
    "elite_buff_second": ("combat_reward",),
    "combat_reward": ROUTE_PAGES,
    "boss": ("blessing", "final_reward"),
    "blessing": ("final_reward",),
    "final_reward": ("results",),
    "results": ("start",),
}
# 领奖界面消失时，右下角可能已经出现地图的「唤息」。
SUMMON_SAFE_RIGHT = 1095
SUMMON_SAFE_BOTTOM = 565
FIXED_CLICK_AREAS = {
    "mystery": ((14, 22, 71, 78),),
    "combat_reward": ((35, 245, 475, 555), (760, 245, 1180, SUMMON_SAFE_BOTTOM), (280, 570, 1045, 710)),
    "final_reward": ((18, 185, 342, 686), (949, 194, 1270, SUMMON_SAFE_BOTTOM), (342, 572, 947, 704)),
    "results": ((800, 165, 1260, SUMMON_SAFE_BOTTOM), (43, 603, SUMMON_SAFE_RIGHT, 715)),
}
# 「选择」模板只含文字和部分边框，按各页面按钮轮廓补齐点击区域。
CHOICE_PADDING = {
    "relic": (31, 8, 28, 10),
    "initial_buff": (29, 13, 35, 11),
    "normal_buff": (27, 9, 43, 13),
    "elite_buff_first": (27, 9, 43, 13),
    "elite_buff_second": (27, 9, 43, 13),
}
MONSTER_OFFSETS = {
    "normal_monster": (8, 4, 114, 151),
    "elite_monster": (4, -14, 96, 141),
}


def _match(frame, asset):
    score, rect = DEVICE.match_asset(asset, frame=frame)
    if rect is not None and score is not None and score >= asset.threshold:
        return score, rect
    return None


def _find(frame, name):
    match = _match(frame, IMAGES[name])
    return match[1] if match is not None else None


def _island_strokes(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    # 提取较亮的笔画，削弱岛屿底图和光效带来的亮度变化。
    return cv2.subtract(gray, cv2.GaussianBlur(gray, (0, 0), 2))


def _shrink_island(gray):
    ratio = 1 / ISLAND_DOWNSAMPLE
    return cv2.resize(gray, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA)


@cache
def _island_template(path, scale):
    text = automation._load_template(path)
    if scale != 1:
        text = cv2.resize(text, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    strokes = _island_strokes(text)
    return strokes, _shrink_island(strokes)


def _match_island(strokes, reduced, asset, scale):
    match_text, template = _island_template(asset.path, scale)
    height, width = match_text.shape
    response = cv2.matchTemplate(reduced, template, cv2.TM_CCOEFF_NORMED)
    (left, top), _ = ISLANDS
    for _ in range(3):
        _, score, _, (x, y) = cv2.minMaxLoc(response)
        if score < asset.threshold - .23:
            break
        # 低分辨率找岛名，原分辨率复核文字框。
        px, py = ISLAND_DOWNSAMPLE * x, ISLAND_DOWNSAMPLE * y
        margin = ISLAND_DOWNSAMPLE + 2
        x1, y1 = max(0, px - margin), max(0, py - margin)
        crop = strokes[y1:py + height + margin, x1:px + width + margin]
        if crop.shape[0] >= height and crop.shape[1] >= width:
            comparison = cv2.matchTemplate(crop, match_text, cv2.TM_CCOEFF_NORMED)
            _, score, _, (dx, dy) = cv2.minMaxLoc(comparison)
            if score >= asset.threshold:
                px, py = left + x1 + dx, top + y1 + dy
                # 框的右边界不含在内。整个岛名都必须避开小地图。
                if px + width <= MINIMAP_LEFT or py > MINIMAP_BOTTOM:
                    return score, (px, py, px + width, py + height)
        rx, ry = template.shape[1] // 4, template.shape[0] // 4
        response[max(0, y - ry):y + ry + 1, max(0, x - rx):x + rx + 1] = -1
    return None


def _is_map(frame):
    return bool(_find(frame, "map_title")
                and (_find(frame, "map_summon_silver") or _find(frame, "map_summon_gold")))


def _map_node(frame, previous=None):
    if not _is_map(frame):
        return None
    (left, top), (right, bottom) = ISLANDS
    nodes = NODES.items()
    if previous is not None:
        # 补点时岛屿可能已从中央移到两侧，全区域重找同类岛名。
        _, node, _, _ = previous
        nodes = ((node, NODES[node]),)
    strokes = _island_strokes(frame[top:bottom, left:right])
    strokes[:MINIMAP_BOTTOM + 1 - top, MINIMAP_LEFT - left:] = 0
    reduced = _shrink_island(strokes)
    for node, asset in nodes:
        best = None
        for scale in ISLAND_SCALES:
            match = _match_island(strokes, reduced, asset, scale)
            if match is not None and (best is None or match[0] > best[0]):
                best = match
                if best[0] >= .95:
                    break
        if best is not None:
            return node, best[1], asset.name
    return None


def _recognize(frame, expected):
    for page in expected:
        node = None
        template = page
        if page == "map":
            match = _map_node(frame)
            if match is None:
                continue
            node, rect, template = match
        elif page in ("start", "resume", "lineup"):
            marker = "lineup" if page == "lineup" else "map_title"
            template = "start" if page == "lineup" else page
            rect = _find(frame, template) if _find(frame, marker) else None
        elif page == "mystery":
            template = "mystery_title"
            rect = _find(frame, template)
        elif page in ("shop", "hub", "treasure"):
            marker = "treasure" if page == "treasure" else f"{page}_title"
            template = "leave"
            rect = _find(frame, template) if _find(frame, marker) else None
        elif page in ("normal_monster", "elite_monster"):
            title = "normal_title" if page == "normal_monster" else "chaos_title"
            marker = _find(frame, page) if _find(frame, title) else None
            if marker is None or _find(frame, "challenge"):
                continue
            left, _, right, bottom = marker
            dx1, dy1, dx2, dy2 = MONSTER_OFFSETS[page]
            rect = (left + dx1, bottom + dy1, right + dx2, bottom + dy2)
        elif page in ("normal_challenge", "elite_challenge", "boss"):
            title = {"normal_challenge": "normal_title", "elite_challenge": "chaos_title", "boss": "boss_title"}[page]
            template = "challenge"
            rect = _find(frame, template) if _find(frame, title) else None
        elif page == "blessing":
            template = "use_blessing"
            rect = _find(frame, template) if _find(frame, "blessing_prompt") else None
        elif page in REWARD_CHOICE_PAGES:
            template = "combat_buff"
            rect = _find(frame, template)
            if rect is None:
                continue
            elite = bool(_find(frame, "elite_round"))
            first = elite and bool(_find(frame, "elite_first"))
            actual = ("elite_buff_first" if first else "elite_buff_second") if elite else "normal_buff"
            if page != actual:
                continue
        else:
            rect = _find(frame, page)
        if rect is not None:
            if page in CHOICE_PADDING:
                left, top, right, bottom = rect
                pad_left, pad_top, pad_right, pad_bottom = CHOICE_PADDING[page]
                rect = (left - pad_left, top - pad_top, right + pad_right, bottom + pad_bottom)
                if page in REWARD_CHOICE_PAGES and rect[3] > SUMMON_SAFE_BOTTOM:
                    rect = (rect[0], rect[1], min(rect[2], SUMMON_SAFE_RIGHT), rect[3])
            return page, node, FIXED_CLICK_AREAS.get(page, (rect,)), template
    return None


def _wait(seconds, stop_event):
    check_stopped()
    if stop_event is None:
        time.sleep(seconds)
    elif stop_event.wait(seconds):
        raise TaskCancelled()


def _click_match(match, click_callback, point=None, *, island_tap=None):
    """True 已点击，False 发送失败，None 表示点位被拦截，需重新识别。"""
    page, _, areas, template = match
    if point is None:
        point = DEVICE.random_point(random.choice(areas))
    if page == "map" and point[0] >= MINIMAP_LEFT and point[1] <= MINIMAP_BOTTOM:
        return None
    if page == "map" and island_tap is not None:
        clicked = island_tap(*point)
    else:
        clicked = DEVICE.click(*point, retry_on_failure=False, pre_delay=(page != "map"))
    if click_callback is not None:
        click_callback(template, point)
    if clicked is False:
        report_failure("六道之门点击失败")
        return False
    return True


def _retry_target(frame, previous, retries):
    page = previous[0]
    offset = RETRY_POINT_OFFSETS[retries % len(RETRY_POINT_OFFSETS)]
    if page == "map":
        island = _map_node(frame, previous)
        if island is None:
            return None
        node, area, template = island
        match = (page, node, (area,), template)
        left, top, right, bottom = area
        point = ((left + right) // 2, (top + bottom) // 2 + offset * ((bottom - top) // 4))
        return match, point

    match = _recognize(frame, (page,))
    if match is None:
        return None
    # 多个可点区域的奖励页，补点统一使用下方空白处。
    left, top, right, bottom = match[2][-1]
    point = ((left + right) // 2 + offset * ((right - left) // 4), (top + bottom) // 2)
    return match, point


def _poll_interval(expected, previous):
    if previous is not None and previous[0] == "map":
        return ISLAND_RECHECK_INTERVAL
    if "map" in expected:
        return MAP_POLL_INTERVAL
    return POLL_INTERVAL


def _bounty_buttons(frame):
    if frame is None or frame.shape[:2] != (720, 1280):
        return None
    accept = _find(frame, "bounty_accept")
    if accept is None:
        return None
    reject = _find(frame, "bounty_reject")
    # 同一弹窗的两个按钮上下排列，单个通用按钮命中不足以识别邀请。
    if reject is not None and abs(accept[0] - reject[0]) <= 25 and 60 <= reject[1] - accept[1] <= 120:
        return accept, reject
    return None


def _wait_for_page(expected, timeout, stop_event, *, previous=None, click_callback=None,
                   click_match=None, accept_bounty_magatama=False, progress_callback=None):
    click_match = click_match or _click_match
    deadline = time.monotonic() + timeout
    island_clicked = previous is not None and previous[0] == "map"
    leaving = previous is not None and previous[3] == "leave"
    leaving_treasure_or_hub = leaving and previous[0] in ("treasure", "hub")
    retry_limit = ISLAND_RETRY_LIMIT if island_clicked else len(RETRY_POINT_OFFSETS)
    retry_delay = TRANSITION_RECHECK_DELAY
    if leaving_treasure_or_hub:
        retry_limit = 1
        retry_delay = ISLAND_LEAVE_RETRY_DELAY
    retry_at = None if island_clicked else time.monotonic() + retry_delay
    retries = 0
    poll_interval = _poll_interval(expected, previous)
    bounty_budget = BOUNTY_TIMEOUT

    def capture():
        nonlocal deadline, bounty_budget
        frame = DEVICE.screenshot()
        buttons = _bounty_buttons(frame)
        if buttons is None:
            return frame, True

        # 给前景弹窗留出独立预算，处理完再继续等待原来的页面。
        if progress_callback:
            progress_callback("bounty", True)
        start = time.monotonic()
        bounty_deadline = start + bounty_budget
        while buttons is not None:
            remaining = bounty_deadline - time.monotonic()
            if remaining <= 0:
                report_game_stall("悬赏协作邀请未能关闭", frame=frame)
                return frame, False
            _wait(min(BOUNTY_RECHECK_DELAY, remaining), stop_event)
            frame = DEVICE.screenshot()
            buttons = _bounty_buttons(frame)
            if buttons is not None and time.monotonic() < bounty_deadline:
                accept = accept_bounty_magatama and _find(frame, "bounty_jade") is not None
                template = "bounty_accept" if accept else "bounty_reject"
                area = buttons[0] if accept else buttons[1]
                _wait(0, stop_event)
                if not click_match(("bounty", None, (area,), template), click_callback):
                    return frame, False
                if progress_callback:
                    progress_callback("action", template)

        if progress_callback:
            progress_callback("bounty", False)
        elapsed = time.monotonic() - start
        bounty_budget -= elapsed
        deadline += elapsed
        return frame, True

    if island_clicked:
        _wait(random.uniform(*ISLAND_AFTER_CLICK_DELAY), stop_event)
    elif leaving:
        # 离开后画面会短暂停顿，等转场更新再识别，避免把旧按钮当作仍可点击。
        _wait(LEAVE_TRANSITION_DELAY, stop_event)
    while time.monotonic() < deadline:
        _wait(0, stop_event)
        next_poll = time.monotonic() + poll_interval
        frame, cleared = capture()
        if not cleared:
            return None
        if frame is not None:
            if frame.shape[:2] != (720, 1280):
                report_failure("请将游戏分辨率设置为 1280×720", frame=frame)
                return None
            match = _recognize(frame, expected)
            if match is not None:
                return match
            if leaving_treasure_or_hub and retries < retry_limit and _is_map(frame):
                # 地图已出现，后续只等可识别的岛名或首领，不再补点离开。
                retry_limit = 0
            if expected == ENTRY_PAGES and _match(frame, StartupAssets.I_MAIN):
                report_failure("截到的是庭院，请检查所选 MuMu 实例并进入六道之门", frame=frame)
                return None
            if previous is not None and retries < retry_limit:
                if retry_at is None:
                    # 点岛后先确认仍在地图，下一帧再定位并补点。
                    if _is_map(frame):
                        retry_at = next_poll
                elif time.monotonic() >= retry_at:
                    target = _retry_target(frame, previous, retries)
                    if target is not None:
                        retry_match, point = target
                        _wait(0, stop_event)
                        sent = click_match(retry_match, click_callback, point)
                        if sent is False:
                            return None
                        if sent is None:
                            target = None
                        else:
                            retries += 1
                            if progress_callback:
                                progress_callback("retry", retry_match[3])
                    if island_clicked:
                        retry_at = None
                        if target is not None:
                            _wait(random.uniform(*ISLAND_AFTER_CLICK_DELAY), stop_event)
                    else:
                        delay = TRANSITION_RECHECK_DELAY * (2 ** retries if target is not None else 1)
                        retry_at = time.monotonic() + delay
                        if leaving and target is not None:
                            _wait(LEAVE_TRANSITION_DELAY, stop_event)
        elif island_clicked:
            retry_at = None
        _wait(max(0, next_poll - time.monotonic()), stop_event)

    if leaving:
        _wait(0, stop_event)
        frame, cleared = capture()
        if not cleared:
            return None
        if frame is not None and frame.shape[:2] == (720, 1280):
            cancel = _recognize(frame, ("summon_cancel",))
            if cancel is not None:
                _wait(0, stop_event)
                if not click_match(cancel, click_callback):
                    return None
                if progress_callback:
                    progress_callback("action", "summon_cancel")
                _wait(TRANSITION_RECHECK_DELAY, stop_event)
                frame, cleared = capture()
                if not cleared:
                    return None
            if (frame is not None and frame.shape[:2] == (720, 1280)
                    and (cancel is None or _find(frame, "summon_cancel") is None)):
                match = _recognize(frame, expected)
                if match is not None:
                    return match

    if previous is not None:
        _, node, _, template = previous
        label = node or TEMPLATE_LABELS[template]
        report_game_stall(f"点击「{label}」后，等待下一界面超时（已补点 {retries} 次）")
    else:
        report_game_stall("等待六道之门界面超时")
    return None


def run(max_runs, stop_event=None, click_callback=None, *, timing_callback=None, touch_callback=None,
        accept_bounty_magatama=False, progress_callback=None):
    if type(max_runs) is not int or max_runs < 1:
        raise ValueError("最多通关次数必须为正整数")
    if stop_event is not None and stop_event.is_set():
        return True
    if not automation.connect_to_mumu():
        report_failure("无法连接 MuMu ADB，请检查模拟器设置")
        return False

    completed = 0
    opened_from_entry = False
    started_at = None
    timed_runs = 0
    total_elapsed = 0.0
    expected = ENTRY_PAGES
    reselect_deadline = None
    timeout = PAGE_TIMEOUT
    previous = None
    previous_interval = automation.config.get("screenshot_speed", .5)
    set_stage("识别六道之门")
    resources = ExitStack()
    try:
        adb_tap = resources.enter_context(automation.adb_tap_shell())
        using_minitouch = automation.get_minitouch() is not None

        def tap_with_fallback(x, y):
            nonlocal using_minitouch
            if using_minitouch:
                device = automation.get_minitouch()
                result = device.tap(x, y) if device is not None else None
                if result is not None:
                    return result
                using_minitouch = False
                if touch_callback is not None:
                    touch_callback("Minitouch 不可用，改用 ADB")
            if adb_tap is not None:
                return adb_tap(x, y)
            return DEVICE.click(x, y, retry_on_failure=False, pre_delay=False)

        island_tap = tap_with_fallback if using_minitouch else adb_tap
        click_match = partial(_click_match, island_tap=island_tap) if island_tap else _click_match
        while True:
            automation.config["screenshot_speed"] = _poll_interval(expected, previous)
            match = _wait_for_page(expected, timeout, stop_event,
                                   previous=previous, click_callback=click_callback, click_match=click_match,
                                   accept_bounty_magatama=accept_bounty_magatama,
                                   progress_callback=progress_callback)
            if match is None:
                return False
            page, node, _, _ = match
            if page == "start" and expected == ("start",):
                completed += 1
                if started_at is not None:
                    elapsed = time.monotonic() - started_at
                    started_at = None
                    timed_runs += 1
                    total_elapsed += elapsed
                    if timing_callback is not None:
                        timing_callback(elapsed, total_elapsed / timed_runs, timed_runs)
                if progress_callback:
                    progress_callback("completed", completed)
                if completed == max_runs:
                    return True
            if progress_callback:
                progress_callback("page", page, node)
            if node or page in PAGE_NODES:
                set_stage(node or PAGE_NODES[page])
            elif page in START_PAGES:
                set_stage("开启六道之门")
            elif page == "resume":
                set_stage("继续六道之门")

            click_delay = 0 if page == "map" else random.uniform(.12, .20)
            if page == "combat_reward":
                click_delay += .20
            _wait(click_delay, stop_event)
            sent = click_match(match, click_callback)
            if sent is None:
                # 不沿用上一页的补点目标，也不进入岛内等待。连续拦截仍受超时限制。
                if reselect_deadline is None:
                    reselect_deadline = time.monotonic() + PAGE_TIMEOUT
                _wait(MAP_POLL_INTERVAL, stop_event)
                timeout = reselect_deadline - time.monotonic()
                if timeout <= 0:
                    report_game_stall("等待安全选岛位置超时")
                    return False
                expected, previous = ROUTE_PAGES, None
                continue
            if not sent:
                return False
            reselect_deadline = None
            if progress_callback:
                progress_callback("action", page, node)
            if page == "start":
                opened_from_entry = True
            elif page == "lineup" and opened_from_entry:
                started_at = time.monotonic()
                opened_from_entry = False
            previous = match
            expected = NODE_PAGES[node] if page == "map" else NEXT_PAGES[page]
            timeout = PAGE_TIMEOUT
            if page in ("normal_challenge", "elite_challenge", "boss"):
                _wait(10 if page == "boss" else 5, stop_event)
                timeout = BATTLE_TIMEOUT
    except TaskCancelled:
        return True
    finally:
        automation.config["screenshot_speed"] = previous_interval
        resources.close()

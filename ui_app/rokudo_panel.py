"""六道之门的展示状态只在页面事件循环中更新。"""
import math
import os
import time

import flet as ft

from tasks.RokuDo.assets import TEMPLATE_LABELS
from ui_app.components import build_log_view
from ui_app.constants import COLORS


ACTIONS = {
    "start": "开启六道之门", "confirm": "确认开启", "resume": "继续上次探索",
    "lineup": "确认出战阵容", "relic": "选择法器", "initial_buff": "选择初始增益",
    "mystery": "离开神秘之岛", "shop": "离开宁息之岛", "treasure": "离开混沌宝匣",
    "hub": "离开淬炼之域", "normal_monster": "选择普通敌人", "elite_monster": "选择精英敌人",
    "normal_challenge": "挑战普通敌人", "elite_challenge": "挑战精英敌人", "boss": "挑战首领",
    "normal_buff": "选择战斗奖励", "elite_buff_first": "选择第一轮精英奖励",
    "elite_buff_second": "选择第二轮精英奖励", "combat_reward": "领取战斗奖励",
    "blessing": "使用万相赐福", "final_reward": "领取通关奖励", "results": "结算本次探索",
    "bounty_accept": "接受勾协", "bounty_reject": "拒绝悬赏邀请", "summon_cancel": "取消唤息",
}
ISLANDS = {"神秘": "神秘之岛", "宁息": "宁息之岛", "混沌": "混沌之岛", "鏖战": "鏖战之岛"}
POLICIES = {"reject_all": "全部拒绝", "magatama_only": "仅接受勾协"}
FIELD_WIDTH, FIELD_HEIGHT = 168, 34


def duration(seconds):
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours:02d}:" if hours else "") + f"{minutes:02d}:{secs:02d}"


class RokudoPanel:
    def __init__(self, settings, save):
        self.save = save
        self.log_limit = max(1, int(settings.get("log_max_lines", 300)))
        self.running = self.stopping = False
        self.started = self.animation_start = None
        self.max_runs = ft.TextField(
            value=str(settings.get("rokudo_max_runs", "")), hint_text="输入次数",
            keyboard_type=ft.KeyboardType.NUMBER, dense=True, on_blur=self.persist,
            # Flet 的紧凑数字输入框在 34px 行高中默认基线偏高。
            border=ft.InputBorder.NONE, text_vertical_align=0.5,
            text_size=14, color=COLORS["text"],
            content_padding=ft.Padding.only(left=8, right=8, top=5),
            # 底色由整行的外框绘制，避免输入区单独叠加悬停色。
            width=FIELD_WIDTH, height=FIELD_HEIGHT, filled=False, hover_color="transparent",
            hint_style=ft.TextStyle(size=14, color=COLORS["muted"]),
        )
        self.validation = ft.Text(size=12, color=COLORS["error"], visible=False)
        policy = settings.get("rokudo_bounty_policy")
        self.policy_key = policy if policy in POLICIES else "reject_all"
        self.policy_label = ft.Text(POLICIES[self.policy_key], size=14, color=COLORS["text"], expand=True)
        self.chevron = ft.Icon(ft.Icons.KEYBOARD_ARROW_DOWN_ROUNDED, size=18, color=COLORS["muted"])
        self.policy = ft.PopupMenuButton(
            content=ft.Container(ft.Row([self.policy_label, self.chevron],
                                         vertical_alignment=ft.CrossAxisAlignment.CENTER),
                                 padding=ft.Padding.only(left=12, right=9)),
            # 空字符串关闭 Flutter 的默认 “Show menu” 提示。
            tooltip="", width=FIELD_WIDTH, height=FIELD_HEIGHT, padding=0,
            menu_position=ft.PopupMenuPosition.UNDER,
            shape=ft.RoundedRectangleBorder(radius=7), elevation=3,
            items=[ft.PopupMenuItem(content=label, data=key, height=36, checked=key == self.policy_key,
                                    on_click=self.select_policy) for key, label in POLICIES.items()],
        )
        self.count = ft.Text(size=14, font_family="Consolas")
        self.bar = ft.ProgressBar(value=0, bar_height=5, border_radius=4, bgcolor=COLORS["border"])
        self.elapsed_label = ft.Text("已运行", size=13, color=COLORS["muted"], expand=True)
        self.values = [ft.Text(size=14, font_family="Consolas" if i < 3 else None) for i in range(4)]
        self.metrics = [ft.Row([label, value], visible=i == 0)
                        for i, (label, value) in enumerate(zip(
                            [self.elapsed_label, *[ft.Text(s, size=13, color=COLORS["muted"], expand=True)
                                                   for s in ("上局用时", "平均用时", "预计剩余")]], self.values))]
        self.stats = ft.Column([ft.Row([ft.Text("通关进度", size=13, expand=True), self.count]),
                                self.bar, *self.metrics], spacing=6, visible=False)
        self.reason = ft.Text(size=13, color="#C4D1DB", expand=True, selectable=True)
        self.picture = ft.TextButton(content="查看截图", visible=False, on_click=self.open_picture)
        self.issue = ft.Row([
            ft.Icon(ft.Icons.INFO_OUTLINE_ROUNDED, size=16, color=COLORS["warning"]),
            self.reason, self.picture,
        ], spacing=8, visible=False)

        def setting_row(label, control):
            value = ft.Container(control, width=FIELD_WIDTH, height=FIELD_HEIGHT,
                                 bgcolor="#10FFFFFF", border_radius=6, clip_behavior=ft.ClipBehavior.ANTI_ALIAS)
            return ft.Row([ft.Text(label, size=14, color=COLORS["text"], expand=True), value],
                          vertical_alignment=ft.CrossAxisAlignment.CENTER)

        self.options = ft.Column([setting_row("目标通关次数", self.max_runs),
                                  self.validation,
                                  setting_row("悬赏邀请策略", self.policy), self.stats,
                                  self.issue], spacing=12, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.log = build_log_view(spacing=6)
        self._log_sequence = 0
        self.empty = ft.Column([ft.Icon(ft.Icons.TERMINAL_ROUNDED, color=COLORS["muted"]),
                                ft.Text("等待任务启动", color=COLORS["muted"], size=13)],
                               expand=True, alignment=ft.MainAxisAlignment.CENTER,
                               horizontal_alignment=ft.CrossAxisAlignment.CENTER)
        self.logs = ft.Column([self.empty, self.log], expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self.log.visible = False

    async def select_policy(self, event):
        if self.running:
            return
        self.policy_key = event.control.data
        self.policy_label.value = POLICIES[self.policy_key]
        for item in self.policy.items:
            item.checked = item.data == self.policy_key
        await self.persist(event)

    def validate(self):
        self.validation.visible = "rokudo_max_runs" not in self.settings_values()
        self.validation.value = "请输入大于 0 的整数"
        return not self.validation.visible

    async def persist(self, _event):
        try:
            values = self.settings_values()
            self.save(values)
            self.validate()
        except OSError:
            self.validation.value = "未能保存六道之门设置"
            self.validation.visible = True

    def settings_values(self):
        values = {"rokudo_bounty_policy": self.policy_key}
        try:
            runs = int(self.max_runs.value or "")
            if runs > 0:
                values["rokudo_max_runs"] = runs
        except ValueError:
            pass
        return values

    def show(self, visible):
        self.options.visible = self.logs.visible = visible
        self.max_runs.cursor_color = COLORS["active"]
        self.policy.bgcolor = COLORS["panel_alt"]
        if self.running and not self.stopping:
            self.bar.color = COLORS["active"]

    def show_issue(self, reason=None, picture=None):
        self.reason.value = reason or ""
        self.picture.data = picture
        self.picture.visible = bool(picture)
        self.issue.visible = bool(reason)

    def write(self, text, color="text", *, divider=False):
        if len(self.log.controls) >= self.log_limit:
            self.log.controls.pop(0)
        self._log_sequence = getattr(self, "_log_sequence", 0) + 1
        key = f"rokudo-log-{self._log_sequence}"
        message = ft.Text(text, color=COLORS[color], size=14, selectable=True,
                          weight=ft.FontWeight.W_600 if color == "done" else None, expand=not divider)
        if divider:
            self.log.controls.append(ft.Row([ft.Divider(expand=True), message, ft.Divider(expand=True)], key=key))
        else:
            stamp = time.strftime("%H:%M:%S")
            self.log.controls.append(ft.Row([ft.Text(stamp, size=13, color=COLORS["muted"], font_family="Consolas"),
                                             message], key=key, spacing=12, vertical_alignment=ft.CrossAxisAlignment.START))
        self.log.visible = True
        self.empty.visible = False

    async def open_picture(self, _event):
        try:
            os.startfile(self.picture.data)
        except OSError:
            self.write("无法打开截图，请检查文件是否仍在保存目录中", "warning")

    def begin(self):
        self.target = int(self.max_runs.value)
        self.accept_jade = self.policy_key == "magatama_only"
        self.max_runs.read_only = self.policy.disabled = self.running = self.stats.visible = True
        self.chevron.visible = self.stopping = False
        self.show_issue()
        self.completed = 0
        self.started = time.monotonic()
        self.animation_start = self.last = self.average = None
        self.bar.value = 0
        self.bar.color = COLORS["active"]
        self.elapsed_label.value = "已运行"
        self.values[0].value = "00:00"
        self.count.value = f"0 / {self.target}"
        for row in self.metrics[1:]:
            row.visible = False
        self.log.controls.clear()
        self.write(f"开始探索，目标通关 {self.target} 次")
        self.new_round()

    def new_round(self):
        self.write(f"第 {self.completed + 1} 次探索", "active", divider=True)

    def stop(self):
        self.stopping = True

    def tick(self):
        if not self.running and self.animation_start is None:
            return False
        now = time.monotonic()
        changed = False
        if self.animation_start is not None:
            fraction = min(1, (now - self.animation_start) / .3)
            self.bar.value = (self.completed - (1 - fraction) ** 2) / self.target
            if fraction >= 1:
                self.animation_start = None
            changed = True
        if self.running:
            elapsed = int(now - self.started)
            if self.values[0].value != duration(elapsed):
                self.values[0].value = duration(elapsed)
                changed = True
        return changed

    def event(self, kind, *args):
        if not self.running:
            return
        if kind == "click":
            template, (x, y) = args
            self.write(f"模板 {TEMPLATE_LABELS.get(template, template)}，点击位置 ({x}, {y})", "muted")
        elif kind == "touch":
            self.write(args[0], "warning")
        elif kind == "timing":
            self.last, self.average, _ = args
            self.values[1].value, self.values[2].value = duration(self.last), duration(self.average)
            self.metrics[1].visible = self.metrics[2].visible = True
        elif kind == "completed":
            self.completed = args[0]
            self.animation_start = time.monotonic()
            self.count.value = f"{self.completed} / {self.target}"
            suffix = f"用时 {duration(self.last)}" if self.last is not None else "途中接管，未计入平均用时"
            self.write(f"✓ 第 {self.completed} 次通关 · {suffix}", "done")
            self.last = None
            if self.completed < self.target:
                if self.average is not None:
                    minutes = math.ceil(self.average * (self.target - self.completed) / 60)
                    self.values[3].value = f"约 {minutes} 分钟"
                    self.metrics[3].visible = True
                self.new_round()
        elif kind == "retry":
            self.write(f"重试 · {TEMPLATE_LABELS.get(args[0], args[0])}", "warning")
        elif kind == "action":
            page = args[0]
            text = ("前往" + ISLANDS.get(args[1], args[1])) if page == "map" else ACTIONS.get(page, page)
            color = {"bounty_accept": "active", "bounty_reject": "muted"}.get(page, "text")
            self.write(text, color)

    def finish(self, success, stopped, reason, picture):
        self.tick()
        self.stopping = self.running = self.max_runs.read_only = self.policy.disabled = False
        self.chevron.visible = True
        self.elapsed_label.value = "总用时"
        self.metrics[3].visible = False
        if stopped:
            text, color = f"已停止，本次完成 {self.completed} 次通关", "muted"
        elif success:
            text, color = f"✓ 已完成 {self.completed} 次通关，已返回开启页", "done"
        else:
            reason = reason or "请检查游戏画面"
            self.show_issue(reason.removesuffix("（已补点 0 次）"), picture)
            text, color = f"探索中断，{reason}", "error"
        self.bar.color = COLORS[color]
        self.write(text, color)

"""同心队设置页，支持拖放和依次点选。"""

from datetime import datetime

import flet as ft

import main as controller
from controller.heart_teams import EXTERNAL, HeartTeams
from ui_app.constants import COLORS


def _text(value, size=13, color="text", **kwargs):
    return ft.Text(value, size=size, color=COLORS[color], max_lines=1,
                   overflow=ft.TextOverflow.ELLIPSIS, **kwargs)


def _icon(icon, tip, handler):
    return ft.IconButton(icon=icon, tooltip=tip, icon_size=17, icon_color=COLORS["muted"],
                         width=32, height=32, padding=4, on_click=handler)


class HeartTeamEditor:
    def __init__(self, dashboard):
        self.ui = dashboard
        self.region = controller.SAME_REGION
        self.model = None
        self.selected = None
        self.editing = None
        self.tabs = ft.Row(spacing=2)
        self.hint = _text("", 12, "muted")
        self.count = _text("待编队", weight=ft.FontWeight.W_600)
        self.search = ft.TextField(
            hint_text="搜索账号或系统", prefix_icon=ft.Icons.SEARCH_ROUNDED,
            dense=True, text_size=13, height=40, border_radius=9,
            border_color=COLORS["border"], on_change=lambda _: self._render_pool(),
        )
        self.pool = ft.ListView(expand=True, spacing=6)
        self.teams = ft.ListView(expand=True, spacing=12)
        self.drop_pool = ft.DragTarget(
            content=ft.Container(content=self.pool, expand=True, border_radius=10, padding=3),
            on_will_accept=self._highlight, on_leave=self._clear_highlight,
            on_accept=lambda event: self._drop(event, None), expand=True,
        )
        self.add_button = ft.Button(
            content="新建队伍", icon=ft.Icons.ADD_ROUNDED, on_click=self._add,
            bgcolor=COLORS["active"], color=COLORS["page"],
        )
        body = ft.Column([
            _text("按游戏内已有队伍分配身份，调整后自动保存。移出角色会关闭该角色的同心队任务。", 12, "muted"),
            ft.Row([
                ft.Column([self.count, self.search, self.drop_pool], width=246, spacing=10),
                ft.VerticalDivider(width=1, color=COLORS["border"]),
                self.teams,
            ], expand=True, spacing=16, vertical_alignment=ft.CrossAxisAlignment.STRETCH),
            self.hint,
        ], expand=True, spacing=14)
        self.panel = dashboard._panel(
            "同心队", ft.Icons.GROUPS_ROUNDED, body, heading_extra=self.tabs,
            actions=self.add_button,
        )
        self.panel.disabled = dashboard.running

    def reload(self):
        self.selected = self.editing = None
        try:
            state, _ = controller.load_state(controller.STATUS_PATH)
            self.model = HeartTeams(state, self.region)
        except (ValueError, OSError) as exc:
            self.model = None
            self._render(f"读取账号失败，重新进入同心队可重试。{exc}")
            return
        self._render()

    def _switch(self, event):
        self.region = event.control.data
        self.search.value = ""
        self.reload()

    def _save(self, edit):
        if self.ui.running or self.model is None:
            return False
        try:
            # 进度可能刚更新过，不能回写打开页面时的整份状态。
            state, _ = controller.load_state(controller.STATUS_PATH)
            model = HeartTeams(state, self.region)
            if model.teams != self.model.teams or model.roles.keys() != self.model.roles.keys():
                self.reload()
                self._render("账号或队伍已变更，已刷新，请重新操作")
                return False
            edit(model)
            model.apply()
            controller.save_state(state, controller.STATUS_PATH)
        except (OSError, ValueError, IndexError, KeyError) as exc:
            self._render(f"未保存，{exc}")
            return False
        self.selected = self.editing = None
        self.model = model
        self.ui.task_settings_state = state
        self.ui.task_settings_message.value = ""
        self.ui._apply_task_settings_selection()
        self.ui.refresh_cards(update=False)
        self._render()
        return True

    async def _add(self, _):
        if self._save(HeartTeams.add):
            self.ui._safe_update()
            await self.teams.scroll_to(offset=-1)

    @staticmethod
    def _highlight(event):
        if event.accept:
            event.control.content.bgcolor = COLORS["active"]

    @staticmethod
    def _clear_highlight(event):
        event.control.content.bgcolor = None

    def _drop(self, event, target):
        self._clear_highlight(event)
        if getattr(event, "src", None) is None or event.src.group != self.drop_pool.group:
            return
        source = event.src.data
        if source != target and (target is not None or isinstance(source[0], int)):
            self._save(lambda model: model.move(source, target))

    def _select(self, source):
        if self.selected is None or source == self.selected:
            self.selected = None if self.selected else source
        elif isinstance(source[0], str):
            self.selected = source
        else:
            self._save(lambda model: model.move(self.selected, source))
            return
        self._render()

    def _render(self, error=""):
        self.tabs.controls = [
            ft.Container(
                content=_text(label, 13, "active" if key == self.region else "muted"),
                data=key, on_click=self._switch, padding=ft.Padding.symmetric(horizontal=16, vertical=7),
                bgcolor=COLORS["active_bg"] if key == self.region else None, border_radius=8,
            )
            for key, label in controller.REGION_STATE_KEYS.items()
        ]
        self.drop_pool.group = f"heart-{self.region}"
        self.drop_pool.content.bgcolor = None
        self.add_button.disabled = self.model is None
        self.search.disabled = self.model is None
        self._render_pool()
        self.teams.controls = []
        if self.model is not None:
            self.teams.controls = [self._team(i, team) for i, team in enumerate(self.model.teams)]
            if not self.teams.controls:
                self.teams.controls = [ft.Container(
                    padding=ft.Padding.only(top=125),
                    content=ft.Column([
                        ft.Icon(ft.Icons.GROUPS_OUTLINED, color=COLORS["muted"], size=44),
                        _text("还没有队伍", 16, weight=ft.FontWeight.W_600),
                        _text("点击右上角「新建队伍」，分配一位队长和两位成员", 12, "muted"),
                    ], horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                )]
        hint = "拖动角色或先点角色再点位置。拖回左侧可移出，队内和队间都能交换位置。"
        if self.selected is not None:
            hint = ("请选择位置，原角色将移回左侧。再次点击已选角色可取消。"
                    if isinstance(self.selected[0], str) else "请选择新位置，已有角色会互换。再次点击已选角色可取消。")
        self.hint.value = error or hint
        self.hint.color = COLORS["error" if error else "active" if self.selected else "muted"]

    def _render_pool(self):
        self.pool.controls = []
        self.count.value = "待编队"
        if self.model is None:
            return
        used = self.model.positions()
        roles = [key for key in self.model.roles if key not in used and self.model.available(key)]
        self.count.value = f"待编队  {len(roles)}"
        query = (self.search.value or "").strip().casefold()
        self.pool.controls = [
            self._card(key, key) for key in roles if query in " ".join(key).casefold()
        ]
        if not self.pool.controls:
            message = "没有匹配的角色" if query else "全部角色已编队"
            if not query and self.region == controller.CROSS_REGION and not any(
                self.model.available(key) for key in self.model.roles
            ):
                message = "请先在任务设置中启用跨区账号"
            self.pool.controls = [_text(message, 12, "muted")]

    def _set_editing(self, index):
        self.editing = index
        self._render()

    def _team(self, index, team):
        if self.editing == index:
            field = ft.TextField(value=team["name"], dense=True, autofocus=True, text_size=14,
                                 height=38, expand=True)
            def rename(_):
                self._save(lambda model: model.rename(index, field.value))
            field.on_submit = rename
            title = [field, _icon(ft.Icons.CHECK_ROUNDED, "保存队名", rename),
                     _icon(ft.Icons.CLOSE_ROUNDED, "取消", lambda _: self._set_editing(None))]
        else:
            title = [_text(team["name"], 15, weight=ft.FontWeight.W_600),
                     _icon(ft.Icons.EDIT_OUTLINED, "修改队名", lambda _: self._set_editing(index)),
                     ft.Container(expand=True)]

        def toggle(event):
            self._save(lambda model: model.teams[index].update(enabled=event.control.value))

        title.extend([
            ft.Switch(value=team["enabled"], active_color=COLORS["active"],
                      tooltip="启用整队同心队任务", on_change=toggle),
            _icon(ft.Icons.DELETE_OUTLINE_ROUNDED, "删除空队伍",
                  lambda _: self._save(lambda model: model.remove(index))),
        ])
        slots = [
            ft.Column([
                _text("队长" if j == 0 else "成员", 12, "muted"),
                self._slot((index, j), role),
            ], expand=True, spacing=5)
            for j, role in enumerate(team["slots"])
        ]
        return ft.Container(
            content=ft.Column([ft.Row(title, spacing=3, height=38), ft.Row(slots, spacing=10)], spacing=6),
            border=ft.Border.all(1, COLORS["border"]), border_radius=12, padding=12,
            bgcolor=COLORS["panel_alt"],
        )

    def _slot(self, position, role):
        if role is None:
            content = ft.Container(
                height=84, bgcolor=COLORS["panel_alt"],
                border=ft.Border.all(1, COLORS["active"] if self.selected else COLORS["border"]),
                border_radius=9, padding=10,
                content=ft.Row([
                    _text("放到这里" if self.selected else "空位", 13, "muted", expand=True),
                    _icon(ft.Icons.PERSON_ADD_ALT_1_ROUNDED, "设为外部队友，不执行任务",
                          lambda _: self._save(lambda model: model.move(EXTERNAL, position))),
                ]),
                on_click=lambda _: self._select(position) if self.selected else None,
            )
        else:
            content = self._card(role, position)
        return ft.DragTarget(
            content=ft.Container(content=content, padding=2, border_radius=11),
            group=self.drop_pool.group, on_will_accept=self._highlight, on_leave=self._clear_highlight,
            on_accept=lambda event: self._drop(event, position),
        )

    def _detail(self, key, source):
        if key == EXTERNAL:
            return "不执行任务", ""
        if not self.model.available(key):
            return "跨区账号已关闭", "请在任务设置中启用跨区账号"
        system = self.model.roles[key]
        cross = self.region == controller.CROSS_REGION
        record = system.get("cross_region_tasks", {}) if cross else system
        task = controller.HEART_TEAM_TASK
        if key == source:
            role = controller.heart_team_role(record)
            enabled = controller.cross_region_task_is_enabled if cross else controller.task_is_enabled
            if role and enabled(system, task):
                return "单独执行 · " + controller.HEART_TEAM_ROLE_DETAILS[role], ""
            return "", ""
        if source[1] == 0:
            now = datetime.now().astimezone()
            done, target = controller.battle_progress(record, task, now)
            return f"今日战斗  {done} / {target or controller.heart_team_battle_target(now)}", ""
        timestamp = controller.task_record_time(record, task)
        detail = datetime.fromisoformat(timestamp).astimezone().strftime("预存  %m-%d %H:%M") if timestamp else "暂无预存记录"
        return detail, record.get(task, {}).get("reserve_warning") or ""

    def _card(self, key, source):
        in_team = source != key
        selected = source == self.selected
        account, system = ("外部队友", "") if key == EXTERNAL else key
        detail, warning = self._detail(key, source)
        title = f"{account} · {system}" if system else account
        lines = [_text(account, weight=ft.FontWeight.W_600)]
        if in_team and system:
            lines.append(_text(system, 11, "muted"))
        status = detail if in_team else "  ·  ".join(filter(None, (system, detail)))
        lines.append(_text(status, 12, "warning" if warning else "muted"))
        row = [ft.Column(lines, spacing=2, expand=True, alignment=ft.MainAxisAlignment.CENTER)]
        if in_team:
            row.append(_icon(ft.Icons.CLOSE_ROUNDED, "移出队伍", lambda _: self._save(
                lambda model: model.move(source, None))))
        else:
            row.insert(0, ft.Icon(ft.Icons.DRAG_INDICATOR_ROUNDED, size=16, color=COLORS["muted"]))
        return ft.Draggable(
            group=self.drop_pool.group, data=source, max_simultaneous_drags=1,
            content=ft.Container(
                content=ft.Row(row, spacing=4), height=84 if in_team else 58, padding=8,
                tooltip=title + (f"\n{warning}" if warning else ""),
                border_radius=9, bgcolor=COLORS["active_bg" if selected else "pending_bg"],
                border=ft.Border.all(1, COLORS["active" if selected else "border"]),
                on_click=lambda _: self._select(source),
            ),
            content_feedback=ft.Container(content=_text(title), bgcolor=COLORS["active_bg"],
                                          width=200, border_radius=9, padding=12),
        )

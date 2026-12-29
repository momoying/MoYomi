"""同心队编排。队伍按区独立，执行器继续读取各角色的身份和任务开关。"""

from __future__ import annotations

from .constants import CROSS_REGION, HEART_TEAM_TASK, VALID_REGIONS
from .state_store import cross_region_is_enabled, cross_region_task_state, set_heart_team_role

Role = tuple[str, str]
Position = tuple[int, int]
EXTERNAL = "external"


class HeartTeams:
    def __init__(self, state: dict, region: str):
        if region not in VALID_REGIONS:
            raise ValueError("无效的同心队分区")
        self.state = state
        self.region = region
        self.roles = {
            (account, system): record
            for account, data in state["accounts"].items()
            for system, record in data["systems"].items()
        }
        self.teams = []
        seen = set()
        raw = state.get("heart_teams", {}).get(region, [])
        for team in raw if isinstance(raw, list) else []:
            if not isinstance(team, dict) or not isinstance(team.get("slots"), list):
                continue
            slots = [None, None, None]
            for index, value in enumerate(team["slots"][:3]):
                if value == EXTERNAL:
                    slots[index] = EXTERNAL
                elif isinstance(value, list) and len(value) == 2 and all(isinstance(v, str) for v in value):
                    key = tuple(value)
                    if key in self.roles and key not in seen:
                        slots[index] = key
                        seen.add(key)
            name = team.get("name")
            self.teams.append({
                "name": name.strip() if isinstance(name, str) and name.strip() else self._default_name(),
                "enabled": team.get("enabled", True) is True,
                "slots": slots,
            })

    def _default_name(self):
        names = {team["name"] for team in self.teams}
        number = 1
        while f"第 {number} 队" in names:
            number += 1
        return f"第 {number} 队"

    def positions(self) -> dict[Role, Position]:
        return {
            role: (i, j)
            for i, team in enumerate(self.teams)
            for j, role in enumerate(team["slots"])
            if isinstance(role, tuple)
        }

    def available(self, role: Role) -> bool:
        return role in self.roles and (
            self.region != CROSS_REGION or cross_region_is_enabled(self.roles[role])
        )

    def add(self):
        self.teams.append({"name": self._default_name(), "enabled": True, "slots": [None] * 3})

    def remove(self, index: int):
        if any(self.teams[index]["slots"]):
            raise ValueError("请先移出队内角色和外部队友")
        self.teams.pop(index)

    def rename(self, index: int, name: str):
        name = name.strip()
        if not name or len(name) > 16:
            raise ValueError("队名请填写 1 到 16 个字")
        if any(i != index and team["name"] == name for i, team in enumerate(self.teams)):
            raise ValueError("当前分区已有同名队伍")
        self.teams[index]["name"] = name

    def move(self, source: Role | Position | str, target: Position | None):
        """从角色列表放入、队内或跨队交换、移回列表。外部队友不关联账号。"""
        origin = None
        if source == EXTERNAL:
            if target is None or self.teams[target[0]]["slots"][target[1]] is not None:
                raise ValueError("请在空位添加外部队友")
            value = EXTERNAL
        elif isinstance(source[0], str):
            if not self.available(source) or source in self.positions():
                raise ValueError("角色已入队或未启用跨区账号")
            value = source
        else:
            origin = source
            value = self.teams[origin[0]]["slots"][origin[1]]
            if value is None:
                raise ValueError("当前位置没有角色")
        displaced = None
        if target is not None:
            slots = self.teams[target[0]]["slots"]
            displaced = slots[target[1]]
            slots[target[1]] = value
        if origin is not None:
            self.teams[origin[0]]["slots"][origin[1]] = displaced

    def apply(self):
        """只同步本区编队涉及的角色，保留未编队的旧配置和每个角色的历史。"""
        old = HeartTeams(self.state, self.region).positions()
        current = self.positions()
        cross = self.region == CROSS_REGION
        for key in old.keys() | current.keys():
            system = self.roles[key]
            record = cross_region_task_state(system, HEART_TEAM_TASK) if cross else system
            position = current.get(key)
            role = None
            enabled = False
            if position is not None:
                team, slot = position
                role = "leader" if slot == 0 else "member"
                enabled = self.teams[team]["enabled"]
            set_heart_team_role(record, role)
            system["cross_region_task_enabled" if cross else "task_enabled"][HEART_TEAM_TASK] = enabled
        self.state.setdefault("heart_teams", {})[self.region] = [
            {**team, "slots": [list(key) if isinstance(key, tuple) else key for key in team["slots"]]}
            for team in self.teams
        ]

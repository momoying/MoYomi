"""UI 共享常量、样式与仓库路径。"""

from __future__ import annotations

from pathlib import Path

import flet as ft

import main as controller


ROOT_DIR = Path(__file__).resolve().parents[1]
HELPER_DIR = ROOT_DIR
CONFIG_DIR = ROOT_DIR / "config"
SETTINGS_PATH = CONFIG_DIR / "ui_settings.json"
TOOLS_DIR = ROOT_DIR / "tasks"
TOOL_MODULE_PATHS = {
    "story_skip": TOOLS_DIR / "StorySkip" / "story_skip.py",
    "secret_battle": TOOLS_DIR / "SecretBattle" / "secret_battle.py",
    "market_sniper": TOOLS_DIR / "MarketSniper" / "market_sniper.py",
    "super_oni": TOOLS_DIR / "SuperOni" / "super_oni.py",
    "rokudo": TOOLS_DIR / "RokuDo" / "rokudo.py",
    "duel_drop": TOOLS_DIR / "DuelDrop" / "duel_drop.py",
}

TOOL_LABELS = {
    "story_skip": "剧情跳过",
    "secret_battle": "一键秘闻",
    "market_sniper": "抢商品",
    "super_oni": "超鬼王刷票",
    "rokudo": "六道之门",
    "duel_drop": "斗技掉分",
}

TOOL_DESCRIPTIONS = {
    "duel_drop": "从斗技大厅启动。匹配后自动退出战斗，回到大厅时分数不高于目标即停止。单场扣分可能使分数低于目标。",
    "rokudo": "自动挑战茨木路线，支持从开启页、继续页或探索途中启动。",
    "super_oni": "从觉醒一层界面启动，自动锁定阵容，按各实例选择设置觉醒加成；达到 50/50 后关闭使用的加成，返回觉醒一层停止。",
    "story_skip": (
        "自动识别并处理剧情跳过、对话气泡、挑战、"
        "战斗准备和战斗奖励。每帧最多点击一个最高优先级目标。"
    ),
    "secret_battle": (
        "重复挑战当前秘闻层；获得黑蛋、协战次数耗尽或挑战失败时自动停止。\n"
        "鹿丸可过：红叶，雨女，大天狗，海坊主，青行灯，吸血姬，彼岸花，清姬，雪童子，青蛙瓷器，犬神，河童"
    ),
    "market_sniper": (
        "在寄售屋藏品页随机点击藏品预览，按设定次数刷新列表；"
        "发现商品后随机点击第一行并购买。每次刷新前随机等待 5–6 秒。"
    ),
}

DEFAULT_ADB_PATH = r"D:\Program Files\Netease\MuMu\nx_main\adb.exe"

DEFAULT_MUMU_PATH = r"D:\Program Files\Netease\MuMu"

MUMU_MANAGER_PATH = Path(DEFAULT_MUMU_PATH) / "nx_main" / "MuMuManager.exe"

DEFAULT_SETTINGS = {
    "same_region_name": "",
    "cross_region_name": "",
    "screenshot_interval": 0.5,
    "touch_method": "adb",
    "battle_detection_interval": 2.0,
    "log_max_lines": 300,
    "recovery_retry_count": 1,
    "recovery_timeout_seconds": 90.0,
    "recovery_unknown_grace_seconds": 10.0,
    "error_screenshot_keep_count": 20,
    "adb_path": DEFAULT_ADB_PATH,
    "mumu_path": DEFAULT_MUMU_PATH,
    "mumu_index": None,
    "adb_port": None,
    "secret_battle_attempts": 0,
    "market_sniper_refresh_count": 0,
    "wallpaper_path": "",
    "wallpaper_opacity": 0.46,
    "wallpaper_blur": 4.0,
    "wallpaper_fit": "cover",
    "monet_enabled": True,
    "monet_palette": {},
    "hide_unavailable_tasks": False,
    "serverchan_enabled": False,
}

COLORS = {
    "page": "#090E1A",
    "panel": "#111827",
    "panel_alt": "#151E2E",
    "border": "#263247",
    "text": "#E6EDF7",
    "muted": "#8997AC",
    "pending": "#64748B",
    "pending_bg": "#202A3A",
    "done": "#39D98A",
    "done_bg": "#123728",
    "active": "#4DA3FF",
    "active_bg": "#153A63",
    "error": "#FF647C",
    "error_bg": "#4A1D29",
    "warning": "#F6C85F",
    "warning_bg": "#443719",
    # 不可用/已关闭任务的图标色，以及主按钮上的文字色。
    "disabled": "#566174",
    "on_active": "#07111F",
}

BASE_COLORS = dict(COLORS)


def with_alpha(color: str, alpha: str) -> str:
    """给 #RRGGBB 颜色加上两位十六进制透明度前缀（Flet 使用 #AARRGGBB）。"""
    return f"#{alpha}{color.lstrip('#')[-6:]}"


def darken(color: str, amount: float) -> str:
    """把 #RRGGBB 颜色向黑色混合 amount（0~1），用于由主题面板色派生顶栏色。"""
    value = color.lstrip("#")[-6:]
    channels = (int(value[index:index + 2], 16) for index in (0, 2, 4))
    return "#" + "".join(f"{round(c * (1 - amount)):02X}" for c in channels)

TASK_HIGHLIGHT_STYLES = {
    "default": {
        "colors": ("#302A4A", "#263C50", "#45303F"),
        "border": "#D8B4FE",
        "width": 2,
    },
    "bounty_normal": {
        "colors": ("#283C55", "#2F5265", "#3B4668"),
        "border": "#93C5FD",
        "width": 2,
    },
    "bounty_sharing": {
        "colors": ("#7C2D12", "#BE123C", "#6D28D9"),
        "border": "#FFD166",
        "width": 3,
    },
    "merchant_50": {
        "colors": ("#392E21", "#463927"),
        "border": "#FFD166",
        "width": 2,
    },
    "merchant_60": {
        "colors": ("#113A41", "#164351"),
        "border": "#A5F3FC",
        "width": 2,
    },
    "merchant_70": {
        "colors": ("#163440", "#134051"),
        "border": "#67E8F9",
        "width": 2,
    },
    "merchant_80": {
        "colors": ("#17304B", "#213E61"),
        "border": "#60A5FA",
        "width": 2,
    },
    "merchant_90": {
        "colors": ("#192F47", "#233A52"),
        "border": "#74B4D7",
        "width": 1,
    },
    "merchant_shards": {
        "colors": ("#362B55", "#47316B"),
        "border": "#C4A6FF",
        "width": 2,
    },
}

MERCHANT_HIGHLIGHT_STYLES = {
    "blue_ticket_50": "merchant_50",
    "blue_ticket_60": "merchant_60",
    "blue_ticket_70": "merchant_70",
    "blue_ticket_80": "merchant_80",
    "blue_ticket_90": "merchant_90",
}

BOUNTY_HIGHLIGHT_STYLES = {
    "normal_magatama_collaboration": "bounty_normal",
    "sharing_magatama_collaboration": "bounty_sharing",
}

TASK_ICONS = {
    "mail_collected": ft.Icons.MAIL_ROUNDED,
    "liked": ft.Icons.THUMB_UP_ROUNDED,
    "coop_reward_completed": ft.Icons.HANDSHAKE_ROUNDED,
    "experience_monster_completed": ft.Icons.AUTO_AWESOME_ROUNDED,
    "one_tap_daily_completed": ft.Icons.DONE_ALL_ROUNDED,
    "bounty_checked": ft.Icons.SEARCH_ROUNDED,
    "merchant_checked": ft.Icons.STOREFRONT_ROUNDED,
    "guild_kirin_completed": ft.Icons.PETS_ROUNDED,
    controller.HEART_TEAM_TASK: ft.Icons.GROUPS_ROUNDED,
    controller.CONSIGNMENT_HOUSE_TASK: ft.Icons.SELL_ROUNDED,
}

UI_TASK_ORDER = (
    "mail_collected",
    "one_tap_daily_completed",
    "bounty_checked",
    "merchant_checked",
    "liked",
    "coop_reward_completed",
    "experience_monster_completed",
    "guild_kirin_completed",
    controller.HEART_TEAM_TASK,
)

WEEKLY_UI_TASK_ORDER = (controller.CONSIGNMENT_HOUSE_TASK,)

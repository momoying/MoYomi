"""本任务的图片、识别区域和固定操作坐标。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from module.base.assets import ImageAsset, TaskAssets
from tasks.CoopReward.assets import CoopRewardAssets


ASSET_DIR = Path(__file__).resolve().parent
RES_DIR = ASSET_DIR / "res"
TASKS_DIR = ASSET_DIR.parent
PROJECT_ROOT = ASSET_DIR.parents[1]
MODULE_RES_DIR = PROJECT_ROOT / "module" / "res"


@dataclass(frozen=True)
class StoryAction:
    key: str
    label: str
    templates: tuple[ImageAsset, ...] = ()


class StorySkipAssets(TaskAssets):
    # 确认跳过按钮
    I_CONFIRM_SKIP = ImageAsset(
        file=RES_DIR / "confirm_skip.png",
        region=((480, 290), (1040, 610)),
        threshold=0.8,
        name='confirm_skip',
    )

    # 剧情简介弹出动画期间，确认按钮尚未放大到最终尺寸
    I_CONFIRM_SKIP_SMALL = ImageAsset(
        file=RES_DIR / "confirm_skip_small.png",
        region=I_CONFIRM_SKIP.region,
        threshold=0.87,
        name='confirm_skip_small',
    )

    # 人物头顶气泡，避开顶部聊天图标和底部菜单，保留屏幕两侧
    BUBBLE_REGION = ((0, 72), (1280, 572))
    # 半透明背景上的三个浅色圆点，按 BGR 筛选
    DOT_COLOR_RANGE = ((160, 165, 170), (246, 246, 250))
    DOT_SPACING = 13
    # 旋转外圈约有一半亮起，按可见圆弧的比例复核
    RING_RADII = (25, 26, 27, 28, 29)
    MIN_RING_COVERAGE = 0.45

    # 对话跳过按钮
    I_DIALOGUE_SKIP = ImageAsset(
        file=RES_DIR / "dialogue_skip.png",
        region=((720, 490), (1030, 650)),
        threshold=0.8,
        name='dialogue_skip',
    )

    # 过场动画右上角最右侧的跳过图标，避开相邻的快进键
    I_STORY_SKIP = ImageAsset(
        file=RES_DIR / "story_skip.png",
        region=((1150, 0), (1280, 130)),
        threshold=0.88,
        name='story_skip',
    )

    # 兼容旧版大号跳过图标
    I_STORY_SKIP_LARGE = ImageAsset(
        file=RES_DIR / "story_skip_large.png",
        region=((1080, 0), (1280, 160)),
        threshold=0.8,
        name='story_skip_large',
    )

    # 挑战按钮
    I_CHALLENGE = ImageAsset(
        file=RES_DIR / "challenge.png",
        region=((0, 0), (1280, 720)),
        threshold=0.8,
        name='challenge',
    )

    # 天眼按钮
    I_TIANYAN = ImageAsset(
        file=RES_DIR / "tianyan.png",
        region=((0, 0), (1280, 720)),
        threshold=0.8,
        name='tianyan',
    )

    # 未知问号标志
    I_UNKNOWN_SYMBOL = ImageAsset(
        file=RES_DIR / "unknown_symbol.png",
        region=((0, 0), (1280, 720)),
        threshold=0.8,
        name='unknown_symbol',
    )
    # 问号用气泡外圈复核，双刀图案用更高的半幅匹配阈值
    EDGE_SYMBOL_THRESHOLD = 0.88
    EDGE_CHALLENGE_THRESHOLD = 0.92
    EDGE_CLICK_INSET = 5

    # 战斗准备按钮
    I_BATTLE_PREPARE = ImageAsset(
        file=RES_DIR / "battle_prepare.png",
        region=((0, 0), (1280, 720)),
        threshold=0.82,
        name='battle_prepare',
    )

    # 协战共用的胜利鼓与福袋，沿用相同的识别区域和阈值
    I_VICTORY_TRANSITION = CoopRewardAssets.I_VICTORY_TRANSITION
    # 福袋弹出后才进入实际领奖阶段
    I_WIN = CoopRewardAssets.I_WIN
    # 旧版剧情福袋的局部图，兼容奖励动画遮挡
    I_BATTLE_REWARD = ImageAsset(
        file=RES_DIR / "battle_reward.png",
        region=I_WIN.region,
        threshold=0.82,
        name='battle_reward',
    )

    VICTORY = StoryAction('victory', '胜利鼓', (I_VICTORY_TRANSITION,))
    REWARD = StoryAction('reward', '战斗奖励', (I_WIN, I_BATTLE_REWARD))

    # 同帧并发识别，按前景弹窗、跳过按钮、人物交互的顺序决定点击。
    CONFIRM = StoryAction('confirm_skip', '确认跳过', (I_CONFIRM_SKIP, I_CONFIRM_SKIP_SMALL))
    SKIP_ACTIONS = (
        StoryAction('dialogue_skip', '对话跳过', (I_DIALOGUE_SKIP,)),
        StoryAction('story_skip', '右上剧情跳过', (I_STORY_SKIP, I_STORY_SKIP_LARGE)),
    )
    BUBBLE = StoryAction('dialog_bubble', '三点气泡')
    SYMBOL = StoryAction('unknown_symbol', '未知问号标志', (I_UNKNOWN_SYMBOL,))
    CHALLENGE = StoryAction('challenge', '挑战', (I_CHALLENGE,))
    # 先检查两侧截断图标，未命中再做全屏匹配。
    FULL_ACTIONS = (
        SYMBOL, CHALLENGE,
        StoryAction('tianyan', '天眼', (I_TIANYAN,)),
    )
    ACTIONS = (CONFIRM, *SKIP_ACTIONS, BUBBLE, *FULL_ACTIONS)

    BATTLE_PREPARE_TEMPLATE = I_BATTLE_PREPARE.file
    BATTLE_PREPARE_REGION = I_BATTLE_PREPARE.region
    BATTLE_PREPARE_THRESHOLD = I_BATTLE_PREPARE.threshold

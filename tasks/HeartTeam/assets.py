"""本任务的图片、识别区域和固定操作坐标。"""

from __future__ import annotations

from pathlib import Path

from module.assets import CommonUIAssets
from module.base.assets import ClickAsset, ImageAsset, TaskAssets


ASSET_DIR = Path(__file__).resolve().parent
RES_DIR = ASSET_DIR / "res"
TASKS_DIR = ASSET_DIR.parent
PROJECT_ROOT = ASSET_DIR.parents[1]
MODULE_RES_DIR = PROJECT_ROOT / "module" / "res"


class HeartTeamAssets(TaskAssets):
    # 庭院主界面
    I_MAIN = ImageAsset(
        file=TASKS_DIR / "CoopReward" / "res" / "explore.png",
        region=((500, 80), (800, 280)),
        threshold=0.8,
        name='main',
    )

    # 组队入口
    I_TEAM = ImageAsset(
        file=CommonUIAssets.I_TEAM.file,
        region=((300, 560), (600, 710)),
        threshold=0.8,
        name='team',
    )

    # 功能菜单卷轴
    I_MENU_SCROLL = ImageAsset(
        file=CommonUIAssets.I_MENU_SCROLL.file,
        region=((1100, 540), (1280, 720)),
        threshold=0.8,
        name='menu_scroll',
    )

    # 同心队入口
    I_HEART_TEAM = ImageAsset(
        file=RES_DIR / "heart_team.png",
        region=((0, 520), (190, 720)),
        threshold=0.8,
        name='heart_team',
    )

    # 集结按钮
    I_RALLY = ImageAsset(
        file=RES_DIR / "rally.png",
        region=((1030, 540), (1280, 720)),
        threshold=0.8,
        name='rally',
    )

    # 队员已确认标记
    I_CONFIRMED = ImageAsset(
        file=RES_DIR / "confirmed.png",
        region=None,
        threshold=0.8,
        name='confirmed',
    )

    # 在三条集结口号中定位“觉醒”，避免按固定行号选错口号
    I_AWAKENING_RALLY = ImageAsset(
        file=RES_DIR / "awakening_rally.png",
        region=((475, 290), (695, 550)),
        threshold=0.85,
        name='awakening_rally',
    )

    # 副本选择入口
    I_DUNGEON = ImageAsset(
        file=RES_DIR / "dungeon.png",
        region=((900, 540), (1110, 720)),
        threshold=0.8,
        name='dungeon',
    )

    # 觉醒副本类型
    I_AWAKENING_TYPE = ImageAsset(
        file=RES_DIR / "awakening_type.png",
        region=((390, 110), (650, 195)),
        threshold=0.8,
        name='awakening_type',
    )

    # 已选中的第一层
    I_FIRST_LEVEL_SELECTED = ImageAsset(
        file=RES_DIR / "first_level_selected.png",
        region=((500, 110), (680, 195)),
        threshold=0.8,
        name='first_level_selected',
    )

    # 第一层选项
    I_FIRST_LEVEL_OPTION = ImageAsset(
        file=RES_DIR / "first_level_option.png",
        region=((390, 170), (590, 570)),
        threshold=0.8,
        name='first_level_option',
    )

    # 创建队伍按钮
    I_CREATE = ImageAsset(
        file=RES_DIR / "create.png",
        region=((760, 520), (990, 660)),
        threshold=0.8,
        name='create',
    )

    # 挑战按钮
    I_CHALLENGE = ImageAsset(
        file=RES_DIR / "challenge.png",
        region=((1100, 500), (1280, 720)),
        threshold=0.85,
        name='challenge',
    )

    # 同心队挑战页左下角的阵容锁
    I_FORMATION_LOCKED = ImageAsset(
        file=RES_DIR / "formation_locked.png",
        region=((15, 625), (75, 710)),
        threshold=0.70,
        name='formation_locked',
    )
    # 左下角阵容未锁定标记
    I_FORMATION_UNLOCKED = ImageAsset(
        file=CommonUIAssets.I_FORMATION_UNLOCKED.file,
        region=((15, 625), (75, 710)),
        threshold=0.55,
        name='formation_unlocked',
    )

    # 胜利过渡界面
    I_VICTORY_TRANSITION = ImageAsset(
        file=CommonUIAssets.I_VICTORY_TRANSITION.file,
        region=((180, 20), (1080, 420)),
        threshold=0.9,
        name='victory_transition',
    )

    # 奖励结算界面
    I_REWARD = ImageAsset(
        file=CommonUIAssets.I_REWARD.file,
        region=((350, 300), (900, 680)),
        threshold=0.9,
        name='reward',
    )

    # 返回按钮
    I_BACK = ImageAsset(
        file=CommonUIAssets.I_BACK.file,
        region=((0, 0), (120, 105)),
        threshold=0.9,
        name='back',
    )

    # 退出队伍按钮
    I_EXIT_TEAM = ImageAsset(
        file=RES_DIR / "exit_team.png",
        region=((690, 0), (920, 135)),
        threshold=0.9,
        name='exit_team',
    )

    # 确认按钮
    I_CONFIRM = ImageAsset(
        file=CommonUIAssets.I_CONFIRM.file,
        region=((600, 350), (900, 520)),
        threshold=0.9,
        name='confirm',
    )

    # 弹窗动画中按钮边框有变化，局部复核“确定”文字
    I_EXIT_CONFIRM_TEXT = ImageAsset(
        file=RES_DIR / "exit_confirm_text.png",
        region=((685, 390), (825, 485)),
        threshold=0.90,
        name='exit_confirm_text',
    )

    # 庭院可能被退出集结的弹窗覆盖，此时不可直接进入组队
    I_EXIT_GATHERING_PROMPT = ImageAsset(
        file=RES_DIR / "exit_gathering_prompt.png",
        region=((490, 255), (790, 365)),
        threshold=0.80,
        name='exit_gathering_prompt',
    )

    # 预存确认框的“一键预存？”文字，区分其他同样带确定键的弹窗
    I_RESERVE_PROMPT = ImageAsset(
        file=RES_DIR / "reserve_prompt.png",
        region=((470, 282), (693, 375)),
        threshold=0.88,
        name='reserve_prompt',
    )

    # 体力预存确认键
    I_RESERVE_CONFIRM = ImageAsset(
        file=CommonUIAssets.I_CONFIRM.file,
        region=((600, 350), (900, 520)),
        threshold=0.86,
        name='reserve_confirm',
    )

    # 体力预存入口
    I_RESERVE = ImageAsset(
        file=RES_DIR / "reserve.png",
        region=((850, 150), (1040, 610)),
        threshold=0.9,
        name='reserve',
    )

    # 一键预存按钮
    I_ONE_CLICK_RESERVE = ImageAsset(
        file=RES_DIR / "one_click_reserve.png",
        region=((1120, 470), (1280, 700)),
        threshold=0.9,
        name='one_click_reserve',
    )
    # 蒙层下按钮轮廓仍可匹配，用红色按钮的亮度排除弹窗和过渡帧
    RESERVE_BUTTON_MIN_RED = 135

    # 觉醒副本分类按钮
    C_AWAKENING_CATEGORY = ClickAsset(area=(145, 270, 365, 330), name='awakening_category_button')

    # 创建队伍确认按钮
    C_CREATE_TEAM = ClickAsset(area=(982, 595, 1160, 662), name='create_team_button')

    # 胜利过渡快速点击区域
    C_VICTORY_TRANSITION_CLICK = ClickAsset(area=(1030, 540, 1250, 700), name='victory_transition_click_area')

    # 奖励界面左侧安全点击区域
    C_REWARD_BLANK_AREAS_LEFT = ClickAsset(area=(15, 420, 90, 650), name='reward_blank_areas_left')

    # 奖励界面右侧安全点击区域
    C_REWARD_BLANK_AREAS_RIGHT = ClickAsset(area=(1190, 350, 1270, 650), name='reward_blank_areas_right')

    AWAKENING_CATEGORY_BUTTON = C_AWAKENING_CATEGORY.area

    CREATE_TEAM_BUTTON = C_CREATE_TEAM.area

    VICTORY_TRANSITION_CLICK_AREA = C_VICTORY_TRANSITION_CLICK.area

    REWARD_BLANK_AREAS = {
        '左侧': C_REWARD_BLANK_AREAS_LEFT.area,
        '右侧': C_REWARD_BLANK_AREAS_RIGHT.area,
    }

    # 队友 1 头像点击区域
    C_MEMBER_1_AVATAR = ClickAsset(area=(545, 202, 630, 292), name='member_1_avatar')

    # 队友 2 头像点击区域
    C_MEMBER_2_AVATAR = ClickAsset(area=(650, 202, 735, 292), name='member_2_avatar')

    MEMBER_SLOTS = (
        {
            'label': '队友1',
            'avatar': C_MEMBER_1_AVATAR.area,
            'confirmed': (592, 245, 632, 285),
        },
        {
            'label': '队友2',
            'avatar': C_MEMBER_2_AVATAR.area,
            'confirmed': (697, 245, 737, 285),
        },
    )

    MATCH_THRESHOLD = 0.80

    LEVEL_LIST_BOUNDS = (400, 170, 575, 570)

    LEVEL_OPTION_VERTICAL_PADDING = 8

    STAMINA_TEXT_REGION = (930, 410, 1100, 495)

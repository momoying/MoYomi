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


class MerchantAssets(TaskAssets):
    # 庭院主界面
    I_MAIN = ImageAsset(
        file=TASKS_DIR / "CoopReward" / "res" / "explore.png",
        region=((500, 80), (800, 280)),
        threshold=0.8,
        name='main',
    )

    # 商店入口
    I_STORE_ENTRY = ImageAsset(
        file=CommonUIAssets.I_STORE_ENTRY.file,
        region=((550, 560), (850, 720)),
        threshold=0.88,
        name='store_entry',
    )

    # 功能菜单卷轴
    I_MENU_SCROLL = ImageAsset(
        file=CommonUIAssets.I_MENU_SCROLL.file,
        region=((1100, 540), (1280, 720)),
        threshold=0.8,
        name='menu_scroll',
    )

    # 热门推荐页标记
    I_POPULAR_MARKER = ImageAsset(
        file=RES_DIR / "popular_marker.png",
        region=((100, 0), (380, 100)),
        threshold=0.9,
        name='popular_marker',
    )

    # 商店返回按钮
    I_SHOP_BACK = ImageAsset(
        file=RES_DIR / "shop_back.png",
        region=((0, 0), (100, 100)),
        threshold=0.88,
        name='shop_back',
    )

    # 神秘商店入口
    I_MERCHANT_ENTRY = ImageAsset(
        file=RES_DIR / "merchant_entry.png",
        region=((0, 350), (180, 600)),
        threshold=0.9,
        name='merchant_entry',
    )

    # 普通蓝票商品
    I_BLUE_TICKET = ImageAsset(
        file=RES_DIR / "blue_ticket.png",
        region=((100, 80), (1050, 580)),
        threshold=0.88,
        name='blue_ticket',
    )

    # 特殊样式蓝票商品
    I_BLUE_TICKET_SPECIAL = ImageAsset(
        file=RES_DIR / "blue_ticket_special.png",
        region=None,
        threshold=0.9,
        name='blue_ticket_special',
    )

    # 御行达摩碎片的脸部，避开右上角特惠标和右下角数量
    I_SHARD_FACE = ImageAsset(
        file=RES_DIR / "shard_face.png", region=I_BLUE_TICKET.region,
        threshold=0.90, name="shard_face",
    )
    # 同一货格的红色特惠角标
    I_SHARD_SPECIAL = ImageAsset(
        file=RES_DIR / "shard_special.png", threshold=0.90, name="shard_special",
    )
    # 单张黑碎右下角没有数字，必须命中空白底图
    I_SHARD_COUNT_1 = ImageAsset(
        file=RES_DIR / "shard_count_1.png", threshold=0.90, name="shard_count_1",
    )
    # 双张黑碎图标右下角的白色数字
    I_SHARD_COUNT_2 = ImageAsset(
        file=RES_DIR / "shard_count_2.png", threshold=0.90, name="shard_count_2",
    )
    # 特惠黑碎 40 勾玉的数字，识别失败时兜底
    I_SHARD_PRICE_40 = ImageAsset(
        file=RES_DIR / "shard_price_40.png", threshold=0.94, name="shard_price_40",
    )

    # 均相对脸部匹配框左上角；不读取商品上方的剩余购买次数
    SHARD_SPECIAL_OFFSET = (68, -9, 130, 34)
    SHARD_COUNT_OFFSET = (60, 47, 86, 77)
    SHARD_DIGIT_OFFSET = (62, 49, 84, 75)
    SHARD_PRICE_OFFSET = (48, 119, 92, 152)
    SHARD_COUNT_TEMPLATES = {1: I_SHARD_COUNT_1, 2: I_SHARD_COUNT_2}
    SHARD_OCR_CONFIDENCE = 0.90

    # 刷新按钮
    I_REFRESH = ImageAsset(
        file=RES_DIR / "refresh.png",
        region=((1120, 450), (1280, 650)),
        threshold=0.9,
        name='refresh',
    )

    # 确认按钮
    I_CONFIRM = ImageAsset(
        file=CommonUIAssets.I_CONFIRM.file,
        region=((550, 350), (920, 520)),
        threshold=0.9,
        name='confirm',
    )

    # 一键返回庭院按钮
    I_COURTYARD_BACK = ImageAsset(
        file=CommonUIAssets.I_COURTYARD_BACK.file,
        region=((60, 0), (180, 100)),
        threshold=0.9,
        name='courtyard_back',
    )

    # 售价 50 勾玉数字
    I_PRICE_50 = ImageAsset(
        file=RES_DIR / "price_50.png",
        region=None,
        threshold=0.94,
        name='price_50',
    )

    # 售价 60 勾玉数字
    I_PRICE_60 = ImageAsset(
        file=RES_DIR / "price_60.png",
        region=None,
        threshold=0.94,
        name='price_60',
    )

    # 售价 70 勾玉数字
    I_PRICE_70 = ImageAsset(
        file=RES_DIR / "price_70.png",
        region=None,
        threshold=0.94,
        name='price_70',
    )

    # 售价 80 勾玉数字
    I_PRICE_80 = ImageAsset(
        file=RES_DIR / "price_80.png",
        region=None,
        threshold=0.94,
        name='price_80',
    )

    # 售价 90 勾玉数字
    I_PRICE_90 = ImageAsset(
        file=RES_DIR / "price_90.png",
        region=None,
        threshold=0.94,
        name='price_90',
    )

    BLUE_TICKET_TEMPLATE_THRESHOLDS = {
            "blue_ticket": 0.88,
            "blue_ticket_special": 0.90,
        }

    PRICE_SEARCH_OFFSET = (25, 115, 110, 180)

    PRICE_DIGIT_LEFT = {
            "50": 34,
            "60": 34,
            "70": 0,
            "80": 34,
            "90": 34,
        }

    PRICE_MATCH_THRESHOLD = 0.94

    POPULAR_FALLBACK_THRESHOLD = 0.78

    # 刷新键中间的箭头会变化，只比对上、下边框。价格条相对按钮左上角定位。
    REFRESH_TOP_HEIGHT = 11
    REFRESH_BOTTOM_HEIGHT = 9
    REFRESH_PRICE_OFFSET = (-1, 68, 71, 89)
    # 按钮、价格条红通道第 90 百分位，实测可用约 250/172，已用约 150/102。
    REFRESH_BRIGHT_MIN = (220, 145)
    REFRESH_DIM_MAX = (175, 122)
    REFRESH_DIM_MIN = (125, 80)
    # 庭院键亮度用于排除弹窗遮罩、进场和退场渐变。
    COURTYARD_BRIGHT_MIN = 220

    _TEMPLATE_CACHE: dict[str, object] = {}

    PRICE_TEMPLATES = {
        '50': I_PRICE_50.path,
        '60': I_PRICE_60.path,
        '70': I_PRICE_70.path,
        '80': I_PRICE_80.path,
        '90': I_PRICE_90.path,
    }

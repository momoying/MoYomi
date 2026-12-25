"""1280×720 斗技掉分的识别资源与固定点击区域。"""

from pathlib import Path

from module.base.assets import ClickAsset, ImageAsset, TaskAssets


RES_DIR = Path(__file__).resolve().parent / "res"


class DuelDropAssets(TaskAssets):
    EXIT_REGION = ((0, 0), (85, 78))
    CONFIRM_REGION = ((638, 384), (875, 495))
    DRUM_REGION = ((342, 12), (602, 236))

    # 斗技大厅标题。
    I_LOBBY = ImageAsset(RES_DIR / "lobby.png", ((125, 5), (245, 75)), .86, "lobby")
    # 大厅右下角的开战按钮。
    I_FIGHT = ImageAsset(RES_DIR / "fight.png", ((1110, 530), (1278, 692)), .86, "fight")
    # 选人界面左上角的退出按钮。
    I_EXIT = ImageAsset(RES_DIR / "exit.png", EXIT_REGION, .86, "exit")
    # 斗技场左上角的退出箭头。
    I_ARENA_EXIT = ImageAsset(RES_DIR / "arena_exit.png", EXIT_REGION, .86, "arena_exit")
    # 斗技场退出箭头的按下状态。
    I_ARENA_EXIT_PRESSED = ImageAsset(RES_DIR / "arena_exit_pressed.png", EXIT_REGION, .86, "arena_exit_pressed")
    # 退出战斗确认框的提示文字。
    I_QUESTION = ImageAsset(RES_DIR / "question.png", ((500, 270), (780, 360)), .86, "question")
    # 确认退出战斗按钮。
    I_CONFIRM = ImageAsset(RES_DIR / "confirm.png", CONFIRM_REGION, .86, "confirm")
    # 确认退出战斗按钮的按下状态。
    I_CONFIRM_PRESSED = ImageAsset(RES_DIR / "confirm_pressed.png", CONFIRM_REGION, .86, "confirm_pressed")
    # 失败结算页的鼓。
    I_DRUM = ImageAsset(RES_DIR / "drum.png", DRUM_REGION, .86, "drum")
    # 胜利结算页的鼓，对方先退出时也会出现。
    I_VICTORY_DRUM = ImageAsset(RES_DIR / "victory_drum.png", DRUM_REGION, .86, "victory_drum")
    # 两种结算页共用分数条下方、继续提示上方的空白区。
    C_RESULT_BLANK = ClickAsset((490, 618, 790, 674), "result_blank")

    SCORE_BOXES = {
        "lobby": (606, 486, 704, 510),
        "result": (436, 566, 534, 590),
        "guatai": (437, 566, 535, 594),
    }

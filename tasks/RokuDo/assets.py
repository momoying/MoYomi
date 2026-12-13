"""六道之门茨木的 1280×720 界面模板。"""

from pathlib import Path

from module.base.assets import ImageAsset


RES = Path(__file__).with_name("res")
ISLANDS = ((20, 115), (1260, 625))
TITLE = ((90, 20), (244, 72))
LOWER_RIGHT = ((1118, 566), (1275, 708))
REWARD_BUTTON = ((1012, 542), (1166, 609))


def image(name, region, threshold=.85):
    return ImageAsset(RES / f"{name}.png", region, threshold, name)


IMAGES = {
    "start": image("start", LOWER_RIGHT, .92),
    "resume": image("resume", LOWER_RIGHT, .90),
    "confirm": image("confirm", LOWER_RIGHT, .90),
    "lineup": image("lineup", ((495, 22), (820, 68)), .88),
    "relic": image("relic", ((155, 580), (310, 648)), .87),
    "initial_buff": image("initial_buff", ((892, 544), (1018, 607)), .88),
    "map_title": image("map_title", TITLE),
    "map_summon_silver": image("map_summon_silver", ((1128, 580), (1211, 645)), .85),
    "map_summon_gold": image("map_summon_gold", ((1128, 580), (1211, 645)), .85),
    "summon_cancel": image("summon_cancel", ((421, 392), (631, 487)), .90),
    # OAS GlobalGame/gg 的悬赏邀请截图与搜索区（nearaura/OnmyojiAutoScript@349ab823）。
    "bounty_accept": image("bounty_accept", ((810, 448), (930, 640)), .80),
    "bounty_reject": image("bounty_reject", ((826, 458), (925, 630)), .80),
    "bounty_jade": image("bounty_jade", ((549, 483), (751, 594)), .80),
    "mystery_title": image("mystery_title", TITLE),
    "shop_title": image("shop_title", TITLE),
    "hub_title": image("hub_title", TITLE),
    "normal_title": image("normal_title", TITLE),
    "chaos_title": image("chaos_title", TITLE),
    "boss_title": image("boss_title", TITLE),
    "leave": image("leave", LOWER_RIGHT, .82),
    "normal_monster": image("normal_monster", ((635, 155), (900, 296)), .81),
    "elite_monster": image("elite_monster", ((495, 145), (835, 314)), .81),
    "treasure": image("treasure", ((550, 180), (770, 425)), .86),
    "challenge": image("challenge", LOWER_RIGHT, .78),
    "combat_buff": image("combat_buff", REWARD_BUTTON, .88),
    "elite_round": image("elite_round", ((540, 13), (760, 60)), .84),
    "elite_first": image("elite_first", ((622, 18), (663, 56)), .86),
    "combat_reward": image("combat_reward", ((480, 105), (805, 230)), .88),
    "blessing_prompt": image("blessing_prompt", ((461, 234), (783, 316)), .88),
    "use_blessing": image("use_blessing", ((649, 402), (806, 485)), .90),
    "final_reward": image("final_reward", ((470, 100), (820, 250)), .88),
    "results": image("results", ((509, 646), (731, 712)), .82),
}

# 每种岛名共用一张文字模板，按画面中的位置和大小匹配。
NODES = {
    "神秘": image("mystery_node", ISLANDS, .72),
    "宁息": image("shop_node", ISLANDS, .72),
    "鏖战": image("normal_node", ISLANDS, .72),
    "混沌": image("chaos_node", ISLANDS, .72),
    "淬炼之域": image("hub_node", ISLANDS, .72),
}

TEMPLATE_LABELS = {
    "start": "开启",
    "resume": "继续",
    "confirm": "确认",
    "lineup": "式神上阵",
    "relic": "选择法器",
    "initial_buff": "选择初始增益",
    "map_title": "净佛刹标题",
    "map_summon_silver": "灰色唤息按钮",
    "map_summon_gold": "金色唤息按钮",
    "summon_cancel": "取消唤息",
    "bounty_accept": "接受勾玉悬赏协作",
    "bounty_reject": "拒绝悬赏协作",
    "mystery_title": "神秘之屿标题",
    "shop_title": "宁息之屿标题",
    "hub_title": "淬炼之屿标题",
    "normal_title": "鏖战之屿标题",
    "chaos_title": "混沌之屿标题",
    "boss_title": "首领挑战标题",
    "leave": "离开",
    "normal_monster": "普通怪",
    "elite_monster": "精英怪",
    "treasure": "混沌宝匣",
    "challenge": "挑战",
    "combat_buff": "选择战斗奖励",
    "elite_round": "精英奖励轮次",
    "elite_first": "精英第一轮奖励",
    "combat_reward": "获得战斗奖励",
    "use_blessing": "使用万相赐福",
    "final_reward": "获得最终奖励",
    "results": "通关结算",
    "mystery_node": "神秘岛",
    "shop_node": "宁息岛",
    "normal_node": "鏖战岛",
    "chaos_node": "混沌岛",
    "hub_node": "淬炼之域",
}

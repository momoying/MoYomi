"""奸商卡片的分区商品行和悬停明细。"""

import flet as ft

import main as controller
from module.merchant_plan import rank_shelves
from ui_app.constants import COLORS, MERCHANT_HIGHLIGHT_STYLES


REGION_SUFFIX = {controller.SAME_REGION: "同", controller.CROSS_REGION: "跨"}


def _ticket_price(result):
    if result in MERCHANT_HIGHLIGHT_STYLES:
        return result.rsplit("_", 1)[-1]
    return "?" if result == "unknown_price" else None


def offer_detail(offer):
    count, price = offer["count"], offer["price"]
    quantity = f"{count} 张" if count else "数量未知"
    total = f"总价 {price} 勾玉" if price else "总价未知"
    unit = ""
    if count and price and count > 1:
        amount = f"{price / count:.2f}".rstrip("0").rstrip(".")
        unit = f"（每张 {amount} 勾玉）"
    return f"特惠黑碎  {quantity}，{total}{unit}"


def merchant_tooltip(regions, results, shards):
    sections = []
    for region in regions:
        ticket = results.get(region)
        price = _ticket_price(ticket)
        lines = [controller.REGION_STATE_KEYS[region]]
        if region not in results:
            lines.append("待检测")
        elif ticket == controller.MERCHANT_SKIPPED_RESULT:
            lines.append("已有 50 蓝票，本次跳过")
        else:
            if price:
                lines.append("蓝票  价格未知" if price == "?" else f"蓝票  {price} 勾玉")
            else:
                lines.append("无蓝票")
            lines.extend(offer_detail(offer) for offer in shards.get(region, ()))
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def product_rows(regions, results, shards):
    """每项单独一行，重复的同跨区商品合并。价格一律展示总价。"""
    items = {}
    for region in regions:
        ticket = _ticket_price(results.get(region))
        if ticket:
            items.setdefault((0, int(ticket) if ticket != "?" else None), set()).add(region)
        for offer in shards.get(region, ()):
            items.setdefault((offer["count"], offer["price"]), set()).add(region)
    rows = []
    for count, price in sorted(items, key=lambda k: (k[0] if k[0] is not None else 4, k[1] or 1000)):
        owners = items[count, price]
        zone = "双" if len(owners) == 2 else REGION_SUFFIX[next(iter(owners))]
        name = "蓝票" if count == 0 else f"黑碎×{count or '?'}"
        rows.append((zone, name, str(price or "待定")))
    # 前两行优先各放一类商品，避免两张蓝票挤掉黑碎。
    if len(rows) > 2:
        other = next((i for i, row in enumerate(rows) if row[1] != rows[0][1]), None)
        if other is not None:
            rows.insert(1, rows.pop(other))
    return rows


def product_line(zone, name, price):
    color = "#ACE8FF" if name == "蓝票" else "#E1C6FF"
    font = dict(size=11, no_wrap=True, max_lines=1)
    return ft.Row([
        ft.Text(zone, color="#BBC9DC", **font),
        ft.Text(name, color=color, expand=True, **font),
        ft.Text(price, color=color, weight=ft.FontWeight.BOLD, **font),
    ], height=14, spacing=5)


def show_details(page, card):
    """左键只读展开本角色货架，与右键编辑分离。"""
    sections = []
    for region in card.merchant_regions:
        record = card.merchant_records[region]
        ticket = _ticket_price(record.get("merchant_result"))
        lines = []
        if ticket:
            lines.append("蓝票  价格未知" if ticket == "?" else f"蓝票  {ticket} 勾玉")
        lines.extend(offer_detail(item) for item in record.get("special_shards", ()))
        if not lines:
            lines.append("无特惠商品" if record.get("merchant_result") else "待检测")
        sections.append(ft.Container(
            bgcolor=COLORS["panel_alt"], border_radius=10, padding=14,
            content=ft.Column([
                ft.Text(controller.REGION_STATE_KEYS[region], color=COLORS["active"],
                        weight=ft.FontWeight.W_600, size=13),
                *(ft.Text(line, color=COLORS["text"], size=13) for line in lines),
            ], tight=True, spacing=7),
        ))
    page.show_dialog(ft.AlertDialog(
        title=ft.Text("奸商货架", size=18, weight=ft.FontWeight.BOLD),
        bgcolor=COLORS["panel"], scrollable=True,
        content=ft.Column([
            ft.Text(f"{card.account} · {card.system}", size=13, color=COLORS["muted"]),
            *sections,
        ], tight=True, width=340, spacing=10, horizontal_alignment=ft.CrossAxisAlignment.STRETCH),
        actions=[ft.TextButton(content="关闭", on_click=lambda _: page.pop_dialog())],
    ))


def best_summary(cards):
    """用未经卡片折叠和筛选的货架实时比价，同价时与调度选中同一来源。"""
    records = {
        (card.account, card.system, region): record
        for card in cards.values()
        for region, record in card.merchant_records.items()
    }
    plan = rank_shelves(records)
    title = "最低价" if plan.complete and not plan.refreshable else "当前最低"
    entries = []
    for kind, (price, (account, system, region)) in plan.best.items():
        product = "蓝票" if kind == 0 else f"黑碎×{kind}"
        label = f"{product}  {price} · {REGION_SUFFIX[region]}"
        tip = f"{account} · {system} · {controller.REGION_STATE_KEYS[region]}\n{product}  总价 {price} 勾玉"
        entries.append((label, tip, cards[account, system], kind, price))
    return title, entries


def offer_editor(region, result, offers, on_save, on_cancel):
    """右键编辑本区货架。每行代表一件特惠商品，删除所有行表示无黑碎。"""
    prices = {key: f"{key.split('_')[-1]} 勾玉" for key in MERCHANT_HIGHLIGHT_STYLES}
    prices.update(no_blue_ticket="无蓝票", unknown_price="蓝票价格未知")
    field_style = dict(dense=True, border_color=COLORS["border"], focused_border_color=COLORS["active"],
                       border_radius=9, text_size=14)
    ticket = ft.Dropdown(
        label="蓝票", value=result if result in prices else "no_blue_ticket", width=312, **field_style,
        options=[ft.DropdownOption(key=key, text=label) for key, label in prices.items()],
    )
    items = ft.Column(spacing=12, tight=True, scroll=ft.ScrollMode.AUTO)
    item_box = ft.Container(content=items, padding=ft.Padding.only(top=6))
    message = ft.Text(size=12, color="#FCA5A5", visible=False)

    def resize():
        item_box.visible = bool(items.controls)
        item_box.height = min(192, len(items.controls) * 64)
        message.visible = False

    def add(count=None, price=None):
        quantity = ft.Dropdown(
            label="数量", value=str(count or 0), width=110, **field_style,
            options=[ft.DropdownOption(key=str(i), text=f"{i} 张" if i else "未知") for i in range(4)],
        )
        total = ft.TextField(label="总价（勾玉）", value=str(price or ""), hint_text="未知",
                             expand=True, keyboard_type=ft.KeyboardType.NUMBER, **field_style)
        row = ft.Row([quantity, total], spacing=8)

        def remove(_):
            items.controls.remove(row)
            resize()

        row.controls.append(ft.IconButton(
            icon=ft.Icons.DELETE_OUTLINE_ROUNDED, tooltip="移除这件黑碎", on_click=remove,
        ))
        items.controls.append(row)
        resize()

    def save(_):
        updated = []
        for row in items.controls:
            quantity, total = row.controls[:2]
            text = (total.value or "").strip()
            if text and (not text.isdecimal() or len(text) not in (2, 3) or int(text) < 10):
                message.value = "总价请填两位或三位整数，未知可留空"
                message.visible = True
                return
            updated.append({"count": int(quantity.value) or None, "price": int(text) if text else None})
        on_save(ticket.value, updated)

    for offer in offers:
        add(offer["count"], offer["price"])
    if not offers:
        add(1)
    return ft.Column([
        ft.Text(f"{controller.REGION_STATE_KEYS[region]} · {controller.REGION_LABELS[region]}", size=14),
        ticket,
        ft.Text("特惠黑碎", size=14, weight=ft.FontWeight.W_600),
        ft.Text("每件商品填一行，删除全部行表示无黑碎。", size=12, color="#A9B6CB"),
        item_box,
        ft.TextButton(content="添加黑碎", on_click=lambda _: add(1)),
        message,
        ft.Row([ft.TextButton(content="取消", on_click=lambda _: on_cancel()),
                ft.Button(content="保存", on_click=save, bgcolor=COLORS["active"], color=COLORS["page"])],
               alignment=ft.MainAxisAlignment.END),
    ], width=360, tight=True, spacing=10)

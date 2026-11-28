"""Populate the supplied Softline PDF layout with draft pricing."""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pymupdf as pdf

ASSETS = Path(__file__).with_name("assets")
TEMPLATE = ASSETS / "softline-quote-template.pdf"
FONT_FILE = ASSETS / "manrope-regular.ttf"
COLUMNS = (35, 98, 304, 340, 410, 481, 567)
HEADINGS = ("Артикул", "Наименование", "Кол-во", "Цена, руб.", "Сумма, руб.", "В т. ч. НДС, руб.")
ROWS_PER_PAGE = 4
SIGNED_PAGE_ROWS = 2
SIGNATURE_AREA = (54, 498, 527, 623)


def money(minor):
    if minor is None:
        return "Уточняется"
    units, cents = divmod(minor, 100)
    whole = f"{units:,}".replace(",", " ")
    return f"{whole},{cents:02d}"


def wrap(value, width, font, size):
    lines, line = [], ""
    for word in str(value).split():
        candidate = f"{line} {word}" if line else word
        if font.text_length(candidate, fontsize=size) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
        line = ""
        for char in word:
            if font.text_length(line + char, fontsize=size) > width:
                lines.append(line)
                line = ""
            line += char
    return lines + ([line] if line else [])


def write(page, area, value, font, *, size=9, align=0, max_lines=5):
    x0, top, x1 = area
    lines = wrap(value, x1 - x0, font, size)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while font.text_length(last + "…", fontsize=size) > x1 - x0:
            last = last[:-1]
        lines[-1] = last + "…"
    for index, line in enumerate(lines):
        width = font.text_length(line, fontsize=size)
        x = x0 + (x1 - x0 - width) * align
        page.insert_text((x, top + size + index * (size + 2)), line, fontname="Manrope", fontsize=size)


def draw_table(page, rows, font):
    top = 247
    page.draw_rect(pdf.Rect(COLUMNS[0], top, COLUMNS[-1], top+25), fill=(0.975,)*3, width=.55)
    for index, name in enumerate(HEADINGS):
        write(page, (COLUMNS[index]+4, top+4, COLUMNS[index+1]-4), name, font, size=8 if index == 2 else 9, align=.5, max_lines=2)
    top += 25
    for item in rows:
        cells = (
            item["sku"] or item["offer_id"], item["name"], item["quantity"], money(item.get("unit_price_minor", item["price_minor"])),
            money(item["total_minor"]), "Уточняется",
        )
        lines = max(len(wrap(value, COLUMNS[i+1]-COLUMNS[i]-8, font, 8.5)) for i, value in enumerate(cells))
        height = max(28, min(lines, 5) * 10.5 + 11)
        page.draw_rect(pdf.Rect(COLUMNS[0], top, COLUMNS[-1], top+height), width=.55)
        for index,value in enumerate(cells):
            alignment = 0 if index < 2 else (.5 if index in (2, 5) else 1)
            write(page, (COLUMNS[index]+4, top+4, COLUMNS[index+1]-4), value, font, size=7.5 if index == 0 else 8.5, align=alignment)
        top += height
    for x in COLUMNS[1:-1]:
        page.draw_line((x,247),(x,top),width=.55)
    return top


def render_quote(draft):
    font = pdf.Font(fontfile=str(FONT_FILE))
    issue_date = datetime.now(ZoneInfo("Asia/Novosibirsk")).strftime("%d.%m.%Y")
    items = draft["items"]
    continuation = items[:-SIGNED_PAGE_ROWS]
    pages = [continuation[start:start+ROWS_PER_PAGE] for start in range(0, len(continuation), ROWS_PER_PAGE)]
    pages.append(items[-SIGNED_PAGE_ROWS:])
    page_count = len(pages)
    with pdf.open(TEMPLATE) as template, pdf.open() as document:
        for index, rows in enumerate(pages):
            document.insert_pdf(template)
            page = document[-1]
            last_page = index + 1 == page_count
            if not last_page:
                page.add_redact_annot(pdf.Rect(SIGNATURE_AREA), fill=(1, 1, 1))
                page.apply_redactions(images=pdf.PDF_REDACT_IMAGE_REMOVE,
                                      graphics=pdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
            page.insert_font(fontname="Manrope", fontfile=str(FONT_FILE))
            customer = draft.get("customer") or "не указан"
            write(page, (370,56,560), f"Куда: {customer}", font, align=1, max_lines=3)
            requisites = " · ".join(f"{label} {draft[key]}" for key, label in (("inn", "ИНН"), ("kpp", "КПП")) if draft.get(key))
            if requisites:
                write(page, (340, 104, 560), requisites, font, align=1, max_lines=2)
            write(page, (370,92,560), f"Исх. № б/н от {issue_date}", font, align=1)
            write(page, (55,172,560), "Коммерческое предложение", font, size=10, align=.5)
            top = draw_table(page, rows, font)
            if last_page:
                totals = [item["total_minor"] for item in items]
                total = sum(totals) if all(value is not None for value in totals) else None
                page.draw_rect(pdf.Rect(COLUMNS[0],top,COLUMNS[-1],top+24),width=.55)
                write(page,(COLUMNS[1]+4,top+5,COLUMNS[-1]-5),
                      f"Итого по всем позициям: {money(total)}" + (" руб." if total is not None else ""),font,align=1)
                top += 24
                bps = items[0].get("discount_bps", 0)
                note = f"Учтена скидка {bps / 100:g}% от цены каталога." if bps else "Цены проставлены по каталогу Softline."
                write(page,(78,top+14,560),note,font)
                unresolved = [item["sku"] or item["offer_id"] for item in items if item.get("supply_unconfirmed")]
                if unresolved:
                    write(page, (78, top+29, 560), "Поставку подтверждает менеджер: " + ", ".join(unresolved), font, max_lines=3)
            if page_count > 1:
                write(page,(420,750,560),f"Страница {index+1} из {page_count}",font,align=1)
        document.set_metadata({"title": "Коммерческое предложение Softline — черновик"})
        document.subset_fonts()
        return document.tobytes(garbage=4,deflate=True)

"""Catalog + orders module. Products are added by an admin from Telegram:
photo with caption  Name | price | sizes, comma | colors, comma | note
Orders from the page/Mini App go to every admin chat."""
import base64, io, json, re, urllib.request, uuid
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from aiohttp import web
from aiogram.types import BufferedInputFile, FSInputFile, Message

SERIES = {"poster": "коллекция Poster", "sweater": "коллекция Sweater", "yarn": "коллекция Yarn"}
ALIASES = {"bright": "poster", "knit": "sweater"}
CATS = {"tshirt": "Футболка", "longsleeve": "Лонгслив", "hoodie": "Толстовка", "tote": "Шопер", "postcard": "Открытка"}
COLORS = {"blue": "синяя", "green": "зелёная", "lilac": "сиреневая", "pink": "розовая", "lime": "лаймовая"}
TSHIRT_SIZES = ["XS", "S", "M", "L", "XL", "2XL"]
PRICES = {"tshirt": 12000, "longsleeve": 14000, "hoodie": 16000, "postcard": 1000}
GIFT_PRICE = 3000  # postcard sent by us anywhere in the world, stamp and handwriting included
HERE = Path(__file__).parent
SITE = "https://barev-janik.up.railway.app"
HELP = ("Формат подписи к фото:\nНазвание | цена | размеры через запятую | цвета через запятую | примечание\n"
        "Например: Hoodie | 15000 | S,M,L | Blue,Lilac | Notebook as a gift\nПустые поля можно пропустить.\n\n"
        "Каталог: вид коллекция цвет | цена | размеры\n"
        "Например: tshirt yarn blue | 12000\n"
        "Виды: tshirt, longsleeve, hoodie, tote, postcard\n"
        "Коллекции: poster, sweater, yarn\n"
        "Цвета: blue, green, lilac, pink, lime\n"
        "Футболкам размеры XS-2XL ставятся сами.\n"
        "Цены ставятся сами: футболка 12000, лонгслив 14000, толстовка 16000, открытка 1000.\n\n"
        "Второе фото к товару (например, оборот открытки): фото с подписью back и номер товара, например: back 6f64d6")


class Catalog:
    def __init__(self, data: Path, bot, admin_chats):
        self.dir = data / "products"; self.dir.mkdir(parents=True, exist_ok=True)
        self.db = data / "products.json"; self.bot = bot; self.admin_chats = admin_chats

    def seed(self):
        """Postcards Poster (blue, green, lilac): drawn here once, front + back, so they need no upload."""
        mark = self.dir / ".seeded_postcards3"
        if mark.exists():
            return
        first = not (self.dir / ".seeded_postcards").exists()
        hand = hand_font(self.dir.parent)
        items = self.load(); have = {p["id"] for p in items}
        for color, (bg, acc) in SEED_COLORS.items():
            pid = "pc" + color
            if pid in have or not first:
                if pid in have:  # redraw: the card itself, no background
                    card_jpg(front_card(bg, acc), self.dir / f"{pid}.jpg")
                    card_jpg(handwrite(back_card(bg, acc, color), hand), self.dir / f"{pid}_2.jpg")
                continue
            card_jpg(front_card(bg, acc), self.dir / f"{pid}.jpg")
            card_jpg(handwrite(back_card(bg, acc, color), hand), self.dir / f"{pid}_2.jpg")
            items.append({"id": pid, "name": f"Открытка, коллекция Poster, {COLORS[color]}", "price": PRICES["postcard"],
                          "sizes": [], "colors": [], "note": "", "cat": "postcard", "series": "poster", "color": color, "photos": 2})
        self.save(items); mark.write_text("1"); (self.dir / ".seeded_postcards").write_text("1")
        (self.dir / ".seeded_postcards2").write_text("1")

    def load(self):
        items = json.loads(self.db.read_text()) if self.db.exists() else []
        for p in items:
            cat = p.get("cat") or ("tshirt" if p.get("series") or p.get("color") else "")
            if cat in PRICES:
                p["price"] = PRICES[cat]
        return items

    def save(self, items):
        self.db.write_text(json.dumps(items, ensure_ascii=False))

    @staticmethod
    def parse(caption):
        parts = [x.strip() for x in caption.split("|")]
        price = parts[1].replace(" ", "") if len(parts) > 1 else ""
        first = [ALIASES.get(w, w) for w in parts[0].lower().split()]
        known = next((w for w in first if w in PRICES), "")
        if not known and not any(w in CATS for w in first) and any(w in SERIES or w in COLORS for w in first):
            known = "tshirt"
        if known:
            price = str(PRICES[known])
        if not parts[0] or not price.isdigit():
            return None
        split = lambda i: [x.strip() for x in parts[i].split(",") if x.strip()] if len(parts) > i else []
        p = {"name": parts[0], "price": int(price), "sizes": split(2), "colors": split(3),
             "note": parts[4] if len(parts) > 4 else ""}
        words = [ALIASES.get(w, w) for w in parts[0].lower().split()]
        cat = next((w for w in words if w in CATS), "")
        series = next((w for w in words if w in SERIES), "")
        color = next((w for w in words if w in COLORS), "")
        if cat or series or color:
            cat = cat or "tshirt"
            p["cat"], p["series"], p["color"] = cat, series, color
            p["name"] = CATS[cat] + (", " + SERIES[series] if series else "") + (", " + COLORS[color] if color else "")
            if cat == "tshirt" and not p["sizes"]:
                p["sizes"] = TSHIRT_SIZES
        return p

    # ---- telegram (admin) ----
    async def add(self, m: Message, buf):
        cap = (m.caption or "").split()
        if len(cap) == 2 and cap[0].lower() == "back":
            items = self.load(); p = next((x for x in items if x["id"] == cap[1]), None)
            if not p:
                return await m.answer("Не найдено. Список: /products")
            buf.seek(0); im = Image.open(buf).convert("RGB"); im.thumbnail((1200, 1500))
            im.save(self.dir / f"{p['id']}_2.jpg", quality=86); p["photos"] = 2; self.save(items)
            return await m.answer(f"Второе фото добавлено: {p['name']}")
        p = self.parse(m.caption or "")
        if not p:
            return await m.answer(HELP)
        buf.seek(0)
        pid = uuid.uuid4().hex[:6]
        im = Image.open(buf).convert("RGB"); im.thumbnail((1200, 1500)); im.save(self.dir / f"{pid}.jpg", quality=86)
        p["id"] = pid; items = self.load(); items.append(p); self.save(items)
        await m.answer(f"В каталоге: {p['name']}, {p['price']} AMD\nРазмеры: {', '.join(p['sizes']) or '-'}\n"
                       f"Цвета: {', '.join(p['colors']) or '-'}\nУдалить: /pdel {pid}")

    async def listing(self, m: Message):
        items = self.load()
        await m.answer("\n".join(f"{p['id']}  {p['name']}  {p['price']} AMD" for p in items) or "Каталог пуст.\n\n" + HELP)

    async def delete(self, m: Message):
        pid = (m.text or "").split(maxsplit=1)[1].strip() if len((m.text or "").split()) > 1 else ""
        items = self.load(); left = [p for p in items if p["id"] != pid]
        if len(left) == len(items):
            return await m.answer("Не найдено. Список: /products")
        self.save(left); (self.dir / f"{pid}.jpg").unlink(missing_ok=True); (self.dir / f"{pid}_2.jpg").unlink(missing_ok=True)
        await m.answer(f"Удалено: {pid}")

    # ---- web ----
    async def api(self, _):
        return web.json_response(self.load())

    async def photo(self, req):
        f = self.dir / (req.match_info["pid"] + ".jpg")
        if "/" in req.match_info["pid"] or ".." in req.match_info["pid"]:
            return web.Response(status=404)
        return web.FileResponse(f, headers={"Cache-Control": "public, max-age=3600"}) if f.exists() else web.Response(status=404)

    def next_no(self, kind, info):
        f = self.dir.parent / "order_counter"
        try:
            n = int(f.read_text()) + 1
        except Exception:
            n = 1
        f.write_text(str(n)); no = f"BJ-{n:04d}"
        try:
            with open(self.dir.parent / "orders.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"no": no, "kind": kind, "time": int(__import__("time").time()), **info}, ensure_ascii=False) + "\n")
        except Exception:
            pass
        return no

    async def order(self, req):
        try:
            d = await req.json()
        except Exception:
            return web.json_response({"ok": False}, status=400)
        p = {x["id"]: x for x in self.load()}.get(str(d.get("id", "")))
        name = str(d.get("name", "")).strip()[:60]; phone = str(d.get("phone", "")).strip()[:30]
        if not p or not name or sum(c.isdigit() for c in phone) < 6:
            return web.json_response({"ok": False}, status=400)
        gift = d.get("gift") if isinstance(d.get("gift"), dict) else None
        if gift and p.get("cat") == "postcard":
            return await self.gift_order(p, name, phone, gift, d)
        no = self.next_no("order", {"id": p["id"], "name": name, "phone": phone, "size": str(d.get("size") or "")[:10]})
        text = (f"🛍 Новый заказ № {no}\n{p['name']} · {p['price']} AMD\nЦвет: {str(d.get('color') or '-')[:30]}\n"
                f"Размер: {str(d.get('size') or '-')[:10]}\nИмя: {name}\nТелефон: {phone}\n"
                f"Комментарий: {str(d.get('note') or '-')[:300]}\n"
                f"Язык страницы: {str(d.get('lang') or '-')[:5]}")
        sent = 0
        for cid in self.admin_chats():
            try:
                await self.bot.send_photo(cid, FSInputFile(self.dir / f"{p['id']}.jpg"), caption=text); sent += 1
            except Exception:
                pass
        return web.json_response({"ok": sent > 0, "no": no})

    async def gift_order(self, p, name, phone, g, d):
        f = lambda k, n=80: str(g.get(k) or "").strip()[:n]
        need = ["first", "last", "country", "city", "street", "zip"]
        latin = re.compile(r"^[\x20-\x7E]*$")
        if any(not f(k) for k in need) or not all(latin.match(f(k)) for k in need + ["region", "apt", "rphone"]):
            return web.json_response({"ok": False}, status=400)
        mode = "photo" if g.get("mode") == "photo" else "write"
        note = f("text", 300)
        photo = None
        if mode == "photo":
            try:
                raw = base64.b64decode(str(g.get("photo") or "").split(",")[-1])
                im = Image.open(io.BytesIO(raw)).convert("RGB"); im.thumbnail((1600, 1600)); photo = io.BytesIO(); im.save(photo, "JPEG", quality=88)
            except Exception:
                return web.json_response({"ok": False}, status=400)
        elif not note:
            return web.json_response({"ok": False}, status=400)
        addr = "\n".join(x for x in [f"{f('first')} {f('last')}", f"{f('street')}" + (f", apt {f('apt')}" if f('apt') else ""),
                                       f"{f('zip')} {f('city')}" + (f", {f('region')}" if f('region') else ""), f("country"),
                                       (f"tel {f('rphone')}" if f("rphone") else "")] if x.strip())
        no = self.next_no("gift", {"id": p["id"], "name": name, "phone": phone, "to": addr, "mode": mode, "text": note})
        text = (f"🎁 Барев в подарок № {no} · {GIFT_PRICE} AMD\n{p['name']}\n\nКому:\n{addr}\n\n"
                f"Подпись: {'фото почерка покупателя (ниже)' if mode == 'photo' else 'пишем от руки сами'}\n"
                + (f"Текст: {note}\n" if note else "") +
                f"\nЗаказчик: {name}, {phone}\nЯзык страницы: {str(d.get('lang') or '-')[:5]}\n"
                f"Отправить в течение 2 рабочих дней, клиенту фото с почты. Чек хранить под № {no}. Оплата: уточнить с заказчиком.")
        sent = 0
        for cid in self.admin_chats():
            try:
                await self.bot.send_photo(cid, FSInputFile(self.dir / f"{p['id']}.jpg"), caption=text[:1024]); sent += 1
                if photo:
                    await self.bot.send_photo(cid, BufferedInputFile(photo.getvalue(), "handwriting.jpg"), caption="Почерк для открытки")
            except Exception:
                pass
        return web.json_response({"ok": sent > 0, "no": no})

    def routes(self, app):
        app.router.add_get("/api/products", self.api)
        app.router.add_get("/products/{pid}.jpg", self.photo)
        app.router.add_post("/api/order", self.order)


# ---- postcards Poster, drawn with the brand fonts ----
INK = (10, 26, 85)
SEED_COLORS = {"blue": ((20, 51, 162), (217, 248, 19)), "green": ((6, 123, 53), (244, 114, 158)),
               "lilac": ((187, 132, 239), (217, 248, 19))}


def _font(name, size):
    return ImageFont.truetype(str(HERE / f"{name}.otf"), size)


def front_card(bg, acc, w=1240, h=1748):
    im = Image.new("RGB", (w, h), bg); d = ImageDraw.Draw(im); f = _font("Heavy", 300)
    d.text((round(w * .1), round(h * .709)), "BAREV,", font=f, fill=acc, anchor="ls")
    d.text((round(w * .1), round(h * .898)), "JANIK", font=f, fill=acc, anchor="ls")
    return im


def back_card(bg, acc, color, w=1240, h=1748):
    gray, box = (208, 208, 208), (225, 225, 225)
    sx, sy = w / 911, h / 1303
    X = lambda v: round(v * sx); Y = lambda v: round(v * sy)
    im = Image.new("RGB", (w, h), "white"); d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w, Y(60)], fill=bg)
    d.text((X(26), Y(30)), "BAREV, JANIK", font=_font("Heavy", 46), fill=acc, anchor="lm")
    d.rectangle([0, Y(1248), w, h], fill=acc)
    d.text((X(26), Y(1275)), "@barev.janik  ·  Made in Yerevan", font=_font("Medium", 34), fill=INK, anchor="lm")
    dv = X(513); d.line([dv, Y(86), dv, Y(1230)], fill=gray, width=3)
    lab = _font("Heavy", 26)
    d.text((X(26), Y(130)), "MESSAGE", font=lab, fill=INK, anchor="lm")
    for y in (233, 398, 562, 726, 890, 1055):
        d.line([0, Y(y), dv, Y(y)], fill=gray, width=3)
    d.rounded_rectangle([X(699), Y(122), X(864), Y(345)], radius=14, fill=box)
    d.text(((X(699) + X(864)) // 2, (Y(122) + Y(345)) // 2), "STAMP", font=_font("Medium", 26), fill="white", anchor="mm")
    d.text((X(531), Y(366)), "TO", font=lab, fill=INK, anchor="lm")
    for y in (398, 480):
        d.line([dv, Y(y), w, Y(y)], fill=gray, width=3)
    d.text((X(531), Y(531)), "ADDRESS", font=lab, fill=INK, anchor="lm")
    for y in (562, 644, 726):
        d.line([dv, Y(y), w, Y(y)], fill=gray, width=3)
    d.text((X(531), Y(752)), "ZIP", font=lab, fill=INK, anchor="lm")
    d.rounded_rectangle([X(545), Y(782), X(860), Y(860)], radius=14, fill=box)
    q = qrcode.QRCode(border=0, box_size=10, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(SITE); q.make()
    qi = q.make_image(fill_color=INK, back_color="white").convert("RGB").resize((300, 300), Image.NEAREST)
    qx, qy = X(545), Y(895); im.paste(qi, (qx, qy))
    cap, col = _font("Heavy", 34), (INK if color == "lilac" else bg)
    d.text((qx, qy + 324), "Someone in Yerevan", font=cap, fill=col)
    d.text((qx, qy + 364), "is calling you", font=cap, fill=col)
    return im


FONT_URLS = ["https://cdn.jsdelivr.net/npm/@fontsource/caveat@5/files/caveat-latin-600-normal.woff",
             "https://github.com/google/fonts/raw/main/ofl/caveat/Caveat%5Bwght%5D.ttf"]
WISH = ["Barev, janik!", "Missing you and", "our walks in Yerevan.", "Happy New Year!", "With love, Ani"]


def hand_font(folder):
    """Caveat (SIL Open Font License) for the handwriting sample; downloaded once and kept on the volume."""
    f = folder / "Caveat.font"
    for url in ([] if f.exists() else FONT_URLS):
        try:
            data = urllib.request.urlopen(url, timeout=20).read()
            ImageFont.truetype(io.BytesIO(data), 40)
            f.write_bytes(data); break
        except Exception:
            continue
    return str(f) if f.exists() else None


def handwrite(card, font_path, w=1240, h=1748):
    """Example wish written by hand in the MESSAGE half of the back."""
    if not font_path:
        return card
    layer = Image.new("RGBA", card.size, (0, 0, 0, 0)); d = ImageDraw.Draw(layer)
    sy = h / 1303; size = 80
    while size > 40 and max(ImageFont.truetype(font_path, size).getlength(x) for x in WISH) > 600:
        size -= 2
    f = ImageFont.truetype(font_path, size)
    for i, line in enumerate(WISH):
        y = round((233 + 164.5 * i) * sy) - 14
        d.text((44 + (90 if i == 4 else 0), y), line, font=f, fill=(28, 46, 140, 235), anchor="ls")
    layer = layer.rotate(1.2, resample=Image.BICUBIC, center=(0, 0))
    out = card.convert("RGBA"); out.alpha_composite(layer)
    return out.convert("RGB")


def card_jpg(card, path):
    card.resize((900, round(900 * card.height / card.width)), Image.LANCZOS).save(path, quality=90)


def framed(card, W=1200, H=1800):
    """Whole card on the cream background, so nothing is cropped in the catalogue."""
    bg = Image.new("RGB", (W, H), (247, 243, 234))
    w = 980; h = round(w * card.height / card.width); card = card.resize((w, h), Image.LANCZOS)
    x, y = (W - w) // 2, (H - h) // 2
    sh = Image.new("L", (W, H), 0); sh.paste(70, (x + 14, y + 22, x + w + 14, y + h + 22)); sh = sh.filter(ImageFilter.GaussianBlur(18))
    bg = Image.composite(Image.new("RGB", (W, H), INK), bg, sh); bg.paste(card, (x, y))
    return bg

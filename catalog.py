"""Catalog + orders module. Products are added by an admin from Telegram:
photo with caption  Name | price | sizes, comma | colors, comma | note
Orders from the page/Mini App go to every admin chat."""
import io, json, uuid
from pathlib import Path

from PIL import Image
from aiohttp import web
from aiogram.types import FSInputFile, Message

SERIES = {"poster": "коллекция Poster", "sweater": "коллекция Sweater", "yarn": "коллекция Yarn"}
ALIASES = {"bright": "poster", "knit": "sweater"}
CATS = {"tshirt": "Футболка", "longsleeve": "Лонгслив", "hoodie": "Толстовка", "tote": "Шопер", "postcard": "Открытка"}
COLORS = {"blue": "синяя", "green": "зелёная", "lilac": "сиреневая", "pink": "розовая", "lime": "лаймовая"}
TSHIRT_SIZES = ["XS", "S", "M", "L", "XL", "2XL"]
PRICES = {"tshirt": 12000, "longsleeve": 14000, "hoodie": 16000}
HELP = ("Формат подписи к фото:\nНазвание | цена | размеры через запятую | цвета через запятую | примечание\n"
        "Например: Hoodie | 15000 | S,M,L | Blue,Lilac | Notebook as a gift\nПустые поля можно пропустить.\n\n"
        "Каталог: вид коллекция цвет | цена | размеры\n"
        "Например: tshirt yarn blue | 12000\n"
        "Виды: tshirt, longsleeve, hoodie, tote, postcard\n"
        "Коллекции: poster, sweater, yarn\n"
        "Цвета: blue, green, lilac, pink, lime\n"
        "Футболкам размеры XS-2XL ставятся сами.\n"
        "Цены ставятся сами: футболка 12000, лонгслив 14000, толстовка 16000.")


class Catalog:
    def __init__(self, data: Path, bot, admin_chats):
        self.dir = data / "products"; self.dir.mkdir(parents=True, exist_ok=True)
        self.db = data / "products.json"; self.bot = bot; self.admin_chats = admin_chats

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
        self.save(left); (self.dir / f"{pid}.jpg").unlink(missing_ok=True)
        await m.answer(f"Удалено: {pid}")

    # ---- web ----
    async def api(self, _):
        return web.json_response(self.load())

    async def photo(self, req):
        f = self.dir / (req.match_info["pid"] + ".jpg")
        return web.FileResponse(f, headers={"Cache-Control": "public, max-age=3600"}) if f.exists() else web.Response(status=404)

    async def order(self, req):
        try:
            d = await req.json()
        except Exception:
            return web.json_response({"ok": False}, status=400)
        p = {x["id"]: x for x in self.load()}.get(str(d.get("id", "")))
        name = str(d.get("name", "")).strip()[:60]; phone = str(d.get("phone", "")).strip()[:30]
        if not p or not name or sum(c.isdigit() for c in phone) < 6:
            return web.json_response({"ok": False}, status=400)
        text = (f"🛍 Новый заказ\n{p['name']} · {p['price']} AMD\nЦвет: {str(d.get('color') or '-')[:30]}\n"
                f"Размер: {str(d.get('size') or '-')[:10]}\nИмя: {name}\nТелефон: {phone}\n"
                f"Комментарий: {str(d.get('note') or '-')[:300]}\n"
                f"Язык страницы: {str(d.get('lang') or '-')[:5]}")
        sent = 0
        for cid in self.admin_chats():
            try:
                await self.bot.send_photo(cid, FSInputFile(self.dir / f"{p['id']}.jpg"), caption=text); sent += 1
            except Exception:
                pass
        return web.json_response({"ok": sent > 0})

    def routes(self, app):
        app.router.add_get("/api/products", self.api)
        app.router.add_get("/products/{pid}.jpg", self.photo)
        app.router.add_post("/api/order", self.order)

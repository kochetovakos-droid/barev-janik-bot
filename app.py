"""BAREV, JANIK: postcard bot + call page. One process: Telegram polling + web server."""
import os, json, asyncio, io, time, uuid, shutil, re, base64
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFont
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           InlineQuery, InlineQueryResultPhoto, InputMediaPhoto, Message)
from game import Game
from tree import Tree
from game_rewards import Rewards
from game_telegram import register_reward_handlers
from postcard_stats import PostcardStats
from catalog import Catalog

BASE = Path(__file__).parent
TOKEN = os.environ["BOT_TOKEN"]
ADMINS = {a.strip().lstrip("@").lower() for a in os.environ.get("ADMINS", "").split(",") if a.strip()}
DOMAIN = os.environ.get("PUBLIC_URL") or (("https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"]) if os.environ.get("RAILWAY_PUBLIC_DOMAIN") else "")
QR_URL = os.environ.get("POSTCARD_QR_URL") or ((DOMAIN.rstrip("/") + "/?from=postcard") if DOMAIN else "https://instagram.com/barev.janik")
DATA = Path(os.environ.get("DATA_DIR") or ("/data" if Path("/data").exists() else BASE / "data"))
SRC, OUT, DB = DATA / "src", DATA / "cards", DATA / "cards.json"

W, IH, S = 720, 894, 170
BLUE = (20, 51, 162)
LINES = ["8 Pap Tagavor St, Yerevan", "courtyard · 12:00-20:00", "@barev.janik · made in Yerevan"]
FB = ImageFont.truetype(str(BASE / "Heavy.otf"), 34)
FM = ImageFont.truetype(str(BASE / "Medium.otf"), 21)


def qr_img():
    q = qrcode.QRCode(border=1, box_size=10, error_correction=qrcode.constants.ERROR_CORRECT_M)
    q.add_data(QR_URL); q.make()
    n = q.modules_count + 2; px = n * max(3, round(128 / n))  # whole pixels per module, about 128 px
    return q.make_image(fill_color=BLUE, back_color="white").convert("RGB").resize((px, px), Image.NEAREST)


def render(src: Path, out: Path, qr):
    """Whole picture, no crop, no margins: fit to 720x894, extend the flat edge colour if proportions differ."""
    im = Image.open(src).convert("RGB")
    r = im.height / im.width
    if abs(r - IH / W) < 0.01:
        im = im.resize((W, IH), Image.LANCZOS)
    elif r > IH / W:  # taller: fit height, extend to the right with the top-right colour
        bg = im.getpixel((im.width - 3, 3)); im = im.resize((round(im.width * IH / im.height), IH), Image.LANCZOS)
        ext = Image.new("RGB", (W, IH), bg); ext.paste(im, (0, 0)); im = ext
    else:  # wider: fit width, extend upward with the top-left colour
        bg = im.getpixel((3, 3)); im = im.resize((W, round(im.height * W / im.width)), Image.LANCZOS)
        ext = Image.new("RGB", (W, IH), bg); ext.paste(im, (0, IH - im.height)); im = ext
    card = Image.new("RGB", (W, IH + S), "white"); card.paste(im, (0, 0))
    d = ImageDraw.Draw(card); y = IH + 22
    card.paste(qr, (32, y)); d.text((184, y - 4), "BAREV, JANIK", font=FB, fill=BLUE)
    for i, line in enumerate(LINES):
        d.text((184, y + 44 + i * 27), line, font=FM, fill=BLUE)
    card.save(out, quality=80)


def load():
    return json.loads(DB.read_text()) if DB.exists() else []


def save(ids):
    DB.write_text(json.dumps(ids))


def setup():
    for p in (SRC, OUT): p.mkdir(parents=True, exist_ok=True)
    if not DB.exists():
        ids = []
        for f in sorted(BASE.glob("[0-9][0-9]_*.jpg")):
            cid = f.stem.split("_", 1)[1]; shutil.copy(f, SRC / f"{cid}.jpg"); ids.append(cid)
        save(ids)
    stamp = DATA / "qr.txt"; fresh = not stamp.exists() or stamp.read_text() != QR_URL
    qr = qr_img()
    for cid in load():
        if fresh or not (OUT / f"{cid}.jpg").exists():
            render(SRC / f"{cid}.jpg", OUT / f"{cid}.jpg", qr)
    stamp.write_text(QR_URL)


VER = str(int(time.time()))
bot = Bot(TOKEN)
dp = Dispatcher()
ME = {"u": ""}


def is_admin(m):
    u = m.from_user
    return bool(u) and ((u.username or "").lower() in ADMINS or str(u.id) in ADMINS)


DATA.mkdir(parents=True, exist_ok=True)
rewards = Rewards(DATA / "game-rewards.sqlite3")
game = Game(rewards, lambda: ME["u"])
tree = Tree(rewards, lambda: ME["u"])
register_reward_handlers(dp, rewards, bot, lambda: rewards.admin_chats(ADMINS), is_admin, lambda: ME["u"])
postcard_stats = PostcardStats(DATA / "postcard-stats.sqlite3", load, DOMAIN)
postcard_stats.register_telegram(dp, is_admin)
catalog = Catalog(DATA, bot, lambda: rewards.admin_chats(ADMINS))
catalog.seed()


def card_kb(i, ids):
    n = len(ids); cid = ids[i]
    rows = [[InlineKeyboardButton(text="◀", callback_data=f"n:{(i - 1) % n}"),
             InlineKeyboardButton(text=f"{i + 1} / {n}", callback_data="noop"),
             InlineKeyboardButton(text="▶", callback_data=f"n:{(i + 1) % n}")],
            [InlineKeyboardButton(text="💌 Send to someone dear", switch_inline_query=cid)]]
    if DOMAIN:
        rows.append([InlineKeyboardButton(text="BAREV, JANIK", url=DOMAIN)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@dp.message(CommandStart())
async def start(m: Message):
    if m.chat.type == "private" and is_admin(m):
        rewards.remember_admin(m.from_user.id, m.from_user.username)
    if m.chat.type == "private" and is_admin(m):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📊 Статистика открыток", callback_data="admin:stats")],
            [InlineKeyboardButton(text="🎁 Призы и контакты", callback_data="admin:prizes")],
            [InlineKeyboardButton(text="💌 Открытки", callback_data="n:0")],
        ])
        return await m.answer("BAREV, JANIK · управление\n\nВыбери нужный раздел.", reply_markup=kb)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📞 Answer", callback_data="n:0")]])
    await m.answer("📞 BAREV, JANIK is calling…", reply_markup=kb)


@dp.callback_query(F.data == "noop")
async def noop(c: CallbackQuery):
    await c.answer()


@dp.callback_query(F.data.startswith("n:"))
async def nav(c: CallbackQuery):
    ids = load()
    if not ids:
        return await c.answer("No postcards yet")
    i = int(c.data[2:]) % len(ids); photo = FSInputFile(OUT / f"{ids[i]}.jpg")
    if c.message.photo:
        await c.message.edit_media(InputMediaPhoto(media=photo), reply_markup=card_kb(i, ids))
    else:
        await c.message.edit_text("Barev, janik! 💛\n\"Hello, dear\" in Armenian.\nPick a postcard and send it to someone dear.")
        await c.message.answer_photo(photo, reply_markup=card_kb(i, ids))
    await c.answer()


@dp.inline_query()
async def inline(q: InlineQuery):
    ids = load(); want = q.query.strip()
    if want in ids:
        ids = [want] + [x for x in ids if x != want]
    res = [InlineQueryResultPhoto(id=cid, photo_url=f"{DOMAIN}/cards/{cid}.jpg?v={VER}",
                                  thumbnail_url=f"{DOMAIN}/cards/{cid}.jpg?v={VER}", photo_width=W, photo_height=IH + S)
           for cid in ids[:50]]
    await q.answer(res, cache_time=0, is_personal=True)


@dp.message(Command("myid"))
async def myid(m: Message):
    if m.chat.type == "private" and is_admin(m):
        rewards.remember_admin(m.from_user.id, m.from_user.username)
    await m.answer(f"id: {m.from_user.id}\nusername: @{m.from_user.username}")


@dp.message(Command("list"))
async def lst(m: Message):
    if is_admin(m):
        await m.answer("Postcards (newest first):\n" + "\n".join(load()) + "\n\nDelete: /del name\n📊 Статистика - /stats\n🎁 Призы и контакты - /prizes\nМеню управления - /start")


@dp.message(Command("del"))
async def delete(m: Message):
    if not is_admin(m):
        return
    cid = (m.text or "").split(maxsplit=1)[1].strip() if len((m.text or "").split()) > 1 else ""
    ids = load()
    if cid not in ids:
        return await m.answer("Not found. See /list")
    ids.remove(cid); save(ids); (OUT / f"{cid}.jpg").unlink(missing_ok=True)
    await m.answer(f"Deleted: {cid}")


@dp.message(Command("products"))
async def products(m: Message):
    if is_admin(m):
        await catalog.listing(m)


@dp.message(Command("pdel"))
async def product_delete(m: Message):
    if is_admin(m):
        await catalog.delete(m)


@dp.message(F.photo | (F.document & F.document.mime_type.startswith("image/")))
async def add(m: Message):
    if not is_admin(m):
        return
    obj = m.photo[-1] if m.photo else m.document
    if (getattr(obj, "file_size", 0) or 0) > 20 * 1024 * 1024:
        return await m.answer("Файл больше 20 МБ, бот не может его скачать. Отправь картинку как фото (со сжатием) или файл до 20 МБ.")
    buf = io.BytesIO()
    try:
        await bot.download(obj, destination=buf)
    except Exception:
        return await m.answer("Не получилось скачать файл. Отправь его как фото (со сжатием) или файл до 20 МБ.")
    if "|" in (m.caption or ""):
        buf.seek(0)
        return await catalog.add(m, buf)
    cid = uuid.uuid4().hex[:8]
    Image.open(buf).convert("RGB").save(SRC / f"{cid}.jpg", quality=92)
    render(SRC / f"{cid}.jpg", OUT / f"{cid}.jpg", qr_img())
    ids = load(); ids.insert(0, cid); save(ids)
    await m.answer_photo(FSInputFile(OUT / f"{cid}.jpg"), caption=f"Added: {cid}\nDelete: /del {cid}")


async def page(request):
    response = web.FileResponse(BASE / "page.html", headers={"Cache-Control": "no-cache"})
    postcard_stats.page_visit(request, response)
    return response


async def ui_language(_):
    return web.FileResponse(BASE / "ui-language.js", headers={"Content-Type": "text/javascript; charset=utf-8"})


async def catalog_page(request):
    return web.FileResponse(BASE / "catalog.html", headers={"Cache-Control": "no-cache"})


async def font(request):
    name = request.match_info["name"]
    f = BASE / name
    if not f.exists():
        f = DATA / name
        if not f.exists():
            w = {"Book.otf": "400", "Demi.otf": "700"}[name]
            m = re.search(r"base64,([A-Za-z0-9+/=]+)\)[^}]*font-weight:" + w, (BASE / "page.html").read_text())
            f.write_bytes(base64.b64decode(m.group(1)))
    return web.FileResponse(f, headers={"Content-Type": "font/otf", "Cache-Control": "public, max-age=604800"})


def og_image():
    """Link preview: logo on blue, drawn once with the brand font."""
    f = DATA / "og.png"
    if not f.exists():
        im = Image.new("RGB", (1200, 630), (20, 51, 162)); d = ImageDraw.Draw(im)
        font = ImageFont.truetype(str(BASE / "Heavy.otf"), 190)
        d.text((90, 300), "BAREV,", font=font, fill=(217, 248, 19), anchor="ls")
        d.text((90, 520), "JANIK", font=font, fill=(217, 248, 19), anchor="ls")
        im.save(f)
    return f


async def og(_):
    return web.FileResponse(og_image(), headers={"Content-Type": "image/png", "Cache-Control": "public, max-age=86400"})


async def music(request):
    return web.FileResponse(BASE / request.match_info["filename"], headers={"Content-Type": "audio/mpeg"})


async def api(_):
    return web.json_response({"cards": load(), "bot": ME["u"], "v": VER})


async def card(req):
    f = OUT / (req.match_info["cid"] + ".jpg")
    return web.FileResponse(f) if f.exists() else web.Response(status=404)


async def main():
    setup()
    ME["u"] = (await bot.get_me()).username
    app = web.Application()
    app.router.add_get("/", page); app.router.add_get("/api/cards", api); app.router.add_get("/cards/{cid}.jpg", card)
    app.router.add_get("/ui-language.js", ui_language)
    app.router.add_get(r"/music/{filename:barev-(?:one|two)\.mp3}", music)
    app.router.add_post("/api/postcard-events", postcard_stats.web_event)
    app.router.add_post("/api/page-actions", postcard_stats.web_action)
    app.router.add_get("/catalog", catalog_page)
    app.router.add_get("/og.png", og)
    app.router.add_get(r"/fonts/{name:(?:Heavy|Medium|Book|Demi)\.otf}", font)
    catalog.routes(app)
    game.routes(app)
    tree.routes(app)
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.environ.get("PORT", 8080))).start()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

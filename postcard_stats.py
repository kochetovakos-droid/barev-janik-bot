"""Count postcard activity for the bot's private admin report."""
from contextlib import closing
from html import escape
import re
import secrets
import sqlite3
from urllib.parse import urlparse
from datetime import datetime, timedelta, timezone

from aiohttp import web
from aiogram import F
from aiogram.filters import Command
from aiogram.types import ChosenInlineResult, LinkPreviewOptions, Message, Update


WEB_METHODS = {"web_share", "web_download"}
METHODS = ("telegram", "web_share", "web_download")
CARD_ID = re.compile(r"[a-z0-9_-]{1,64}")
WEB_EVENT_ID = re.compile(r"[a-f0-9]{32}")
VISITOR_COOKIE = "bj_v"
SOURCE = re.compile(r"[a-z0-9_-]{1,32}")
SOURCE_TITLES = {
    "postcard": "QR на открытках",
    "instagram": "Instagram",
    "telegram": "Telegram",
    "direct": "Напрямую или бумажный QR",
}
ACTIONS = {
    "call_answer": "Ответили на звонок",
    "call_decline": "Сбросили звонок",
    "save_contact": "Сохранили контакт",
    "maps": "Открыли карту",
    "instagram": "Перешли в Instagram",
    "phone": "Нажали «Позвонить»",
    "postcards": "Открыли выбор открыток",
    "catalogue": "Открыли каталог",
    "game_open": "Открыли игру с корзиной",
    "tree_open": "Открыли игру с ёлкой",
    "music_open": "Открыли пластинку",
    "music_play": "Включили песню",
}
CARD_TITLES = {
    "plain_blue": "Синяя",
    "plain_lilac": "Сиреневая",
    "plain_green": "Зелёная",
    "phone_pink": "Трубка на розовом",
    "phone_green": "Трубка на зелёном",
    "rotary": "Дисковый телефон",
    "balls": "Мячи",
    "dalmatians": "Далматинцы",
    "metro": "Метро",
    "living": "Гостиная",
    "printer": "Принтер",
    "made_in_yerevan": "Made in Yerevan",
    "drip": "Капельница",
}


class PostcardStats:
    def __init__(self, path, list_cards, domain):
        self.path = path
        self.list_cards = list_cards
        self.domain = domain.rstrip("/")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS postcard_events (
                    event_id TEXT PRIMARY KEY,
                    card_id TEXT NOT NULL,
                    method TEXT NOT NULL
                )
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(postcard_events)")}
            if "created_at" not in columns:
                db.execute("ALTER TABLE postcard_events ADD COLUMN created_at TEXT")
            db.execute("""
                CREATE TABLE IF NOT EXISTS page_visits (
                    visitor TEXT NOT NULL,
                    source TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS page_actions (
                    visitor TEXT NOT NULL,
                    action TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)

    @staticmethod
    def visitor(request):
        value = request.cookies.get(VISITOR_COOKIE, "")
        return value if WEB_EVENT_ID.fullmatch(value) else ""

    def page_visit(self, request, response):
        """Count one opening of the call page and where the visitor came from."""
        visitor = self.visitor(request)
        if not visitor:
            visitor = secrets.token_hex(16)
            response.set_cookie(VISITOR_COOKIE, visitor, max_age=2 * 365 * 24 * 3600,
                                samesite="Lax", secure=request.secure, httponly=True)
        source = (request.query.get("from") or "").strip().lower()
        if not SOURCE.fullmatch(source):
            host = (urlparse(request.headers.get("Referer", "")).hostname or "").lower()
            if "instagram" in host:
                source = "instagram"
            elif host in ("t.me", "telegram.org", "web.telegram.org") or host.endswith(".telegram.org"):
                source = "telegram"
            else:
                source = "direct"
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("INSERT INTO page_visits (visitor, source) VALUES (?, ?)", (visitor, source))
        except sqlite3.Error:
            pass

    async def web_action(self, request):
        if request.content_type != "application/json" or not 0 < (request.content_length or 0) <= 128:
            raise web.HTTPBadRequest()
        try:
            action = (await request.json())["a"]
        except (ValueError, TypeError, KeyError):
            raise web.HTTPBadRequest() from None
        if not isinstance(action, str) or action not in ACTIONS:
            raise web.HTTPBadRequest()
        visitor = self.visitor(request) or "anonymous"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO page_actions (visitor, action) VALUES (?, ?)", (visitor, action))
        return web.Response(status=204)

    def page_report(self):
        week_start = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
        with closing(sqlite3.connect(self.path)) as db:
            total = db.execute("SELECT COUNT(*), COUNT(DISTINCT visitor) FROM page_visits").fetchone()
            week = db.execute("SELECT COUNT(*), COUNT(DISTINCT visitor) FROM page_visits WHERE created_at >= ?",
                              (week_start,)).fetchone()
            sources = db.execute("SELECT source, COUNT(*), COUNT(DISTINCT visitor) FROM page_visits "
                                 "GROUP BY source ORDER BY COUNT(*) DESC").fetchall()
            actions = dict((a, (n, u)) for a, n, u in db.execute(
                "SELECT action, COUNT(*), COUNT(DISTINCT visitor) FROM page_actions GROUP BY action"))
        lines = [
            "<b>Карточка-звонок</b>",
            f"Открытий · {total[0]} (людей · {total[1]})",
            f"За последние 7 дней · {week[0]} (людей · {week[1]})",
            "",
            "<b>Откуда пришли</b> · открытий / людей",
        ]
        if sources:
            lines += [f"{escape(SOURCE_TITLES.get(s, s))} · {n} / {u}" for s, n, u in sources]
        else:
            lines.append("Пока никого.")
        lines += ["", "<b>Что делали</b> · раз / людей"]
        lines += [f"{title} · {actions.get(key, (0, 0))[0]} / {actions.get(key, (0, 0))[1]}"
                  for key, title in ACTIONS.items()]
        lines += ["", "Учёт ведётся с момента подключения. Один человек = один браузер на одном телефоне."]
        return "\n".join(lines)

    def record(self, event_id, card_id, method):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO postcard_events (event_id, card_id, method, created_at) "
                "VALUES (?, ?, ?, CURRENT_TIMESTAMP) "
                "ON CONFLICT (event_id) DO NOTHING",
                (event_id, card_id, method),
            )

    async def web_event(self, request):
        if request.content_type != "application/json" or not 0 < (request.content_length or 0) <= 512:
            raise web.HTTPBadRequest()
        try:
            body = await request.json()
            event_id, card_id, method = (body[key] for key in ("id", "card", "method"))
        except (ValueError, TypeError, KeyError):
            raise web.HTTPBadRequest() from None
        if (
            not all(isinstance(value, str) for value in (event_id, card_id, method))
            or not WEB_EVENT_ID.fullmatch(event_id)
            or not CARD_ID.fullmatch(card_id)
            or method not in WEB_METHODS
            or card_id not in self.list_cards()
        ):
            raise web.HTTPBadRequest()
        self.record(f"web:{event_id}", card_id, method)
        return web.Response(status=204)

    def report(self):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT card_id, method, COUNT(*) FROM postcard_events GROUP BY card_id, method"
            ).fetchall()
            week_start = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
            week_total = db.execute(
                "SELECT COUNT(*) FROM postcard_events WHERE created_at >= ?", (week_start,),
            ).fetchone()[0]
        totals = dict.fromkeys(METHODS, 0)
        cards = {}
        for card_id, method, count in rows:
            cards.setdefault(card_id, {})[method] = count
            totals[method] += count

        header = (
            "<b>Статистика открыток</b>\n"
            f"Всего зарегистрировано действий · {sum(totals.values())}\n"
            f"За последние 7 дней · {week_total}\n\n"
            f"Отправлено из бота в Telegram · {totals['telegram']}\n"
            f"Действия «Поделиться» на сайте · {totals['web_share']}\n"
            f"Скачивания с сайта · {totals['web_download']}"
            "\n\nУчёт ведётся с момента подключения. В системном меню «Поделиться» "
            "сайт получает событие действия. Получатель и выбранное приложение ему недоступны."
            "\nДля отправок из бота включи Inline Feedback 100% в @BotFather."
        )
        if not cards:
            return [header + "\n\nПока нет зарегистрированных действий.", self.page_report()]

        available = set(self.list_cards())
        lines = []
        for card_id in sorted(cards, key=lambda card: (-sum(cards[card].values()), card)):
            title = escape(CARD_TITLES.get(card_id, card_id))
            if self.domain and card_id in available:
                url = escape(f"{self.domain}/cards/{card_id}.jpg", quote=True)
                title = f'<a href="{url}">{title}</a>'
            counts = " / ".join(str(cards[card_id].get(method, 0)) for method in METHODS)
            lines.append(f"{title} · {counts}")
        return [
            (header + "\n\n" if offset == 0 else "")
            + "<b>По открыткам</b>\nTelegram / «Поделиться» / скачивания\n"
            + "\n".join(lines[offset:offset + 15])
            for offset in range(0, len(lines), 15)
        ] + [self.page_report()]

    def register_telegram(self, router, is_admin):
        async def send_report(message):
            for part in self.report():
                await message.answer(part, parse_mode="HTML",
                                     link_preview_options=LinkPreviewOptions(is_disabled=True))

        @router.callback_query(F.data == "admin:stats")
        async def stats_button(callback):
            if callback.message.chat.type != "private" or not is_admin(callback):
                return await callback.answer("Только для администратора.", show_alert=True)
            await callback.answer()
            await send_report(callback.message)

        @router.chosen_inline_result()
        async def chosen(result: ChosenInlineResult, event_update: Update):
            if CARD_ID.fullmatch(result.result_id):
                self.record(f"telegram:{event_update.update_id}", result.result_id, "telegram")

        @router.message(Command("stats"), F.chat.type == "private")
        async def stats(message: Message):
            if is_admin(message):
                await send_report(message)

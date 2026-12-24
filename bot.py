"""TANISHAMIZMI? - anonim tanishuv chat boti (18+).

Kerakli sozlamalar (Render -> Environment):
  BOT_TOKEN     - @BotFather bergan token
  DATABASE_URL  - Neon Postgres manzili
  ADMIN_ID      - admin Telegram ID raqami (ixtiyoriy)
"""
import asyncio
import hashlib
import html
import logging
import os
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import (TelegramAPIError, TelegramBadRequest,
                                TelegramForbiddenError, TelegramRetryAfter)
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (BotCommand, CallbackQuery, InlineKeyboardButton,
                           InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup)
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("tanish")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID") or "7989726085")
BASE_URL = (os.getenv("BASE_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
PORT = int(os.getenv("PORT") or "10000")

NAME = "TANISHAMIZMI?"
MIN_AGE = 18
AUTO_BAN_REPORTS = 3    # 7 kunda shuncha har xil odam shikoyat qilsa, 24 soatga blok
REMATCH_PAUSE = 300     # bir odam bilan qayta uchrashmaslik vaqti (soniya)
FOREVER = 4102444800    # 2100-yil

REGIONS = ["Toshkent shahri", "Toshkent viloyati", "Andijon", "Buxoro", "Farg'ona",
           "Jizzax", "Xorazm", "Namangan", "Navoiy", "Qashqadaryo", "Samarqand",
           "Sirdaryo", "Surxondaryo", "Qoraqalpog'iston", "Boshqa davlat"]
AGES = [(18, 22), (23, 27), (28, 35), (36, 99)]
GENDER = {"m": "👨 Yigit", "f": "👩 Qiz"}
REASONS = {"spam": "Reklama / spam", "rude": "Haqorat, odobsizlik",
           "minor": "18 yoshga to'lmagan", "scam": "Pul so'rash, firibgarlik",
           "other": "Boshqa sabab"}

B_FIND = "🎲 Suhbatdosh topish"
B_FILTER = "🎯 Filtr bilan topish"
B_ME = "👤 Profilim"
B_REF = "👥 Do'st taklif qilish"
B_RULES = "📜 Qoidalar"
B_CANCEL = "❌ Qidiruvni to'xtatish"
B_NEXT = "⏭ Keyingisi"
B_STOP = "⛔️ Tugatish"
B_REPORT = "🚩 Shikoyat"

RULES = (
    "📜 <b>Qoidalar</b>\n\n"
    "🔞 Bot faqat <b>18 yoshdan kattalar</b> uchun.\n"
    "🤝 Haqorat, tahdid va odobsiz rasm yubormang.\n"
    "🚫 Reklama va havola yuborish mumkin emas.\n"
    "💸 Hech kimga pul, karta raqami yoki SMS kod bermang.\n"
    "🕶 Ismingiz va username'ingiz suhbatdoshga ko'rinmaydi. "
    "U faqat jins, yosh va viloyatingizni ko'radi.\n"
    "🚩 Shikoyat tushsa, admin o'sha suhbatdagi oxirgi xabarlarni ko'radi."
)


BIO = (
    "Yangi odam bilan gaplashgingiz keldimi? 💬\n\n"
    "Tugmani bosing, bot sizga suhbatdosh topadi. "
    "Ismingiz va username'ingiz unga ko'rinmaydi.\n\n"
    "🎲 Tasodifiy suhbatdosh\n"
    "🎯 Jins, yosh va viloyat bo'yicha qidirish\n"
    "🚩 Yoqmagan odamga shikoyat qilish\n🆓 Hammasi bepul\n\n"
    "🔞 Faqat 18 yoshdan kattalar uchun.\n\n"
    "Boshlash uchun START ni bosing 👇"
)
SHORT_BIO = "Anonim suhbat, yangi tanishlar 💬 Ismingiz ko'rinmaydi. Tugmani bosing va gaplashing. Faqat 18+"


# ---------------------------------------------------------------- ma'lumotlar

@dataclass(eq=False)
class User:
    id: int
    code: str = ""
    step: str = "rules"            # rules, gender, age, region, done
    gender: str | None = None
    age: int | None = None
    region: int | None = None
    underage: bool = False
    points: int = 0                # eski ustun, ishlatilmaydi
    ref_by: int | None = None
    ref_paid: bool = False
    refs: int = 0
    f_gender: str | None = None
    f_age: int | None = None
    f_region: int | None = None
    partner: int | None = None
    last_partner: int | None = None
    waiting_since: int = 0
    use_filter: bool = False
    banned_until: int = 0
    dead: bool = False             # botni bloklagan
    created: int = 0
    seen: int = 0
    # faqat xotirada
    last_end: float = 0
    sub_ok: float = 0
    hinted: bool = False
    report_target: int | None = None
    report_log: list = field(default_factory=list)
    sent: deque = field(default_factory=lambda: deque(maxlen=15))
    old_sent: list = field(default_factory=list)
    times: deque = field(default_factory=lambda: deque(maxlen=12))
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


COLS = ["id", "code", "step", "gender", "age", "region", "underage", "points", "ref_by",
        "ref_paid", "refs", "f_gender", "f_age", "f_region", "partner", "last_partner",
        "waiting_since", "use_filter", "banned_until", "dead", "created", "seen"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id BIGINT PRIMARY KEY, code TEXT UNIQUE NOT NULL, step TEXT NOT NULL,
  gender TEXT, age INT, region INT, underage BOOL NOT NULL, points INT NOT NULL,
  ref_by BIGINT, ref_paid BOOL NOT NULL, refs INT NOT NULL,
  f_gender TEXT, f_age INT, f_region INT, partner BIGINT, last_partner BIGINT,
  waiting_since BIGINT NOT NULL, use_filter BOOL NOT NULL, banned_until BIGINT NOT NULL,
  dead BOOL NOT NULL, created BIGINT NOT NULL, seen BIGINT NOT NULL);
CREATE TABLE IF NOT EXISTS reports(
  reporter BIGINT, target BIGINT, reason TEXT, created BIGINT,
  PRIMARY KEY(reporter, target));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS daily(day DATE PRIMARY KEY, chats INT NOT NULL);
"""
UPSERT = (f"INSERT INTO users({','.join(COLS)}) VALUES({','.join(f'${i+1}' for i in range(len(COLS)))}) "
          f"ON CONFLICT(id) DO UPDATE SET {','.join(f'{c}=EXCLUDED.{c}' for c in COLS[1:])}")

pool: asyncpg.Pool = None
users: dict[int, User] = {}
waiting: dict[int, User] = {}
avoid: set[frozenset] = set()      # shikoyat bo'lgan juftliklar qayta uchrashmaydi
channels: list[str] = []
match_lock = asyncio.Lock()
bot_username = ""
tasks: set[asyncio.Task] = set()

router = Router()


def now() -> int:
    return int(time.time())


def spawn(coro):
    t = asyncio.create_task(coro)
    tasks.add(t)
    t.add_done_callback(tasks.discard)


def clean_dsn(dsn: str) -> str:
    """asyncpg tushunmaydigan channel_binding parametrini olib tashlaydi."""
    p = urlsplit(dsn)
    q = [(k, v) for k, v in parse_qsl(p.query) if k != "channel_binding"]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


async def db_start():
    global pool, channels
    pool = await asyncpg.create_pool(clean_dsn(DATABASE_URL), min_size=0, max_size=5,
                                     statement_cache_size=0, command_timeout=30,
                                     max_inactive_connection_lifetime=60)
    await pool.execute(SCHEMA)
    for r in await pool.fetch("SELECT * FROM users WHERE partner IS NOT NULL OR waiting_since>0"):
        u = User(**dict(r))
        users[u.id] = u
        if u.waiting_since and not u.partner:
            waiting[u.id] = u
    for r in await pool.fetch("SELECT reporter, target FROM reports"):
        avoid.add(frozenset((r["reporter"], r["target"])))
    v = await pool.fetchval("SELECT value FROM settings WHERE key='channels'")
    channels = v.split() if v else []


async def save(*us: User):
    async with pool.acquire() as c, c.transaction():
        for u in sorted(us, key=lambda x: x.id):
            await c.execute(UPSERT, *(getattr(u, k) for k in COLS))


async def find_user(uid: int) -> User | None:
    if uid in users:
        return users[uid]
    r = await pool.fetchrow("SELECT * FROM users WHERE id=$1", uid)
    return users.setdefault(uid, User(**dict(r))) if r else None


async def get_user(uid: int) -> tuple[User, bool]:
    u = await find_user(uid)
    if u:
        return u, False
    u = User(id=uid, code=secrets.token_urlsafe(6), created=now(), seen=now())
    cur = users.setdefault(uid, u)
    if cur is u:
        await save(u)
    return cur, cur is u


# ---------------------------------------------------------------- tugmalar

def rkb(*rows):
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=t) for t in row] for row in rows])


def ikb(*rows):
    out = []
    for row in rows:
        out.append([InlineKeyboardButton(text=t, url=d) if d.startswith("https://")
                    else InlineKeyboardButton(text=t, callback_data=d) for t, d in row])
    return InlineKeyboardMarkup(inline_keyboard=out)


MENU = rkb([B_FIND], [B_FILTER], [B_ME, B_REF], [B_RULES])
CHAT = rkb([B_NEXT, B_STOP], [B_REPORT])
WAIT = rkb([B_CANCEL])


def region_kb(prefix: str, extra=()):
    btns = [(r, f"{prefix}:{i}") for i, r in enumerate(REGIONS)]
    rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
    return ikb(*extra, *rows)


def filter_view(u: User):
    def mark(on, t):
        return ("✅ " if on else "") + t
    reg = REGIONS[u.f_region] if u.f_region is not None else "farqi yo'q"
    kb = ikb(
        [(mark(u.f_gender == "f", "👩 Qiz"), "fg:f"), (mark(u.f_gender == "m", "👨 Yigit"), "fg:m"),
         (mark(u.f_gender is None, "Farqi yo'q"), "fg:-")],
        [(mark(u.f_age == i, f"{a}–{b}" if b < 99 else f"{a}+"), f"fa:{i}") for i, (a, b) in enumerate(AGES)],
        [(mark(u.f_age is None, "Yosh farqi yo'q"), "fa:-")],
        [(f"📍 Viloyat: {reg}", "fr:list")],
        [("🔎 Qidirish", "fgo")],
    )
    return "🎯 <b>Kimni qidiramiz?</b>\n\nTanlang va «Qidirish» ni bosing. Hammasi bepul.", kb


def about(u: User) -> str:
    return f"{GENDER[u.gender]}, {u.age} yosh, {REGIONS[u.region]}"


async def send(bot: Bot, uid: int, text: str, **kw) -> bool:
    """Xabar yuboradi. Odam botni bloklagan bo'lsa False qaytaradi."""
    try:
        await bot.send_message(uid, text, **kw)
        return True
    except TelegramForbiddenError:
        return False
    except TelegramAPIError as e:
        log.warning("send %s: %s", uid, e)
        return True


async def drop_dead(bot: Bot, uid: int):
    """Botni bloklagan odamni suhbat va navbatdan chiqaradi."""
    u = await find_user(uid)
    if not u:
        return
    u.dead = True
    async with match_lock:
        waiting.pop(uid, None)
        u.waiting_since = 0
        p = await unlink(u)
    if p:
        await send(bot, p.id, "😔 Suhbatdoshingiz botdan chiqib ketdi.", reply_markup=MENU)


# ---------------------------------------------------------------- suhbat

def fits(a: User, b: User) -> bool:
    """b odam a ning filtriga to'g'ri keladimi."""
    if not a.use_filter:
        return True
    if a.f_gender and b.gender != a.f_gender:
        return False
    if a.f_age is not None and not AGES[a.f_age][0] <= b.age <= AGES[a.f_age][1]:
        return False
    return a.f_region is None or b.region == a.f_region


def can_meet(a: User, b: User) -> bool:
    if a.id == b.id or frozenset((a.id, b.id)) in avoid:
        return False
    if a.last_partner == b.id and time.time() - max(a.last_end, b.last_end) < REMATCH_PAUSE:
        return False
    return fits(a, b) and fits(b, a)


async def unlink(u: User) -> User | None:
    """Suhbatni uzadi (match_lock ichida chaqiriladi). Suhbatdoshni qaytaradi."""
    p = await find_user(u.partner) if u.partner else None
    u.partner = None
    if not p:
        await save(u)
        return None
    p.partner = None
    for x, y in ((u, p), (p, u)):
        x.last_partner = y.id
        x.last_end = time.time()
        x.old_sent, x.sent = list(x.sent), deque(maxlen=15)
    await save(u, p)
    return p


async def try_match(bot: Bot, u: User) -> bool:
    async with match_lock:
        if u.id not in waiting:
            return False
        p = next((w for w in sorted(waiting.values(), key=lambda w: w.waiting_since)
                  if can_meet(u, w)), None)
        if not p:
            return False
        for x, y in ((u, p), (p, u)):
            waiting.pop(x.id, None)
            x.partner, x.waiting_since = y.id, 0
            x.sent.clear()
        await save(u, p)
        await pool.execute("INSERT INTO daily VALUES((now() AT TIME ZONE 'Asia/Tashkent')::date,1) "
                           "ON CONFLICT(day) DO UPDATE SET chats=daily.chats+1")
    for x, y in ((u, p), (p, u)):
        ok = await send(bot, x.id, f"🎉 <b>Suhbatdosh topildi!</b>\n{about(y)}\n\nSalom deb yozing 👋",
                        reply_markup=CHAT)
        if not ok:
            await drop_dead(bot, x.id)
            break
    return True


async def subscribed(bot: Bot, u: User) -> bool:
    if not channels or u.id == ADMIN_ID or time.time() - u.sub_ok < 600:
        return True
    for ch in channels:
        try:
            m = await bot.get_chat_member(ch, u.id)
            if m.status in ("left", "kicked") or (m.status == "restricted" and not m.is_member):
                return False
        except TelegramAPIError as e:
            # Bot kanalda admin bo'lmasa, odamlar tashqarida qolib ketmasin
            log.warning("kanal %s: %s", ch, e)
    u.sub_ok = time.time()
    return True


async def ask_sub(bot: Bot, u: User):
    rows = [[(f"📢 {ch}", f"https://t.me/{ch[1:]}")] for ch in channels]
    await send(bot, u.id, "Davom etish uchun kanalimizga obuna bo'ling 👇",
               reply_markup=ikb(*rows, [("✅ Obuna bo'ldim", "sub")]))


async def start_search(bot: Bot, u: User, with_filter: bool):
    if u.partner:
        return await send(bot, u.id, "Siz hozir suhbatdasiz.", reply_markup=CHAT)
    if not await subscribed(bot, u):
        return await ask_sub(bot, u)
    if u.ref_by and not u.ref_paid:
        u.ref_paid = True
        inviter = await find_user(u.ref_by)
        if inviter:
            inviter.refs += 1
            await save(u, inviter)
            await send(bot, inviter.id, "🎉 Siz taklif qilgan do'stingiz botga qo'shildi!")
    async with match_lock:
        if u.partner:
            return
        u.use_filter, u.hinted = with_filter, False
        u.waiting_since = u.waiting_since or now()
        waiting[u.id] = u
        await save(u)
    await send(bot, u.id, "🔎 Suhbatdosh qidiryapman...", reply_markup=WAIT)
    await try_match(bot, u)


async def end_chat(bot: Bot, u: User, note: str) -> bool:
    async with match_lock:
        p = await unlink(u)
    if p:
        ok = await send(bot, p.id, note, reply_markup=MENU)
        if ok:
            await send(bot, p.id, "Suhbat yoqmadimi?", reply_markup=ikb([(B_REPORT, "report")]))
    return bool(p)


async def match_loop(bot: Bot):
    """Navbatdagilarni vaqti-vaqti bilan qayta tekshiradi."""
    while True:
        await asyncio.sleep(10)
        for u in list(waiting.values()):
            try:
                if await try_match(bot, u):
                    continue
                if u.use_filter and not u.hinted and now() - u.waiting_since > 60:
                    u.hinted = True
                    await send(bot, u.id, "Filtringizga mos odam hali topilmadi. Kutishda davom etasizmi "
                               "yoki filtrsiz qidiramizmi?",
                               reply_markup=ikb([("🎲 Filtrsiz qidirish", "nofilter")]))
            except Exception:
                log.exception("match_loop")


# ---------------------------------------------------------------- umumiy tekshiruv

class Gate(BaseMiddleware):
    """Foydalanuvchini yuklaydi, bloklangan va 18 yoshga to'lmaganlarni to'xtatadi."""

    async def __call__(self, handler, event, data):
        bot: Bot = data["bot"]
        if isinstance(event, Message):
            if event.chat.type != "private" or not event.from_user:
                return
        elif not event.message or event.message.chat.type != "private":
            return
        uid = event.from_user.id
        u, new = await get_user(uid)
        u.dead = False
        if now() - u.seen > 3600:
            u.seen = now()
            await save(u)
        data["u"], data["new"] = u, new
        text = None
        if uid != ADMIN_ID:
            if u.underage:
                text = f"🔞 Bot faqat {MIN_AGE} yoshdan kattalar uchun."
            elif u.banned_until > now():
                left = "butunlay" if u.banned_until >= FOREVER else \
                    f"yana {max(1, (u.banned_until - now()) // 3600)} soatga"
                text = f"⛔️ Shikoyatlar sababli siz {left} bloklangansiz."
        if text:
            if isinstance(event, CallbackQuery):
                return await event.answer(text, show_alert=True)
            return await send(bot, uid, text)
        return await handler(event, data)


router.message.outer_middleware(Gate())
router.callback_query.outer_middleware(Gate())


async def ask_step(bot: Bot, u: User):
    if u.step == "rules":
        await send(bot, u.id, f"👋 <b>{NAME}</b> botiga xush kelibsiz!\n"
                   "Bu yerda yangi odamlar bilan anonim suhbatlashasiz.\n\n" + RULES,
                   reply_markup=ikb([("✅ 18 yoshdan kattaman, roziman", "rules")]))
    elif u.step == "gender":
        await send(bot, u.id, "Jinsingizni tanlang:",
                   reply_markup=ikb([(GENDER["m"], "g:m"), (GENDER["f"], "g:f")]))
    elif u.step == "age":
        await send(bot, u.id, "Yoshingiz nechida? Raqam bilan yozing, masalan: <b>21</b>")
    elif u.step == "region":
        await send(bot, u.id, "Qayerdansiz?", reply_markup=region_kb("r"))
    else:
        await send(bot, u.id, "Tugmalardan birini tanlang 👇", reply_markup=MENU)


# ---------------------------------------------------------------- admin

admin = Router()
admin.message.filter(F.from_user.id == ADMIN_ID, F.chat.type == "private")


async def set_ban(bot: Bot, uid: int, until: int) -> bool:
    u = await find_user(uid)
    if not u:
        return False
    u.banned_until = until
    waiting.pop(uid, None)
    u.waiting_since = 0
    age_block = not until and u.underage
    if age_block:                          # yoshi noto'g'ri yozilgan: faqat yosh qayta so'raladi
        u.underage, u.step, u.age = False, "age", None
    await save(u)
    if not until:
        await send(bot, uid, "✅ Admin sizni blokdan ochdi.")
        if age_block:
            await ask_step(bot, u)
    if until > now():
        await end_chat(bot, u, "Suhbat tugadi.")
        await send(bot, uid, "⛔️ Shikoyatlar sababli siz bloklandingiz.", reply_markup=MENU)
    return True


@admin.message(Command("admin"))
async def a_help(m: Message):
    await m.answer("<b>Admin buyruqlari</b>\n\n"
                   "/stat — statistika\n"
                   "/xabar — hammaga xabar (xabarga <b>javob</b> qilib yozing)\n"
                   "/kanal @kanal1 @kanal2 — majburiy obuna\n"
                   "/kanal ochir — obunani o'chirish\n"
                   "/user ID — odam haqida\n"
                   "/ban ID, /unban ID — bloklash va ochish\n"
                   "/reset ID — anketani boshidan to'ldirtirish")


@admin.message(Command("stat"))
async def a_stat(m: Message):
    day = now() - 86400
    r = await pool.fetchrow(
        "SELECT count(*) n, count(*) FILTER (WHERE step='done') d, count(*) FILTER (WHERE created>$1) c, "
        "count(*) FILTER (WHERE seen>$1) s, count(*) FILTER (WHERE gender='m' AND step='done') mm, "
        "count(*) FILTER (WHERE gender='f' AND step='done') ff, "
        "count(*) FILTER (WHERE banned_until>$2) b FROM users", day, now())
    chats = await pool.fetchval("SELECT chats FROM daily WHERE day=(now() AT TIME ZONE 'Asia/Tashkent')::date")
    active = sum(1 for u in users.values() if u.partner) // 2
    await m.answer(f"📊 <b>Statistika</b>\n\nJami: {r['n']} (anketasi to'liq: {r['d']})\n"
                   f"👨 {r['mm']}  👩 {r['ff']}\nOxirgi 24 soatda yangi: {r['c']}\n"
                   f"Oxirgi 24 soatda faol: {r['s']}\nBugungi suhbatlar: {chats or 0}\n"
                   f"Hozir suhbatda: {active} juft\nNavbatda: {len(waiting)}\nBloklangan: {r['b']}")


@admin.message(Command("kanal"))
async def a_channel(m: Message, command: CommandObject, bot: Bot):
    global channels
    args = (command.args or "").split()
    if not args:
        return await m.answer("Hozir: " + (" ".join(channels) or "majburiy obuna yo'q") +
                              "\n\nQo'yish: /kanal @kanal\nO'chirish: /kanal ochir")
    if args[0].lower() in ("ochir", "o'chir", "off"):
        new = []
    else:
        new = ["@" + a.rstrip("/").split("/")[-1].lstrip("@") for a in args]
        for ch in new:
            try:
                me = await bot.get_chat_member(ch, bot.id)
                ok = me.status == "administrator"
            except TelegramAPIError:
                ok = False
            if not ok:
                return await m.answer(f"❗️ Avval botni {html.escape(ch)} kanaliga <b>admin</b> qiling, "
                                      "keyin qayta yozing.")
    channels = new
    for u in users.values():
        u.sub_ok = 0
    await pool.execute("INSERT INTO settings VALUES('channels',$1) ON CONFLICT(key) "
                       "DO UPDATE SET value=EXCLUDED.value", " ".join(new))
    await m.answer("✅ Majburiy obuna: " + (" ".join(new) or "o'chirildi"))


async def broadcast(bot: Bot, chat: int, mid: int):
    ok = bad = 0
    ids = [r["id"] for r in await pool.fetch("SELECT id FROM users WHERE NOT dead AND NOT underage")]
    for uid in ids:
        for _ in range(3):
            try:
                await bot.copy_message(uid, chat, mid)
                ok += 1
                break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
            except TelegramForbiddenError:
                bad += 1
                await drop_dead(bot, uid)
                await pool.execute("UPDATE users SET dead=true WHERE id=$1", uid)
                break
            except TelegramAPIError:
                bad += 1
                break
        await asyncio.sleep(0.05)
    await send(bot, chat, f"✅ Xabar tarqatildi. Yetib bordi: {ok}, bormadi: {bad}")


@admin.message(Command("xabar"))
async def a_broadcast(m: Message, bot: Bot):
    if not m.reply_to_message:
        return await m.answer("Avval xabarni shu yerga yuboring, keyin unga <b>javob</b> qilib /xabar deb yozing.")
    spawn(broadcast(bot, m.chat.id, m.reply_to_message.message_id))
    await m.answer("📨 Yuborish boshlandi...")


@admin.message(Command("ban", "unban", "user", "reset"))
async def a_user(m: Message, command: CommandObject, bot: Bot):
    args = (command.args or "").split()
    if not args or not args[0].isdigit():
        return await m.answer(f"Bunday yozing: /{command.command} 123456789")
    u = await find_user(int(args[0]))
    if not u:
        return await m.answer("Bunday foydalanuvchi yo'q.")
    c = command.command
    if c == "ban":
        await set_ban(bot, u.id, FOREVER)
    elif c == "unban":
        await set_ban(bot, u.id, 0)
    elif c == "reset":
        await end_chat(bot, u, "Suhbat tugadi.")
        waiting.pop(u.id, None)
        u.underage, u.step, u.waiting_since = False, "rules", 0
        await save(u)
    n = await pool.fetchval("SELECT count(*) FROM reports WHERE target=$1", u.id)
    state = "🔞 18 ga to'lmagan" if u.underage else "⛔️ bloklangan" if u.banned_until > now() else "✅ faol"
    await m.answer(f"ID: <code>{u.id}</code>\n{about(u) if u.step == 'done' else 'Anketa tugallanmagan'}\n"
                   f"Holati: {state}\nTaklif qilgan do'stlari: {u.refs}\nShikoyatlar: {n}")


@admin.callback_query(F.data.startswith("ab:"), F.from_user.id == ADMIN_ID)
async def cb_admin_ban(c: CallbackQuery, bot: Bot):
    _, uid, how = c.data.split(":")
    until = {"x": FOREVER, "1": now() + 86400, "0": 0}[how]
    await set_ban(bot, int(uid), until)
    await c.answer("Bajarildi ✅", show_alert=True)


# ---------------------------------------------------------------- foydalanuvchi

@router.message(CommandStart())
async def on_start(m: Message, command: CommandObject, bot: Bot, u: User, new: bool):
    if new and command.args and command.args.startswith("r_"):
        u.ref_by = await pool.fetchval("SELECT id FROM users WHERE code=$1 AND id<>$2",
                                       command.args[2:], u.id)
        await save(u)
    if u.partner:
        return await m.answer("Siz hozir suhbatdasiz.", reply_markup=CHAT)
    if u.id in waiting:
        return await m.answer("🔎 Suhbatdosh qidiryapman...", reply_markup=WAIT)
    await ask_step(bot, u)


@router.callback_query(F.data == "rules")
async def cb_rules(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    if u.step == "rules":
        u.step = "gender"
        await save(u)
        await ask_step(bot, u)


@router.callback_query(F.data.in_({"g:m", "g:f"}))
async def cb_gender(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    if u.step == "gender":
        u.gender, u.step = c.data[2:], "age"
        await save(u)
        await ask_step(bot, u)


@router.callback_query(F.data.regexp(r"^r:\d+$"))
async def cb_region(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    i = int(c.data[2:])
    if u.step == "region" and i < len(REGIONS):
        u.region, u.step = i, "done"
        await save(u)
        await send(bot, u.id, f"✅ <b>Tayyor!</b>\n{about(u)}\n\nHammasi bepul. "
                   "Tasodifiy yoki filtr bilan suhbatdosh qidiring 👇", reply_markup=MENU)


@router.message(lambda m, u: u.step != "done")
async def registration(m: Message, bot: Bot, u: User):
    if u.step == "age" and m.text:
        t = m.text.strip()
        if not re.fullmatch(r"[0-9]{1,2}", t) or int(t) < 5:
            return await m.answer("Yoshingizni raqam bilan yozing, masalan: <b>21</b>")
        u.age = int(t)
        if u.age < MIN_AGE:
            u.underage = True
            await save(u)
            await send(bot, ADMIN_ID, f"🔞 <code>{u.id}</code> yoshini <b>{u.age}</b> deb yozdi va to'xtatildi.\n"
                       "Adashgan bo'lsa va 18 dan kattaligini tekshirgan bo'lsangiz, oching. "
                       "Bot undan yoshini qayta so'raydi.",
                       reply_markup=ikb([("✅ Blokdan ochish", f"ab:{u.id}:0")]))
            return await m.answer(f"🔞 Kechirasiz, bot faqat {MIN_AGE} yoshdan kattalar uchun.")
        u.step = "region"
        await save(u)
    await ask_step(bot, u)


@router.callback_query(lambda c, u: u.step != "done")
async def cb_unfinished(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    await ask_step(bot, u)


@router.callback_query(F.data == "sub")
async def cb_sub(c: CallbackQuery, bot: Bot, u: User):
    if not await subscribed(bot, u):
        return await c.answer("Siz hali obuna bo'lmadingiz.", show_alert=True)
    await c.answer("Rahmat!")
    await start_search(bot, u, False)


@router.callback_query(F.data == "nofilter")
async def cb_nofilter(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    if u.id in waiting:
        u.use_filter = False
        await save(u)
        await send(bot, u.id, "🎲 Endi filtrsiz qidiryapman...", reply_markup=WAIT)
        await try_match(bot, u)


async def edit(c: CallbackQuery, text: str, kb):
    try:
        await c.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        pass


@router.callback_query(F.data.regexp(r"^(fg:[mf-]|fa:([0-3]|-)|fr:(list|-|\d+))$"))
async def cb_filter(c: CallbackQuery, u: User):
    await c.answer()
    if u.partner or u.id in waiting:
        return
    k, v = c.data.split(":")
    if v == "list":
        return await edit(c, "📍 Viloyatni tanlang:", region_kb("fr", [[("Farqi yo'q", "fr:-")]]))
    if k == "fg":
        u.f_gender = None if v == "-" else v
    elif k == "fa":
        u.f_age = None if v == "-" else int(v)
    elif v == "-" or int(v) < len(REGIONS):
        u.f_region = None if v == "-" else int(v)
    await save(u)
    await edit(c, *filter_view(u))


@router.callback_query(F.data == "fgo")
async def cb_filter_go(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    if u.id not in waiting:
        await start_search(bot, u, True)


@router.callback_query(F.data == "refill")
async def cb_refill(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    if u.partner or u.id in waiting:
        return await send(bot, u.id, "Avval suhbat yoki qidiruvni tugating.")
    u.step = "gender"
    await save(u)
    await ask_step(bot, u)


# ---- shikoyat

async def ask_report(bot: Bot, u: User):
    target = u.partner or u.last_partner
    if not target:
        return await send(bot, u.id, "Shikoyat qiladigan suhbat yo'q.")
    t = await find_user(target)
    u.report_target = target
    u.report_log = list(t.sent if u.partner else t.old_sent) if t else []
    # ID raqam tugma ichiga yozilmaydi, aks holda suhbatdosh aniqlanib qoladi
    await send(bot, u.id, "Shikoyat sababini tanlang:",
               reply_markup=ikb(*[[(v, f"rep:{k}")] for k, v in REASONS.items()], [("Bekor qilish", "rep:no")]))


@router.callback_query(F.data == "report")
async def cb_report(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    await ask_report(bot, u)


@router.callback_query(F.data.startswith("rep:"))
async def cb_reason(c: CallbackQuery, bot: Bot, u: User):
    await c.answer()
    reason, target = c.data[4:], u.report_target
    u.report_target = None
    if reason not in REASONS or not target:
        return await edit(c, "Bekor qilindi.", None)
    await edit(c, "✅ Shikoyatingiz qabul qilindi. Bu odam sizga boshqa chiqmaydi.", None)
    msgs, u.report_log = u.report_log, []
    avoid.add(frozenset((u.id, target)))
    await pool.execute("INSERT INTO reports VALUES($1,$2,$3,$4) ON CONFLICT(reporter,target) "
                       "DO UPDATE SET reason=EXCLUDED.reason, created=EXCLUDED.created",
                       u.id, target, reason, now())
    if u.partner == target:
        await end_chat(bot, u, "Suhbatdosh suhbatni tugatdi.")
        await send(bot, u.id, "Suhbat tugadi.", reply_markup=MENU)
    n = await pool.fetchval("SELECT count(*) FROM reports WHERE target=$1 AND created>$2",
                            target, now() - 7 * 86400)
    t = await find_user(target)
    auto = bool(t and n >= AUTO_BAN_REPORTS and t.banned_until < now() and target != ADMIN_ID)
    if auto:
        await set_ban(bot, target, now() + 86400)
    lines = "\n".join("• " + html.escape((txt or f"[{kind}]")[:150]) for kind, txt, _ in msgs)
    await send(bot, ADMIN_ID,
               f"🚩 <b>Shikoyat:</b> {REASONS[reason]}\nKimga: <code>{target}</code>"
               f"{' (' + about(t) + ')' if t and t.step == 'done' else ''}\n"
               f"7 kunda: {n} ta" + ("\n⛔️ Avtomatik 24 soatga bloklandi" if auto else "") +
               f"\n\n<b>Oxirgi xabarlari:</b>\n{lines or '—'}",
               reply_markup=ikb([("⛔️ Butunlay bloklash", f"ab:{target}:x")],
                                [("⏳ 24 soat", f"ab:{target}:1"), ("✅ Blokdan ochish", f"ab:{target}:0")]))
    for kind, _, fid in [x for x in msgs if x[2]][-3:]:
        try:
            await (bot.send_photo if kind == "rasm" else bot.send_video)(ADMIN_ID, fid, has_spoiler=True)
        except TelegramAPIError as e:
            log.warning("shikoyat rasmi: %s", e)


@router.callback_query()
async def cb_other(c: CallbackQuery):
    await c.answer()


# ---- menyu

@router.message(F.text.in_({B_FIND, "/find"}))
async def m_find(m: Message, bot: Bot, u: User):
    await start_search(bot, u, False)


@router.message(F.text.in_({B_CANCEL}) | F.text.in_({B_STOP, "/stop"}))
async def m_stop(m: Message, bot: Bot, u: User):
    if await end_chat(bot, u, "Suhbatdosh suhbatni tugatdi."):
        await m.answer("Suhbat tugadi.", reply_markup=MENU)
        return await m.answer("Suhbat yoqmadimi?", reply_markup=ikb([(B_REPORT, "report")]))
    async with match_lock:
        was = waiting.pop(u.id, None)
        u.waiting_since = 0
        await save(u)
    await m.answer("Qidiruv to'xtatildi." if was else "Siz suhbatda emassiz.",
                   reply_markup=CHAT if u.partner else MENU)


@router.message(F.text.in_({B_NEXT, "/next"}))
async def m_next(m: Message, bot: Bot, u: User):
    if u.id in waiting:
        return await m.answer("🔎 Suhbatdosh qidiryapman...", reply_markup=WAIT)
    f = u.use_filter
    await end_chat(bot, u, "Suhbatdosh suhbatni tugatdi.")
    await start_search(bot, u, f)


@router.message(F.text.in_({B_REPORT, "/report"}))
async def m_report(m: Message, bot: Bot, u: User):
    await ask_report(bot, u)


def idle(m: Message, u: User) -> bool:
    return not u.partner and u.id not in waiting


@router.message(F.text == B_FILTER, idle)
async def m_filter(m: Message, u: User):
    text, kb = filter_view(u)
    await m.answer(text, reply_markup=kb)


@router.message(F.text == B_ME, idle)
async def m_me(m: Message, u: User):
    await m.answer(f"👤 <b>Profilingiz</b>\n\n{about(u)}\n"
                   f"Taklif qilgan do'stlaringiz: <b>{u.refs}</b>",
                   reply_markup=ikb([("✏️ Anketani o'zgartirish", "refill")]))


@router.message(F.text == B_REF, idle)
async def m_ref(m: Message, u: User):
    link = f"https://t.me/{bot_username}?start=r_{u.code}"
    share = "https://t.me/share/url?" + urlencode(
        {"url": link, "text": "Anonim suhbat boti (18+). Yangi odamlar bilan tanishamiz!"})
    await m.answer("👥 Do'stlaringizni chaqiring! Odam qancha ko'p bo'lsa, suhbatdosh shuncha tez topiladi.\n\n"
                   f"Havolangiz:\n{link}\n\nTaklif qilganlaringiz: <b>{u.refs}</b>",
                   reply_markup=ikb([("📤 Do'stlarga yuborish", share)]))


@router.message(F.text.in_({B_RULES, "/rules"}))
async def m_rules(m: Message):
    await m.answer(RULES)


# ---- xabarlarni suhbatdoshga yetkazish

KINDS = {"text": "matn", "photo": "rasm", "video": "video", "voice": "ovozli xabar",
         "video_note": "dumaloq video", "sticker": "stiker", "animation": "gif", "audio": "audio"}
LINK = re.compile(r"https?://|\bt\.me/|\btelegram\.me/|\bwww\.", re.I)


def has_link(m: Message) -> bool:
    ents = (m.entities or []) + (m.caption_entities or [])
    return any(e.type in ("url", "text_link") for e in ents) or bool(LINK.search(m.text or m.caption or ""))


@router.message()
async def relay(m: Message, bot: Bot, u: User):
    if not u.partner:
        if u.id in waiting:
            return await m.answer("🔎 Hali qidiryapman, biroz kuting...", reply_markup=WAIT)
        return await m.answer("Suhbat boshlash uchun tugmani bosing 👇", reply_markup=MENU)
    kind = KINDS.get(m.content_type)
    if not kind:
        return await m.answer("Bu turdagi xabarni yuborib bo'lmaydi.")
    if has_link(m):
        return await m.answer("🚫 Havola yuborish mumkin emas.")
    t = time.time()
    if len(u.times) == u.times.maxlen and t - u.times[0] < 8:
        return await m.answer("Sekinroq yozing 🙂")
    u.times.append(t)
    async with u.lock:                     # xabarlar tartibi buzilmasin
        pid = u.partner
        if not pid:
            return
        try:
            if m.photo or m.content_type == "video":
                fid = m.photo[-1].file_id if m.photo else m.video.file_id
                u.sent.append((kind, m.caption, fid))
                await (bot.send_photo if m.photo else bot.send_video)(
                    pid, fid, caption=m.caption, caption_entities=m.caption_entities,
                    parse_mode=None, has_spoiler=True, protect_content=True)
            else:
                u.sent.append((kind, m.text or m.caption, None))
                await bot.copy_message(pid, m.chat.id, m.message_id, protect_content=True)
        except TelegramForbiddenError:
            await drop_dead(bot, pid)
        except TelegramRetryAfter as e:
            await asyncio.sleep(min(e.retry_after, 30))
            await m.answer("Xabar yetib bormadi, qayta yuboring.")
        except TelegramAPIError as e:
            log.warning("relay: %s", e)
            await m.answer("Xabar yetib bormadi, qayta yuboring.")


# ---------------------------------------------------------------- ishga tushirish

def make_dp() -> Dispatcher:
    dp = Dispatcher()
    dp.include_routers(admin, router)
    return dp


async def health(_):
    return web.Response(text="ok")


async def on_startup(bot: Bot):
    global bot_username
    await db_start()
    bot_username = (await bot.me()).username
    secret = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()
    await bot.set_webhook(f"{BASE_URL}/webhook", secret_token=secret,
                          allowed_updates=["message", "callback_query"])
    try:
        await bot.set_my_commands([
            BotCommand(command="start", description="Botni boshlash"),
            BotCommand(command="find", description="Suhbatdosh topish"),
            BotCommand(command="next", description="Keyingi suhbatdosh"),
            BotCommand(command="stop", description="Suhbatni tugatish"),
            BotCommand(command="report", description="Shikoyat qilish"),
            BotCommand(command="rules", description="Qoidalar")])
        await bot.set_my_description(BIO)
        await bot.set_my_short_description(SHORT_BIO)
    except TelegramAPIError as e:
        log.warning("buyruqlar: %s", e)
    spawn(match_loop(bot))
    log.info("Bot ishga tushdi: @%s", bot_username)


async def on_shutdown(bot: Bot):
    if pool:
        await pool.close()


def main():
    missing = [k for k, v in (("BOT_TOKEN", BOT_TOKEN), ("DATABASE_URL", DATABASE_URL), ("BASE_URL", BASE_URL)) if not v]
    if missing:
        raise SystemExit("Render -> Environment bo'limida yetishmayapti: " + ", ".join(missing))
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode="HTML", link_preview_is_disabled=True))
    dp = make_dp()
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    secret = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()
    SimpleRequestHandler(dp, bot, secret_token=secret).register(app, path="/webhook")
    setup_application(app, dp, bot=bot)
    web.run_app(app, host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()

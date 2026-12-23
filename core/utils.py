import asyncio
import datetime
import html
import re
import time

from aiogram import Bot, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import (
    ANKETA_DAYS,
    DAY,
    MSK,
    OWNER_ID,
    TOKEN,
)
from core.db import conn, cur

# ---------- Общие константы и состояния ----------
BOT_USERNAME = ""
GRID: set[int] = set()
GRID_ROLES: dict[int, str] = {}
ROLE_LABEL = {
    "rp": "🎭 ролевая",
    "flood": "💬 флуд (главная)",
    "admin": "🛡 админ-группа",
    "anketa": "📋 анкеты",
}

WHISPERS: dict[str, tuple[int, int, str]] = {}
last_call: dict[int, float] = {}
LAST_MSG: dict[tuple[int, int], tuple[int, str]] = {}

UNKNOWN_AT = "🪽 Не знаю такого в этом чате. Пусть хоть раз напишет сюда или ответь на его сообщение."
NO_TARGET = "🪽 Ответом на сообщение, @юзернеймом или по ID."
NO_RIGHTS = "\nСделай меня админом с правами банить/ограничивать."

LINE = "┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈"
HR = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬"
MEDALS = ["🥇", "🥈", "🥉"]

EMO_MARK = re.compile(r"⟦(\d+)\|([^⟦⟧|]{1,12})⟧")
EMOJI_RE = re.compile("[\U00010000-\U0010FFFF\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
POST_TAG_RE = re.compile(r"#(\w{1,60})")

_main_cache = {"v": 0, "loaded": False}
_TAG_METHOD = None


# ---------- KV-хранилище и сетка ----------
def kv_get(k: str):
    cur.execute("SELECT v FROM kv WHERE k=%s", (k,))
    r = cur.fetchone()
    return r[0] if r else None


def kv_set(k: str, v: str):
    cur.execute(
        "INSERT INTO kv(k,v) VALUES(%s,%s) ON CONFLICT (k) DO UPDATE SET v=EXCLUDED.v",
        (k, v),
    )
    conn.commit()


def load_grid():
    GRID.clear()
    GRID_ROLES.clear()
    cur.execute("SELECT chat_id, COALESCE(role, '') FROM grid")
    for cid, role in cur.fetchall():
        GRID.add(cid)
        if role:
            GRID_ROLES[cid] = role
    mc = main_chat()
    if mc and not GRID_ROLES.get(mc):
        GRID.add(mc)
        cur.execute("INSERT INTO grid(chat_id, role) VALUES(%s, 'flood') ON CONFLICT (chat_id) DO UPDATE SET role='flood'", (mc,))
        conn.commit()
        GRID_ROLES[mc] = "flood"


def main_chat() -> int:
    if not _main_cache["loaded"]:
        v = kv_get("grid_main")
        _main_cache["v"] = int(v) if v and v.lstrip("-").isdigit() else 0
        _main_cache["loaded"] = True
    return _main_cache["v"]


def set_main_chat(cid: int):
    cid = int(cid)
    if cid:
        kv_set("grid_main", str(cid))
    else:
        cur.execute("DELETE FROM kv WHERE k='grid_main'")
        conn.commit()
    _main_cache.update(v=cid, loaded=True)


def is_silent(cid: int) -> bool:
    mc = main_chat()
    if GRID_ROLES.get(cid) == "admin":
        return False
    return cid != mc and cid in GRID


def admin_chats() -> list[int]:
    return [c for c in sorted(GRID) if GRID_ROLES.get(c) == "admin"]


def staff_targets() -> list[int]:
    return admin_chats() or [OWNER_ID]


# ---------- Объект бота ----------
class MutedBot(Bot):
    """В неглавных беседах сетки бот молчит: исходящие сообщения туда тихо отбрасываются."""

    async def __call__(self, method, request_timeout=None):
        cid = getattr(method, "chat_id", None)
        if (
            isinstance(cid, int)
            and type(method).__name__.startswith(("Send", "Copy", "Forward"))
            and is_silent(cid)
        ):
            return None
        return await super().__call__(method, request_timeout=request_timeout)


bot = MutedBot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))


async def to_staff(text: str, reply_markup=None, **kw) -> int:
    ok = 0
    for t in staff_targets():
        try:
            await bot.send_message(t, text, reply_markup=reply_markup, **kw)
            ok += 1
        except Exception as e:
            print(f"to_staff {t}: {e}")
    if not ok and OWNER_ID not in staff_targets():
        try:
            await bot.send_message(OWNER_ID, text, reply_markup=reply_markup, **kw)
            ok = 1
        except Exception as e:
            print(f"to_staff owner: {e}")
    return ok


async def staff_ok(c: types.CallbackQuery) -> bool:
    return c.from_user.id == OWNER_ID or c.message.chat.id in staff_targets()


async def dm_safe(uid: int, text: str, **kw) -> bool:
    try:
        await bot.send_message(uid, text, **kw)
        return True
    except Exception:
        return False


async def chat_title(cid: int) -> str:
    try:
        return (await bot.get_chat(cid)).title or str(cid)
    except Exception:
        return str(cid)


# ---------- Форматирование текста и эмодзи ----------
def esc(s) -> str:
    return html.escape(str(s or ""))


def _emo_tag(mm):
    return f'<tg-emoji emoji-id="{mm.group(1)}">{esc(mm.group(2))}</tg-emoji>'


def rich(s) -> str:
    out, pos = [], 0
    s = str(s or "")
    for mm in EMO_MARK.finditer(s):
        out += [esc(s[pos : mm.start()]), _emo_tag(mm)]
        pos = mm.end()
    return "".join(out) + esc(s[pos:])


def vis_len(s) -> int:
    return len(EMO_MARK.sub(lambda mm: mm.group(2), s or ""))


def linkify(uid: int, s) -> str:
    a = lambda t: f'<a href="tg://user?id={uid}">{t}</a>' if t else ""
    s = str(s or "")
    if not EMO_MARK.search(s):
        return a(esc(s))
    out, pos = [], 0
    for mm in EMO_MARK.finditer(s):
        out += [a(esc(s[pos : mm.start()])), _emo_tag(mm)]
        pos = mm.end()
    return "".join(out) + a(esc(s[pos:]))


def emojify(m: types.Message, piece: str) -> str:
    piece = (piece or "").strip()
    text = m.text or m.caption or ""
    ents = m.entities or m.caption_entities or []
    idx = text.rfind(piece) if piece else -1
    if idx < 0:
        return piece
    s_u = len(text[:idx].encode("utf-16-le")) // 2
    e_u = s_u + len(piece.encode("utf-16-le")) // 2
    raw = text.encode("utf-16-le")
    seg = lambda a, b: raw[a * 2 : b * 2].decode("utf-16-le", "ignore")
    out, cur_u = [], s_u
    for e in sorted(
        (
            e
            for e in ents
            if e.type == "custom_emoji"
            and e.custom_emoji_id
            and s_u <= e.offset
            and e.offset + e.length <= e_u
        ),
        key=lambda e: e.offset,
    ):
        out.append(seg(cur_u, e.offset))
        fb = seg(e.offset, e.offset + e.length).replace("⟦", "").replace("⟧", "").replace("|", "") or "⭐"
        out.append(f"⟦{e.custom_emoji_id}|{fb}⟧")
        cur_u = e.offset + e.length
    return "".join(out) + seg(cur_u, e_u)


def mention(uid: int, name: str, nick: str | None = None) -> str:
    return linkify(uid, f"{nick} ({name})" if nick else name)


def days_word(n) -> str:
    n = max(0, int(n))
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} дня"
    return f"{n} дней"


def clip(s, n: int = 300) -> str:
    return (s or "").strip()[:n]


def fmt_n(n) -> str:
    return f"{int(n):,}".replace(",", " ")


def bar(v, mx, n: int = 10) -> str:
    k = round(n * min(max(v, 0), max(mx, 1)) / max(mx, 1))
    if v > 0:
        k = max(1, k)
    return "▰" * k + "▱" * (n - k)


def sec(title: str, *rows: str) -> str:
    body = "\n".join(r for r in rows if r)
    return f"{title}\n<blockquote>{body}</blockquote>" if body else ""


# ---------- Глобальные хештеги ----------
def norm_tag(s: str) -> str:
    return (s or "").strip().lower().lstrip("#").strip()


def tag_owner(tag: str):
    cur.execute("SELECT user_id,COALESCE(username,'') FROM hashtags WHERE tag=%s", (norm_tag(tag),))
    return cur.fetchone()


def user_handle(uid: int, fallback: str = "") -> str:
    cur.execute(
        "SELECT username FROM users WHERE user_id=%s AND COALESCE(username,'')!='' "
        "ORDER BY COALESCE(last_active,0) DESC LIMIT 1",
        (uid,),
    )
    r = cur.fetchone()
    return f"@{r[0]}" if r else (fallback or "")


def fix_handle(un: str) -> str:
    un = (un or "").strip()
    return "@" + un if re.fullmatch(r"[A-Za-z0-9_]{4,32}", un) else un


def bind_tag(tag: str, uid: int, username: str = "", anketa_id: int = 0) -> bool:
    tg = norm_tag(tag)
    o = tag_owner(tg)
    if not tg or (o and o[0] != uid):
        return False
    un = fix_handle(username)
    if un in ("", "-", "нет"):
        un = (o[1] if o and o[1] else "") or user_handle(uid)
    cur.execute(
        "INSERT INTO hashtags(chat_id,tag,user_id,anketa_id,username) VALUES(0,%s,%s,%s,%s) "
        "ON CONFLICT(chat_id,tag) DO UPDATE SET user_id=EXCLUDED.user_id, username=EXCLUDED.username, "
        "anketa_id=CASE WHEN EXCLUDED.anketa_id>0 THEN EXCLUDED.anketa_id ELSE hashtags.anketa_id END",
        (tg, uid, anketa_id, un),
    )
    conn.commit()
    return True


def user_tags(uid: int) -> list[str]:
    cur.execute("SELECT tag FROM join_roles WHERE user_id=%s AND status='taken' AND tag!=''", (uid,))
    out = [r[0] for r in cur.fetchall()]
    seen = {norm_tag(t) for t in out}
    cur.execute("SELECT DISTINCT tag FROM hashtags WHERE user_id=%s", (uid,))
    for (t,) in cur.fetchall():
        if t and t not in seen:
            out.append(t)
            seen.add(t)
    return out


def tag_disp(tag: str) -> str:
    cur.execute("SELECT tag FROM join_roles WHERE status='taken' AND tag!=''")
    for (t,) in cur.fetchall():
        if norm_tag(t) == norm_tag(tag):
            return t
    return tag


def tags_line(uid: int) -> str:
    return " ".join("#" + esc(tag_disp(t)) for t in user_tags(uid)[:5])


# ---------- Время и длительности ----------
UNITS = {
    "м": 60, "мин": 60, "минута": 60, "минуты": 60, "минут": 60, "m": 60, "min": 60,
    "ч": 3600, "час": 3600, "часа": 3600, "часов": 3600, "h": 3600,
    "д": 86400, "дн": 86400, "день": 86400, "дня": 86400, "дней": 86400, "d": 86400,
    "н": 604800, "нед": 604800, "неделя": 604800, "недели": 604800, "w": 604800,
    "мес": 2592000, "месяц": 2592000, "месяца": 2592000,
}
FOREVER = {"навсегда", "перм", "перманент", "perm", "forever"}


def now_msk() -> datetime.datetime:
    return datetime.datetime.now(MSK)


def today_str() -> str:
    return now_msk().strftime("%Y-%m-%d")


def week_start_str() -> str:
    n = now_msk()
    return (n - datetime.timedelta(days=n.weekday())).strftime("%Y-%m-%d")


def month_start_str() -> str:
    return now_msk().strftime("%Y-%m-01")


def parse_duration(args: str):
    args = (args or "").strip()
    if not args:
        return None, False, ""
    parts = args.split(maxsplit=1)
    first = parts[0].lower()
    rest = parts[1] if len(parts) > 1 else ""
    if first in FOREVER:
        return None, True, rest
    m = re.fullmatch(r"(\d+)([a-zа-яё]+)", first)
    if m and m.group(2) in UNITS:
        return int(m.group(1)) * UNITS[m.group(2)], False, rest
    if first.isdigit() and rest:
        p2 = rest.split(maxsplit=1)
        if p2[0].lower() in UNITS:
            return int(first) * UNITS[p2[0].lower()], False, (p2[1] if len(p2) > 1 else "")
    return None, False, args


def fmt_dur(sec_val) -> str:
    d, r = divmod(int(sec_val), 86400)
    h, r = divmod(r, 3600)
    mn = r // 60
    p = []
    if d:
        p.append(days_word(d))
    if h:
        p.append(f"{h}ч")
    if mn and not d:
        p.append(f"{mn}м")
    return " ".join(p) or "меньше минуты"


def fmt_ts(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, MSK).strftime("%d.%m %H:%M")


# ---------- Права админов ----------
def db_admin(chat_id: int, uid: int) -> bool:
    cur.execute("SELECT 1 FROM admins WHERE chat_id=%s AND user_id=%s AND level>0", (chat_id, uid))
    return cur.fetchone() is not None


async def is_admin(chat_id: int, uid: int) -> bool:
    if uid == OWNER_ID or db_admin(chat_id, uid):
        return True
    try:
        m = await bot.get_chat_member(chat_id, uid)
        return m.status in ("administrator", "creator")
    except Exception:
        return False


async def is_creator(chat_id: int, uid: int) -> bool:
    if uid == OWNER_ID:
        return True
    try:
        m = await bot.get_chat_member(chat_id, uid)
        return m.status == "creator"
    except Exception:
        return False


async def admin_ids(chat_id: int) -> set[int] | None:
    try:
        ids = {a.user.id for a in await bot.get_chat_administrators(chat_id)}
    except Exception:
        return None
    cur.execute("SELECT user_id FROM admins WHERE chat_id=%s AND level>0", (chat_id,))
    return ids | {r[0] for r in cur.fetchall()} | {OWNER_ID}


def full_perms() -> types.ChatPermissions:
    return types.ChatPermissions(
        can_send_messages=True,
        can_send_audios=True,
        can_send_documents=True,
        can_send_photos=True,
        can_send_videos=True,
        can_send_video_notes=True,
        can_send_voice_notes=True,
        can_send_polls=True,
        can_send_other_messages=True,
        can_add_web_page_previews=True,
        can_invite_users=True,
    )


# ---------- Работа с пользователями в БД ----------
def ensure_user(chat_id: int, user: types.User):
    if user.is_bot:
        return
    now = time.time()
    cur.execute("INSERT INTO chats(chat_id) VALUES(%s) ON CONFLICT DO NOTHING", (chat_id,))
    cur.execute(
        "INSERT INTO users(chat_id,user_id,tg_name,anketa_deadline,last_active,joined) "
        "VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (chat_id, user.id, user.full_name, now + ANKETA_DAYS * DAY, now, now),
    )
    cur.execute(
        "UPDATE users SET tg_name=%s,username=COALESCE(NULLIF(%s,''),username),left_chat=0 "
        "WHERE chat_id=%s AND user_id=%s",
        (user.full_name, (user.username or "").lower(), chat_id, user.id),
    )
    conn.commit()


def get_user(chat_id: int, uid: int):
    cur.execute(
        "SELECT tg_name,rp_nick,anketa_deadline,anketa_done,rest_until,last_rest_taken,"
        "flood_count,post_count,last_post_note,last_active,warns,partner_id,bio,birthday,"
        "city,title,rank,rp_enabled,balance,rep FROM users WHERE chat_id=%s AND user_id=%s",
        (chat_id, uid),
    )
    return cur.fetchone()


def add_logs(chat_id: int, uid: int, amt: int):
    cur.execute("UPDATE users SET balance=balance+%s WHERE chat_id=%s AND user_id=%s", (amt, chat_id, uid))
    conn.commit()


def set_field(chat_id: int, uid: int, field: str, value):
    cur.execute(f"UPDATE users SET {field}=%s WHERE chat_id=%s AND user_id=%s", (value, chat_id, uid))
    conn.commit()


def name_of(chat_id: int, uid: int) -> str:
    cur.execute("SELECT tg_name,rp_nick FROM users WHERE chat_id=%s AND user_id=%s", (chat_id, uid))
    r = cur.fetchone()
    return mention(uid, r[0], r[1]) if r else mention(uid, str(uid))


def plain_name(cid: int, uid: int) -> str:
    cur.execute("SELECT rp_nick,tg_name FROM users WHERE chat_id=%s AND user_id=%s", (cid, uid))
    r = cur.fetchone()
    return rich(r[0]) if r and r[0] else esc(r[1] if r else uid)


def rp_name(chat_id: int, user: types.User) -> str:
    cur.execute("SELECT rp_nick FROM users WHERE chat_id=%s AND user_id=%s", (chat_id, user.id))
    r = cur.fetchone()
    return linkify(user.id, (r[0] if r else "") or user.full_name)


def rp_name_id(cid: int, uid: int, fallback: str = "") -> str:
    cur.execute("SELECT rp_nick,tg_name FROM users WHERE chat_id=%s AND user_id=%s", (cid, uid))
    r = cur.fetchone()
    nm = (r[0] if r and r[0] else None) or (r[1] if r and r[1] else None) or fallback or str(uid)
    return linkify(uid, nm)


def awards_of(chat_id: int, uid: int) -> list[str]:
    cur.execute("SELECT name FROM awards WHERE chat_id=%s AND user_id=%s ORDER BY id", (chat_id, uid))
    return [r[0] for r in cur.fetchall()]


def tag_of(chat_id: int, uid: int) -> str:
    cur.execute("SELECT tag FROM users WHERE chat_id=%s AND user_id=%s", (chat_id, uid))
    r = cur.fetchone()
    return (r[0] if r else "") or ""


def remember_msg(m: types.Message):
    t = m.text or m.caption or ""
    if m.from_user and not m.from_user.is_bot and t and not t.startswith("/"):
        LAST_MSG[(m.chat.id, m.from_user.id)] = (m.message_id, t)


# ---------- Поиск цели команды ----------
def reply_target(m: types.Message):
    r = m.reply_to_message
    return r.from_user if r and r.from_user and not r.from_user.is_bot else None


def _skip_me(name: str) -> bool:
    return bool(BOT_USERNAME) and name.lower() == BOT_USERNAME.lower()


def pick_target(m: types.Message, args: str, lead_only: bool = False):
    args = (args or "").strip()
    for e in (m.entities or []):
        if e.type == "text_mention" and e.user and not e.user.is_bot:
            try:
                frag = e.extract_from(m.text or "")
            except Exception:
                frag = ""
            pos = args.find(frag) if frag else -1
            if lead_only and reply_target(m) and pos > 0 and args[:pos].strip():
                continue
            ensure_user(m.chat.id, e.user)
            return e.user.id, e.user.full_name, (args.replace(frag, "", 1).strip() if frag else args)
    mm = next((x for x in re.finditer(r"@([A-Za-z0-9_]{3,32})", args) if not _skip_me(x.group(1))), None)
    if mm and lead_only and reply_target(m) and args[: mm.start()].strip():
        mm = None
    if mm:
        rest = (args[: mm.start()] + " " + args[mm.end() :]).strip()
        cur.execute(
            "SELECT user_id,tg_name FROM users WHERE chat_id=%s AND username=%s",
            (m.chat.id, mm.group(1).lower()),
        )
        r = cur.fetchone()
        return (r[0], r[1], rest) if r else (0, mm.group(0), rest)
    t = reply_target(m)
    if t:
        ensure_user(m.chat.id, t)
        return t.id, t.full_name, args
    return None, None, args


def pick_targets(m: types.Message, args: str):
    s = (args or "").strip()
    found = []
    for e in (m.entities or []):
        if e.type == "text_mention" and e.user and not e.user.is_bot:
            try:
                frag = e.extract_from(m.text or "")
            except Exception:
                frag = ""
            pos = s.find(frag) if frag else -1
            if pos >= 0:
                ensure_user(m.chat.id, e.user)
                found.append((pos, e.user.id, e.user.full_name))
                s = s[:pos] + " " * len(frag) + s[pos + len(frag) :]
    for mm in re.finditer(r"@([A-Za-z0-9_]{3,32})|(?<![\w@])(\d{6,})(?!\w)", s):
        if mm.group(1):
            if _skip_me(mm.group(1)):
                continue
            cur.execute(
                "SELECT user_id,tg_name FROM users WHERE chat_id=%s AND username=%s",
                (m.chat.id, mm.group(1).lower()),
            )
            r = cur.fetchone()
            found.append((mm.start(), r[0], r[1]) if r else (mm.start(), 0, mm.group(0)))
        else:
            uid = int(mm.group(2))
            cur.execute("SELECT tg_name FROM users WHERE chat_id=%s AND user_id=%s", (m.chat.id, uid))
            r = cur.fetchone()
            found.append((mm.start(), uid, r[0] if r else str(uid)))
    found.sort(key=lambda x: x[0])
    out, seen = [], set()
    for _, uid, nm in found:
        key = uid or nm
        if key in seen:
            continue
        seen.add(key)
        out.append((uid, nm))
    return out


async def resolve(m: types.Message, args: str, lead_only: bool = True):
    uid, name, rest = pick_target(m, args, lead_only)
    if uid == 0:
        await m.reply(UNKNOWN_AT)
        return None
    if uid is None:
        first, _, tail = (args or "").strip().partition(" ")
        if first.isdigit() and len(first) >= 6:
            uid = int(first)
            cur.execute("SELECT tg_name FROM users WHERE chat_id=%s AND user_id=%s", (m.chat.id, uid))
            r = cur.fetchone()
            return uid, (r[0] if r else str(uid)), tail.strip()
        await m.reply(NO_TARGET)
        return None
    return uid, name, rest


async def target_or_self(m: types.Message, rest: str):
    uid, name, r = pick_target(m, rest, True)
    if uid == 0:
        await m.reply(UNKNOWN_AT)
        return None
    if uid is None:
        first, _, tail = (rest or "").strip().partition(" ")
        if first.isdigit() and len(first) >= 6:
            uid = int(first)
            cur.execute("SELECT tg_name FROM users WHERE chat_id=%s AND user_id=%s", (m.chat.id, uid))
            rr = cur.fetchone()
            return uid, (rr[0] if rr else str(uid)), tail.strip()
        ensure_user(m.chat.id, m.from_user)
        return m.from_user.id, m.from_user.full_name, (rest or "").strip()
    return uid, name, r


# ---------- Отправка сообщений и созывы ----------
def split_text(text: str, limit: int = 3900) -> list[str]:
    parts, buf = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if buf:
                parts.append(buf)
                buf = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(buf) + len(line) + 1 > limit:
            parts.append(buf)
            buf = ""
        buf += line + "\n"
    if buf.strip():
        parts.append(buf)
    return parts


async def send_chunks(chat_id: int, text: str, kb=None):
    parts = split_text(text)
    last = None
    for i, p in enumerate(parts):
        last = await bot.send_message(
            chat_id, p.rstrip("\n"), reply_markup=kb if i == len(parts) - 1 else None
        )
    return last


async def reply_lines(m: types.Message, header: str, lines: list[str]):
    chunk = header + "\n"
    for line in lines:
        if len(chunk) + len(line) > 3500:
            await m.reply(chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk:
        await m.reply(chunk)


async def send_lines(chat_id: int, header: str, lines: list[str]):
    chunk = header + "\n"
    for line in lines:
        if len(chunk) + len(line) > 3500:
            await bot.send_message(chat_id, chunk)
            chunk = ""
        chunk += line + "\n"
    if chunk.strip():
        await bot.send_message(chat_id, chunk)


async def link_button(m: types.Message, _text: str, btn: str, payload: str, reply: str):
    me = await bot.get_me()
    kb = InlineKeyboardBuilder()
    kb.button(text=btn, url=f"https://t.me/{me.username}?start={payload}")
    await m.reply(reply, reply_markup=kb.as_markup())


async def ping_admins(chat_id: int, text: str, exclude=()):
    ids = await admin_ids(chat_id) or {OWNER_ID}
    ids = sorted(set(ids) - {bot.id} - set(exclude))
    hidden = lambda b: "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in b)
    batches = [ids[i : i + 30] for i in range(0, len(ids), 30)] or [[]]
    for n, b in enumerate(batches):
        await bot.send_message(chat_id, (text if n == 0 else "🪽") + hidden(b))
        if n < len(batches) - 1:
            await asyncio.sleep(1.5)


async def summon(chat_id: int, text: str, exclude=()):
    cur.execute("SELECT user_id FROM users WHERE chat_id=%s AND left_chat=0", (chat_id,))
    ids = {r[0] for r in cur.fetchall()}
    admins = await admin_ids(chat_id)
    if admins:
        ids |= admins
    ids = sorted(ids - {bot.id} - set(exclude))
    hidden = lambda b: "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in b)
    batches = [ids[i : i + 5] for i in range(0, len(ids), 5)] or [[]]
    for n, b in enumerate(batches):
        await bot.send_message(chat_id, (text if n == 0 else "🦇") + hidden(b))
        if n < len(batches) - 1:
            await asyncio.sleep(1.0)


async def tg_set_tag(chat_id: int, uid: int, tag: str):
    global _TAG_METHOD
    if hasattr(bot, "set_chat_member_tag"):
        return await bot.set_chat_member_tag(chat_id=chat_id, user_id=uid, tag=tag or None)
    if _TAG_METHOD is None:
        from aiogram.methods.base import TelegramMethod

        class SetChatMemberTag(TelegramMethod[bool]):
            __returning__ = bool
            __api_method__ = "setChatMemberTag"
            chat_id: int
            user_id: int
            tag: str | None = None

        _TAG_METHOD = SetChatMemberTag
    return await bot(_TAG_METHOD(chat_id=chat_id, user_id=uid, tag=tag or None))

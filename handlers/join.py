import datetime
import re
import time

import psycopg2
from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import DAY, MSK, OWNER_ID
from core.db import conn, cur
from core.utils import (
    GRID,
    GRID_ROLES,
    admin_chats,
    bind_tag,
    bot,
    clip,
    dm_safe,
    esc,
    is_admin,
    kv_get,
    kv_set,
    main_chat,
    mention,
    norm_tag,
    staff_ok,
    tag_owner,
    tags_line,
    to_staff,
)

router = Router()

BOOK_DAYS = 3
SORS = "id,user_id,tg_name,username,own_role,want_role,age_gender,post_size,criteria"
SL_PAGE = 8
RV_PAGE = 10

ROLES_RAW = """
@@ 🌌 𝙃𝙊𝙉𝙆𝘼𝙄 𝙎𝙏𝘼𝙍 𝙍𝘼𝙄𝙇 | HSR
## 𝘼𝙎𝙏𝙍𝘼𝙇 𝙀𝙓𝙋𝙍𝙀𝙎𝙎
Келус
Стелла
Март 7
Дань Хэн
Вельт
Химеко
Пом-пом
## 𝙃𝙀𝙍𝙏𝘼 𝙎𝙋𝘼𝘾𝙀 𝙎𝙏𝘼𝙏𝙄𝙊𝙉
Аста
Арлан
Герта
## 𝙅𝘼𝙍𝙄𝙇𝙊-𝙑𝙄
Броня
Клара
Лука
Гепард
Рысь
Зеле
Сампо
Пела
Сервал
Наташа
Хук
## 𝙓𝙄𝘼𝙉𝙕𝙃𝙊𝙐 𝙇𝙐𝙊𝙁𝙐
Цзинь Юань
Фу Сюань
Яньцин
Цзинлю
Юйкун
Тинъюнь
Сюэи
Ханья
Сушан
Байлу
Цинцюэ
Лоча
Хохо
Гуйнайфэнь
Цзяоцю
Юньли
Линша
Фэйсяо
Моцзэ
Фуга
## 𝙋𝙀𝙉𝘼𝘾𝙊𝙉𝙔
Ахерон
Воскресенье
Зарянка
Галлахер
Миша
Искорка
## 𝙏𝙀𝙉 𝙎𝙏𝙊𝙉𝙀𝙃𝙀𝘼𝙍𝙏𝙎
Авантюрин
Топаз
Яшма
Жемчуг
Алмаз
Обсидиан
Сугилит
Сапфир
Янтарь
Агат
Опал
## 𝙎𝙏𝙀𝙇𝙇𝘼𝙍𝙊𝙉 𝙃𝙐𝙉𝙏𝙀𝙍𝙎
Кафка
Блейд
Серебрянный волк
Светлячок
Элио
## 𝘼𝙈𝙋𝙃𝙊𝙍𝙀𝙐𝙎
Аглая
Анаксагор
Кастория
Мидей
Трибби
Фаенон
Цифер
Гиацина
Кирена
Керидра
Гисиленса
Темень
## 𝙂𝘼𝙇𝘼𝙓𝙔 𝙍𝘼𝙉𝙂𝙀𝙍𝙎
Бутхилл
Раппа
## 𝙊𝙏𝙃𝙀𝙍
Аргенти
Георгина
Черный Лебедь
Доктор Рацио
Сэйбер
Рин Тосака
Гильгамеш
Арчер
Стелла
## 𝙏𝙒𝙊-𝘿𝙄𝙈𝙀𝙉𝙎𝙄𝙊𝙉𝘼𝙇𝙄𝙏𝙔
Искра
Яо Гуан
Эванесса
Эшвейл
Нигилюкса
## 𝙂𝙀𝙉𝙄𝙐𝙎 𝙎𝙊𝘾𝙄𝙀𝙏𝙔
Скрюллум
Жуань Мэй
Великая Герта
Зандар
Стивен Ллойд
@@ 𝙂𝙀𝙉𝙎𝙃𝙄𝙉 𝙄𝙈𝙋𝘼𝘾𝙏 | GI
## 𝙈𝙊𝙉𝘿𝙎𝙏𝘼𝘿𝙏
Альбедо
Барбара
Беннет
Далия
Дилюк
Дурин
Кли
Кэйа
Лиза
Лоэн
Мика
Мона
Ноэлль
Прюн
Розария
Рейзор
Сахароза
Фишль
Эола
Эмбер
## 𝙇𝙄𝙔𝙐𝙀
Бай Чжу
Бэй Доу
Гань Юй
Е Лань
Ка Мин
Кэ Цин
Лань Янь
Сяо
Шень Хэ
Юнь Цзинь
Янь Фэй
Яо Яо
## 𝙄𝙉𝘼𝙕𝙐𝙈𝘼
Аяка
Аято
Горо
Ёимия
Итто
Кадзуха
Кирара
Кокоми
Сара
Синобу Куки
Тома
Хэйдзо
Яэ Мико
## 𝙎𝙐𝙈𝙀𝙍𝙐
Аль-Хайтам
Дори
Дэхья
Кавех
Кандакия
Коллеи
Лайла
Нилу
Сайно
Сетос
Тигнари
## 𝙁𝙊𝙉𝙏𝘼𝙄𝙉𝙀
Клоринда
Линнет
Лини
Нёвиллет
Навия
Ризли
Сиджвин
Тиори
Фремине
Шарлотта
Шеврёз
Эмилия
Эскофье
## 𝙉𝘼𝙏𝙇𝘼𝙉
Вареса
Иансан
Ифа
Качина
Кинич
Муалани
Оророн
Ситлали
Часка
Шилонен
## 𝙉𝙊𝘿-𝙆𝙍𝘼𝙄
Айно
Иллуги
Инеффа
Лаума
Линнея
Нефер
Флинс
Ягода
## 𝙎𝙉𝙀𝙕𝙃𝙉𝘼𝙔𝘼
Алёша
Валерий
Весна
Водяница
Даника
Митя
Ной
Одетта
## 𝙁𝘼𝙏𝙐𝙄
Арлекино
Дотторе
Капитано
Коломбина
Панталоне
Пульчинелло
Пьеро
Сандроне
Синьора
Скарамучча
Тарталья
## 𝘼𝙍𝘾𝙃𝙊𝙉𝙎
Венти
Мавуика
Нахида
Райден
Фурина
Царица
Чжун Ли
## 𝙃𝙀𝙓𝙀𝙉𝙕𝙄𝙍𝙆𝙀𝙇
Алиса
Андерсдоттер
Барбелот
Ивановна
Рэйндоттир
Николь
Октавия
## 𝙎𝙃𝘼𝘿𝙊𝙒 𝙊𝙁 𝙋𝙃𝘼𝙉𝙀𝙎
Асмодей
Астарот
Набериус
Ронова
Фанет
## 𝙊𝙏𝙃𝙀𝙍
Итер
Люмин
Дайнслейф
Скирк
Хрофтатюр
Рери
Ведрфельнир
"""

JOIN_GAMES = []
for _ln in ROLES_RAW.splitlines():
    _ln = _ln.replace("\u200e", "").replace("\u200f", "").replace("\u200b", "").strip()
    if not _ln:
        continue
    if _ln.startswith("@@"):
        _lab, _code = [x.strip() for x in _ln[2:].split("|")]
        JOIN_GAMES.append((_lab, _code, []))
    elif _ln.startswith("##"):
        JOIN_GAMES[-1][2].append((_ln[2:].strip(), []))
    else:
        JOIN_GAMES[-1][2][-1][1].append(_ln)


class JoinForm(StatesGroup):
    username = State()
    custom = State()
    sorol = State()


# ---------- Общие утилиты ----------
async def _edit(c: types.CallbackQuery, text: str, kb):
    try:
        await c.message.edit_text(text, reply_markup=kb)
    except Exception:
        await c.message.answer(text, reply_markup=kb)


def fmt_until(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, MSK).strftime("%d.%m %H:%M")


def role_tag(name: str) -> str:
    return re.sub(r"\W+", "_", name).strip("_")


def busy_roles(code: str) -> set[str]:
    cur.execute(
        "SELECT name FROM join_roles WHERE game=%s AND status IN ('pending','taken','booked')",
        (code,),
    )
    return {r[0] for r in cur.fetchall()}


async def can_decide(chat_id: int, uid: int) -> bool:
    return uid == OWNER_ID or chat_id in admin_chats() or await is_admin(chat_id, uid)


def first_visit(uid: int) -> bool:
    cur.execute("SELECT 1 FROM bot_users WHERE user_id=%s", (uid,))
    if cur.fetchone():
        return False
    cur.execute(
        "INSERT INTO bot_users(user_id,first) VALUES(%s,%s) ON CONFLICT DO NOTHING",
        (uid, time.time()),
    )
    conn.commit()
    cur.execute("SELECT 1 FROM users WHERE user_id=%s AND left_chat=0", (uid,))
    return cur.fetchone() is None


def own_roles(uid: int) -> str:
    cur.execute("SELECT name FROM join_roles WHERE user_id=%s AND status='taken'", (uid,))
    return ", ".join(r[0] for r in cur.fetchall())


# ---------- Поиск сорола (интерактивный список) ----------
def sorol_rows():
    cur.execute(f"SELECT {SORS} FROM sorol_search WHERE status='active' ORDER BY id")
    return cur.fetchall()


def sorol_get(sid: int):
    cur.execute(f"SELECT {SORS},status FROM sorol_search WHERE id=%s", (sid,))
    return cur.fetchone()


def sorol_mine(uid: int) -> list[int]:
    cur.execute("SELECT id FROM sorol_search WHERE user_id=%s AND status='active' ORDER BY id DESC", (uid,))
    return [r[0] for r in cur.fetchall()]


def sorol_close(sid: int, by: int) -> bool:
    cur.execute(
        "UPDATE sorol_search SET status='removed',closed_by=%s,closed_at=%s WHERE id=%s AND status='active'",
        (by, time.time(), sid),
    )
    conn.commit()
    return cur.rowcount == 1


async def notify_sorol_owner(sid: int, text: str) -> bool:
    s = sorol_get(sid)
    return bool(s) and await dm_safe(s[1], text)


def sorol_card(r, i: int, n: int) -> str:
    sid, uid, tgn, un, own, want, ag, ps, cr = r[:9]
    role = " · ".join(x for x in (esc(own), tags_line(uid)) if x)
    return (
        f"💞 <b>Ищут сорола</b> · {i + 1}/{n}\n\n👤 {mention(uid, tgn)} {esc(un)}\n"
        + (f"🎭 {role}\n" if role else "")
        + f"\n🔎 <b>Кого ищет:</b> {esc(want)}\n<b>Пол/возраст:</b> {esc(ag)}\n"
        f"<b>Размер постов:</b> {esc(ps)}\n<b>Критерии:</b> {esc(cr)}"
    )


def sorol_page(mode: str, i: int, viewer: int):
    rows = sorol_rows()
    if not rows:
        return "💞 Сейчас никто не ищет сорола.", None
    n = len(rows)
    i %= n
    r = rows[i]
    kb = InlineKeyboardBuilder()
    if mode == "j":
        if r[1] != viewer:
            kb.button(text="✅ Я пришёл к нему/ней", callback_data=f"sjp_{r[0]}")
        kb.button(text="🚫 Ни к кому", callback_data="jso_n")
    elif r[1] == viewer:
        kb.button(text="🗑 Снять мою анкету", callback_data=f"sx_{r[0]}")
    kb.adjust(1)
    if n > 1:
        kb.row(
            types.InlineKeyboardButton(text="◀", callback_data=f"sb_{mode}_{(i - 1) % n}"),
            types.InlineKeyboardButton(text=f"{i + 1}/{n}", callback_data="noop"),
            types.InlineKeyboardButton(text="▶", callback_data=f"sb_{mode}_{(i + 1) % n}"),
        )
    return sorol_card(r, i, n), kb.as_markup()


async def sorol_menu(answer, uid: int, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardBuilder()
    kb.button(text=f"🔎 Смотреть, кто ищет ({len(sorol_rows())})", callback_data="sb_b_0")
    kb.button(text="➕ Подать свою анкету сорола", callback_data="sn_new")
    for sid in sorol_mine(uid)[:1]:
        kb.button(text="🗑 Снять мою анкету из поиска", callback_data=f"sx_{sid}")
    kb.adjust(1)
    await answer(
        "💞 <b>Поиск сорола</b>\nЛистай анкеты тех, кто ищет сорола, или подай свою. "
        "Нашёлся сорол — админы уберут анкету из списка.",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data == "noop")
async def noop_cb(c: types.CallbackQuery):
    await c.answer()


@router.callback_query(F.data == "sn_new")
async def sorol_new_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    from handlers.forms import SorolForm

    await c.answer()
    await state.clear()
    await state.update_data(chat_id=0)
    await state.set_state(SorolForm.role)
    await c.message.answer("🦇 <b>Анкета сорола.</b> (/cancel — отмена)\n\n<b>1. Желаемая роль сорола:</b>")


@router.callback_query(F.data.regexp(r"^sb_[bj]_\d+$"))
async def sorol_browse_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    _, mode, i = c.data.split("_")
    if mode == "j" and await state.get_state() != JoinForm.sorol.state:
        return await c.answer("Этот выбор уже закрыт.", show_alert=True)
    await c.answer()
    text, kb = sorol_page(mode, int(i), c.from_user.id)
    await _edit(c, text, kb)


@router.callback_query(F.data.regexp(r"^sx_\d+$"))
async def sorol_remove_self_cb(c: types.CallbackQuery):
    sid = int(c.data[3:])
    s = sorol_get(sid)
    if not s or s[1] != c.from_user.id:
        return await c.answer("Это не твоя анкета.", show_alert=True)
    if not sorol_close(sid, c.from_user.id):
        return await c.answer("Анкета уже снята.", show_alert=True)
    await c.answer("Снял.")
    try:
        await c.message.edit_text("🗑 Твоя анкета снята с поиска сорола.", reply_markup=None)
    except Exception:
        pass
    await to_staff(f"🗑 {mention(s[1], s[2])} сам(а) снял(а) анкету сорола №{sid} из поиска.")


@router.callback_query(F.data.regexp(r"^sxa_\d+$"))
async def sorol_remove_staff_cb(c: types.CallbackQuery):
    if not await staff_ok(c):
        return await c.answer("Убирают из поиска только админы.", show_alert=True)
    sid = int(c.data[4:])
    s = sorol_get(sid)
    if not s:
        return await c.answer("Анкеты нет.", show_alert=True)
    if sorol_close(sid, c.from_user.id):
        await dm_safe(
            s[1],
            "💞 Твою анкету убрали из поиска сорола: сорол найден. "
            "Если ещё ищешь, подай новую в меню «💞 Поиск сорола».",
        )
    await c.answer("Убрал из списка.")
    try:
        await c.message.edit_text(
            (c.message.html_text or "") + f"\n\n🗑 Убрал из поиска: {mention(c.from_user.id, c.from_user.full_name)}",
            reply_markup=None,
        )
    except Exception:
        pass


def sorol_staff_page(page: int):
    rows = sorol_rows()
    if not rows:
        return "💞 В поиске сорола никого нет.", None
    pages = (len(rows) - 1) // SL_PAGE + 1
    page = max(0, min(page, pages - 1))
    kb = InlineKeyboardBuilder()
    lines = []
    for r in rows[page * SL_PAGE : (page + 1) * SL_PAGE]:
        kb.button(text=f"🗑 {r[2]} → {r[5]}"[:60], callback_data=f"sxl_{r[0]}_{page}")
        lines.append(f"• №{r[0]} {mention(r[1], r[2])} {esc(r[3])} — ищет: {esc(r[5])}")
    kb.adjust(1)
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton(text="◀", callback_data=f"slp_{page - 1}"))
    if page < pages - 1:
        nav.append(types.InlineKeyboardButton(text="▶", callback_data=f"slp_{page + 1}"))
    if nav:
        kb.row(*nav)
    return (
        f"💞 <b>Ищут сорола: {len(rows)}</b> · стр. {page + 1}/{pages}\n"
        + "\n".join(lines)
        + "\n\n<i>Нажми на анкету, чтобы убрать её из списка (сорол найден).</i>"
    ), kb.as_markup()


@router.message(Command("sorsearch", "поиск_сорола", "ищут_сорола"))
async def cmd_sorol_search(m: types.Message, cmd: CommandObject = None):
    if not m.from_user:
        return
    if m.chat.type == "private":
        if m.from_user.id != OWNER_ID:
            return
    elif not await is_admin(m.chat.id, m.from_user.id):
        return
    text, kb = sorol_staff_page(0)
    await m.reply(text, reply_markup=kb)


@router.callback_query(F.data.regexp(r"^(slp_\d+|sxl_\d+_\d+)$"))
async def sorol_staff_cb(c: types.CallbackQuery):
    if not await staff_ok(c) and not (
        c.message.chat.type != "private" and await is_admin(c.message.chat.id, c.from_user.id)
    ):
        return await c.answer("Только админы.", show_alert=True)
    if c.data.startswith("slp_"):
        page = int(c.data[4:])
    else:
        _, sid, page = c.data.split("_")
        sid, page = int(sid), int(page)
        s = sorol_get(sid)
        if s and sorol_close(sid, c.from_user.id):
            await dm_safe(
                s[1],
                "💞 Твою анкету убрали из поиска сорола: сорол найден. "
                "Если ещё ищешь, подай новую в меню «💞 Поиск сорола».",
            )
    await c.answer()
    text, kb = sorol_staff_page(page)
    await _edit(c, text, kb)


# ---------- Вступление и бронь ролей ----------
def game_kb():
    kb = InlineKeyboardBuilder()
    for gi, g in enumerate(JOIN_GAMES):
        kb.button(text=g[0], callback_data=f"jg_{gi}")
    kb.button(text="✏️ Нет в списке", callback_data="jc_x")
    kb.adjust(1)
    return kb.as_markup()


def group_kb(gi: int):
    code, groups = JOIN_GAMES[gi][1], JOIN_GAMES[gi][2]
    busy = busy_roles(code)
    kb = InlineKeyboardBuilder()
    for fi, (gl, names) in enumerate(groups):
        if any(n not in busy for n in names):
            kb.button(text=gl, callback_data=f"jf_{gi}_{fi}")
    kb.adjust(2)
    kb.row(
        types.InlineKeyboardButton(text="◀ Назад", callback_data="jx_games"),
        types.InlineKeyboardButton(text="✏️ Нет в списке", callback_data=f"jc_{gi}"),
    )
    return kb.as_markup()


def role_pick_kb(gi: int, fi: int):
    code, (gl, names) = JOIN_GAMES[gi][1], JOIN_GAMES[gi][2][fi]
    busy = busy_roles(code)
    kb = InlineKeyboardBuilder()
    for ri, n in enumerate(names):
        if n not in busy:
            kb.button(text=n, callback_data=f"jq_{gi}_{fi}_{ri}")
    kb.adjust(2)
    kb.row(
        types.InlineKeyboardButton(text="◀ Назад", callback_data=f"jg_{gi}"),
        types.InlineKeyboardButton(text="✏️ Нет в списке", callback_data=f"jc_{gi}"),
    )
    return kb.as_markup()


async def book_check():
    cur.execute(
        "SELECT id,name,user_id,username FROM join_roles WHERE status='booked' AND expires>0 AND expires<=%s",
        (time.time(),),
    )
    rows = cur.fetchall()
    for rid, name, uid, un in rows:
        cur.execute("UPDATE join_roles SET status='expired' WHERE id=%s", (rid,))
        conn.commit()
        await dm_safe(
            uid,
            f"⌛ Бронь роли «{esc(name)}» истекла: роль снова в списке. "
            "Если ещё хочешь её, забронируй или вступи заново.",
        )
        for a in admin_chats():
            try:
                await bot.send_message(a, f"⌛ Бронь истекла, роль «{esc(name)}» ({esc(un)}) снова в списке.")
            except Exception:
                pass


async def join_start(m: types.Message, state: FSMContext, mode: str = "join"):
    await state.clear()
    await book_check()
    uid = m.from_user.id
    cur.execute("SELECT name FROM join_roles WHERE user_id=%s AND status='pending'", (uid,))
    r = cur.fetchone()
    if r:
        return await m.answer(f"🪽 Твоя заявка на роль «{esc(r[0])}» ещё на рассмотрении. Жди.")
    if not admin_chats():
        return await m.answer("🪽 Приём заявок пока закрыт: админ-группа не задана.")
    cur.execute("SELECT id,name,expires FROM join_roles WHERE user_id=%s AND status='booked'", (uid,))
    b = cur.fetchone()
    if b:
        if mode == "book":
            return await m.answer(
                f"📌 У тебя уже забронирована роль «{esc(b[1])}» до {fmt_until(b[2])}. Одна бронь на человека."
            )
        kb = InlineKeyboardBuilder()
        kb.button(text=f"✅ Вступить с ролью «{b[1]}»"[:60], callback_data=f"jv_{b[0]}")
        kb.button(text="❌ Снять бронь и выбрать другую", callback_data=f"jw_{b[0]}")
        kb.adjust(1)
        return await m.answer(
            f"📌 За тобой забронирована роль «{esc(b[1])}» до {fmt_until(b[2])}.",
            reply_markup=kb.as_markup(),
        )
    await state.update_data(jmode=mode)
    await m.answer(
        "🦇 <b>Выбери фандом:</b>"
        if mode == "join"
        else f"📌 <b>Бронь роли на {BOOK_DAYS} дня.</b>\nНе вступишь за это время — роль вернётся в список.\n\n<b>Выбери фандом:</b>",
        reply_markup=game_kb(),
    )


@router.callback_query(F.data.in_({"jx_games"}) | F.data.regexp(r"^jg_\d+$"))
async def join_games_cb(c: types.CallbackQuery):
    if c.message.chat.type != "private":
        return await c.answer()
    await c.answer()
    if c.data == "jx_games":
        return await _edit(c, "🦇 <b>Выбери фандом:</b>", game_kb())
    gi = int(c.data[3:])
    if gi >= len(JOIN_GAMES):
        return
    await _edit(c, f"{esc(JOIN_GAMES[gi][0])}\n<b>Выбери фракцию:</b>", group_kb(gi))


@router.callback_query(F.data.regexp(r"^jf_\d+_\d+$"))
async def join_group_cb(c: types.CallbackQuery):
    if c.message.chat.type != "private":
        return await c.answer()
    await c.answer()
    _, gi, fi = c.data.split("_")
    gi, fi = int(gi), int(fi)
    await _edit(c, f"{esc(JOIN_GAMES[gi][2][fi][0])}\n<b>Выбери роль:</b>", role_pick_kb(gi, fi))


async def ask_username(answer, user: types.User):
    kb = InlineKeyboardBuilder()
    if user.username:
        kb.button(text=f"Взять @{user.username}", callback_data="ju_me")
    await answer(
        "<b>Твой юзернейм:</b>\n<i>Пришли @ник. (/cancel — отмена)</i>",
        reply_markup=kb.as_markup() if user.username else None,
    )


@router.callback_query(F.data.regexp(r"^jq_\d+_\d+_\d+$"))
async def join_role_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    _, gi, fi, ri = c.data.split("_")
    gi, fi, ri = int(gi), int(fi), int(ri)
    code, name = JOIN_GAMES[gi][1], JOIN_GAMES[gi][2][fi][1][ri]
    if name in busy_roles(code):
        await c.answer("Эту роль уже заняли.", show_alert=True)
        return await _edit(c, f"{esc(JOIN_GAMES[gi][2][fi][0])}\n<b>Выбери роль:</b>", role_pick_kb(gi, fi))
    mode = (await state.get_data()).get("jmode", "join")
    await c.answer()
    await state.clear()
    await state.update_data(jmode=mode, jcode=code, jname=name, jcustom=False)
    await state.set_state(JoinForm.username)
    try:
        await c.message.edit_text(f"Роль: <b>{esc(name)}</b>")
    except Exception:
        pass
    await ask_username(c.message.answer, c.from_user)


@router.callback_query(F.data.regexp(r"^jc_(x|\d+)$"))
async def join_custom_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    await c.answer()
    g = c.data[3:]
    code = "X" if g == "x" else JOIN_GAMES[int(g)][1]
    mode = (await state.get_data()).get("jmode", "join")
    await state.clear()
    await state.update_data(jmode=mode, jcode=code, jcustom=True)
    await state.set_state(JoinForm.custom)
    await c.message.answer("✏️ <b>Напиши название роли</b> (до 40 символов).\n<i>/cancel — отмена</i>")


@router.message(JoinForm.custom, F.text)
async def join_custom_msg(m: types.Message, state: FSMContext):
    name = clip(re.sub(r"\s+", " ", m.text or ""), 40)
    cf = name.casefold()
    if len(role_tag(name)) < 2:
        return await m.answer("🪽 В названии нужно минимум 2 буквы или цифры. Напиши ещё раз.")
    cur.execute("SELECT name FROM join_roles WHERE status IN ('pending','taken','booked')")
    if any(r[0].casefold() == cf for r in cur.fetchall()):
        return await m.answer("🪽 Эту роль уже заняли. Напиши другую.")
    if any(n.casefold() == cf for g in JOIN_GAMES for _, ns in g[2] for n in ns):
        return await m.answer(
            "🪽 Такая роль есть в списке и она свободна. Выбери её там: "
            "нажми «🚪 Вступить» или «📌 Забронировать». Либо напиши другую роль."
        )
    await state.update_data(jname=name)
    await state.set_state(JoinForm.username)
    await m.answer(f"Роль: <b>{esc(name)}</b>")
    await ask_username(m.answer, m.from_user)


async def post_application(rid: int) -> int:
    cur.execute(
        "SELECT name,user_id,tg_name,username,kind,custom,sorol_id FROM join_roles WHERE id=%s",
        (rid,),
    )
    r = cur.fetchone()
    if not r:
        return 0
    name, uid, tgn, un, kind, custom, sid = r
    head = "📌 <b>Бронь роли</b>" if kind == "book" else "🚪 <b>Заявка на вступление</b>"
    text = (
        f"{head}\n\nРоль: {esc(name)}\nЮз: {esc(un)}"
        + ("\n📝 Роли нет в списке" if custom else "")
        + f"\n\nОт: {mention(uid, tgn)}"
    )
    if sid:
        s = sorol_get(sid)
        if s:
            text += f"\n\n💞 <b>Приходит к соролу:</b> {mention(s[1], s[2])} {esc(s[3])}\nКого ищет: {esc(s[5])}"
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Принять", callback_data=f"jn_y_{rid}")
    kb.button(text="❌ Отказать", callback_data=f"jn_n_{rid}")
    kb.adjust(2)
    sent = 0
    for a in admin_chats():
        try:
            await bot.send_message(a, text, reply_markup=kb.as_markup())
            sent += 1
        except Exception as e:
            print(f"заявка → {a}: {e}")
    return sent


async def join_submit(user: types.User, answer, state: FSMContext, username: str):
    d = await state.get_data()
    code, name = d.get("jcode"), d.get("jname")
    mode = d.get("jmode", "join")
    if not code or not name:
        await state.clear()
        return await answer("🪽 Заявка потерялась. Нажми «🚪 Вступить» и начни заново.")
    if not admin_chats():
        await state.clear()
        return await answer("🪽 Приём заявок пока закрыт: админ-группа не задана.")
    if mode != "book" and sorol_rows():
        await state.update_data(juser=username)
        await state.set_state(JoinForm.sorol)
        kb = InlineKeyboardBuilder()
        kb.button(text="💞 Да, к соролу", callback_data="jso_y")
        kb.button(text="🙅 Нет", callback_data="jso_n")
        kb.adjust(2)
        return await answer(
            "💞 <b>Ты приходишь к кому-то в соролы?</b>\nЕсли да, покажу тех, кто ищет сорола: "
            "прочитаешь критерии и выберешь, к кому пришёл. Ему и админам придёт уведомление.",
            reply_markup=kb.as_markup(),
        )
    await join_finish(user, answer, state, username, 0)


async def join_finish(user: types.User, answer, state: FSMContext, username: str, sorol_id: int):
    d = await state.get_data()
    await state.clear()
    code, name = d.get("jcode"), d.get("jname")
    mode = d.get("jmode", "join")
    if not code or not name:
        return await answer("🪽 Заявка потерялась. Нажми «🚪 Вступить» и начни заново.")
    if not admin_chats():
        return await answer("🪽 Приём заявок пока закрыт: админ-группа не задана.")
    s = sorol_get(sorol_id) if sorol_id else None
    if not s or s[9] != "active":
        sorol_id = 0
    try:
        cur.execute(
            "INSERT INTO join_roles(game,name,user_id,tg_name,username,created,kind,custom,sorol_id) "
            "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
            (
                code, name, user.id, user.full_name, username, time.time(),
                "book" if mode == "book" else "join", 1 if d.get("jcustom") else 0, sorol_id,
            ),
        )
        rid = cur.fetchone()[0]
        conn.commit()
    except psycopg2.IntegrityError:
        return await answer("🪽 Эту роль только что заняли. Выбери другую.", reply_markup=game_kb())
    if not await post_application(rid):
        cur.execute("DELETE FROM join_roles WHERE id=%s", (rid,))
        conn.commit()
        return await answer("🪽 Не смог отправить заявку админам. Попробуй позже.")
    if mode == "book":
        return await answer("✅ Заявка на бронь отправлена админам. Жди решения.")
    await answer(
        "✅ Заявка отправлена админам. Жди решения."
        + (" Твой сорол тоже получит уведомление." if sorol_id else "")
    )
    if sorol_id:
        await notify_sorol_owner(
            sorol_id,
            f"💞 К тебе хотят прийти в соролы: {mention(user.id, user.full_name)} {esc(username)}, роль «{esc(name)}».\n"
            "Заявка на вступление сейчас на рассмотрении у админов. Как её примут — напишу.",
        )


@router.callback_query(JoinForm.sorol, F.data.in_({"jso_y", "jso_n"}))
async def join_sorol_ask_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    await c.answer()
    d = await state.get_data()
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if c.data == "jso_n" or not sorol_rows():
        return await join_finish(c.from_user, c.message.answer, state, d.get("juser", ""), 0)
    text, kb = sorol_page("j", 0, c.from_user.id)
    await c.message.answer(text, reply_markup=kb)


@router.callback_query(JoinForm.sorol, F.data.regexp(r"^sjp_\d+$"))
async def join_sorol_pick_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    sid = int(c.data[4:])
    s = sorol_get(sid)
    if not s or s[9] != "active":
        await c.answer("Эту анкету уже убрали из поиска.", show_alert=True)
        text, kb = sorol_page("j", 0, c.from_user.id)
        return await _edit(c, text, kb)
    if s[1] == c.from_user.id:
        return await c.answer("Это твоя анкета.", show_alert=True)
    await c.answer()
    d = await state.get_data()
    try:
        await c.message.edit_text(f"💞 Ты приходишь к: {mention(s[1], s[2])} {esc(s[3])}", reply_markup=None)
    except Exception:
        pass
    await join_finish(c.from_user, c.message.answer, state, d.get("juser", ""), sid)


@router.message(JoinForm.sorol)
async def join_sorol_text(m: types.Message, state: FSMContext):
    await m.answer("Нажми кнопку под вопросом выше. (/cancel — отмена)")


@router.message(JoinForm.username, F.text)
async def join_username_msg(m: types.Message, state: FSMContext):
    t = clip(m.text, 64)
    if re.fullmatch(r"[A-Za-z0-9_]{4,32}", t):
        t = "@" + t
    if not t:
        return await m.answer("🪽 Пришли @юзернейм.")
    await join_submit(m.from_user, m.answer, state, t)


@router.callback_query(JoinForm.username, F.data == "ju_me")
async def join_username_me(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    if not c.from_user.username:
        return await c.message.answer("🪽 У тебя нет @юзернейма в Телеграме. Пришли его текстом.")
    await join_submit(c.from_user, c.message.answer, state, f"@{c.from_user.username}")


@router.callback_query(F.data.regexp(r"^j[vw]_\d+$"))
async def booking_convert_cb(c: types.CallbackQuery, state: FSMContext):
    if c.message.chat.type != "private":
        return await c.answer()
    act, rid = c.data[1], int(c.data[3:])
    cur.execute("SELECT name,user_id,status FROM join_roles WHERE id=%s", (rid,))
    r = cur.fetchone()
    if not r or r[1] != c.from_user.id or r[2] != "booked":
        return await c.answer("Бронь уже недействительна.", show_alert=True)
    await c.answer()
    name = r[0]
    if act == "v":
        if not admin_chats():
            return await c.message.answer("🪽 Приём заявок пока закрыт: админ-группа не задана.")
        cur.execute("UPDATE join_roles SET status='pending',kind='join',expires=0 WHERE id=%s", (rid,))
        conn.commit()
        try:
            await c.message.edit_text(f"Роль: <b>{esc(name)}</b>")
        except Exception:
            pass
        if await post_application(rid):
            await c.message.answer("✅ Заявка отправлена админам. Жди решения.")
        else:
            cur.execute("UPDATE join_roles SET status='booked',kind='book' WHERE id=%s", (rid,))
            conn.commit()
            await c.message.answer("🪽 Не смог отправить заявку админам. Бронь осталась за тобой, попробуй позже.")
    else:
        cur.execute("UPDATE join_roles SET status='released' WHERE id=%s", (rid,))
        conn.commit()
        await state.clear()
        await state.update_data(jmode="join")
        try:
            await c.message.edit_text(f"📌 Бронь роли «{esc(name)}» снята.")
        except Exception:
            pass
        await c.message.answer("🦇 <b>Выбери фандом:</b>", reply_markup=game_kb())


# ---------- Ссылка для новичков (/ссылка) ----------
def welcome_link() -> str:
    return kv_get("welcome_link") or ""


async def set_welcome_to(answer, chat_id: int, label: str):
    if not chat_id:
        return await answer(f"🪽 Не найден чат: {label}. Задай тип беседы: «роль_беседы».")
    try:
        link = (await bot.create_chat_invite_link(chat_id, name="Приветствие")).invite_link
    except Exception:
        return await answer("🪽 Не смог создать ссылку. Бот должен быть админом беседы с правом приглашать.")
    kv_set("welcome_link", link)
    await answer(f"🔗 Ссылка для новичков теперь на {label}: {esc(link)}")


@router.message(Command("link", "ссылка"))
async def cmd_welcome_link(m: types.Message, cmd: CommandObject = None):
    if m.chat.type != "private" or m.from_user.id != OWNER_ID:
        return
    a = ((cmd.args if cmd else "") or "").strip()
    if a.lower() in ("флуд", "flood", "главная"):
        return await set_welcome_to(m.answer, main_chat(), "флуд (главная)")
    if a.lower() in ("рп", "ролевая"):
        rp = [c for c in sorted(GRID) if GRID_ROLES.get(c) == "rp"]
        return await set_welcome_to(m.answer, rp[0] if rp else 0, "ролевую")
    if a.startswith(("http://", "https://", "t.me/")):
        kv_set("welcome_link", a)
        return await m.answer(f"🔗 Ссылка для новичков: {esc(a)}")
    kb = InlineKeyboardBuilder()
    kb.button(text="💬 Ссылка на флуд (главная)", callback_data="wl_flood")
    kb.button(text="🎭 Ссылка на ролевую", callback_data="wl_rp")
    kb.adjust(1)
    await m.answer(
        f"🔗 <b>Ссылка для принятых новичков</b>\nСейчас: {esc(welcome_link()) or 'не задана'}\n\n"
        "Выбери кнопкой или пришли свою: <code>/ссылка https://t.me/+…</code>",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.in_({"wl_flood", "wl_rp"}))
async def welcome_link_cb(c: types.CallbackQuery):
    if c.from_user.id != OWNER_ID:
        return await c.answer("Это решает создатель.", show_alert=True)
    await c.answer()
    if c.data == "wl_flood":
        return await set_welcome_to(c.message.answer, main_chat(), "флуд (главная)")
    rp = [x for x in sorted(GRID) if GRID_ROLES.get(x) == "rp"]
    await set_welcome_to(c.message.answer, rp[0] if rp else 0, "ролевую")


# ---------- Решение админов и возврат ролей ----------
@router.callback_query(F.data.regexp(r"^jn_[yn]_\d+$"))
async def join_decide_cb(c: types.CallbackQuery):
    if c.message.chat.id not in admin_chats() or not await can_decide(c.message.chat.id, c.from_user.id):
        return await c.answer("Решают только админы.", show_alert=True)
    _, ans, rid = c.data.split("_")
    rid = int(rid)
    cur.execute(
        "SELECT game,name,user_id,status,kind,username,COALESCE(sorol_id,0),tg_name FROM join_roles WHERE id=%s",
        (rid,),
    )
    r = cur.fetchone()
    if not r:
        return await c.answer("Заявка не найдена.", show_alert=True)
    code, name, uid, st, kind, jun, sorol_id, tgn = r
    if st != "pending":
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
        return await c.answer("Уже решено.", show_alert=True)
    who = mention(c.from_user.id, c.from_user.full_name)
    warn = ""
    after_kb = None
    if ans == "n":
        cur.execute("UPDATE join_roles SET status='declined',decided_by=%s WHERE id=%s", (c.from_user.id, rid))
        conn.commit()
        if not await dm_safe(
            uid,
            f"🪽 {'Бронь роли' if kind == 'book' else 'Заявку на роль'} «{esc(name)}» отклонили. "
            "Можешь выбрать другую роль в боте.",
        ):
            warn = "\n⚠️ Игроку написать не удалось."
        verdict = "❌ Отказал"
    elif kind == "book":
        exp = time.time() + BOOK_DAYS * DAY
        until = fmt_until(exp)
        cur.execute(
            "UPDATE join_roles SET status='booked',expires=%s,decided_by=%s WHERE id=%s",
            (exp, c.from_user.id, rid),
        )
        conn.commit()
        if not await dm_safe(
            uid,
            f"📌 Роль «{esc(name)}» забронирована за тобой до {until}.\n"
            "Чтобы вступить, нажми «🚪 Вступить» в боте. Не успеешь — роль вернётся в список.",
        ):
            warn = "\n⚠️ Игроку написать не удалось: пусть откроет бота."
        verdict = f"✅ Принял, бронь до {until}"
    else:
        tag = role_tag(name)
        o = tag_owner(tag)
        if o and o[0] != uid:
            tag = f"{tag}_{code}"
        cur.execute(
            "UPDATE join_roles SET status='taken',decided_by=%s,tag=%s WHERE id=%s",
            (c.from_user.id, tag, rid),
        )
        conn.commit()
        bind_tag(tag, uid, jun)
        link = welcome_link()
        if not await dm_safe(
            uid,
            "🦇 <b>Добро пожаловать!</b>\n" + (f"{esc(link)}\n" if link else "") + f"\nВаш хештег: #{esc(tag)}",
        ):
            warn = "\n⚠️ Игроку написать не удалось: пусть откроет бота."
        if not link:
            warn += "\n⚠️ Ссылка для новичков не задана: /ссылка в ЛС с ботом."
        if sorol_id:
            kbx = InlineKeyboardBuilder()
            kbx.button(text="🗑 Убрать сорола из поиска", callback_data=f"sxa_{sorol_id}")
            after_kb = kbx.as_markup()
            if not await notify_sorol_owner(
                sorol_id,
                f"✅ {mention(uid, tgn)} принят(а) в беседу и приходит к тебе в соролы.\n"
                f"Роль: «{esc(name)}», хештег #{esc(tag)}, юз {esc(jun)}.",
            ):
                warn += "\n⚠️ Соролу написать не удалось: пусть откроет бота."
            warn += "\n💞 Приходит к соролу: сорол уведомлён. Когда всё решится, убери его анкету из поиска кнопкой ниже."
        verdict = "✅ Принял"
    try:
        await c.message.edit_text((c.message.html_text or "") + f"\n\n{verdict}: {who}{warn}", reply_markup=after_kb)
    except Exception:
        pass
    await c.answer("Готово")


async def return_page(page: int):
    cur.execute(
        "SELECT id,game,name,username,status FROM join_roles WHERE status IN ('taken','booked') ORDER BY game,name"
    )
    rows = cur.fetchall()
    if not rows:
        return "🔁 Занятых ролей нет.", None
    pages = (len(rows) - 1) // RV_PAGE + 1
    page = max(0, min(page, pages - 1))
    kb = InlineKeyboardBuilder()
    for rid, g, name, un, st in rows[page * RV_PAGE : (page + 1) * RV_PAGE]:
        kb.button(text=f"{'⏳ ' if st == 'booked' else ''}{name} · {un}"[:60], callback_data=f"rv_{rid}")
    kb.adjust(1)
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton(text="◀", callback_data=f"rvp_{page - 1}"))
    if page < pages - 1:
        nav.append(types.InlineKeyboardButton(text="▶", callback_data=f"rvp_{page + 1}"))
    if nav:
        kb.row(*nav)
    return (
        f"🔁 <b>Какую роль вернуть в список?</b>\nЗанято: {len(rows)} (⏳ — бронь) · стр. {page + 1}/{pages}"
    ), kb.as_markup()


@router.message(Command("giveback", "вернуть", "вернуть_роль"))
async def cmd_giveback(m: types.Message):
    if m.chat.id not in admin_chats() or not m.from_user or not await can_decide(m.chat.id, m.from_user.id):
        return
    text, kb = await return_page(0)
    await m.reply(text, reply_markup=kb)


@router.callback_query(F.data.regexp(r"^rvp_\d+$"))
async def return_nav_cb(c: types.CallbackQuery):
    if c.message.chat.id not in admin_chats() or not await can_decide(c.message.chat.id, c.from_user.id):
        return await c.answer("Только админы.", show_alert=True)
    await c.answer()
    text, kb = await return_page(int(c.data[4:]))
    await _edit(c, text, kb)


@router.callback_query(F.data.regexp(r"^rv_\d+$"))
async def return_role_cb(c: types.CallbackQuery):
    if c.message.chat.id not in admin_chats() or not await can_decide(c.message.chat.id, c.from_user.id):
        return await c.answer("Только админы.", show_alert=True)
    rid = int(c.data[3:])
    cur.execute("SELECT name,user_id,tag FROM join_roles WHERE id=%s AND status IN ('taken','booked')", (rid,))
    r = cur.fetchone()
    if not r:
        await c.answer("Эта роль уже свободна.", show_alert=True)
    else:
        name, uid, tag = r
        cur.execute("UPDATE join_roles SET status='released' WHERE id=%s", (rid,))
        cur.execute("DELETE FROM hashtags WHERE tag=%s AND user_id=%s", (norm_tag(tag), uid))
        conn.commit()
        await c.answer(f"Роль «{name}» снова свободна.", show_alert=True)
    text, kb = await return_page(0)
    await _edit(c, text, kb)

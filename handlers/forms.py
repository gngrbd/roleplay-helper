import html
import json
import re
import time

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import MAX_REST_DAYS, OWNER_ID
from core.db import conn, cur
from core.utils import (
    bot,
    clip,
    ensure_user,
    esc,
    link_button,
    mention,
    norm_tag,
    send_chunks,
    split_text,
    vis_len,
)
from services.telegraph import html_to_nick, telegraph_publish

router = Router()

AK_MAX = 3500


class SorolForm(StatesGroup):
    role = State()
    age_gender = State()
    post_size = State()
    criteria = State()


class RestForm(StatesGroup):
    role = State()
    days = State()
    reason = State()


class ReportForm(StatesGroup):
    target = State()
    reason = State()


class QuestionForm(StatesGroup):
    text = State()


class AnketaForm(StatesGroup):
    fio = State()
    age = State()
    character = State()
    role = State()
    bio = State()
    headcanons = State()
    design = State()
    hashtag = State()
    username = State()
    photos = State()


@router.message(Command("start"))
async def cmd_start(m: types.Message, state: FSMContext):
    if m.chat.type != "private":
        return
    a = (m.text or "").split()
    try:
        if len(a) > 1 and a[1].startswith("sorol_"):
            await state.clear()
            await state.update_data(chat_id=int(a[1].split("_", 1)[1]))
            await state.set_state(SorolForm.role)
            return await m.answer("🦇 <b>Анкета сорола.</b> (/cancel — отмена)\n\n<b>1. Желаемая роль сорола:</b>")
        if len(a) > 1 and a[1].startswith("rest_"):
            await state.clear()
            await state.update_data(chat_id=int(a[1].split("_", 1)[1]))
            await state.set_state(RestForm.role)
            return await m.answer("🪽 <b>Заявка на рест.</b> (/cancel — отмена)\n\n<b>1. Роль:</b>")
        if len(a) > 1 and a[1].startswith("report_"):
            await state.clear()
            await state.update_data(chat_id=int(a[1].split("_", 1)[1]))
            await state.set_state(ReportForm.target)
            return await m.answer("🪽 <b>Жалоба.</b> (/cancel — отмена)\n\n<b>1. На кого жалуешься? (ID или @юзернейм)</b>")
        if len(a) > 1 and a[1].startswith("anketa_"):
            cid = int(a[1].split("_", 1)[1])
            try:
                st = (await bot.get_chat_member(cid, m.from_user.id)).status
                if st in ("left", "kicked"):
                    return await m.answer("🪽 Не вижу тебя в этом чате.")
            except Exception:
                return await m.answer("🪽 Не могу проверить чат. Напиши там хоть раз и попробуй снова.")
            ensure_user(cid, m.from_user)
            await state.clear()
            await state.update_data(chat_id=cid, photos=[])
            await state.set_state(AnketaForm.fio)
            return await m.answer(
                "📝 <b>Анкета персонажа.</b> (/cancel — отмена)\n"
                "Ответь на вопросы по шаблону. В конце анкета уйдёт создателю на одобрение.\n\n<b>1. ФИО:</b>"
            )
        if len(a) > 1 and a[1].startswith("shop_"):
            from handlers.economy import shop_dm
            return await shop_dm(m, int(a[1].split("_", 1)[1]))
        if len(a) > 1 and a[1].startswith("q_"):
            await state.clear()
            await state.set_state(QuestionForm.text)
            return await m.answer("🦇 <b>Вопрос по сюжету.</b>\nНапиши вопрос — я передам.")
    except ValueError:
        pass

    if m.from_user.id == OWNER_ID:
        await m.answer(
            "🦇 <b>Ты — владелец.</b>\n\n"
            "Добавить анекдот: /addjoke текст\n"
            "Добавить цитату: /addquote текст\n"
            "Все заявки будут приходить сюда."
        )
    else:
        await m.answer(
            "🦇 Я Логос. Мне лень объяснять. Напиши в чат «логос помощь».\n"
            "<i>Если ты играешь в мафию — всё в порядке, роли будут приходить сюда.</i>"
        )


@router.message(Command("cancel", "отмена"))
async def cmd_cancel(m: types.Message, state: FSMContext):
    await state.clear()
    await m.answer("🦇 Отменено.")


# ---------- Анкета сорола ----------
@router.message(SorolForm.role)
async def s1(m: types.Message, state: FSMContext):
    await state.update_data(role=m.text)
    await state.set_state(SorolForm.age_gender)
    await m.answer("<b>2. Желаемые пол/возраст сорола:</b>")


@router.message(SorolForm.age_gender)
async def s2(m: types.Message, state: FSMContext):
    await state.update_data(age_gender=m.text)
    await state.set_state(SorolForm.post_size)
    kb = InlineKeyboardBuilder()
    for x in ("Малострочник", "Среднестрочник", "Многострочник", "Разнострочник"):
        kb.button(text=x, callback_data=f"ps_{x}")
    kb.adjust(1)
    await m.answer("<b>3. Желаемый размер постов сорола:</b>", reply_markup=kb.as_markup())


async def ask_criteria(state: FSMContext, size: str, send):
    await state.update_data(post_size=size)
    await state.set_state(SorolForm.criteria)
    await send("<b>4. Критерии к соролу:</b>\n<i>Что важно: пожелания, табу, жанры, активность. Если нет — напиши «нет».</i>")


@router.callback_query(SorolForm.post_size, F.data.startswith("ps_"))
async def s3b(c: types.CallbackQuery, state: FSMContext):
    size = c.data.split("_", 1)[1]
    await c.message.edit_text(f"<b>3. Желаемый размер постов сорола:</b> {esc(size)}")
    await ask_criteria(state, size, c.message.answer)
    await c.answer()


@router.message(SorolForm.post_size)
async def s3t(m: types.Message, state: FSMContext):
    await ask_criteria(state, m.text or "", m.answer)


@router.message(SorolForm.criteria)
async def s4(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    await bot.send_message(
        OWNER_ID,
        f"📩 <b>Поиск сорола</b>\nОт: {mention(u.id, u.full_name)}\n"
        f"Желаемая роль сорола: {esc(d.get('role'))}\n"
        f"Желаемые пол/возраст сорола: {esc(d.get('age_gender'))}\n"
        f"Желаемый размер постов сорола: {esc(d.get('post_size'))}\n"
        f"Критерии к соролу: {esc(m.text)}",
    )
    await state.clear()
    await m.answer("✅ Отправлено создателю.")


# ---------- Заявка на рест ----------
@router.message(RestForm.role)
async def r1(m: types.Message, state: FSMContext):
    await state.update_data(role=m.text)
    await state.set_state(RestForm.days)
    await m.answer(f"<b>2. Срок (до {MAX_REST_DAYS} дн.):</b>")


@router.message(RestForm.days)
async def r2(m: types.Message, state: FSMContext):
    await state.update_data(days=m.text)
    await state.set_state(RestForm.reason)
    await m.answer("<b>3. Причина:</b>")


@router.message(RestForm.reason)
async def r3(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    await bot.send_message(
        OWNER_ID,
        f"🛌 <b>Заявка на рест</b>\nОт: {mention(u.id, u.full_name)}\n"
        f"Роль: {esc(d.get('role'))}\nСрок: {esc(d.get('days'))}\nПричина: {esc(m.text)}\n\n"
        f"<i>Одобрить: /rest N ответом на сообщение игрока в чате</i>",
    )
    await state.clear()
    await m.answer("🪽 Отправлено. Жди.")


# ---------- Жалоба ----------
@router.message(ReportForm.target)
async def rep1(m: types.Message, state: FSMContext):
    await state.update_data(target=m.text)
    await state.set_state(ReportForm.reason)
    await m.answer("<b>2. Причина жалобы:</b>")


@router.message(ReportForm.reason)
async def rep2(m: types.Message, state: FSMContext):
    d = await state.get_data()
    u = m.from_user
    await bot.send_message(
        OWNER_ID,
        f"🪽 <b>Жалоба</b>\nОт: {mention(u.id, u.full_name)}\nНа: {esc(d.get('target'))}\nПричина: {esc(m.text)}",
    )
    await state.clear()
    await m.answer("🪽 Принял. Разберусь. Может быть.")


# ---------- Вопрос по сюжету ----------
@router.message(QuestionForm.text)
async def q1(m: types.Message, state: FSMContext):
    await bot.send_message(
        OWNER_ID,
        f"🦇 <b>Вопрос по сюжету</b>\nОт: {mention(m.from_user.id, m.from_user.full_name)}\n\n{esc(m.text)}",
    )
    await state.clear()
    await m.answer("🦇 Передал. Жди, пока у меня появится желание ответить.")


# ---------- Анкета персонажа ----------
def _ak_text(m: types.Message) -> str:
    return m.html_text or ""


async def _ak_step(m: types.Message, state: FSMContext, field: str, nxt: State, label: str, hint: str = ""):
    if len(m.text or m.caption or "") > AK_MAX:
        return await m.answer(f"🪽 Слишком длинно: до {AK_MAX} символов. Сократи и пришли ещё раз.")
    await state.update_data(**{field: _ak_text(m)})
    await state.set_state(nxt)
    await m.answer(f"<b>{label}</b>{hint}")


@router.message(AnketaForm.fio, F.text)
async def ak1(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "fio", AnketaForm.age, "2. Возраст:")


@router.message(AnketaForm.age, F.text)
async def ak2(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "age", AnketaForm.character, "3. Характер:")


@router.message(AnketaForm.character, F.text)
async def ak3(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "character", AnketaForm.role, "4. Роль в сюжете, сфера деятельности, местонахождение:")


@router.message(AnketaForm.role, F.text)
async def ak4(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "role", AnketaForm.bio, "5. Биография:")


@router.message(AnketaForm.bio, F.text)
async def ak5(m: types.Message, state: FSMContext):
    await _ak_step(m, state, "bio", AnketaForm.headcanons, "6. Хэдканоны:")


@router.message(AnketaForm.headcanons, F.text)
async def ak6(m: types.Message, state: FSMContext):
    await _ak_step(
        m, state, "headcanons", AnketaForm.design, "7. Оформление:",
        "\n<i>Пожелания по оформлению, ссылки, референсы. Это увидит только создатель, в Telegraph не попадёт. Если нечего — «-».</i>",
    )


@router.message(AnketaForm.design, F.text)
async def ak6b(m: types.Message, state: FSMContext):
    await _ak_step(
        m, state, "design", AnketaForm.hashtag, "8. Ваш хештег:",
        "\n<i>Например: #Иван. По нему бот будет засчитывать твои посты в норму.</i>",
    )


@router.message(AnketaForm.hashtag, F.text)
async def ak7(m: types.Message, state: FSMContext):
    d = await state.get_data()
    tag = norm_tag(m.text)
    if not re.fullmatch(r"\w{2,40}", tag):
        return await m.answer("🪽 Хештег — 2–40 букв, цифр или «_», без пробелов и дефисов. Например: #Иван")
    cur.execute("SELECT user_id FROM hashtags WHERE chat_id=%s AND tag=%s", (d["chat_id"], tag))
    r = cur.fetchone()
    if r and r[0] != m.from_user.id:
        return await m.answer("🪽 Этот хештег уже занят. Придумай другой.")
    await state.update_data(hashtag=tag)
    await state.set_state(AnketaForm.username)
    await m.answer("<b>9. Ваш юзернейм:</b>\n<i>Напиши @ник или «-», чтобы взять текущий из Телеграма.</i>")


@router.message(AnketaForm.username, F.text)
async def ak8(m: types.Message, state: FSMContext):
    t = clip(m.text, 64)
    if t in ("-", "—", ""):
        t = f"@{m.from_user.username}" if m.from_user.username else "нет"
    await state.update_data(username=t, photos=[], mg=None)
    await state.set_state(AnketaForm.photos)
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Готово / без фото", callback_data="ak_done")
    await m.answer(
        "<b>10. Фото:</b>\nПришли одно или несколько фото (до 10). Когда закончишь — нажми «Готово». Фото не нужно — тоже «Готово».",
        reply_markup=kb.as_markup(),
    )


@router.message(AnketaForm.photos, F.photo)
async def ak_photo(m: types.Message, state: FSMContext):
    d = await state.get_data()
    ph = list(d.get("photos", []))
    if len(ph) >= 10:
        return await m.answer("Максимум 10 фото. Жми «Готово».")
    ph.append(m.photo[-1].file_id)
    await state.update_data(photos=ph)
    if m.media_group_id and d.get("mg") == m.media_group_id:
        return
    await state.update_data(mg=m.media_group_id)
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Готово", callback_data="ak_done")
    await m.answer("📷 Фото принято. Ещё или «Готово».", reply_markup=kb.as_markup())


@router.message(AnketaForm.photos, F.text)
async def ak_photo_text(m: types.Message, state: FSMContext):
    if (m.text or "").strip().lower() in ("готово", "пропустить", "-", "нет"):
        return await ak_finish(m.from_user, state)
    await m.answer("Пришли фото или нажми «Готово».")


@router.callback_query(AnketaForm.photos, F.data == "ak_done")
async def ak_done_cb(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    await ak_finish(c.from_user, state)


def anketa_text(a: dict, head: bool = True) -> str:
    s = (
        f"📋 <b>Анкета #{a['id']}</b>\nОт: {mention(a['user_id'], a['tg_name'])} · чат: {esc(a['chat_title'])}\n\n"
        if head
        else ""
    )
    return s + (
        f"<b>ФИО:</b> {a['fio']}\n<b>Возраст:</b> {a['age']}\n<b>Характер:</b> {a['charac']}\n"
        f"<b>Роль в сюжете, сфера деятельности, местонахождение:</b> {a['role']}\n<b>Биография:</b> {a['bio']}\n"
        f"<b>Хэдканоны:</b> {a['head']}\n<b>Хештег:</b> #{esc(a['hashtag'])}\n<b>Юзернейм:</b> {esc(a['username'])}"
        f"\n\n🎨 <b>Оформление</b> <i>(только для тебя, в Telegraph не попадёт)</i>:\n{a.get('design') or '—'}"
    )


async def ak_finish(user: types.User, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    if not d.get("fio"):
        return await bot.send_message(user.id, "🪽 Анкета потерялась. Начни заново: +анкета в чате.")
    cid = d["chat_id"]
    photos = d.get("photos", [])
    cur.execute(
        "INSERT INTO anketas(chat_id,user_id,fio,age,charac,role,bio,head,design,hashtag,username,photos,created) "
        "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
        (
            cid, user.id, d["fio"], d["age"], d["character"], d["role"], d["bio"],
            d["headcanons"], d.get("design", ""), d["hashtag"], d["username"], json.dumps(photos), time.time(),
        ),
    )
    aid = cur.fetchone()[0]
    conn.commit()
    title = str(cid)
    try:
        title = (await bot.get_chat(cid)).title or title
    except Exception:
        pass
    a = dict(
        id=aid, user_id=user.id, tg_name=user.full_name, chat_title=title,
        fio=d["fio"], age=d["age"], charac=d["character"], role=d["role"],
        bio=d["bio"], head=d["headcanons"], design=d.get("design", ""),
        hashtag=d["hashtag"], username=d["username"],
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Одобрить", callback_data=f"ak_y_{aid}")
    kb.button(text="❌ Отклонить", callback_data=f"ak_n_{aid}")
    try:
        if len(photos) == 1:
            await bot.send_photo(OWNER_ID, photos[0])
        elif photos:
            await bot.send_media_group(OWNER_ID, [types.InputMediaPhoto(media=f) for f in photos])
        try:
            await send_chunks(OWNER_ID, anketa_text(a), kb.as_markup())
        except Exception:
            plain = html.unescape(re.sub(r"<[^>]+>", "", anketa_text(a)).strip())
            parts = split_text(plain)
            for k, part in enumerate(parts):
                await bot.send_message(
                    OWNER_ID, part, parse_mode=None, reply_markup=kb.as_markup() if k == len(parts) - 1 else None
                )
    except Exception as e:
        return await bot.send_message(
            user.id,
            f"🪽 Не смог отправить создателю: {esc(e)}\nПусть создатель напишет боту /start и попробуй снова.",
        )
    await bot.send_message(user.id, "✅ Анкета отправлена создателю на одобрение. Как решит — напишу сюда.")


@router.callback_query(F.data.regexp(r"^ak_[ynw]_\d+$"))
async def anketa_cb(c: types.CallbackQuery):
    if c.from_user.id != OWNER_ID:
        return await c.answer("Анкеты решает создатель.", show_alert=True)
    _, ans, aid = c.data.split("_")
    aid = int(aid)
    cur.execute(
        "SELECT chat_id,user_id,fio,age,charac,role,bio,head,hashtag,username,photos,status FROM anketas WHERE id=%s",
        (aid,),
    )
    r = cur.fetchone()
    if not r:
        return await c.answer("Анкеты нет.", show_alert=True)
    cid, uid, fio, age, charac, role, bio, head, tag, uname, photos, status = r
    if status != "pending":
        return await c.answer("Уже решено.", show_alert=True)
    try:
        await c.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if ans == "n":
        cur.execute("UPDATE anketas SET status='rejected' WHERE id=%s", (aid,))
        conn.commit()
        await c.message.answer(f"❌ Анкета #{aid} отклонена.")
        try:
            await bot.send_message(uid, "❌ Создатель отклонил твою анкету. Можно исправить и подать заново: +анкета")
        except Exception:
            pass
        return await c.answer()
    await c.answer("Публикую…")
    a = dict(
        id=aid, user_id=uid, tg_name="", chat_title="", fio=fio, age=age,
        charac=charac, role=role, bio=bio, head=head, hashtag=tag, username=uname,
    )
    url, failed = "", 0
    if ans == "y":
        try:
            url, failed = await telegraph_publish(a, json.loads(photos or "[]"))
        except Exception as e:
            kb = InlineKeyboardBuilder()
            kb.button(text="🔁 Повторить", callback_data=f"ak_y_{aid}")
            kb.button(text="✅ Одобрить без статьи", callback_data=f"ak_w_{aid}")
            kb.button(text="❌ Отклонить", callback_data=f"ak_n_{aid}")
            kb.adjust(1)
            return await c.message.answer(
                f"🪽 Telegraph не принял анкету #{aid}: {esc(str(e)[:300])}", reply_markup=kb.as_markup()
            )
    cur.execute("UPDATE anketas SET status='approved',url=%s WHERE id=%s", (url, aid))
    nick_val = html_to_nick(fio)
    if vis_len(nick_val) > 60:
        nick_val = clip(nick_val, 60)
    cur.execute(
        "UPDATE users SET anketa_done=1,rp_nick=COALESCE(NULLIF(rp_nick,''),%s) WHERE chat_id=%s AND user_id=%s",
        (nick_val, cid, uid),
    )
    cur.execute("SELECT user_id FROM hashtags WHERE chat_id=%s AND tag=%s", (cid, tag))
    o = cur.fetchone()
    taken = bool(o and o[0] != uid)
    if not taken:
        cur.execute(
            "INSERT INTO hashtags(chat_id,tag,user_id,anketa_id) VALUES(%s,%s,%s,%s) "
            "ON CONFLICT (chat_id,tag) DO UPDATE SET user_id=EXCLUDED.user_id, anketa_id=EXCLUDED.anketa_id",
            (cid, tag, uid, aid),
        )
    conn.commit()
    note = (
        (f"\n⚠️ {failed} фото не загрузилось в Telegraph (они у тебя выше в этом чате)." if failed else "")
        + ("\n⚠️ Хештег уже занят другим игроком — не привязан." if taken else "")
    )
    await c.message.answer(
        f"✅ Анкета #{aid} одобрена и засчитана игроку. " + (f"Статья: {url}" if url else "Без статьи.") + note
    )
    try:
        await bot.send_message(
            uid,
            "✅ Твоя анкета одобрена и засчитана! "
            + (f"Статья: {url}\n" if url else "")
            + (f"Посты с хештегом #{tag} будут засчитываться в норму автоматически." if not taken else ""),
        )
    except Exception:
        pass


# ---------- Команды владельца и кнопки-ссылки ----------
@router.message(Command("addjoke"))
async def addj(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID:
        return
    if not cmd.args:
        return await m.reply("Текст?")
    cur.execute("INSERT INTO jokes(text) VALUES(%s)", (cmd.args,))
    conn.commit()
    await m.reply("🦇 Запомнил.")


@router.message(Command("addquote"))
async def addq(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID:
        return
    if not cmd.args:
        return await m.reply("Текст?")
    cur.execute("INSERT INTO quotes_lib(text) VALUES(%s)", (cmd.args,))
    conn.commit()
    await m.reply("🦇 Запомнил.")


@router.message(Command("sorol", "сорол"))
async def sorol_link(m: types.Message):
    await link_button(m, "", "🦇 Анкета сорола", f"sorol_{m.chat.id}", "Жми. Или не жми. Мне похуй.")


@router.message(Command("get_rest", "rest_form", "заявка", "рест_заявка"))
async def rest_link(m: types.Message):
    await link_button(m, "", "🐰 Заявка на рест", f"rest_{m.chat.id}", "Жми, если хочешь свалить.")


@router.message(Command("report", "жб", "жалоба"))
async def report_link(m: types.Message):
    await link_button(m, "", "🪽 Жалоба", f"report_{m.chat.id}", "Жалуйся. Мне всё равно.")


@router.message(Command("question", "вопрос"))
async def question_link(m: types.Message):
    await link_button(m, "", "🦇 Вопрос по сюжету", "q_1", "Спрашивай. Я подумаю, отвечать ли.")
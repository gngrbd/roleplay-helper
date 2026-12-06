import secrets

from aiogram import F, Router, types
from aiogram.filters import Command, CommandObject
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import RPD_MAX
from core.db import conn, cur
from core.utils import (
    EMOJI_RE,
    UNKNOWN_AT,
    WHISPERS,
    bot,
    emojify,
    ensure_user,
    esc,
    get_user,
    link_button,
    mention,
    pick_target,
    resolve,
    rich,
    rp_name,
    rp_name_id,
    send_chunks,
    set_field,
    vis_len,
)
from handlers.relations import bond_add, bond_label, bond_level

router = Router()

RP_ACTIONS = {
    "обнять": "обнял", "поцеловать": "поцеловал", "погладить": "погладил", "приобнять": "приобнял",
    "пожать_руку": "пожал руку", "дать_пять": "дал пять", "поддержать": "поддержал", "покормить": "покормил",
    "укрыть_пледом": "укрыл пледом", "поклониться": "поклонился", "станцевать": "потанцевал с", "спеть": "спел с",
    "помолиться": "ушёл на исповедь с", "проклясть": "проклял", "благословить": "благословил",
    "бездна": "отправил в бездну", "похитить": "похитил", "съесть": "съел", "трахнуть": "трахнул",
    "выебать": "выебал", "уебать": "уебал", "послать_нахуй": "послал нахуй",
    "записать_на_ноготочки": "записал на ноготочки", "испугать": "испугал", "извиниться": "извинился перед",
    "кусь": "сделал кусь", "кастрировать": "кастрировал", "лизнуть": "лизнул", "лизь": "сделал лизь",
    "отравить": "отравил", "отдаться": "отдался", "поздравить": "поздравил", "прижать": "прижал",
    "потрогать": "потрогал", "похвалить": "похвалил", "понюхать": "понюхал",
    "пригласить_на_чаёк": "пригласил на чаёк", "пригласить_на_чай": "пригласил на чай", "пнуть": "пнул",
    "расстрелять": "расстрелял", "секс": "занялся сексом с", "делать_секс": "занялся сексом с",
    "сжечь": "сжёг", "ущипнуть": "ущипнул", "ударить": "ударил", "укусить": "укусил", "куснуть": "куснул",
    "убить": "убил", "шлепнуть": "шлёпнул", "облизать": "облизал",
}

RPD_HELP = (
    f"🌟 <b>Личные рпд</b> — для всех (до {RPD_MAX} штук).\n"
    "Создать: <code>+рпд [название] / [эмодзи] / [текст рп]</code>\n"
    "Пример: <code>+рпд показать язык / 😛 / показал язык</code>\n"
    "В тексте: %user% — кто делает, %target% — на кого направлено.\n"
    "Список: «рпд список» (пришлю в личку). Удалить: <code>-рпд [номер или название]</code>"
)


def custom_list(cid: int, uid: int):
    cur.execute("SELECT id,name,emoji,text FROM custom_rpd WHERE chat_id=%s AND user_id=%s ORDER BY id", (cid, uid))
    return cur.fetchall()


def find_action(cid: int, uid: int, args: str):
    low = (args or "").lower().strip()
    best = None
    for _, name, emoji, text in custom_list(cid, uid):
        if low == name or low.startswith(name + " "):
            if best is None or len(name) > len(best[1]):
                best = ("c", name, emoji, text, args.strip()[len(name) :].strip())
    if best:
        return best
    for key in sorted(RP_ACTIONS, key=len, reverse=True):
        for form in {key, key.replace("_", " ")}:
            if low == form or low.startswith(form + " "):
                return ("b", key, "🪽", RP_ACTIONS[key], args.strip()[len(form) :].strip())
    return None


def base_rpd_text() -> str:
    return "🪽 <b>Базовые рпд:</b>\n" + ", ".join(sorted(k.replace("_", " ") for k in RP_ACTIONS))


@router.message(Command("рпд"))
async def rpd(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private":
        return
    cid, me = m.chat.id, m.from_user
    args = (cmd.args or "").strip()
    ensure_user(cid, me)
    if not args:
        return await m.reply(
            base_rpd_text()
            + "\n\nИспользование: «обнять @ник» или «обнять» ответом на сообщение — слово «рпд» не нужно.\n\n"
            + RPD_HELP
        )
    sub, _, tail = args.partition(" ")
    sl = sub.lower()
    tail = tail.strip()

    if sl == "создать":
        parts = [p.strip() for p in emojify(m, tail).split("/", 2)]
        if len(parts) < 3 or not all(parts):
            return await m.reply(
                "Формат: <code>+рпд [название] / [эмодзи] / [текст рп]</code>\n"
                "Пример: <code>+рпд показать язык / 😛 / показал язык</code>"
            )
        name, emoji, text = parts[0].lower(), parts[1], parts[2]
        if len(name) > 40 or vis_len(text) > 200:
            return await m.reply("Название — до 40 символов, текст — до 200.")
        if not EMOJI_RE.search(emoji) or vis_len(emoji) > 12:
            return await m.reply("Вторым пунктом нужен эмодзи.")
        if name in RP_ACTIONS or name.replace(" ", "_") in RP_ACTIONS:
            return await m.reply("Такая базовая рпд уже есть. Придумай другое название.")
        mine = custom_list(cid, me.id)
        if any(n == name for _, n, _, _ in mine):
            return await m.reply("У тебя уже есть рпд с таким названием.")
        if len(mine) >= RPD_MAX:
            return await m.reply(f"Лимит {RPD_MAX} рпд. Удали лишнее: «-рпд [номер или название]».")
        cur.execute(
            "INSERT INTO custom_rpd(chat_id,user_id,name,emoji,text) VALUES(%s,%s,%s,%s,%s)",
            (cid, me.id, name, emoji, text),
        )
        conn.commit()
        return await m.reply(
            f"🌟 Рпд «{esc(name)}» создана ({len(mine) + 1}/{RPD_MAX}). "
            f"Использовать: «{esc(name)}» + цель (слово «рпд» не нужно)."
        )

    if sl == "удалить":
        mine = custom_list(cid, me.id)
        if not tail:
            return await m.reply("Что удалить? <code>-рпд [номер или название]</code>")
        row = (
            mine[int(tail) - 1]
            if tail.isdigit() and 1 <= int(tail) <= len(mine)
            else next((r for r in mine if r[1] == tail.lower()), None)
        )
        if not row:
            return await m.reply("Не нашёл такую рпд. Номера — в «рпд список».")
        cur.execute("DELETE FROM custom_rpd WHERE id=%s", (row[0],))
        conn.commit()
        return await m.reply(f"🪽 Рпд «{esc(row[1])}» удалена.")

    if sl in ("список", "лист", "list"):
        lines = [base_rpd_text()]
        mine = custom_list(cid, me.id)
        if mine:
            lines += ["", f"🌟 <b>Твои рпд ({len(mine)}/{RPD_MAX}):</b>"] + [
                f"{i}. {rich(e)} {esc(n)} — {rich(t)}" for i, (_, n, e, t) in enumerate(mine, 1)
            ]
        else:
            lines += ["", "У тебя пока нет личных рпд.", RPD_HELP]
        try:
            await send_chunks(me.id, "\n".join(lines))
            return await m.reply("📬 Список отправил тебе в личные сообщения.")
        except Exception:
            return await link_button(
                m,
                "",
                "📬 Открыть ЛС с ботом",
                "start",
                "Я не могу писать первым. Нажми кнопку, запусти бота и повтори «рпд список».",
            )

    act = find_action(cid, me.id, args)
    if not act:
        return await m.reply("Не знаю такого действия. «рпд» — список базовых.")
    kind, name, emoji, text, rest = act
    t_uid = t_name = None
    if rest.strip().isdigit() and len(rest.strip()) >= 6 and not m.reply_to_message:
        t_uid = int(rest.strip())
        t_name = ""
    else:
        t_uid, t_name, _ = pick_target(m, rest, True)
        if t_uid == 0:
            return await m.reply(UNKNOWN_AT)
    needs_target = kind == "b" or "%target%" in text
    if t_uid is None and needs_target:
        return await m.reply("Ответом на сообщение, @юзернеймом или по ID.")
    if t_uid == me.id and kind == "b":
        return await m.reply("Себя? Серьёзно?")
    if t_uid:
        u = get_user(cid, t_uid)
        if u and not u[17]:
            return await m.reply("🪽 У него РП выключено. Уважай.")
    user_l = rp_name(cid, me)
    target_l = rp_name_id(cid, t_uid, t_name) if t_uid else ""
    if kind == "b":
        out = f"🪽 {user_l} {text} {target_l}"
    else:
        body = rich(text)
        if "%user%" not in body:
            body = "%user% " + body
        if t_uid and "%target%" not in body:
            body += " %target%"
        out = f"{rich(emoji)} " + body.replace("%user%", user_l).replace("%target%", target_l)
    if t_uid and t_uid != me.id:
        old, new = bond_add(cid, me.id, t_uid, 1, daily_cap=5)
        if bond_level(new) > bond_level(old):
            out += f"\n💞 Новый уровень отношений: {bond_label(new)}"
    await m.reply(out)


@router.message(Command("рп_нет"))
async def rp_off(m: types.Message):
    if m.chat.type == "private":
        return
    ensure_user(m.chat.id, m.from_user)
    set_field(m.chat.id, m.from_user.id, "rp_enabled", 0)
    await m.reply("🪽 РП выключено. Не трогайте.")


@router.message(Command("рп_да"))
async def rp_on(m: types.Message):
    if m.chat.type == "private":
        return
    ensure_user(m.chat.id, m.from_user)
    set_field(m.chat.id, m.from_user.id, "rp_enabled", 1)
    await m.reply("🐰 РП включено. Можете.")


@router.message(Command("whisper", "шёпот", "шепот"))
async def whisper(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not cmd.args:
        return
    r = await resolve(m, cmd.args)
    if not r:
        return
    tid, tname, text = r
    text = text.strip()
    if tid == m.from_user.id or tid == bot.id:
        return await m.reply("Некому шептать.")
    if not text:
        return await m.reply("Что шептать? «шёпот @ник текст» или ответом.")
    if len(text) > 190:
        return await m.reply("Максимум 190 символов.")
    if len(WHISPERS) > 500:
        WHISPERS.pop(next(iter(WHISPERS)))
    tok = secrets.token_hex(4)
    WHISPERS[tok] = (m.from_user.id, tid, text)
    try:
        await m.delete()
    except Exception:
        pass
    kb = InlineKeyboardBuilder()
    kb.button(text="🪽 Прочитать", callback_data=f"wh_{tok}")
    await m.answer(
        f"🪽 {mention(m.from_user.id, m.from_user.full_name)} шепчет {mention(tid, tname)}…",
        reply_markup=kb.as_markup(),
    )


@router.callback_query(F.data.startswith("wh_"))
async def whisper_cb(c: types.CallbackQuery):
    tok = c.data[3:]
    w = WHISPERS.get(tok)
    if not w:
        return await c.answer("Шёпот уже растаял.", show_alert=True)
    sender_id, target_id, text = w
    if c.from_user.id not in (sender_id, target_id):
        return await c.answer("Не подслушивай.", show_alert=True)
    await c.answer(text, show_alert=True)


@router.message(Command("репорт"))
async def report_reply(m: types.Message):
    if m.chat.type == "private" or not m.reply_to_message:
        return await m.reply("Ответом на сообщение.")
    t = m.reply_to_message.from_user
    await m.reply(
        f"🪽 Логосу птичка напела, что здесь правила нарушают. "
        f"{mention(m.from_user.id, m.from_user.full_name)} жалуется на {mention(t.id, t.full_name)}. Разберётесь?"
    )
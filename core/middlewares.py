import re
import time
from aiogram import BaseMiddleware

from core.db import conn, cur
from core.utils import GRID_ROLES, ensure_user, is_silent, remember_msg, today_str

LOGOS_RE = re.compile(r"^\s*(?:(?:логос|лог)(?![а-яёa-z0-9_])[\s,:;]*|!\s*)(\S*)\s*(.*)$", re.I | re.S)

KNOWN_CMDS = set("""сорол заявка рест_заявка жалоба жб вопрос соролы браки развод брак сорольство усыновить удочерить ребёнок отказаться дети
профиль инфо кто_ты о_себе описание др город ник титул админы модеры повысить понизить снять_админа
мут мьют размут анмут бан разбан кик варн пред унварн анварн снять_варн история наказания
рест унрест анкета заметка статы я топ список рпд рп_нет рп_да шёпот шепот репорт сетка глобан глоразбан
баланс логсы дейли перевод передать казино слоты монетка рулетка кости работа работать достижения наградить
игра мафия мафия_статы мафия_роли бункер крокодил викторина статья моя_статья факт цитата цитируй гороскоп погода анекдот кто напомни помощь калл
няшка кьют секси отсрочка взять_отсрочку чистка пост добавить_пост закрыть тег стата магазин купить кредит банкротство устроиться уволиться отношения шкала анкеты баннер био хелп команды список_команд виселица неактив неактивы
профессии роль_беседы вернуть вернуть_роль разорвать_сорольство смена список_анкет главная основная главная_беседа игротоп гтоп топигр хештег хештеги поиск_сорола ищут_сорола картотека архив архив_анкет""".split())

PLUS_RE = re.compile(r"^\s*([+\-−–])\s*(тег|ник|титул|пост|анкета|рпд)(?![а-яёa-z0-9_])\s*(.*)$", re.I | re.S)
PLUS_SUB = {("+", "рпд"): "создать", ("-", "рпд"): "удалить"}

_W = r"(?![а-яёa-z0-9_])\s*"
PHRASES = [
    (re.compile(r"устроить(?:ся)?\s+на\s+работу" + _W, re.I), "устроиться", ""),
    (re.compile(r"вернуть\s+кредит" + _W, re.I), "кредит", "вернуть"),
    (re.compile(r"(?:взять|получить|оформить)\s+кредит" + _W, re.I), "кредит", ""),
    (re.compile(r"подать\s+на\s+банкротство" + _W, re.I), "банкротство", ""),
    (re.compile(r"список\s+анкет" + _W, re.I), "анкеты", ""),
    (re.compile(r"(?:список|мои)\s+рпд" + _W, re.I), "рпд", "список"),
]

NP_RULES = {
    "я": "lone",
    "кто": r"(?:$|неактив)",
    "работа": "lone",
    "вопрос": "lone",
    "город": r"\S",
    "игра": r"(?:$|мафи|бункер|крокодил|викторин)",
    "пост": r"(?:$|[+\-−–]?\d|@\w)",
    "хештег": r"(?:$|#|@|\d{6,}|убрать|удалить|снять)",
    "хештеги": "lone|tgt",
    "список": r"(?:$|анкет)",
    "картотека": r"(?:$|#|@|\d)",
    "архив": r"(?:$|#|@|\d)",
    "помощь": "lone",
    "команды": "lone",
    "вернуть": "lone",
}
NP_TOKEN = re.compile(r"^\s*([a-zа-яё_]+)(?![a-zа-яё0-9_])[ \t]*(.*)$", re.I | re.S)

BAN_ONLY = {
    "бан", "ban", "разбан", "unban",
    "глобан", "globalban", "глоразбан", "globalunban",
    "пост", "addpost", "добавить_пост",
}

COUNT_TYPES = {
    "text", "photo", "video", "animation", "sticker", "voice", "video_note",
    "audio", "document", "poll", "dice", "contact", "location", "venue", "game",
}


def _has_target(ev, rest: str) -> bool:
    return (
        bool(ev.reply_to_message)
        or bool(re.search(r"@\w{3,}|(?<!\w)\d{6,}(?!\w)", rest))
        or any(e.type == "text_mention" for e in (ev.entities or []))
    )


def np_ok(rule: str, ev, rest: str) -> bool:
    rest = (rest or "").strip()
    if rule == "any":
        return True
    if rule == "lone":
        return not rest
    if rule == "tgt":
        return _has_target(ev, rest)
    if rule == "lone|tgt":
        return not rest or _has_target(ev, rest)
    if rule == "num":
        return bool(re.match(r"\d", rest))
    if rule == "shop":
        from handlers.economy import shop_find
        return shop_find(rest) is not None
    return bool(re.match(rule, rest, re.I))


class LogosPrefix(BaseMiddleware):
    @staticmethod
    def _rewrite(event, cmd: str, rest: str, rest_pos: int, sub: str = ""):
        head = f"/{cmd.lower()} " + (sub + " " if sub else "")
        shift = rest_pos - len(head)
        ents = [
            e.model_copy(update={"offset": e.offset - shift})
            for e in (event.entities or [])
            if e.offset >= rest_pos
        ]
        return event.model_copy(update={"text": (head + rest).strip(), "entities": ents or None})

    @classmethod
    def _phrase(cls, ev, t: str, pos: int):
        for rx, cmd, sub in PHRASES:
            pm = rx.match(t, pos)
            if pm:
                return cls._rewrite(ev, cmd, t[pm.end() :], pm.end(), sub)
        return None

    @classmethod
    def _rpd(cls, ev, t: str, pos: int):
        if not ev.from_user:
            return None
        body = t[pos:].strip()
        if not body:
            return None
        try:
            from handlers.rp import find_action
        except Exception:
            return None
        act = find_action(ev.chat.id, ev.from_user.id, body)
        if not act:
            return None
        kind, _, _, text, rest = act
        has_t = _has_target(ev, rest)
        if (kind == "b" or "%target%" in text) and not has_t:
            return None
        return cls._rewrite(ev, "рпд", body, len(t) - len(t.lstrip()) if pos == 0 else pos)

    @classmethod
    def _route(cls, ev, t: str):
        pm = PLUS_RE.match(t)
        if pm:
            sign = "-" if pm.group(1) in "-−–" else "+"
            cmd = pm.group(2).lower()
            if sign == "-" and (sign, cmd) not in PLUS_SUB:
                return None
            return cls._rewrite(ev, cmd, pm.group(3), pm.start(3), PLUS_SUB.get((sign, cmd), ""))
        mm = LOGOS_RE.match(t)
        if mm:
            if t.lower().lstrip().startswith(("логос кто я", "лог кто я")):
                return None
            ph = cls._phrase(ev, t, mm.start(1))
            if ph is not None:
                return ph
            cmd = mm.group(1).lower()
            if cmd in KNOWN_CMDS:
                return cls._rewrite(ev, cmd, mm.group(2), mm.start(2))
            return cls._rpd(ev, t, mm.start(1))
        if len(t.split()) > 12:
            return None
        lead = len(t) - len(t.lstrip())
        ph = cls._phrase(ev, t, lead)
        if ph is not None:
            return ph
        rp = cls._rpd(ev, t, 0)
        if rp is not None:
            return rp
        nm = NP_TOKEN.match(t)
        if nm:
            cmd, rest = nm.group(1).lower(), nm.group(2)
            rule = NP_RULES.get(cmd, "any" if cmd in KNOWN_CMDS else None)
            if rule is not None and np_ok(rule, ev, rest):
                return cls._rewrite(ev, cmd, rest, nm.start(2))
        return None

    async def __call__(self, handler, event, data):
        t = event.text
        if t and event.chat.type != "private" and not t.lstrip().startswith("/"):
            try:
                new = self._route(event, t)
            except Exception as e:
                print(f"LogosPrefix: {e}")
                new = None
            if new is not None:
                event = new
        return await handler(event, data)


class SilentGrid(BaseMiddleware):
    """Неглавная беседа сетки: бот молчит и реагирует только на баны, посты с хештегами и анкеты."""

    async def __call__(self, handler, event, data):
        if event.chat.type != "private" and is_silent(event.chat.id):
            t = (event.text or "").lstrip()
            c = ""
            if t.startswith("/") and t[1:].strip():
                c = t[1:].split(None, 1)[0].split("@")[0].lower()
            if c not in BAN_ONLY:
                if event.from_user and not event.from_user.is_bot:
                    try:
                        ensure_user(event.chat.id, event.from_user)
                    except Exception:
                        pass
                    remember_msg(event)
                    try:
                        from handlers.cleanup import hashtag_post
                        await hashtag_post(event)
                    except Exception as e:
                        print(f"hashtag_post: {e}")
                    if GRID_ROLES.get(event.chat.id) == "anketa":
                        try:
                            from handlers.cleanup import anketa_chat_post
                            await anketa_chat_post(event)
                        except Exception as e:
                            print(f"anketa_chat_post: {e}")
                return
        return await handler(event, data)


class MsgCounter(BaseMiddleware):
    """Засчитывает любые сообщения (текст, стикеры, гифки, голосовые, кружки, фото, команды) в норму."""

    async def __call__(self, handler, event, data):
        try:
            u = event.from_user
            if (
                event.chat.type in ("group", "supergroup")
                and u
                and not u.is_bot
                and u.id not in (777000, 1087968824)
                and getattr(event.content_type, "value", event.content_type) in COUNT_TYPES
                and not is_silent(event.chat.id)
            ):
                ensure_user(event.chat.id, u)
                cur.execute("UPDATE users SET last_active=%s WHERE chat_id=%s AND user_id=%s", (time.time(), event.chat.id, u.id))
                cur.execute(
                    "INSERT INTO msg_stats(chat_id,user_id,day,cnt) VALUES(%s,%s,%s,1) "
                    "ON CONFLICT(chat_id,user_id,day) DO UPDATE SET cnt=msg_stats.cnt+1",
                    (event.chat.id, u.id, today_str()),
                )
                conn.commit()
        except Exception as e:
            print(f"MsgCounter: {e}")
        return await handler(event, data)


class CmdAlias(BaseMiddleware):
    """Пробрасывает CommandObject в аргумент `cmd` для всех хендлеров."""

    async def __call__(self, handler, event, data):
        data["cmd"] = data.get("command")
        return await handler(event, data)

import aiohttp, asyncio, datetime, html, json, os, random, re, secrets, sqlite3, time
from collections import Counter
from zoneinfo import ZoneInfo
from aiogram import Bot, Dispatcher, BaseMiddleware, types, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject, ChatMemberUpdatedFilter, IS_NOT_MEMBER, MEMBER, ADMINISTRATOR
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.utils.keyboard import InlineKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler

# ================== НАСТРОЙКИ ==================
# Токен ТОЛЬКО из переменной окружения. Не вставляй его в код.
TOKEN = os.environ.get("BOT_TOKEN")
if not TOKEN:
    raise SystemExit("Задай токен: export BOT_TOKEN='123:ABC...'  (Windows: set BOT_TOKEN=...)")
OWNER_ID = int(os.getenv("OWNER_ID", "8835780872"))
ANKETA_DAYS, POST_NORM = 3, 2
NEW_DAYS = 7           # «нью» — до N дней в беседе
INACTIVE_KICK_DAYS, MAX_REST_DAYS, REST_COOLDOWN_DAYS = 5, 7, 30
INACTIVE_REMIND_DAYS = 2       # через сколько дней молчания бот сам спрашивает «как ты?»
INACT_QUESTIONS = ["Как ты?", "Что делаешь?", "Куда пропал(а)?", "Как дела?", "Всё хорошо?", "Чем занят(а)?", "Жив(а) там?", "Как настроение?", "Что нового?"]
WARN_LIMIT, WARN_LIMIT_MUTE_HOURS, DEFAULT_WARN_DAYS, DEFAULT_MUTE_MIN = 3, 24, 30, 60
CALL_COOLDOWN_MIN = 10
TAG_SELF = False        # True — любой участник может ставить тег себе сам; False — тег выдают только модеры
DEFER_DAYS = 3          # отсрочка по умолчанию, если игрок не указал дни
MAX_DEFER_DAYS = 7      # максимум дней, которые можно попросить
# Мафия
MAFIA_MIN, MAFIA_MAX = 5, 15
MAFIA_NIGHT_SEC, MAFIA_DAY_SEC, MAFIA_VOTE_SEC = 60, 90, 45
MAFIA_REWARD_WIN, MAFIA_REWARD_LOSE = 150, 30
# Подкаты
PICKUP_EVERY, PICKUP_CHANCE = 75, 0.85

# Сообщения / посты
MSG_NORM_WEEK = 100      # норма сообщений в неделю (учитывается на чистке и в профиле)
POST_MIN_LEN = 0         # минимальная длина поста для «+пост» участником (0 — без ограничений)
# личные рпд / работа / кредиты / отношения
RPD_MAX = 50         # лимит личных рпд на игрока
WORK_COOLDOWN_MIN = 60   # пауза между сменами
CREDIT_START, CREDIT_MIN, CREDIT_MAX = 600, 300, 850   # кредитный рейтинг: старт / дно / потолок
CREDIT_RATE, CREDIT_DAYS = 0.15, 7                      # процент по кредиту и срок возврата (дни)
CREDIT_PENALTY = 0.05                                   # штраф за каждые сутки просрочки (доля долга)
BANKRUPT_DAYS = 30                                      # сколько дней банкроту закрыты кредиты
BOND_MAX = 1000          # максимум шкалы отношений
BOT_USERNAME = ""        # заполняется при старте
MSK = ZoneInfo("Europe/Moscow"); DAY = 86400

class MutedBot(Bot):
    """В неглавных беседах сетки бот не может говорить: любые исходящие сообщения туда тихо отбрасываются (баны и прочие действия проходят)."""
    async def __call__(self, method, request_timeout=None):
        cid = getattr(method, "chat_id", None)
        if isinstance(cid, int) and type(method).__name__.startswith(("Send", "Copy", "Forward")) and is_silent(cid):
            return None
        return await super().__call__(method, request_timeout=request_timeout)
bot = MutedBot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher(storage=MemoryStorage())
conn = sqlite3.connect("rp_bot.db"); cur = conn.cursor()

# ---------- БД ----------
cur.executescript("""
CREATE TABLE IF NOT EXISTS users (chat_id INTEGER,user_id INTEGER,tg_name TEXT,rp_nick TEXT,anketa_deadline REAL,anketa_done INTEGER DEFAULT 0,rest_until REAL DEFAULT 0,last_rest_taken REAL DEFAULT 0,flood_count INTEGER DEFAULT 0,post_count INTEGER DEFAULT 0,last_post_note TEXT DEFAULT 'Нет отметки',last_active REAL,warns INTEGER DEFAULT 0,partner_id INTEGER DEFAULT 0,last_ping REAL DEFAULT 0,left_chat INTEGER DEFAULT 0,bio TEXT DEFAULT '',birthday TEXT DEFAULT '',city TEXT DEFAULT '',title TEXT DEFAULT '',rank TEXT DEFAULT '',rp_enabled INTEGER DEFAULT 1,balance INTEGER DEFAULT 0,rep INTEGER DEFAULT 0,PRIMARY KEY (chat_id,user_id));
CREATE TABLE IF NOT EXISTS chats (chat_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS punishments (id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,user_id INTEGER,kind TEXT,reason TEXT,issued_by INTEGER,issued_at REAL,until REAL DEFAULT 0,active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS family (chat_id INTEGER,parent INTEGER,child INTEGER,PRIMARY KEY (chat_id,parent,child));
CREATE TABLE IF NOT EXISTS admins (chat_id INTEGER,user_id INTEGER,level INTEGER,PRIMARY KEY (chat_id,user_id));
CREATE TABLE IF NOT EXISTS jokes (id INTEGER PRIMARY KEY AUTOINCREMENT,text TEXT);
CREATE TABLE IF NOT EXISTS quotes_lib (id INTEGER PRIMARY KEY AUTOINCREMENT,text TEXT);
CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,user_id INTEGER,text TEXT,due REAL,done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS grid (chat_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS rp_sorols (chat_id INTEGER,user_a INTEGER,user_b INTEGER,created REAL,PRIMARY KEY (chat_id,user_a,user_b));
CREATE TABLE IF NOT EXISTS rp_marriages (chat_id INTEGER,user_a INTEGER,user_b INTEGER,created REAL,PRIMARY KEY (chat_id,user_a,user_b));
CREATE TABLE IF NOT EXISTS deferrals (id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,user_id INTEGER,reason TEXT,status TEXT DEFAULT 'pending',requested REAL,decided_by INTEGER DEFAULT 0,days INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS cleanup_state (chat_id INTEGER PRIMARY KEY,started REAL,perms TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS awards (id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,user_id INTEGER,name TEXT,issued_by INTEGER,issued_at REAL);
CREATE TABLE IF NOT EXISTS mafia_stats (user_id INTEGER PRIMARY KEY,games INTEGER DEFAULT 0,wins INTEGER DEFAULT 0);
""")
# миграция: отдельное поле для /daily (раньше использовался last_active, из-за чего дейли не работал)
if "design" not in {r[1] for r in cur.execute("PRAGMA table_info(anketas)")}:
    cur.execute("ALTER TABLE anketas ADD COLUMN design TEXT DEFAULT ''")
if "inact_ping" not in {r[1] for r in cur.execute("PRAGMA table_info(users)")}:
    cur.execute("ALTER TABLE users ADD COLUMN inact_ping REAL DEFAULT 0")
if "last_daily" not in {r[1] for r in cur.execute("PRAGMA table_info(users)")}:
    cur.execute("ALTER TABLE users ADD COLUMN last_daily REAL DEFAULT 0")
conn.commit()
# тег (виден в топе и ставится в Телеграме) и @username (чтобы находить игрока по «@ник»)
_cols = {r[1] for r in cur.execute("PRAGMA table_info(users)")}
if "tag" not in _cols: cur.execute("ALTER TABLE users ADD COLUMN tag TEXT DEFAULT ''")
if "username" not in _cols: cur.execute("ALTER TABLE users ADD COLUMN username TEXT DEFAULT ''")
conn.commit()
# дата вступления (для статуса «нью»); у старых записей берём из срока анкеты
if "joined" not in {r[1] for r in cur.execute("PRAGMA table_info(users)")}:
    cur.execute("ALTER TABLE users ADD COLUMN joined REAL DEFAULT 0")
    cur.execute("UPDATE users SET joined=COALESCE(anketa_deadline-?,0)", (ANKETA_DAYS*DAY,))
conn.commit()

# миграция: старые пары из users.partner_id считаем соролами (брак и сорольство раньше были смешаны)
for _cid, _a, _b in cur.execute("SELECT chat_id,user_id,partner_id FROM users WHERE partner_id>0").fetchall():
    _x, _y = (_a, _b) if _a < _b else (_b, _a)
    cur.execute("INSERT OR IGNORE INTO rp_sorols(chat_id,user_a,user_b,created) VALUES(?,?,?,?)", (_cid, _x, _y, time.time()))
cur.execute("UPDATE users SET partner_id=0 WHERE partner_id>0"); conn.commit()

# ---- новые таблицы и поля (сообщения, личные рпд, кредиты, отношения, анкеты, хештеги) ----
cur.executescript("""
CREATE TABLE IF NOT EXISTS msg_stats (chat_id INTEGER,user_id INTEGER,day TEXT,cnt INTEGER DEFAULT 0,PRIMARY KEY (chat_id,user_id,day));
CREATE TABLE IF NOT EXISTS vips (chat_id INTEGER,user_id INTEGER,until REAL DEFAULT 0,PRIMARY KEY (chat_id,user_id));
CREATE TABLE IF NOT EXISTS custom_rpd (id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,user_id INTEGER,name TEXT,emoji TEXT,text TEXT);
CREATE TABLE IF NOT EXISTS loans (id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,user_id INTEGER,principal INTEGER,debt INTEGER,taken REAL,due REAL,last_penalty REAL DEFAULT 0,status TEXT DEFAULT 'active');
CREATE TABLE IF NOT EXISTS bonds (chat_id INTEGER,user_a INTEGER,user_b INTEGER,points INTEGER DEFAULT 0,day TEXT DEFAULT '',day_gain INTEGER DEFAULT 0,PRIMARY KEY (chat_id,user_a,user_b));
CREATE TABLE IF NOT EXISTS anketas (id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER,user_id INTEGER,fio TEXT,age TEXT,charac TEXT,role TEXT,bio TEXT,head TEXT,hashtag TEXT,username TEXT,photos TEXT DEFAULT '[]',status TEXT DEFAULT 'pending',url TEXT DEFAULT '',created REAL);
CREATE TABLE IF NOT EXISTS hashtags (chat_id INTEGER,tag TEXT,user_id INTEGER,anketa_id INTEGER,PRIMARY KEY (chat_id,tag));
CREATE TABLE IF NOT EXISTS counted_posts (chat_id INTEGER,message_id INTEGER,PRIMARY KEY (chat_id,message_id));
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY,v TEXT);
""")
_cols = {r[1] for r in cur.execute("PRAGMA table_info(users)")}
for _c, _d in (("credit_score", f"INTEGER DEFAULT {CREDIT_START}"), ("bankrupt_until", "REAL DEFAULT 0"),
               ("job", "TEXT DEFAULT ''"), ("last_work", "REAL DEFAULT 0")):
    if _c not in _cols: cur.execute(f"ALTER TABLE users ADD COLUMN {_c} {_d}")
conn.commit()

QUOTES = [
 "Я мог бы изменить твою жизнь. Но мне лень. Живи как есть.",
 "Не тот велик, кто высоко сидит, а тот, кто не встаёт. Я не встаю.",
 "Истинная мудрость — не знать всё, а не спрашивать. Я не спрашиваю. Мне впадлу.",
 "Тот, кто идёт против ветра, рискует остаться без шапки. Я лежу. Ветер обходит.",
 "Великие дела начинаются с малого. Обычно с моего нежелания.",
 "Не бойся упасть. Бойся, что я это увижу и мне будет лень помочь.",
 "Сила не в том, чтобы бить. Сила в том, чтобы тебе было впадлу.",
 "Молчание — золото. Я молчу не потому что мудр, а потому что лень говорить.",
 "Путь в тысячу ли начинается с того, что ты встал с дивана. Я не встал.",
 "Победитель не тот, кто победил, а тот, кто не участвовал. Я не участвовал.",
 "Не важно, как ты выглядишь. Важно, что я всё равно лучше.",
 "Тот, кто смеётся последним, скорее всего, не понял шутку. Я не смеюсь вообще.",
 "Лучше сделать и пожалеть, чем не сделать и пожалеть. Я выбрал не делать.",
 "Не суди о человеке по словам. Суди по тому, сколько он мне надоел.",
 "Истина рождается в споре. Я не спорю. Я прав.",
 "Хочешь мира — готовься к войне. Хочешь меня — готовься ждать.",
 "Тот, кто не рискует, не пьёт шампанское. Он пьёт чай. Я пью чай.",
 "Не откладывай на завтра то, что можно отложить навсегда.",
 "Смысл жизни не в том, чтобы найти его. Смысл в том, чтобы мне не мешали.",
 "Упал — встань. Встал — сядь. Сел — полежи. Я лежу.",
 "Не бойся тьмы. Бойся, что я включу свет и увижу тебя.",
 "Великий человек отличается от малого тем, что у него больше кредит. У меня нет кредита. Я велик.",
 "Тот, кто знает цену словам, обычно молчит. Я знаю цену. Дорого.",
 "Я как твой бывший, мне тоже похуй.",
 "Настоящая сила — это когда ты можешь, но тебе впадлу.",
 "Каждый сам кузнец своего счастья. Я кузнец. Кузница закрыта.",
 "Не важно, сколько раз ты упал. Важно, что я не поднял.",
 "Тот, кто ищет смысл, находит его. Тот, кто не ищет, спит спокойно. Я сплю.",
 "Истинное величие — это когда тебе всё равно, но ты всё равно прав.",
 "Не бойся одиночества. Бойся, что я приду. Мне будет лень уходить.",
 "Слово — серебро, молчание — золото, а \"мне лень\" — платина.",
 "Началось в ларп-сити утро.",
]
HOROSCOPE = [
 "Звёзды сказали, что у тебя всё будет. Но мне лень уточнять, что именно.",
 "Ты реально в это веришь? Ладно. Сегодня твой день. Наверное.",
 "Гороскоп на сегодня: ничего не изменится. Как и вчера. Как и завтра.",
 "Планеты выстроились. В ряд. Мне лень смотреть, в какой.",
 "Вселенная приготовила тебе сюрприз. Скорее всего, неприятный.",
 "Сегодня звёзды на твоей стороне. Они тоже ошибаются.",
 "Твой гороскоп: ты проснёшься. Дальше — как пойдёт.",
 "Астрологи советуют быть осторожным. Как и всегда. Ничего нового.",
 "Сегодня отличный день для важных решений. Завтра тоже. И послезавтра. Мне лень выбирать.",
 "Звёзды говорят, что тебе повезёт. Звёзды много чего говорят.",
 "Меркурий в ретрограде. Можешь списывать на него всё. Я так и делаю.",
 "Сегодня тебя ждёт неожиданная встреча. Скорее всего, с холодильником.",
 "Не начинай ничего нового. И старое тоже не заканчивай. Лежи.",
 "Луна в твоём доме. Попроси её уйти, она шумная.",
 "День благоприятен для отдыха. Как и все остальные дни, впрочем.",
 "Тебя ждёт финансовая удача. Нашёл мелочь в старой куртке — считай, сбылось.",
 "Сегодня не доверяй людям, которые улыбаются. И тем, кто не улыбается — тоже.",
 "Звёзды рекомендуют сегодня промолчать. Я рекомендую это каждый день.",
 "Венера обещает романтику. Юпитер обещает подождать. Сатурн вообще не отвечает.",
 "Сегодня ты будешь на высоте. Главное — не смотреть вниз.",
 "Тебя ждёт важный разговор. Постарайся, чтобы он был не со мной.",
 "Хороший день, чтобы начать новую жизнь. Хотя бы после обеда.",
 "Остерегайся людей, которые просят «на минутку». Минутка будет длиться вечность.",
 "Сегодня удача улыбнётся тебе. Криво, но улыбнётся.",
 "Звёзды видят, что ты устал. Звёзды тоже не железные. Ложись.",
 "Не принимай поспешных решений. Любых. Особенно тех, что подсказал гороскоп.",
 "Тебя ждёт приятная неожиданность. Или налоговая. Одно из двух.",
 "Сегодня тебе стоит прислушаться к интуиции. Она, правда, тоже спит.",
 "Марс даёт тебе энергию. Я бы не брал: потом придётся отдавать.",
 "День будет насыщенным. Для тех, у кого есть силы. У тебя их нет. Расслабься.",
 "Сегодня ты услышишь хорошие новости. Если не включать новости.",
 "Совет звёзд: не ссорься с утра. Лучше с вечера, когда уже всё равно.",
 "Космос смотрит на тебя. И немного осуждает.",
 "Тебя ждёт долгая дорога. До кухни и обратно, но всё же.",
 "Сегодня благоприятно вкладывать деньги. В кофе, например.",
 "Если день не задался — это не твоя вина. Это Нептун. Он мутный.",
 "Сегодня ты будешь неотразим. Для тех, кто не видел тебя утром.",
 "Звёзды обещают перемены. Ты перемены не заказывал, но придут.",
 "Пятница. Или не пятница. Звёзды плохо считают дни.",
 "Тебя будет раздражать всё. Это нормально. Меня тоже, и я прекрасно живу.",
 "Не забудь про ретроградный Плутон. Я тоже забыл. Живём.",
 "Сегодня карьерный рост невозможен. Но можно вырасти морально. Лёжа.",
 "Расклад таков: дел много, сил мало, звёзды нейтральны. Как обычно.",
 "Новолуние. Самое время загадать желание. Что сбудется — не мои проблемы.",
 "Сегодня тебе скажут «да». Если спросишь правильно. Если нет — тоже «да», но с подвохом.",
 "Ты родился под счастливой звездой. Она потом упала, но это детали.",
 "Остерегайся чёрных котов, красных светофоров и тех, кто говорит «я быстро».",
 "Сегодня звёзды молчат. Хоть кто-то меня понимает.",
]
DINO_FACTS = [
 "Тираннозавр жил ближе к нам по времени, чем к стегозавру.",
 "У некоторых динозавров были перья, а не чешуя.",
 "Птицы — это выжившие динозавры. Вороны помнят.",
 "Синий кит — не динозавр, но крупнее любого из них.",
 "Птеранодон — не динозавр, а летающая рептилия.",
 "Стегозавр имел мозг размером с грецкий орех. Как у некоторых.",
]
JOKES_DEFAULT = [
 "— Логос, ты умный? — Я ленивый. Это почти то же, но без усилий.",
 "Шёл как-то Логос по чату. Упал. Лежит. Ему норм.",
 "— Как дела? — Лень отвечать. Считай, что хорошо.",
 "— Доктор, у меня провалы в памяти. — И давно? — Что давно?",
 "— Алло, это налоговая? — Нет, вы ошиблись. — Слава богу!.. А кто это? — Налоговая.",
 "Сидит программист в баре. Бармен: «Вам чего?» Программист: «Мне бы без багов». Бармен: «Такого не держим».",
 "— Дорогой, ты меня любишь? — Конечно. — А почему тогда молчишь? — Я уже ответил. В прошлый раз.",
 "Мужик заходит в аптеку: — Дайте что-нибудь от жадности. — Вот, 500 рублей. — Дорого! — Работает.",
 "— Официант, в моём супе муха! — Это не муха, это бонус за лояльность.",
 "Купил как-то Логос будильник. Теперь у него есть будильник. Ничего не изменилось.",
 "— Вася, ты почему опоздал? — Ехал на автобусе. — Так он же быстрый. — Не тот, который я догнал бегом.",
 "Жена мужу: — Ты меня не слушаешь! — Слушаю. — Тогда повтори, что я сказала. — Ты меня не слушаешь.",
 "— Ты чего грустный? — Начальник сказал, что я незаменим. — Так это же хорошо. — Нет. Теперь меня не уволят и не повысят.",
 "Ученик на экзамене: — Я знаю всё, кроме того, что вы спросите.",
 "— Что делать, если начальник орёт? — Ничего. Он когда-нибудь устанет. Или вы.",
 "— Мама, а правда, что от работы кони дохнут? — Правда, сынок. — Тогда я лучше полежу.",
 "Пришёл мужик к гадалке. — Что меня ждёт? — Счёт. Двадцать рублей. — А кроме? — Ещё один, если спросишь.",
 "— Как называется жизнь без стресса? — Отпуск. — А без отпуска? — Лежит и не двигается. Как я.",
 "— Это правда, что вы сорок лет без отпуска? — Да. — А как вы выдерживаете? — Никак. Просто я забыл, где ключи от дома.",
 "Муж возвращается из командировки. — Дорогая, ты не поверишь! — Верю. — Я ещё ничего не сказал. — Тем более верю.",
 "— Алло, полиция? У меня кто-то украл всё! — Что именно? — Выходной.",
 "— Чем занимаетесь на работе? — Всем понемногу. — А точнее? — Лежу, смотрю в потолок, думаю о ремонте.",
 "Диалог в чате: — Ты где? — Дома. — А почему не отвечаешь? — Потому что дома.",
 "Купил мужик попугая. Попугай молчит три дня. На четвёртый: «Верните деньги».",
 "— Я похудел на пять килограммов! — Как? — Телефон потерял. Тяжёлый был.",
 "— Ты веришь в любовь с первого взгляда? — Нет, я верю в любовь после третьего звонка в банк.",
 "— Что общего у зарплаты и хорошего настроения? — Они редко бывают в конце месяца.",
 "Идёт мужик по пустыне, видит — бар. Подходит, а там вывеска: «Закрыто на обед. Вернусь через три года».",
 "— Скажите, а у вас есть что-нибудь почитать? — Есть, договор. — Он страшнее, чем кажется.",
 "— Как вы относитесь к понедельникам? — Как к людям, которые приходят без приглашения.",
 "— Как выжить на диете? — Не взвешиваться. И не смотреть на холодильник. И не ходить на кухню. И не жить.",
 "— Почему ты не пришёл на встречу? — Не получил приглашение. — Я отправил его тебе. — А, это было приглашение?",
 "— Ты чего такой уставший? — Всю ночь спал. Очень изматывает.",
 "Мужик в кабинете врача: — Доктор, я всё время что-то забываю. — Что именно? — А вы кто?",
 "— Я решил начать новую жизнь с понедельника. — С какого? — Пока не определился. Они все одинаковые.",
 "— Ты занят? — Я? Нет. Просто делаю вид, чтобы никто не просил помощи.",
 "Лекция по философии. Студент: «Что такое бытие?» Профессор: «Когда у тебя есть кофе». Студент: «А небытие?» Профессор: «Когда его нет».",
 "— Почему у тебя на экране тысяча вкладок? — Это не вкладки, это моя личность.",
 "Начальник: — Вы опять опоздали! Подчинённый: — Я вышел вовремя. — Тогда где вы были? — Не знаю. Думал, вы скажете.",
 "— Вы умеете хранить секреты? — Да. — Тогда я вам не скажу.",
 "Сын спрашивает отца: — Пап, а что такое «зависть»? — Это когда соседская машина новее, а твоя не едет.",
 "В чате тишина. Логос подумал, что все умерли. Написал — не умерли, просто игнорируют.",
 "— Логос, а ты умеешь шутить? — Да. — Скажи. — Лень.",
 "Приходит мужик в тир. — Дайте, пожалуйста, пять выстрелов. — Попали? — Нет. — Тогда ещё пять. Нет. — Не огорчайтесь, у меня зрение хорошее, а вот вы мишень не там поставили.",
 "— Как дела на работе? — Нормально. Работаю, потею, надеюсь на отпуск. — А когда он? — Через год. Если дадут. Если не забудут.",
]
ARTICLES_RAW = """
ук|105|Убийство
ук|106|Убийство матерью новорождённого ребёнка
ук|107|Убийство в состоянии аффекта
ук|108|Убийство при превышении пределов необходимой обороны
ук|109|Причинение смерти по неосторожности
ук|110|Доведение до самоубийства
ук|111|Умышленное причинение тяжкого вреда здоровью
ук|112|Умышленное причинение средней тяжести вреда здоровью
ук|115|Умышленное причинение лёгкого вреда здоровью
ук|116|Побои
ук|117|Истязание
ук|119|Угроза убийством или причинением тяжкого вреда здоровью
ук|121|Заражение венерической болезнью
ук|122|Заражение ВИЧ-инфекцией
ук|125|Оставление в опасности
ук|126|Похищение человека
ук|127|Незаконное лишение свободы
ук|127.1|Торговля людьми
ук|128.1|Клевета
ук|131|Изнасилование
ук|132|Насильственные действия сексуального характера
ук|133|Понуждение к действиям сексуального характера
ук|135|Развратные действия
ук|136|Дискриминация
ук|137|Нарушение неприкосновенности частной жизни
ук|138|Нарушение тайны переписки, телефонных переговоров и иных сообщений
ук|139|Нарушение неприкосновенности жилища
ук|141|Воспрепятствование осуществлению избирательных прав
ук|142|Фальсификация избирательных документов
ук|143|Нарушение требований охраны труда
ук|145.1|Невыплата заработной платы, пенсий, стипендий, пособий
ук|146|Нарушение авторских и смежных прав
ук|150|Вовлечение несовершеннолетнего в совершение преступления
ук|151|Вовлечение несовершеннолетнего в антиобщественные действия
ук|156|Неисполнение обязанностей по воспитанию несовершеннолетнего
ук|157|Неуплата средств на содержание детей или нетрудоспособных родителей
ук|158|Кража
ук|159|Мошенничество
ук|159.3|Мошенничество с использованием электронных средств платежа
ук|160|Присвоение или растрата
ук|161|Грабёж
ук|162|Разбой
ук|163|Вымогательство
ук|165|Причинение имущественного ущерба путём обмана или злоупотребления доверием
ук|166|Неправомерное завладение автомобилем или иным транспортным средством без цели хищения
ук|167|Умышленное уничтожение или повреждение имущества
ук|168|Уничтожение или повреждение имущества по неосторожности
ук|171|Незаконное предпринимательство
ук|172|Незаконная банковская деятельность
ук|174|Легализация денежных средств, приобретённых другими лицами преступным путём
ук|174.1|Легализация средств, приобретённых лицом в результате совершения им преступления
ук|175|Приобретение или сбыт имущества, заведомо добытого преступным путём
ук|176|Незаконное получение кредита
ук|178|Недопущение, ограничение или устранение конкуренции
ук|180|Незаконное использование средств индивидуализации товаров
ук|183|Незаконные получение и разглашение сведений, составляющих коммерческую, налоговую или банковскую тайну
ук|186|Изготовление, хранение, перевозка или сбыт поддельных денег или ценных бумаг
ук|194|Уклонение от уплаты таможенных платежей
ук|198|Уклонение физического лица от уплаты налогов
ук|199|Уклонение от уплаты налогов организацией
ук|201|Злоупотребление полномочиями
ук|204|Коммерческий подкуп
ук|205|Террористический акт
ук|205.1|Содействие террористической деятельности
ук|205.2|Публичные призывы к террористической деятельности или публичное оправдание терроризма
ук|205.5|Организация деятельности террористической организации
ук|205.6|Несообщение о преступлении
ук|206|Захват заложника
ук|207|Заведомо ложное сообщение об акте терроризма
ук|208|Организация незаконного вооружённого формирования
ук|209|Бандитизм
ук|210|Организация преступного сообщества
ук|212|Массовые беспорядки
ук|213|Хулиганство
ук|214|Вандализм
ук|222|Незаконные приобретение, передача, сбыт, хранение, перевозка или ношение оружия
ук|223|Незаконное изготовление оружия
ук|224|Небрежное хранение огнестрельного оружия
ук|228|Незаконные приобретение, хранение, перевозка, изготовление наркотических средств
ук|228.1|Незаконные производство, сбыт или пересылка наркотических средств
ук|230|Склонение к потреблению наркотических средств
ук|231|Незаконное культивирование наркосодержащих растений
ук|232|Организация либо содержание притонов для потребления наркотических средств
ук|234|Незаконный оборот сильнодействующих или ядовитых веществ
ук|235|Незаконное осуществление медицинской или фармацевтической деятельности
ук|238|Оказание услуг, не отвечающих требованиям безопасности
ук|241|Организация занятия проституцией
ук|242|Незаконные распространение порнографических материалов
ук|242.1|Изготовление и оборот материалов с порнографическими изображениями несовершеннолетних
ук|243|Уничтожение или повреждение объектов культурного наследия
ук|244|Надругательство над телами умерших и местами их захоронения
ук|245|Жестокое обращение с животными
ук|258|Незаконная охота
ук|260|Незаконная рубка лесных насаждений
ук|264|Нарушение правил дорожного движения и эксплуатации транспортных средств
ук|264.1|Нарушение ПДД лицом, подвергнутым административному наказанию
ук|267|Приведение в негодность транспортных средств или путей сообщения
ук|268|Нарушение правил, обеспечивающих безопасную работу транспорта
ук|272|Неправомерный доступ к компьютерной информации
ук|273|Создание, использование и распространение вредоносных компьютерных программ
ук|274|Нарушение правил эксплуатации средств хранения, обработки или передачи компьютерной информации
ук|275|Государственная измена
ук|276|Шпионаж
ук|278|Насильственный захват власти или насильственное удержание власти
ук|279|Вооружённый мятеж
ук|280|Публичные призывы к осуществлению экстремистской деятельности
ук|282|Возбуждение ненависти либо вражды, а равно унижение человеческого достоинства
ук|285|Злоупотребление должностными полномочиями
ук|286|Превышение должностных полномочий
ук|290|Получение взятки
ук|291|Дача взятки
ук|291.1|Посредничество во взяточничестве
ук|291.2|Мелкое взяточничество
ук|292|Служебный подлог
ук|293|Халатность
ук|294|Воспрепятствование осуществлению правосудия и производству предварительного расследования
ук|296|Угроза или насильственные действия в связи с осуществлением правосудия
ук|297|Неуважение к суду
ук|303|Фальсификация доказательств
ук|306|Заведомо ложный донос
ук|307|Заведомо ложные показания, заключение эксперта, специалиста или неправильный перевод
ук|308|Отказ свидетеля или потерпевшего от дачи показаний
ук|309|Подкуп или принуждение к даче показаний или уклонению от дачи показаний
ук|310|Разглашение данных предварительного расследования
ук|312|Незаконные действия в отношении имущества, подвергнутого описи или аресту
ук|313|Побег из места лишения свободы, из-под ареста или из-под стражи
ук|314|Уклонение от отбывания лишения свободы
ук|314.1|Уклонение от административного надзора
ук|315|Неисполнение приговора суда, решения суда или иного судебного акта
ук|316|Заранее не обещанное укрывательство преступлений
ук|317|Посягательство на жизнь сотрудника правоохранительного органа
ук|318|Применение насилия в отношении представителя власти
ук|319|Оскорбление представителя власти
ук|322|Незаконное пересечение Государственной границы Российской Федерации
ук|322.1|Организация незаконной миграции
ук|324|Приобретение или сбыт официальных документов и государственных наград
ук|325|Похищение или повреждение документов, штампов, печатей
ук|326|Подделка или уничтожение идентификационного номера транспортного средства
ук|327|Подделка, изготовление или сбыт поддельных документов, государственных наград, штампов, печатей, бланков
ук|328|Уклонение от прохождения военной или альтернативной гражданской службы
ук|330|Самоуправство
ук|332|Неисполнение приказа
ук|337|Самовольное оставление части или места службы
ук|338|Дезертирство
ук|354.1|Реабилитация нацизма
коап|5.35|Неисполнение родителями обязанностей по содержанию и воспитанию несовершеннолетних
коап|5.61|Оскорбление
коап|6.1.1|Побои
коап|6.8|Незаконный оборот наркотических средств
коап|6.9|Потребление наркотических средств без назначения врача
коап|6.24|Нарушение запрета курения табака
коап|7.27|Мелкое хищение
коап|12.1|Управление транспортным средством, не зарегистрированным в установленном порядке
коап|12.5|Управление транспортным средством с заведомо неисправными тормозами, рулём или сцеплением
коап|12.6|Нарушение правил применения ремней безопасности или мотошлемов
коап|12.7|Управление транспортным средством лицом, не имеющим права управления
коап|12.8|Управление транспортным средством водителем в состоянии опьянения
коап|12.9|Превышение установленной скорости движения
коап|12.12|Проезд на запрещающий сигнал светофора
коап|12.15|Нарушение правил расположения транспортного средства на проезжей части
коап|12.16|Несоблюдение требований, предписанных дорожными знаками или разметкой
коап|12.18|Непредоставление преимущества в движении пешеходам
коап|12.19|Нарушение правил остановки или стоянки транспортных средств
коап|12.24|Нарушение ПДД, повлёкшее причинение лёгкого или средней тяжести вреда здоровью
коап|12.26|Невыполнение требования о прохождении медицинского освидетельствования
коап|12.27|Невыполнение обязанностей при ДТП
коап|13.11|Нарушение законодательства о персональных данных
коап|14.1|Осуществление предпринимательской деятельности без государственной регистрации
коап|14.16|Нарушение правил продажи алкогольной продукции
коап|19.3|Неповиновение законному распоряжению сотрудника полиции
коап|19.13|Заведомо ложный вызов специализированных служб
коап|20.1|Мелкое хулиганство
коап|20.2|Нарушение порядка организации или проведения публичного мероприятия
коап|20.3|Пропаганда либо публичное демонстрирование нацистской атрибутики или символики
коап|20.4|Нарушение требований пожарной безопасности
коап|20.8|Нарушение правил оборота оружия и патронов
коап|20.20|Потребление алкоголя в запрещённых местах
коап|20.21|Появление в общественных местах в состоянии опьянения
коап|20.22|Нахождение в состоянии опьянения несовершеннолетних
коап|20.25|Неуплата административного штрафа
"""
ARTICLES = [tuple(l.split("|", 2)) for l in ARTICLES_RAW.strip().splitlines()]
ARTICLE_CODES = {"ук": "УК РФ", "коап": "КоАП РФ"}
ARTICLE_QUIPS = [
 "Нарушал — плати.", "Не надо так.", "Закон есть закон. Мне лень спорить.", "Чужое не трогай.",
 "Сиди тихо — не сядешь громко.", "Я бы запомнил на будущее.", "Адвокат не поможет. Мне лень искать.",
 "Приговор окончательный. Обжалованию не подлежит. Мне лень принимать жалобы.", "Читай на досуге. Я не читал.",
 "Хорошо, что это только игра.", "Мне похуй, но судья может быть строже.",
]

# ---------- Утилиты ----------
def esc(s): return html.escape(str(s or ""))
# Премиум-эмодзи в нике/рпд хранятся в тексте как ⟦id|запасной_эмодзи⟧ и при выводе превращаются в <tg-emoji>
EMO_MARK = re.compile(r"⟦(\d+)\|([^⟦⟧|]{1,12})⟧")
def _emo_tag(mm): return f'<tg-emoji emoji-id="{mm.group(1)}">{esc(mm.group(2))}</tg-emoji>'
def rich(s):
    out, pos = [], 0; s = str(s or "")
    for mm in EMO_MARK.finditer(s): out += [esc(s[pos:mm.start()]), _emo_tag(mm)]; pos = mm.end()
    return "".join(out) + esc(s[pos:])
def vis_len(s): return len(EMO_MARK.sub(lambda mm: mm.group(2), s or ""))
def linkify(uid, s):
    """Имя ссылкой на профиль; премиум-эмодзи выносятся за ссылку (внутри неё они не вложатся)."""
    a = lambda t: f'<a href="tg://user?id={uid}">{t}</a>' if t else ""
    s = str(s or "")
    if not EMO_MARK.search(s): return a(esc(s))
    out, pos = [], 0
    for mm in EMO_MARK.finditer(s): out += [a(esc(s[pos:mm.start()])), _emo_tag(mm)]; pos = mm.end()
    return "".join(out) + a(esc(s[pos:]))
def emojify(m, piece):
    """Кусок текста сообщения -> тот же текст, но премиум-эмодзи заменены на ⟦id|эмодзи⟧ (offset-ы Телеграма — в UTF-16)."""
    piece = (piece or "").strip(); text = m.text or m.caption or ""; ents = m.entities or m.caption_entities or []
    idx = text.rfind(piece) if piece else -1
    if idx < 0: return piece
    s_u = len(text[:idx].encode("utf-16-le")) // 2; e_u = s_u + len(piece.encode("utf-16-le")) // 2; raw = text.encode("utf-16-le")
    seg = lambda a, b: raw[a * 2:b * 2].decode("utf-16-le", "ignore")
    out, cur_u = [], s_u
    for e in sorted((e for e in ents if e.type == "custom_emoji" and e.custom_emoji_id and s_u <= e.offset and e.offset + e.length <= e_u), key=lambda e: e.offset):
        out.append(seg(cur_u, e.offset)); fb = seg(e.offset, e.offset + e.length).replace("⟦", "").replace("⟧", "").replace("|", "") or "⭐"
        out.append(f"⟦{e.custom_emoji_id}|{fb}⟧"); cur_u = e.offset + e.length
    return "".join(out) + seg(cur_u, e_u)
def mention(uid, name, nick=None):
    return linkify(uid, f"{nick} ({name})" if nick else name)
def days_word(n):
    n = max(0, int(n))
    if n % 10 == 1 and n % 100 != 11: return f"{n} день"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14: return f"{n} дня"
    return f"{n} дней"
def clip(s, n=300): return (s or "").strip()[:n]

def db_admin(chat_id, uid):
    cur.execute("SELECT 1 FROM admins WHERE chat_id=? AND user_id=? AND level>0", (chat_id, uid))
    return cur.fetchone() is not None
async def is_admin(chat_id, uid):
    """Владелец бота, мод из /promote или админ/создатель в Telegram."""
    if uid == OWNER_ID or db_admin(chat_id, uid): return True
    try:
        m = await bot.get_chat_member(chat_id, uid)
        return m.status in ("administrator", "creator")
    except Exception: return False
async def is_creator(chat_id, uid):
    if uid == OWNER_ID: return True
    try:
        m = await bot.get_chat_member(chat_id, uid)
        return m.status == "creator"
    except Exception: return False
async def admin_ids(chat_id):
    """Все админы чата одним запросом (для плановых проверок). None — если чат недоступен."""
    try:
        ids = {a.user.id for a in await bot.get_chat_administrators(chat_id)}
    except Exception: return None
    cur.execute("SELECT user_id FROM admins WHERE chat_id=? AND level>0", (chat_id,))
    return ids | {r[0] for r in cur.fetchall()} | {OWNER_ID}

def ensure_user(chat_id, user):
    if user.is_bot: return
    now = time.time()
    cur.execute("INSERT OR IGNORE INTO chats(chat_id) VALUES(?)", (chat_id,))
    cur.execute("INSERT OR IGNORE INTO users(chat_id,user_id,tg_name,anketa_deadline,last_active,joined) VALUES(?,?,?,?,?,?)",
                (chat_id, user.id, user.full_name, now + ANKETA_DAYS*DAY, now, now))
    cur.execute("UPDATE users SET tg_name=?,username=COALESCE(NULLIF(?,''),username),left_chat=0 WHERE chat_id=? AND user_id=?",
                (user.full_name, (user.username or "").lower(), chat_id, user.id))
    conn.commit()
def get_user(chat_id, uid):
    cur.execute("SELECT tg_name,rp_nick,anketa_deadline,anketa_done,rest_until,last_rest_taken,flood_count,post_count,last_post_note,last_active,warns,partner_id,bio,birthday,city,title,rank,rp_enabled,balance,rep FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid))
    return cur.fetchone()
def add_logs(chat_id, uid, amt):
    cur.execute("UPDATE users SET balance=balance+? WHERE chat_id=? AND user_id=?", (amt, chat_id, uid)); conn.commit()
def set_field(chat_id, uid, field, value):
    cur.execute(f"UPDATE users SET {field}=? WHERE chat_id=? AND user_id=?", (value, chat_id, uid)); conn.commit()
def name_of(chat_id, uid):
    cur.execute("SELECT tg_name,rp_nick FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid)); r = cur.fetchone()
    return mention(uid, r[0], r[1]) if r else mention(uid, str(uid))
def reply_target(m):
    """Пользователь из реплая (не бот) или None."""
    r = m.reply_to_message
    return r.from_user if r and r.from_user and not r.from_user.is_bot else None

def _skip_me(name): return bool(BOT_USERNAME) and name.lower() == BOT_USERNAME.lower()

def pick_target(m, args, lead_only=False):
    """Цель команды: упоминание без @ (text_mention) → «@ник» из базы → автор реплая.
    lead_only: при реплае «@ник» считается целью, только если стоит в начале аргументов (иначе это часть текста).
    Возвращает (uid, имя, остаток текста). uid=None — цели нет, uid=0 — «@ник» не найден в базе."""
    args = (args or "").strip()
    for e in (m.entities or []):
        if e.type == "text_mention" and e.user and not e.user.is_bot:
            try: frag = e.extract_from(m.text or "")
            except Exception: frag = ""
            pos = args.find(frag) if frag else -1
            if lead_only and reply_target(m) and pos > 0 and args[:pos].strip(): continue
            ensure_user(m.chat.id, e.user)
            return e.user.id, e.user.full_name, (args.replace(frag, "", 1).strip() if frag else args)
    mm = next((x for x in re.finditer(r"@([A-Za-z0-9_]{3,32})", args) if not _skip_me(x.group(1))), None)
    if mm and lead_only and reply_target(m) and args[:mm.start()].strip(): mm = None
    if mm:
        rest = (args[:mm.start()] + " " + args[mm.end():]).strip()
        cur.execute("SELECT user_id,tg_name FROM users WHERE chat_id=? AND username=?", (m.chat.id, mm.group(1).lower())); r = cur.fetchone()
        return (r[0], r[1], rest) if r else (0, mm.group(0), rest)
    t = reply_target(m)
    if t: ensure_user(m.chat.id, t); return t.id, t.full_name, args
    return None, None, args

def pick_targets(m, args):
    """Все цели из текста по порядку (text_mention, @ник, числовой ID): [(uid, имя)]. uid=0 — @ник не найден в базе."""
    s = (args or "").strip(); found = []
    for e in (m.entities or []):
        if e.type == "text_mention" and e.user and not e.user.is_bot:
            try: frag = e.extract_from(m.text or "")
            except Exception: frag = ""
            pos = s.find(frag) if frag else -1
            if pos >= 0:
                ensure_user(m.chat.id, e.user); found.append((pos, e.user.id, e.user.full_name))
                s = s[:pos] + " " * len(frag) + s[pos + len(frag):]
    for mm in re.finditer(r"@([A-Za-z0-9_]{3,32})|(?<![\w@])(\d{6,})(?!\w)", s):
        if mm.group(1):
            if _skip_me(mm.group(1)): continue
            cur.execute("SELECT user_id,tg_name FROM users WHERE chat_id=? AND username=?", (m.chat.id, mm.group(1).lower())); r = cur.fetchone()
            found.append((mm.start(), r[0], r[1]) if r else (mm.start(), 0, mm.group(0)))
        else:
            uid = int(mm.group(2)); cur.execute("SELECT tg_name FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, uid)); r = cur.fetchone()
            found.append((mm.start(), uid, r[0] if r else str(uid)))
    found.sort(key=lambda x: x[0]); out = []; seen = set()
    for _, uid, nm in found:
        key = uid or nm
        if key in seen: continue
        seen.add(key); out.append((uid, nm))
    return out

UNKNOWN_AT = "🪽 Не знаю такого в этом чате. Пусть хоть раз напишет сюда или ответь на его сообщение."

NO_TARGET = "🪽 Ответом на сообщение, @юзернеймом или по ID."
async def resolve(m, args, lead_only=True):
    """Цель: text_mention → @юзернейм → автор реплая → числовой ID. -> (uid, имя, остаток) или None (ответ уже отправлен)."""
    uid, name, rest = pick_target(m, args, lead_only)
    if uid == 0: await m.reply(UNKNOWN_AT); return None
    if uid is None:
        first, _, tail = (args or "").strip().partition(" ")
        if first.isdigit() and len(first) >= 6:
            uid = int(first); cur.execute("SELECT tg_name FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, uid)); r = cur.fetchone()
            return uid, (r[0] if r else str(uid)), tail.strip()
        await m.reply(NO_TARGET); return None
    return uid, name, rest
async def target_or_self(m, rest):
    """Как resolve, но без цели берёт самого автора команды."""
    uid, name, r = pick_target(m, rest, True)
    if uid == 0: await m.reply(UNKNOWN_AT); return None
    if uid is None:
        first, _, tail = (rest or "").strip().partition(" ")
        if first.isdigit() and len(first) >= 6:
            uid = int(first); cur.execute("SELECT tg_name FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, uid)); rr = cur.fetchone()
            return uid, (rr[0] if rr else str(uid)), tail.strip()
        ensure_user(m.chat.id, m.from_user); return m.from_user.id, m.from_user.full_name, (rest or "").strip()
    return uid, name, r

def fmt_n(n): return f"{int(n):,}".replace(",", " ")
def rp_name_id(cid, uid, fallback=""):
    cur.execute("SELECT rp_nick,tg_name FROM users WHERE chat_id=? AND user_id=?", (cid, uid)); r = cur.fetchone()
    nm = (r[0] if r and r[0] else None) or (r[1] if r and r[1] else None) or fallback or str(uid)
    return linkify(uid, nm)
def now_msk(): return datetime.datetime.now(MSK)
def today_str(): return now_msk().strftime("%Y-%m-%d")
def week_start_str():
    n = now_msk(); return (n - datetime.timedelta(days=n.weekday())).strftime("%Y-%m-%d")
def month_start_str(): return now_msk().strftime("%Y-%m-01")
def kv_get(k):
    cur.execute("SELECT v FROM kv WHERE k=?", (k,)); r = cur.fetchone(); return r[0] if r else None
def kv_set(k, v):
    cur.execute("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", (k, v)); conn.commit()
# Главная беседа сетки: тут засчитываются хештеги-посты; в остальных беседах сетки бот молчит и умеет только банить
_main_cache = {"v": 0, "loaded": False}
def main_chat():
    if not _main_cache["loaded"]:
        v = kv_get("grid_main"); _main_cache["v"] = int(v) if v and v.lstrip("-").isdigit() else 0; _main_cache["loaded"] = True
    return _main_cache["v"]
def set_main_chat(cid):
    cid = int(cid)
    if cid: kv_set("grid_main", str(cid))
    else: cur.execute("DELETE FROM kv WHERE k='grid_main'"); conn.commit()
    _main_cache.update(v=cid, loaded=True)
def is_silent(cid):
    mc = main_chat()
    return bool(mc) and cid != mc and cid in globals().get("GRID", ())

def split_text(text, limit=3900):
    parts, buf = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if buf: parts.append(buf); buf = ""
            parts.append(line[:limit]); line = line[limit:]
        if len(buf) + len(line) + 1 > limit: parts.append(buf); buf = ""
        buf += line + "\n"
    if buf.strip(): parts.append(buf)
    return parts
async def send_chunks(chat_id, text, kb=None):
    parts = split_text(text); last = None
    for i, p in enumerate(parts):
        last = await bot.send_message(chat_id, p.rstrip("\n"), reply_markup=kb if i == len(parts) - 1 else None)
    return last
async def ping_admins(chat_id, text, exclude=()):
    """Сообщение + скрытые упоминания всех админов (пачками по 30)."""
    ids = await admin_ids(chat_id) or {OWNER_ID}
    ids = sorted(set(ids) - {bot.id} - set(exclude))
    hidden = lambda b: "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in b)
    batches = [ids[i:i+30] for i in range(0, len(ids), 30)] or [[]]
    for n, b in enumerate(batches):
        await bot.send_message(chat_id, (text if n == 0 else "🪽") + hidden(b))
        if n < len(batches) - 1: await asyncio.sleep(1.5)

def rp_name(chat_id, user):
    """Имя для РП-действий: ник, если задан, иначе имя из Телеграма."""
    cur.execute("SELECT rp_nick FROM users WHERE chat_id=? AND user_id=?", (chat_id, user.id)); r = cur.fetchone()
    return linkify(user.id, (r[0] if r else "") or user.full_name)

EMOJI_RE = re.compile("[\U00010000-\U0010FFFF\u2190-\u21FF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")
_TAG_METHOD = None
async def tg_set_tag(chat_id, uid, tag):
    """Ставит тег участника в Телеграме (setChatMemberTag; боту нужно право can_manage_tags)."""
    global _TAG_METHOD
    if hasattr(bot, "set_chat_member_tag"):
        return await bot.set_chat_member_tag(chat_id=chat_id, user_id=uid, tag=tag or None)
    if _TAG_METHOD is None:       # старый aiogram без метода — вызываем напрямую
        from aiogram.methods.base import TelegramMethod
        class SetChatMemberTag(TelegramMethod[bool]):
            __returning__ = bool
            __api_method__ = "setChatMemberTag"
            chat_id: int
            user_id: int
            tag: str | None = None
        _TAG_METHOD = SetChatMemberTag
    return await bot(_TAG_METHOD(chat_id=chat_id, user_id=uid, tag=tag or None))

def awards_of(chat_id, uid):
    cur.execute("SELECT name FROM awards WHERE chat_id=? AND user_id=? ORDER BY id", (chat_id, uid)); return [r[0] for r in cur.fetchall()]
def tag_of(chat_id, uid):
    cur.execute("SELECT tag FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid)); r = cur.fetchone(); return (r[0] if r else "") or ""

# ---------- Состояния ----------
class SorolForm(StatesGroup): role=State(); age_gender=State(); post_size=State(); criteria=State()
class RestForm(StatesGroup): role=State(); days=State(); reason=State()
class ReportForm(StatesGroup): target=State(); reason=State()
class QuestionForm(StatesGroup): text=State()
class AnketaForm(StatesGroup): fio=State(); age=State(); character=State(); role=State(); bio=State(); headcanons=State(); design=State(); hashtag=State(); username=State(); photos=State()

# ---------- Обращение без слэша: «логос статы», «лог мут 1ч», «! топ» ----------
LOGOS_RE = re.compile(r"^\s*(?:(?:логос|лог)(?![а-яёa-z0-9_])[\s,:;]*|!\s*)(\S*)\s*(.*)$", re.I | re.S)
KNOWN_CMDS = set("""сорол заявка рест_заявка жалоба жб вопрос соролы браки развод брак сорольство усыновить удочерить ребёнок отказаться дети
профиль инфо кто_ты о_себе описание др город ник титул админы модеры повысить понизить снять_админа
мут мьют размут анмут бан разбан кик варн пред унварн анварн снять_варн история наказания
рест унрест анкета заметка статы я топ список рпд рп_нет рп_да шёпот шепот репорт сетка глобан глоразбан
баланс логсы дейли перевод передать казино слоты монетка рулетка кости работа работать достижения наградить
игра мафия мафия_статы мафия_роли бункер крокодил викторина статья моя_статья факт цитата цитируй гороскоп погода анекдот кто напомни помощь калл
няшка кьют секси отсрочка взять_отсрочку чистка пост добавить_пост закрыть тег стата магазин купить кредит банкротство устроиться уволиться отношения шкала анкеты баннер био хелп команды список_команд виселица неактив неактивы
профессии разорвать_сорольство смена список_анкет главная основная главная_беседа игротоп гтоп топигр""".split())
PLUS_RE = re.compile(r"^\s*([+\-−–])\s*(тег|ник|титул|пост|анкета|рпд)(?![а-яёa-z0-9_])\s*(.*)$", re.I | re.S)   # «+тег …», «+пост», «+рпд …», «-рпд …»
PLUS_SUB = {("+", "рпд"): "создать", ("-", "рпд"): "удалить"}
_W = r"(?![а-яёa-z0-9_])\s*"
PHRASES = [   # многословные команды: (шаблон, команда, подкоманда)
    (re.compile(r"устроить(?:ся)?\s+на\s+работу" + _W, re.I), "устроиться", ""),
    (re.compile(r"вернуть\s+кредит" + _W, re.I), "кредит", "вернуть"),
    (re.compile(r"(?:взять|получить|оформить)\s+кредит" + _W, re.I), "кредит", ""),
    (re.compile(r"подать\s+на\s+банкротство" + _W, re.I), "банкротство", ""),
    (re.compile(r"список\s+анкет" + _W, re.I), "анкеты", ""),
    (re.compile(r"(?:список|мои)\s+рпд" + _W, re.I), "рпд", "список"),
]
# Команды, которые работают БЕЗ префикса («топ», «соролы @a @b»). Правило защищает от случайных срабатываний в обычной речи.
# Теперь ВСЕ команды работают без «/» и без «логос»: «топ», «мут 1ч @ник», «баланс», «профиль»…
# Защита от срабатывания в обычной речи осталась только у слов, которые часто стоят в начале фраз.
NP_RULES = {
    "я": "lone", "кто": r"(?:$|неактив)", "работа": "lone", "вопрос": "lone", "город": r"\S", "игра": r"(?:$|мафи|бункер|крокодил|викторин)",
    "пост": r"(?:$|[+\-−–]?\d|@\w)", "список": r"(?:$|анкет)", "помощь": "lone", "команды": "lone",
}
NP_TOKEN = re.compile(r"^\s*([a-zа-яё_]+)(?![a-zа-яё0-9_])[ \t]*(.*)$", re.I | re.S)
def _has_target(ev, rest):
    return bool(ev.reply_to_message) or bool(re.search(r"@\w{3,}|(?<!\w)\d{6,}(?!\w)", rest)) or any(e.type == "text_mention" for e in (ev.entities or []))
def np_ok(rule, ev, rest):
    rest = (rest or "").strip()
    if rule == "any": return True
    if rule == "lone": return not rest
    if rule == "tgt": return _has_target(ev, rest)
    if rule == "lone|tgt": return not rest or _has_target(ev, rest)
    if rule == "num": return bool(re.match(r"\d", rest))
    if rule == "shop": return shop_find(rest) is not None
    return bool(re.match(rule, rest, re.I))

class LogosPrefix(BaseMiddleware):
    @staticmethod
    def _rewrite(event, cmd, rest, rest_pos, sub=""):
        """Переписывает «логос cmd rest» в «/cmd rest»; сдвигает entities, чтобы упоминания не поехали."""
        head = f"/{cmd.lower()} " + (sub + " " if sub else ""); shift = rest_pos - len(head)
        ents = [e.model_copy(update={"offset": e.offset - shift}) for e in (event.entities or []) if e.offset >= rest_pos]
        return event.model_copy(update={"text": (head + rest).strip(), "entities": ents or None})
    @classmethod
    def _phrase(cls, ev, t, pos):
        for rx, cmd, sub in PHRASES:
            pm = rx.match(t, pos)
            if pm: return cls._rewrite(ev, cmd, t[pm.end():], pm.end(), sub)
        return None
    @classmethod
    def _rpd(cls, ev, t, pos):
        """«поцеловать @ник», «показать язык» (личная рпд) — без слова «рпд». Базовым нужна цель, чтобы не срабатывать на обычную речь."""
        if not ev.from_user: return None
        body = t[pos:].strip()
        if not body: return None
        act = find_action(ev.chat.id, ev.from_user.id, body)
        if not act: return None
        kind, _, _, text, rest = act
        has_t = _has_target(ev, rest)
        if (kind == "b" or "%target%" in text) and not has_t: return None
        return cls._rewrite(ev, "рпд", body, len(t) - len(t.lstrip()) if pos == 0 else pos)
    @classmethod
    def _route(cls, ev, t):
        pm = PLUS_RE.match(t)
        if pm:
            sign = "-" if pm.group(1) in "-−–" else "+"; cmd = pm.group(2).lower()
            if sign == "-" and (sign, cmd) not in PLUS_SUB: return None
            return cls._rewrite(ev, cmd, pm.group(3), pm.start(3), PLUS_SUB.get((sign, cmd), ""))
        mm = LOGOS_RE.match(t)
        if mm:                                            # «логос …», «лог …», «! …»
            if t.lower().lstrip().startswith(("логос кто я", "лог кто я")): return None
            ph = cls._phrase(ev, t, mm.start(1))
            if ph is not None: return ph
            cmd = mm.group(1).lower()
            if cmd in KNOWN_CMDS: return cls._rewrite(ev, cmd, mm.group(2), mm.start(2))
            return cls._rpd(ev, t, mm.start(1))                  # «логос обнять @ник»
        if len(t.split()) > 12: return None               # длинный текст — это не команда
        lead = len(t) - len(t.lstrip())
        ph = cls._phrase(ev, t, lead)
        if ph is not None: return ph
        rp = cls._rpd(ev, t, 0)                           # «обнять @ник» — без «рпд»
        if rp is not None: return rp
        nm = NP_TOKEN.match(t)
        if nm:
            cmd, rest = nm.group(1).lower(), nm.group(2); rule = NP_RULES.get(cmd, "any" if cmd in KNOWN_CMDS else None)   # все команды — без префикса (защита — только у слов из NP_RULES)
            if rule is not None and np_ok(rule, ev, rest): return cls._rewrite(ev, cmd, rest, nm.start(2))
        return None
    async def __call__(self, handler, event, data):
        t = event.text
        if t and event.chat.type != "private" and not t.lstrip().startswith("/"):
            try: new = self._route(event, t)
            except Exception as e: print(f"LogosPrefix: {e}"); new = None
            if new is not None: event = new
        return await handler(event, data)
dp.message.outer_middleware(LogosPrefix())

BAN_ONLY = {"бан", "ban", "разбан", "unban", "глобан", "globalban", "глоразбан", "globalunban", "пост", "addpost", "добавить_пост"}   # баны и «+пост» (пост засчитается в главной)
class SilentGrid(BaseMiddleware):
    """Неглавная беседа сетки: бот ничего не говорит и ни на что не реагирует, кроме банов."""
    async def __call__(self, handler, event, data):
        if event.chat.type != "private" and is_silent(event.chat.id):
            t = (event.text or "").lstrip(); c = ""
            if t.startswith("/") and t[1:].strip(): c = t[1:].split(None, 1)[0].split("@")[0].lower()
            if c not in BAN_ONLY:
                if event.from_user and not event.from_user.is_bot:
                    try: ensure_user(event.chat.id, event.from_user)     # запоминаем людей — чтобы «бан @ник» находил игрока
                    except Exception: pass
                    remember_msg(event)
                    try: await hashtag_post(event)                       # «#» отсюда засчитывается в главной беседе
                    except Exception as e: print(f"hashtag_post: {e}")
                return
        return await handler(event, data)
dp.message.outer_middleware(SilentGrid())     # регистрируется ПОСЛЕ LogosPrefix: видит уже переписанную «/команду»

class CmdAlias(BaseMiddleware):
    """aiogram кладёт CommandObject в data['command'], а хендлеры ниже принимают его как `cmd`
    (без этого каждая команда с параметром cmd падала с TypeError). Внутренний middleware — он
    срабатывает после фильтров, когда 'command' уже есть."""
    async def __call__(self, handler, event, data):
        data["cmd"] = data.get("command")
        return await handler(event, data)
dp.message.middleware(CmdAlias())

# ---------- /start и формы в ЛС ----------
@dp.message(Command("start"))
async def cmd_start(m: types.Message, state: FSMContext):
    if m.chat.type != "private": return
    a = (m.text or "").split()
    try:
        if len(a) > 1 and a[1].startswith("sorol_"):
            await state.clear(); await state.update_data(chat_id=int(a[1].split("_", 1)[1])); await state.set_state(SorolForm.role)
            return await m.answer("🦇 <b>Анкета сорола.</b> (/cancel — отмена)\n\n<b>1. Желаемая роль сорола:</b>")
        if len(a) > 1 and a[1].startswith("rest_"):
            await state.clear(); await state.update_data(chat_id=int(a[1].split("_", 1)[1])); await state.set_state(RestForm.role)
            return await m.answer("🪽 <b>Заявка на рест.</b> (/cancel — отмена)\n\n<b>1. Роль:</b>")
        if len(a) > 1 and a[1].startswith("report_"):
            await state.clear(); await state.update_data(chat_id=int(a[1].split("_", 1)[1])); await state.set_state(ReportForm.target)
            return await m.answer("🪽 <b>Жалоба.</b> (/cancel — отмена)\n\n<b>1. На кого жалуешься? (ID или @юзернейм)</b>")
        if len(a) > 1 and a[1].startswith("anketa_"):
            cid = int(a[1].split("_", 1)[1])
            try:
                st = (await bot.get_chat_member(cid, m.from_user.id)).status
                if st in ("left", "kicked"): return await m.answer("🪽 Не вижу тебя в этом чате.")
            except Exception: return await m.answer("🪽 Не могу проверить чат. Напиши там хоть раз и попробуй снова.")
            ensure_user(cid, m.from_user)
            await state.clear(); await state.update_data(chat_id=cid, photos=[]); await state.set_state(AnketaForm.fio)
            return await m.answer("📝 <b>Анкета персонажа.</b> (/cancel — отмена)\nОтветь на вопросы по шаблону. В конце анкета уйдёт создателю на одобрение.\n\n<b>1. ФИО:</b>")
        if len(a) > 1 and a[1].startswith("shop_"):
            return await shop_dm(m, int(a[1].split("_", 1)[1]))
        if len(a) > 1 and a[1].startswith("q_"):
            await state.clear(); await state.set_state(QuestionForm.text)
            return await m.answer("🦇 <b>Вопрос по сюжету.</b>\nНапиши вопрос — я передам.")
    except ValueError: pass
    if m.from_user.id == OWNER_ID:
        await m.answer("🦇 <b>Ты — владелец.</b>\n\nДобавить анекдот: /addjoke текст\nДобавить цитату: /addquote текст\nВсе заявки будут приходить сюда.")
    else:
        await m.answer("🦇 Я Логос. Мне лень объяснять. Напиши в чат «логос помощь».\n<i>Если ты играешь в мафию — всё в порядке, роли будут приходить сюда.</i>")

@dp.message(Command("cancel", "отмена"))
async def cmd_cancel(m: types.Message, state: FSMContext):
    await state.clear(); await m.answer("🦇 Отменено.")

# Анкета сорола: желаемые пол/возраст сорола → желаемый размер постов → критерии к соролу
@dp.message(SorolForm.role)
async def s1(m, state): await state.update_data(role=m.text); await state.set_state(SorolForm.age_gender); await m.answer("<b>2. Желаемые пол/возраст сорола:</b>")
@dp.message(SorolForm.age_gender)
async def s2(m, state):
    await state.update_data(age_gender=m.text); await state.set_state(SorolForm.post_size)
    kb = InlineKeyboardBuilder()
    for x in ("Малострочник", "Среднестрочник", "Многострочник", "Разнострочник"): kb.button(text=x, callback_data=f"ps_{x}")
    kb.adjust(1); await m.answer("<b>3. Желаемый размер постов сорола:</b>", reply_markup=kb.as_markup())
async def ask_criteria(state, size, send):
    await state.update_data(post_size=size); await state.set_state(SorolForm.criteria)
    await send("<b>4. Критерии к соролу:</b>\n<i>Что важно: пожелания, табу, жанры, активность. Если нет — напиши «нет».</i>")
@dp.callback_query(SorolForm.post_size, F.data.startswith("ps_"))
async def s3b(c: types.CallbackQuery, state: FSMContext):
    size = c.data.split("_", 1)[1]
    await c.message.edit_text(f"<b>3. Желаемый размер постов сорола:</b> {esc(size)}")
    await ask_criteria(state, size, c.message.answer); await c.answer()
@dp.message(SorolForm.post_size)
async def s3t(m, state): await ask_criteria(state, m.text or "", m.answer)
@dp.message(SorolForm.criteria)
async def s4(m, state):
    d = await state.get_data(); u = m.from_user
    await bot.send_message(OWNER_ID, f"📩 <b>Поиск сорола</b>\nОт: {mention(u.id,u.full_name)}\nЖелаемая роль сорола: {esc(d.get('role'))}\nЖелаемые пол/возраст сорола: {esc(d.get('age_gender'))}\nЖелаемый размер постов сорола: {esc(d.get('post_size'))}\nКритерии к соролу: {esc(m.text)}")
    await state.clear(); await m.answer("✅ Отправлено создателю.")

# Рест
@dp.message(RestForm.role)
async def r1(m, state): await state.update_data(role=m.text); await state.set_state(RestForm.days); await m.answer(f"<b>2. Срок (до {MAX_REST_DAYS} дн.):</b>")
@dp.message(RestForm.days)
async def r2(m, state): await state.update_data(days=m.text); await state.set_state(RestForm.reason); await m.answer("<b>3. Причина:</b>")
@dp.message(RestForm.reason)
async def r3(m, state):
    d = await state.get_data(); u = m.from_user
    await bot.send_message(OWNER_ID, f"🛌 <b>Заявка на рест</b>\nОт: {mention(u.id,u.full_name)}\nРоль: {esc(d.get('role'))}\nСрок: {esc(d.get('days'))}\nПричина: {esc(m.text)}\n\n<i>Одобрить: /rest N ответом на сообщение игрока в чате</i>")
    await state.clear(); await m.answer("🪽 Отправлено. Жди.")

# Жалоба
@dp.message(ReportForm.target)
async def rep1(m, state): await state.update_data(target=m.text); await state.set_state(ReportForm.reason); await m.answer("<b>2. Причина жалобы:</b>")
@dp.message(ReportForm.reason)
async def rep2(m, state):
    d = await state.get_data(); u = m.from_user
    await bot.send_message(OWNER_ID, f"🪽 <b>Жалоба</b>\nОт: {mention(u.id,u.full_name)}\nНа: {esc(d.get('target'))}\nПричина: {esc(m.text)}")
    await state.clear(); await m.answer("🪽 Принял. Разберусь. Может быть.")

# Вопрос
@dp.message(QuestionForm.text)
async def q1(m, state):
    await bot.send_message(OWNER_ID, f"🦇 <b>Вопрос по сюжету</b>\nОт: {mention(m.from_user.id,m.from_user.full_name)}\n\n{esc(m.text)}")
    await state.clear(); await m.answer("🦇 Передал. Жди, пока у меня появится желание ответить.")

# ---------- Анкета персонажа по шаблону (ЛС) → создатель одобряет → статья в Telegraph ----------
AK_MAX = 3500
def _ak_text(m): return m.html_text or ""          # HTML из entities: цитаты, спойлеры, премиум-эмодзи, ссылки — как написал игрок
def _ak_next(state_name, label, hint=""):
    async def go(m, state, field, nxt):
        if len(m.text or m.caption or "") > AK_MAX: return await m.answer(f"🪽 Слишком длинно: до {AK_MAX} символов. Сократи и пришли ещё раз.")
        await state.update_data(**{field: _ak_text(m)}); await state.set_state(nxt); await m.answer(f"<b>{label}</b>{hint}")
    return go
@dp.message(AnketaForm.fio, F.text)
async def ak1(m, state): await _ak_next("", "2. Возраст:")(m, state, "fio", AnketaForm.age)
@dp.message(AnketaForm.age, F.text)
async def ak2(m, state): await _ak_next("", "3. Характер:")(m, state, "age", AnketaForm.character)
@dp.message(AnketaForm.character, F.text)
async def ak3(m, state): await _ak_next("", "4. Роль в сюжете, сфера деятельности, местонахождение:")(m, state, "character", AnketaForm.role)
@dp.message(AnketaForm.role, F.text)
async def ak4(m, state): await _ak_next("", "5. Биография:")(m, state, "role", AnketaForm.bio)
@dp.message(AnketaForm.bio, F.text)
async def ak5(m, state): await _ak_next("", "6. Хэдканоны:")(m, state, "bio", AnketaForm.headcanons)
@dp.message(AnketaForm.headcanons, F.text)
async def ak6(m, state): await _ak_next("", "7. Оформление:", "\n<i>Пожелания по оформлению, ссылки, референсы. Это увидит только создатель, в Telegraph не попадёт. Если нечего — «-».</i>")(m, state, "headcanons", AnketaForm.design)
@dp.message(AnketaForm.design, F.text)
async def ak6b(m, state): await _ak_next("", "8. Ваш хештег:", "\n<i>Например: #Иван. По нему бот будет засчитывать твои посты в норму.</i>")(m, state, "design", AnketaForm.hashtag)
@dp.message(AnketaForm.hashtag, F.text)
async def ak7(m, state):
    d = await state.get_data(); tag = norm_tag(m.text)
    if not re.fullmatch(r"\w{2,40}", tag): return await m.answer("🪽 Хештег — 2–40 букв, цифр или «_», без пробелов и дефисов. Например: #Иван")
    cur.execute("SELECT user_id FROM hashtags WHERE chat_id=? AND tag=?", (d["chat_id"], tag)); r = cur.fetchone()
    if r and r[0] != m.from_user.id: return await m.answer("🪽 Этот хештег уже занят. Придумай другой.")
    await state.update_data(hashtag=tag); await state.set_state(AnketaForm.username)
    await m.answer("<b>9. Ваш юзернейм:</b>\n<i>Напиши @ник или «-», чтобы взять текущий из Телеграма.</i>")
@dp.message(AnketaForm.username, F.text)
async def ak8(m, state):
    t = clip(m.text, 64)
    if t in ("-", "—", ""): t = f"@{m.from_user.username}" if m.from_user.username else "нет"
    await state.update_data(username=t, photos=[], mg=None); await state.set_state(AnketaForm.photos)
    kb = InlineKeyboardBuilder(); kb.button(text="✅ Готово / без фото", callback_data="ak_done")
    await m.answer("<b>10. Фото:</b>\nПришли одно или несколько фото (до 10). Когда закончишь — нажми «Готово». Фото не нужно — тоже «Готово».", reply_markup=kb.as_markup())
@dp.message(AnketaForm.photos, F.photo)
async def ak_photo(m, state):
    d = await state.get_data(); ph = list(d.get("photos", []))
    if len(ph) >= 10: return await m.answer("Максимум 10 фото. Жми «Готово».")
    ph.append(m.photo[-1].file_id); await state.update_data(photos=ph)
    if m.media_group_id and d.get("mg") == m.media_group_id: return        # альбом: отвечаем один раз
    await state.update_data(mg=m.media_group_id)
    kb = InlineKeyboardBuilder(); kb.button(text="✅ Готово", callback_data="ak_done")
    await m.answer("📷 Фото принято. Ещё или «Готово».", reply_markup=kb.as_markup())
@dp.message(AnketaForm.photos, F.text)
async def ak_photo_text(m, state):
    if (m.text or "").strip().lower() in ("готово", "пропустить", "-", "нет"): return await ak_finish(m.from_user, state)
    await m.answer("Пришли фото или нажми «Готово».")
@dp.callback_query(AnketaForm.photos, F.data == "ak_done")
async def ak_done_cb(c: types.CallbackQuery, state: FSMContext):
    await c.answer(); await ak_finish(c.from_user, state)

def anketa_text(a, head=True):
    s = (f"📋 <b>Анкета #{a['id']}</b>\nОт: {mention(a['user_id'], a['tg_name'])} · чат: {esc(a['chat_title'])}\n\n" if head else "")
    return s + (f"<b>ФИО:</b> {a['fio']}\n<b>Возраст:</b> {a['age']}\n<b>Характер:</b> {a['charac']}\n"
                f"<b>Роль в сюжете, сфера деятельности, местонахождение:</b> {a['role']}\n<b>Биография:</b> {a['bio']}\n"
                f"<b>Хэдканоны:</b> {a['head']}\n<b>Хештег:</b> #{esc(a['hashtag'])}\n<b>Юзернейм:</b> {esc(a['username'])}"
                f"\n\n🎨 <b>Оформление</b> <i>(только для тебя, в Telegraph не попадёт)</i>:\n{a.get('design') or '—'}")
async def ak_finish(user, state):
    d = await state.get_data(); await state.clear()
    if not d.get("fio"): return await bot.send_message(user.id, "🪽 Анкета потерялась. Начни заново: +анкета в чате.")
    cid = d["chat_id"]; photos = d.get("photos", [])
    cur.execute("INSERT INTO anketas(chat_id,user_id,fio,age,charac,role,bio,head,design,hashtag,username,photos,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (cid, user.id, d["fio"], d["age"], d["character"], d["role"], d["bio"], d["headcanons"], d.get("design", ""), d["hashtag"], d["username"], json.dumps(photos), time.time())); conn.commit()
    aid = cur.lastrowid; title = str(cid)
    try: title = (await bot.get_chat(cid)).title or title
    except Exception: pass
    a = dict(id=aid, user_id=user.id, tg_name=user.full_name, chat_title=title, fio=d["fio"], age=d["age"], charac=d["character"], role=d["role"], bio=d["bio"], head=d["headcanons"], design=d.get("design", ""), hashtag=d["hashtag"], username=d["username"])
    kb = InlineKeyboardBuilder(); kb.button(text="✅ Одобрить", callback_data=f"ak_y_{aid}"); kb.button(text="❌ Отклонить", callback_data=f"ak_n_{aid}")
    try:
        if len(photos) == 1: await bot.send_photo(OWNER_ID, photos[0])
        elif photos: await bot.send_media_group(OWNER_ID, [types.InputMediaPhoto(media=f) for f in photos])
        try: await send_chunks(OWNER_ID, anketa_text(a), kb.as_markup())
        except Exception:
            plain = html.unescape(re.sub(r"<[^>]+>", "", anketa_text(a)).strip()); parts = split_text(plain)
            for k, part in enumerate(parts): await bot.send_message(OWNER_ID, part, parse_mode=None, reply_markup=kb.as_markup() if k == len(parts) - 1 else None)
    except Exception as e:
        return await bot.send_message(user.id, f"🪽 Не смог отправить создателю: {esc(e)}\nПусть создатель напишет боту /start и попробуй снова.")
    await bot.send_message(user.id, "✅ Анкета отправлена создателю на одобрение. Как решит — напишу сюда.")

TELEGRAPH = "https://api.telegra.ph"
async def telegraph_token():
    tok = os.environ.get("TELEGRAPH_TOKEN") or kv_get("telegraph_token")
    if tok: return tok
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as s:
        async with s.post(f"{TELEGRAPH}/createAccount", data={"short_name": "LogosBot", "author_name": "Логос"}) as r: j = await r.json(content_type=None)
    if not j.get("ok"): raise RuntimeError(f"createAccount: {j}")
    kv_set("telegraph_token", j["result"]["access_token"]); return j["result"]["access_token"]
async def telegraph_upload(file_id):
    buf = await bot.download(file_id)
    fd = aiohttp.FormData(); fd.add_field("file", buf.read(), filename="photo.jpg", content_type="image/jpeg")
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as s:
        async with s.post("https://telegra.ph/upload", data=fd) as r: j = await r.json(content_type=None)
    if isinstance(j, list) and j and j[0].get("src"): return "https://telegra.ph" + j[0]["src"]
    raise RuntimeError(f"upload: {j}")
from html.parser import HTMLParser
def strip_emo(t): return EMO_MARK.sub(lambda mm: mm.group(2), t or "")      # для ников/рпд: Telegraph не умеет премиум-эмодзи
def strip_html(h): return html.unescape(re.sub(r"<[^>]+>", "", h or ""))
def html_to_nick(h):
    """HTML ответа (с премиум-эмодзи) -> ник с метками ⟦id|эмодзи⟧ без тегов."""
    h = re.sub(r'<tg-emoji emoji-id="(\d+)">(.*?)</tg-emoji>', lambda mm: f"⟦{mm.group(1)}|{html.unescape(mm.group(2))}⟧", h or "")
    return strip_html(h)
_TGPH = {"b": "strong", "strong": "strong", "i": "em", "em": "em", "u": "u", "ins": "u", "s": "s", "strike": "s", "del": "s", "code": "code", "pre": "pre", "a": "a", "blockquote": "blockquote"}
class _H2N(HTMLParser):
    def __init__(self): super().__init__(convert_charrefs=True); self.root = {"children": []}; self.stack = [self.root]
    def handle_starttag(self, tag, attrs):
        if tag == "br": self.stack[-1]["children"].append({"tag": "br"}); return
        node = {"tag": _TGPH.get(tag, "_skip"), "children": []}
        if tag == "a" and dict(attrs).get("href"): node["attrs"] = {"href": dict(attrs)["href"]}
        self.stack[-1]["children"].append(node); self.stack.append(node)
    def handle_endtag(self, tag):
        if tag != "br" and len(self.stack) > 1: self.stack.pop()
    def handle_data(self, d):
        for i, part in enumerate(d.split("\n")):
            if i: self.stack[-1]["children"].append({"tag": "br"})
            if part: self.stack[-1]["children"].append(part)
def html_to_nodes(h):
    """Ответ игрока (HTML Телеграма) -> узлы Telegraph: жирный, курсив, цитаты, ссылки сохраняются; спойлер и премиум-эмодзи — обычным текстом."""
    ps = _H2N(); ps.feed(h or ""); ps.close()
    def clean(ch):
        out = []
        for c in ch:
            if isinstance(c, str): out.append(c)
            elif c["tag"] == "_skip": out += clean(c["children"])
            elif "children" not in c: out.append(c)                 # <br>
            else: out.append({**c, "children": clean(c["children"])})
        return out
    blocks, run = [], []
    for k in clean(ps.root["children"]):
        if isinstance(k, dict) and k["tag"] in ("blockquote", "pre"):
            if run: blocks.append({"tag": "p", "children": run}); run = []
            blocks.append(k)
        else: run.append(k)
    if run: blocks.append({"tag": "p", "children": run})
    return blocks or [{"tag": "p", "children": ["—"]}]
def anketa_nodes(a, photo_urls):
    """Статья без подписей («ФИО:» и т.п.): ответы по порядку, оформление игрока сохранено. «Оформление» (для создателя) сюда не попадает."""
    nodes = [{"tag": "figure", "children": [{"tag": "img", "attrs": {"src": u}}]} for u in photo_urls]
    nodes.append({"tag": "p", "children": [{"tag": "strong", "children": [strip_html(a["fio"]) or "—"]}]})
    for key in ("age", "charac", "role", "bio", "head"): nodes += html_to_nodes(a[key])
    nodes.append({"tag": "p", "children": ["#" + a["hashtag"]]}); nodes.append({"tag": "p", "children": [a["username"]]})
    return nodes
async def telegraph_publish(a, photos):
    """Статья в Telegraph (фото грузятся туда же). -> (url, сколько фото не загрузилось)."""
    urls, failed = [], 0
    for f in photos:
        try: urls.append(await telegraph_upload(f))
        except Exception as e: failed += 1; print(f"telegraph upload: {e}")
    tok = await telegraph_token()
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as s:
        async with s.post(f"{TELEGRAPH}/createPage", data={"access_token": tok, "title": (strip_html(a["fio"]) or "Анкета")[:256], "author_name": (a["username"] or "")[:128],
                                                           "content": json.dumps(anketa_nodes(a, urls), ensure_ascii=False)}) as r: j = await r.json(content_type=None)
    if not j.get("ok"): raise RuntimeError(f"createPage: {j.get('error') or j}")
    return j["result"]["url"], failed
@dp.callback_query(F.data.regexp(r"^ak_[ynw]_\d+$"))
async def anketa_cb(c: types.CallbackQuery):
    """y — одобрить (статья в Telegraph), w — одобрить без статьи, n — отклонить."""
    if c.from_user.id != OWNER_ID: return await c.answer("Анкеты решает создатель.", show_alert=True)
    _, ans, aid = c.data.split("_"); aid = int(aid)
    cur.execute("SELECT chat_id,user_id,fio,age,charac,role,bio,head,hashtag,username,photos,status FROM anketas WHERE id=?", (aid,)); r = cur.fetchone()
    if not r: return await c.answer("Анкеты нет.", show_alert=True)
    cid, uid, fio, age, charac, role, bio, head, tag, uname, photos, status = r
    if status != "pending": return await c.answer("Уже решено.", show_alert=True)
    try: await c.message.edit_reply_markup(reply_markup=None)
    except Exception: pass
    if ans == "n":
        cur.execute("UPDATE anketas SET status='rejected' WHERE id=?", (aid,)); conn.commit()
        await c.message.answer(f"❌ Анкета #{aid} отклонена.")
        try: await bot.send_message(uid, "❌ Создатель отклонил твою анкету. Можно исправить и подать заново: +анкета")
        except Exception: pass
        return await c.answer()
    await c.answer("Публикую…")
    a = dict(id=aid, user_id=uid, tg_name="", chat_title="", fio=fio, age=age, charac=charac, role=role, bio=bio, head=head, hashtag=tag, username=uname)
    url, failed = "", 0
    if ans == "y":
        try: url, failed = await telegraph_publish(a, json.loads(photos or "[]"))
        except Exception as e:
            kb = InlineKeyboardBuilder(); kb.button(text="🔁 Повторить", callback_data=f"ak_y_{aid}"); kb.button(text="✅ Одобрить без статьи", callback_data=f"ak_w_{aid}"); kb.button(text="❌ Отклонить", callback_data=f"ak_n_{aid}"); kb.adjust(1)
            return await c.message.answer(f"🪽 Telegraph не принял анкету #{aid}: {esc(str(e)[:300])}", reply_markup=kb.as_markup())
    cur.execute("UPDATE anketas SET status='approved',url=? WHERE id=?", (url, aid))
    cur.execute("UPDATE users SET anketa_done=1,rp_nick=COALESCE(NULLIF(rp_nick,''),?) WHERE chat_id=? AND user_id=?", (clip(html_to_nick(fio), 60) if vis_len(html_to_nick(fio)) > 60 else html_to_nick(fio), cid, uid))   # анкета засчитана автоматически
    cur.execute("SELECT user_id FROM hashtags WHERE chat_id=? AND tag=?", (cid, tag)); o = cur.fetchone(); taken = bool(o and o[0] != uid)
    if not taken: cur.execute("INSERT OR REPLACE INTO hashtags(chat_id,tag,user_id,anketa_id) VALUES(?,?,?,?)", (cid, tag, uid, aid))
    conn.commit()
    note = (f"\n⚠️ {failed} фото не загрузилось в Telegraph (они у тебя выше в этом чате)." if failed else "") + ("\n⚠️ Хештег уже занят другим игроком — не привязан." if taken else "")
    await c.message.answer(f"✅ Анкета #{aid} одобрена и засчитана игроку. " + (f"Статья: {url}" if url else "Без статьи.") + note)
    try: await bot.send_message(uid, f"✅ Твоя анкета одобрена и засчитана! " + (f"Статья: {url}\n" if url else "") + (f"Посты с хештегом #{tag} будут засчитываться в норму автоматически." if not taken else ""))
    except Exception: pass

# Анекдоты/цитаты от владельца
@dp.message(Command("addjoke"))
async def addj(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID: return
    if not cmd.args: return await m.reply("Текст?")
    cur.execute("INSERT INTO jokes(text) VALUES(?)", (cmd.args,)); conn.commit(); await m.reply("🦇 Запомнил.")
@dp.message(Command("addquote"))
async def addq(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID: return
    if not cmd.args: return await m.reply("Текст?")
    cur.execute("INSERT INTO quotes_lib(text) VALUES(?)", (cmd.args,)); conn.commit(); await m.reply("🦇 Запомнил.")

# Кнопки-ссылки в ЛС
async def link_button(m, text, btn, payload, reply):
    me = await bot.get_me(); kb = InlineKeyboardBuilder()
    kb.button(text=btn, url=f"https://t.me/{me.username}?start={payload}")
    await m.reply(reply, reply_markup=kb.as_markup())
@dp.message(Command("sorol", "сорол"))
async def sorol_link(m: types.Message): await link_button(m, "", "🦇 Анкета сорола", f"sorol_{m.chat.id}", "Жми. Или не жми. Мне похуй.")
@dp.message(Command("get_rest", "rest_form", "заявка", "рест_заявка"))
async def rest_link(m: types.Message): await link_button(m, "", "🐰 Заявка на рест", f"rest_{m.chat.id}", "Жми, если хочешь свалить.")
@dp.message(Command("report", "жб", "жалоба"))
async def report_link(m: types.Message): await link_button(m, "", "🪽 Жалоба", f"report_{m.chat.id}", "Жалуйся. Мне всё равно.")
@dp.message(Command("question", "вопрос"))
async def question_link(m: types.Message): await link_button(m, "", "🦇 Вопрос по сюжету", "q_1", "Спрашивай. Я подумаю, отвечать ли.")

# ---------- Соролы и браки (это РАЗНЫЕ вещи) ----------
# Сорол — ролевой партнёр, их может быть несколько (до MAX_SOROLS). Брак — один супруг(а) за раз.
MAX_SOROLS = 5
def _pair(a, b): return (a, b) if a < b else (b, a)
def sorols_of(cid, uid):
    cur.execute("SELECT CASE WHEN user_a=? THEN user_b ELSE user_a END FROM rp_sorols WHERE chat_id=? AND (user_a=? OR user_b=?)", (uid, cid, uid, uid))
    return [r[0] for r in cur.fetchall()]
def are_sorols(cid, a, b):
    a, b = _pair(a, b); cur.execute("SELECT 1 FROM rp_sorols WHERE chat_id=? AND user_a=? AND user_b=?", (cid, a, b)); return cur.fetchone() is not None
def add_sorol(cid, a, b):
    a, b = _pair(a, b); cur.execute("INSERT OR IGNORE INTO rp_sorols(chat_id,user_a,user_b,created) VALUES(?,?,?,?)", (cid, a, b, time.time())); conn.commit()
def del_sorol(cid, a, b):
    a, b = _pair(a, b); cur.execute("DELETE FROM rp_sorols WHERE chat_id=? AND user_a=? AND user_b=?", (cid, a, b)); conn.commit()
def spouse_of(cid, uid):
    cur.execute("SELECT CASE WHEN user_a=? THEN user_b ELSE user_a END FROM rp_marriages WHERE chat_id=? AND (user_a=? OR user_b=?)", (uid, cid, uid, uid))
    r = cur.fetchone(); return r[0] if r else None
def add_marriage(cid, a, b):
    a, b = _pair(a, b); cur.execute("INSERT OR IGNORE INTO rp_marriages(chat_id,user_a,user_b,created) VALUES(?,?,?,?)", (cid, a, b, time.time())); conn.commit()
def del_marriage(cid, uid):
    cur.execute("DELETE FROM rp_marriages WHERE chat_id=? AND (user_a=? OR user_b=?)", (cid, uid, uid)); conn.commit()
def rel_line(cid, uid):
    sp = spouse_of(cid, uid); ss = sorols_of(cid, uid)
    return f"Брак: {name_of(cid,sp) if sp else '—'}\nСоролы: {', '.join(name_of(cid,x) for x in ss) or '—'}"
async def reply_lines(m, header, lines):
    chunk = header + "\n"
    for line in lines:
        if len(chunk) + len(line) > 3500: await m.reply(chunk); chunk = ""
        chunk += line + "\n"
    if chunk: await m.reply(chunk)

async def offer(m: types.Message, kind, args=""):
    if m.chat.type == "private": return
    cid, p = m.chat.id, m.from_user
    tid, tname, _ = pick_target(m, args, True)
    if tid == 0: return await m.reply(UNKNOWN_AT)
    if tid is None: return await m.reply("Ответом на сообщение игрока или @юзернеймом. Или никак.")
    if tid == p.id: return await m.reply("Себе — нельзя. Мне лень объяснять почему.")
    ensure_user(cid, p)
    if kind == "s":
        if are_sorols(cid, p.id, tid): return await m.reply("Вы и так соролы.")
        if len(sorols_of(cid, p.id)) >= MAX_SOROLS: return await m.reply(f"У тебя уже {MAX_SOROLS} соролов. Хватит с тебя.")
        if len(sorols_of(cid, tid)) >= MAX_SOROLS: return await m.reply(f"У него уже {MAX_SOROLS} соролов.")
        text = f"💞 {mention(p.id,p.full_name)} предлагает {mention(tid,tname)} стать соролами. Примешь?"
    else:
        if spouse_of(cid, p.id): return await m.reply("Ты уже в браке. Сначала разведись.")
        if spouse_of(cid, tid): return await m.reply("Он уже в браке.")
        text = f"💍 {mention(p.id,p.full_name)} делает предложение {mention(tid,tname)}: вступить в брак. Согласие?"
    kb = InlineKeyboardBuilder()
    kb.button(text="🐰 Да", callback_data=f"{kind}y_{p.id}_{tid}"); kb.button(text="🪽 Нет", callback_data=f"{kind}n_{p.id}_{tid}")
    await m.answer(text, reply_markup=kb.as_markup())

async def force_pair(m, args, kind):
    """Админская команда: «соролы @user1 @user2» / «брак @user1 @user2» — без согласия."""
    ts = pick_targets(m, args)
    if len(ts) < 2: return await m.reply("Два игрока: «соролы @user1 @user2» или «брак @user1 @user2».")
    (a, _), (b, _) = ts[0], ts[1]
    if 0 in (a, b): return await m.reply(UNKNOWN_AT)
    if a == b: return await m.reply("Это один и тот же человек.")
    cid = m.chat.id
    if kind == "s":
        if are_sorols(cid, a, b): return await m.reply("Они и так соролы.")
        add_sorol(cid, a, b); await m.reply(f"💞 {name_of(cid,a)} и {name_of(cid,b)} теперь соролы. По решению админа. 🎉")
    else:
        del_marriage(cid, a); del_marriage(cid, b); add_marriage(cid, a, b)
        await m.reply(f"💍 {name_of(cid,a)} и {name_of(cid,b)} теперь в браке. По решению админа. 🎉")

def _args_of(m, cmd, *phrases):
    if cmd and cmd.args: return cmd.args
    return re.sub(r"(?i)^\s*(?:" + "|".join(phrases) + r")", "", m.text or "") if phrases else ""

@dp.message(Command("sorol_offer", "сорольство"))
@dp.message(F.text.lower().startswith(("предложить сорольство", "стать соролами")))
async def propose_sorol(m: types.Message, cmd: CommandObject = None):
    args = _args_of(m, cmd, "предложить сорольство", "стать соролами")
    if m.chat.type != "private" and len(pick_targets(m, args)) >= 2:
        if not await is_admin(m.chat.id, m.from_user.id): return await m.reply("Соединять соролов могут только админы.")
        return await force_pair(m, args, "s")
    await offer(m, "s", args)
@dp.message(Command("marry", "брак"))
@dp.message(F.text.lower().startswith(("предложить брак", "вступить в брак")))
async def propose_marry(m: types.Message, cmd: CommandObject = None):
    args = _args_of(m, cmd, "предложить брак", "вступить в брак")
    if m.chat.type != "private" and len(pick_targets(m, args)) >= 2:
        if not await is_admin(m.chat.id, m.from_user.id): return await m.reply("Заключать браки без согласия могут только админы.")
        return await force_pair(m, args, "m")
    await offer(m, "m", args)

@dp.callback_query(F.data.regexp(r"^[sm][yn]_\d+_\d+$"))
async def union_cb(c: types.CallbackQuery):
    act, pid, tid = c.data.split("_"); kind, ans = act[0], act[1]; pid, tid = int(pid), int(tid)
    if c.from_user.id != tid: return await c.answer("Это не тебе.", show_alert=True)
    if ans == "n": await c.message.edit_text("💔 Отклонено."); return await c.answer()
    cid = c.message.chat.id; u1, u2 = get_user(cid, pid), get_user(cid, tid)
    if not u1 or not u2: await c.message.edit_text("🪽 Не вышло."); return await c.answer()
    n1, n2 = mention(pid, u1[0], u1[1]), mention(tid, u2[0], u2[1])
    if kind == "s":
        if are_sorols(cid, pid, tid) or len(sorols_of(cid, pid)) >= MAX_SOROLS or len(sorols_of(cid, tid)) >= MAX_SOROLS:
            await c.message.edit_text("🪽 Уже не получится."); return await c.answer()
        add_sorol(cid, pid, tid); await c.message.edit_text(f"💞 {n1} и {n2} теперь соролы! 🎉")
    else:
        if spouse_of(cid, pid) or spouse_of(cid, tid):
            await c.message.edit_text("🪽 Кто-то уже в браке."); return await c.answer()
        add_marriage(cid, pid, tid); await c.message.edit_text(f"💍 {n1} и {n2} теперь в браке! 🎉")
    await c.answer()

# Расторжение
@dp.message(Command("divorce", "развод"))
@dp.message(F.text.lower().startswith(("развестись", "расторгнуть брак")))
async def divorce(m: types.Message):
    if m.chat.type == "private": return
    sp = spouse_of(m.chat.id, m.from_user.id)
    if not sp: return await m.reply("Ты не в браке. Свободен.")
    del_marriage(m.chat.id, m.from_user.id)
    await m.reply(f"💔 Брак с {name_of(m.chat.id,sp)} расторгнут. Живи дальше.")
@dp.message(Command("unsorol", "разорвать_сорольство"))
@dp.message(F.text.lower().startswith("разорвать сорольство"))
async def unsorol(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    cid, uid = m.chat.id, m.from_user.id; mine = sorols_of(cid, uid)
    if not mine: return await m.reply("У тебя нет соролов. Свободен.")
    tid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if tid == 0: return await m.reply(UNKNOWN_AT)
    if tid is None and cmd and (cmd.args or "").strip().isdigit(): tid = int(cmd.args.strip())
    if tid is None and len(mine) == 1: tid = mine[0]
    if tid is None: return await m.reply("С кем? Ответом на сообщение сорола, @юзернеймом или ID.")
    if tid not in mine: return await m.reply("Это не твой сорол.")
    del_sorol(cid, uid, tid); await m.reply(f"💔 Сорольство с {name_of(cid,tid)} разорвано. Живи дальше.")

# Списки. Админ: «соролы @user1 @user2» — соединить без согласия
@dp.message(Command("sorols", "соролы"))
async def list_sorols(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    args = ((cmd.args if cmd else "") or "").strip()
    if args:
        ts = pick_targets(m, args)
        if len(ts) >= 2:
            if not await is_admin(m.chat.id, m.from_user.id): return await m.reply("Соединять соролов могут только админы.")
            return await force_pair(m, args, "s")
        if len(ts) == 1:
            uid = ts[0][0]
            if uid == 0: return await m.reply(UNKNOWN_AT)
            ss = sorols_of(m.chat.id, uid)
            return await m.reply(f"💞 Соролы {name_of(m.chat.id,uid)}: " + (", ".join(name_of(m.chat.id, x) for x in ss) or "нет."))
    cur.execute("SELECT user_a,user_b FROM rp_sorols WHERE chat_id=?", (m.chat.id,)); rows = cur.fetchall()
    if not rows: return await m.reply("Соролов нет. Пусто, как в моей душе.")
    await reply_lines(m, "💞 <b>Соролы:</b>", [f"{name_of(m.chat.id,a)} + {name_of(m.chat.id,b)}" for a, b in rows])
@dp.message(Command("marriages", "браки"))
async def list_marriages(m: types.Message):
    if m.chat.type == "private": return
    cur.execute("SELECT user_a,user_b FROM rp_marriages WHERE chat_id=?", (m.chat.id,)); rows = cur.fetchall()
    if not rows: return await m.reply("Браков нет. Любовь умерла. Или не рождалась.")
    await reply_lines(m, "💍 <b>Браки:</b>", [f"{name_of(m.chat.id,a)} + {name_of(m.chat.id,b)}" for a, b in rows])

# Принудительно (владелец чата; то же умеют админы через «соролы @a @b» / «брак @a @b»)
@dp.message(Command("sorol_force"))
async def force_sorol(m: types.Message, cmd: CommandObject):
    if not await is_creator(m.chat.id, m.from_user.id): return
    await force_pair(m, cmd.args, "s")
@dp.message(Command("marry_force"))
async def force_marry(m: types.Message, cmd: CommandObject):
    if not await is_creator(m.chat.id, m.from_user.id): return
    await force_pair(m, cmd.args, "m")

# ---------- Семья ----------
@dp.message(Command("adopt", "усыновить", "удочерить", "ребёнок"))
async def adopt(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    uid, name, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if uid == 0: return await m.reply(UNKNOWN_AT)
    if uid is None: return await m.reply("Ответом на сообщение или @юзернеймом.")
    p = m.from_user
    if p.id == uid: return await m.reply("Нет.")
    ensure_user(m.chat.id, p)
    cur.execute("INSERT OR IGNORE INTO family(chat_id,parent,child) VALUES(?,?,?)", (m.chat.id, p.id, uid)); conn.commit()
    await m.reply(f"🪽 {mention(p.id,p.full_name)} теперь родитель {mention(uid,name)}. Поздравляю. Наверное.")
@dp.message(Command("disown", "отказаться"))
async def disown(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    uid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if uid == 0: return await m.reply(UNKNOWN_AT)
    if uid is None: return
    cur.execute("DELETE FROM family WHERE chat_id=? AND parent=? AND child=?", (m.chat.id, m.from_user.id, uid)); conn.commit()
    await m.reply("🪽 Связь разорвана.")
@dp.message(Command("children", "дети"))
async def children(m: types.Message):
    if m.chat.type == "private": return
    cur.execute("SELECT child FROM family WHERE chat_id=? AND parent=?", (m.chat.id, m.from_user.id)); rows = cur.fetchall()
    if not rows: return await m.reply("Детей нет. Свобода.")
    await m.reply("🪽 <b>Твои дети:</b>\n" + "\n".join(name_of(m.chat.id, r[0]) for r in rows))

# ---------- Профиль ----------
LINE = "┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈┈"
def bar(v, mx, n=10):
    k = round(n * min(max(v, 0), max(mx, 1)) / max(mx, 1))
    if v > 0: k = max(1, k)
    return "▰" * k + "▱" * (n - k)
def plain_name(cid, uid):
    cur.execute("SELECT rp_nick,tg_name FROM users WHERE chat_id=? AND user_id=?", (cid, uid)); r = cur.fetchone()
    return rich(r[0]) if r and r[0] else esc(r[1] if r else uid)
cur.execute("CREATE TABLE IF NOT EXISTS banners (user_id INTEGER PRIMARY KEY, file_id TEXT)"); conn.commit()
def get_banner(uid):
    cur.execute("SELECT file_id FROM banners WHERE user_id=?", (uid,)); r = cur.fetchone(); return r[0] if r else ""
@dp.message(Command("banner", "баннер"))
async def cmd_banner(m: types.Message, cmd: CommandObject = None):
    """баннер — ответом на фото (или фото с подписью «баннер»): картинка в твоём профиле. «баннер убрать» — снять."""
    if m.chat.type == "private": return
    a = ((cmd.args if cmd else "") or "").strip().lower()
    if a in ("убрать", "удалить", "снять", "сброс"):
        cur.execute("DELETE FROM banners WHERE user_id=?", (m.from_user.id,)); conn.commit(); return await m.reply("🦇 Баннер снят.")
    ph = (m.reply_to_message.photo if m.reply_to_message else None) or m.photo
    if not ph: return await m.reply("🖼 Ответь командой «баннер» на фото, и оно станет баннером твоего профиля. «баннер убрать» — снять.")
    cur.execute("INSERT OR REPLACE INTO banners(user_id,file_id) VALUES(?,?)", (m.from_user.id, ph[-1].file_id)); conn.commit()
    await m.reply("🖼 Баннер установлен. Смотри в «профиль».")
@dp.message(F.photo, F.caption.lower().startswith(("баннер", "/баннер", "/banner")), F.chat.type.in_({"group", "supergroup"}))
async def banner_caption(m: types.Message): await cmd_banner(m, None)
HR = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬"
def sec(title, *rows):
    """Секция карточки: заголовок + цитата со строками."""
    body = "\n".join(r for r in rows if r)
    return f"{title}\n<blockquote>{body}</blockquote>" if body else ""
@dp.message(Command("profile", "профиль", "info", "инфо", "кто_ты"))
@dp.message(F.text.lower().startswith(("логос кто я", "лог кто я", "кто я")))
async def profile(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    cid = m.chat.id; args = (cmd.args if cmd else "") or ""
    rt = m.reply_to_message
    if rt and rt.from_user and rt.from_user.is_bot and not args.strip(): return await m.reply("Я не веду досье на ботов.")
    tid, tname, _ = pick_target(m, args, True)
    if tid == 0: return await m.reply(UNKNOWN_AT)
    if tid is None: ensure_user(cid, m.from_user); tid = m.from_user.id
    u = get_user(cid, tid)
    if not u: return await m.reply(UNKNOWN_AT)
    now = time.time(); mc = msg_counts(cid, tid); tg = tag_of(cid, tid)
    cur.execute("SELECT credit_score,bankrupt_until,job,joined FROM users WHERE chat_id=? AND user_id=?", (cid, tid)); cs, bk, job, joined = cur.fetchone()
    loan = active_loan(cid, tid); aw = awards_of(cid, tid)
    # --- шапка ---
    flags = ("  ·  🆕 <b>нью</b>" if joined and now - joined < NEW_DAYS * DAY else "")
    L = [f"🦇 <b>ПРОФИЛЬ</b>{flags}", HR, f"👤 <b>{mention(tid, u[0], u[1])}</b>"]
    badges = [x for x in ((f"🎖 {esc(u[15])}" if u[15] else ""), (f"🏷 {esc(tg)}" if tg else ""), (f"⭐ {esc(u[16])}" if u[16] else "")) if x]
    if badges: L.append("  ·  ".join(badges))
    meta = [x for x in ((f"🎂 {esc(u[13])}" if u[13] else ""), (f"🏙 {esc(u[14])}" if u[14] else "")) if x]
    if meta: L.append("  ·  ".join(meta))
    if u[12]: L.append(f"<i>«{esc(u[12])}»</i>")
    # --- активность ---
    anketa = "✅ принята" if u[3] else f"⏳ ещё {days_word(max(0, (u[2] - now) // DAY))}"
    L += ["", sec("📊 <b>АКТИВНОСТЬ</b>",
        f"💬 сегодня <b>{mc[0]}</b>  ·  месяц <b>{mc[2]}</b>  ·  всего <b>{fmt_n(mc[3])}</b>",
        f"📅 неделя  {bar(mc[1], MSG_NORM_WEEK)}  <b>{mc[1]}/{MSG_NORM_WEEK}</b>",
        f"📝 посты   {bar(u[7], POST_NORM)}  <b>{u[7]}/{POST_NORM}</b>",
        f"📋 анкета: {anketa}")]
    # --- финансы ---
    fin = [f"🦇 <b>{fmt_n(u[18])}</b> логсов  ·  ⭐ реп. <b>{u[19]}</b>",
           f"💼 {esc(job) if job else 'безработный'}  ·  🏦 рейтинг <b>{cs}</b> ({score_label(cs)})"]
    if loan: fin.append(f"📉 долг <b>{fmt_n(loan[2])}</b> до {fmt_ts(loan[4])}" + (" ⚠️ просрочен" if loan[4] < now else ""))
    if bk > now: fin.append(f"🏴 банкрот до {fmt_ts(bk)}")
    L += ["", sec("💰 <b>ФИНАНСЫ</b>", *fin)]
    # --- отношения ---
    sp = spouse_of(cid, tid); ss = sorols_of(cid, tid)
    L += ["", sec("💞 <b>ОТНОШЕНИЯ</b>",
        f"💍 брак: {name_of(cid, sp) if sp else '—'}",
        f"🦇 соролы: {', '.join(name_of(cid, x) for x in ss) if ss else '—'}",
        "🤝 " + bond_top_line(cid, tid).replace("Лучшие отношения: ", "лучшая связь: "))]
    if aw: L += ["", sec("🏆 <b>НАГРАДЫ</b>", " · ".join(esc(a) for a in aw))]
    status = []
    if u[4] > now: status.append(f"🛌 рест до {fmt_ts(u[4])}")
    wn = count_warns(cid, tid)
    if wn: status.append(f"⚠️ варны {wn}/{WARN_LIMIT}")
    if status: L += ["", "  ·  ".join(status)]
    text = "\n".join(L); banner = get_banner(tid)
    if banner:
        try:
            if len(text) <= 1024: return await m.reply_photo(banner, caption=text)
            await m.reply_photo(banner)
        except Exception: pass
    await m.reply(text)
# Поля профиля: храним сырой текст, экранируем при выводе (раньше экранировалось дважды)
async def set_profile(m, cmd, field, limit, ok, default=None):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user)
    set_field(m.chat.id, m.from_user.id, field, clip(cmd.args or default or "", limit)); await m.reply(ok)
@dp.message(Command("bio", "био", "о_себе", "описание"))
async def bio(m: types.Message, cmd: CommandObject): await set_profile(m, cmd, "bio", 300, "🦇 Записал. Наверное, это важно. Или нет.")
@dp.message(Command("birthday", "др"))
async def bday(m: types.Message, cmd: CommandObject): await set_profile(m, cmd, "birthday", 30, "🦇 ДР записан. Поздравлю. Может быть.")
@dp.message(Command("city", "город"))
async def city(m: types.Message, cmd: CommandObject): await set_profile(m, cmd, "city", 60, "🦇 Город записан.")
@dp.message(Command("nick", "ник"))
async def nick_cmd(m: types.Message, cmd: CommandObject):
    """+ник Текст — свой ник (он показывается в РП-действиях). Модер: +ник @игрок Текст / ответом. «+ник» без текста — сбросить."""
    if m.chat.type == "private": return
    cid = m.chat.id; ensure_user(cid, m.from_user); admin = await is_admin(cid, m.from_user.id)
    uid, text = m.from_user.id, emojify(m, cmd.args)
    if admin:
        t_uid, _, rest = pick_target(m, cmd.args)
        if t_uid == 0: return await m.reply(UNKNOWN_AT)
        if t_uid: uid, text = t_uid, emojify(m, rest)
    if vis_len(text) > 60: return await m.reply("Ник — до 60 символов.")
    set_field(cid, uid, "rp_nick", text)
    await m.reply(f"🦇 Ник: {rich(text)}. Теперь в РП-действиях он." if text else "🦇 Ник сброшен.")
@dp.message(Command("title", "титул"))
async def title_cmd(m: types.Message, cmd: CommandObject):
    """+титул Текст (модер) — ответом / @игрок / себе. Титул пишется в профиле (инфо). «+титул @игрок» без текста — снять."""
    if m.chat.type == "private": return
    if not await is_admin(m.chat.id, m.from_user.id): return await m.reply("Только модер.")
    uid, name, text = pick_target(m, cmd.args)
    if uid == 0: return await m.reply(UNKNOWN_AT)
    if uid is None: ensure_user(m.chat.id, m.from_user); uid, name = m.from_user.id, m.from_user.full_name
    text = clip(text, 60); set_field(m.chat.id, uid, "title", text)
    await m.reply(f"🪽 {mention(uid, name)} получает титул: {esc(text)}." if text else f"🪽 У {mention(uid, name)} больше нет титула.")
@dp.message(Command("tag", "тег"))
async def tag_cmd(m: types.Message, cmd: CommandObject):
    """+тег Текст — тег в Телеграме (до 16 символов, без эмодзи) + показывается в топе. «+тег снять» — убрать."""
    if m.chat.type == "private": return
    cid = m.chat.id; ensure_user(cid, m.from_user); admin = await is_admin(cid, m.from_user.id)
    if not admin and not TAG_SELF: return await m.reply("Тег выдаёт модер.")
    uid, name, text = m.from_user.id, m.from_user.full_name, (cmd.args or "").strip()
    if admin:
        t_uid, t_name, text = pick_target(m, cmd.args)
        if t_uid == 0: return await m.reply(UNKNOWN_AT)
        if t_uid: uid, name = t_uid, t_name
    text = text.strip()
    if not text: return await m.reply("🪽 «+тег Текст» — поставить (ответом или @ником — другому, модеру). «+тег снять» — убрать. До 16 символов, без эмодзи.")
    if text.lower() in ("снять", "убрать", "сброс", "-"): text = ""
    if len(text) > 16: return await m.reply(f"🪽 Тег — до 16 символов, у тебя {len(text)}.")
    if EMOJI_RE.search(text): return await m.reply("🪽 Эмодзи в теге нельзя — Телеграм не пропускает.")
    set_field(cid, uid, "tag", text); note = ""
    try: await tg_set_tag(cid, uid, text)
    except Exception as e:
        note = f"\n⚠️ В Телеграме тег не встал ({esc(str(e)[:150])}). В топе он будет. Боту нужны права админа с «Управление тегами»; админам/создателю тег поставить нельзя."
    await m.reply((f"🪽 {mention(uid, name)} получает тег: <b>{esc(text)}</b>." if text else f"🪽 Тег {mention(uid, name)} убран.") + note)

# ---------- Админы бота ----------
@dp.message(Command("admins", "админы", "модеры"))
async def admins_list(m: types.Message):
    if m.chat.type == "private": return
    cur.execute("SELECT user_id,level FROM admins WHERE chat_id=?", (m.chat.id,)); rows = cur.fetchall()
    if not rows: return await m.reply("Модеров нет. Всё держится на мне. Как всегда.")
    lv = {1: "Мл. админ", 2: "Ст. админ", 3: "Владелец"}
    await m.reply("🦇 <b>Модерация:</b>\n" + "\n".join(f"{name_of(m.chat.id,u)} — {lv.get(l,'?')}" for u, l in rows))
@dp.message(Command("promote", "повысить"))
async def promote(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_creator(m.chat.id, m.from_user.id): return await m.reply("Только владелец.")
    r = await resolve(m, cmd.args or "")
    if not r: return
    uid, name, rest = r
    try: level = int((rest or "1").split()[0])
    except ValueError: level = 1
    if level not in (1, 2, 3): return await m.reply("1/2/3.")
    cur.execute("INSERT OR REPLACE INTO admins(chat_id,user_id,level) VALUES(?,?,?)", (m.chat.id, uid, level)); conn.commit()
    await m.reply(f"🪽 {mention(uid,name)} повышен до уровня {level}. Теперь может пользоваться командами модерации.")
@dp.message(Command("demote", "понизить", "снять_админа"))
async def demote(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not await is_creator(m.chat.id, m.from_user.id): return await m.reply("Только владелец.")
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r: return
    cur.execute("DELETE FROM admins WHERE chat_id=? AND user_id=?", (m.chat.id, r[0])); conn.commit()
    await m.reply(f"🪽 {mention(r[0],r[1])} лишён полномочий бота.")

# ---------- Наказания ----------
UNITS = {"м":60,"мин":60,"минута":60,"минуты":60,"минут":60,"m":60,"min":60,"ч":3600,"час":3600,"часа":3600,"часов":3600,"h":3600,"д":86400,"дн":86400,"день":86400,"дня":86400,"дней":86400,"d":86400,"н":604800,"нед":604800,"неделя":604800,"недели":604800,"w":604800,"мес":2592000,"месяц":2592000,"месяца":2592000}
FOREVER = {"навсегда", "перм", "перманент", "perm", "forever"}
def parse_duration(args):
    args = (args or "").strip()
    if not args: return None, False, ""
    parts = args.split(maxsplit=1); first = parts[0].lower(); rest = parts[1] if len(parts) > 1 else ""
    if first in FOREVER: return None, True, rest
    m = re.fullmatch(r"(\d+)([a-zа-яё]+)", first)
    if m and m.group(2) in UNITS: return int(m.group(1))*UNITS[m.group(2)], False, rest
    if first.isdigit() and rest:
        p2 = rest.split(maxsplit=1)
        if p2[0].lower() in UNITS: return int(first)*UNITS[p2[0].lower()], False, (p2[1] if len(p2) > 1 else "")
    return None, False, args
def fmt_dur(sec):
    d, r = divmod(int(sec), 86400); h, r = divmod(r, 3600); mn = r // 60; p = []
    if d: p.append(days_word(d))
    if h: p.append(f"{h}ч")
    if mn and not d: p.append(f"{mn}м")
    return " ".join(p) or "меньше минуты"
def fmt_ts(ts): return datetime.datetime.fromtimestamp(ts, MSK).strftime("%d.%m %H:%M")
def add_pun(chat_id, uid, kind, reason, by, duration, active=1):
    now = time.time(); until = now + duration if duration else 0
    cur.execute("INSERT INTO punishments(chat_id,user_id,kind,reason,issued_by,issued_at,until,active) VALUES(?,?,?,?,?,?,?,?)", (chat_id, uid, kind, reason, by, now, until, active)); conn.commit(); return until
def count_warns(chat_id, uid):
    cur.execute("SELECT COUNT(*) FROM punishments WHERE chat_id=? AND user_id=? AND kind='warn' AND active=1 AND (until=0 OR until>?)", (chat_id, uid, time.time()))
    return cur.fetchone()[0]
def _limit(sec):
    if sec is None: return None
    sec = max(int(sec), 60)
    return None if sec > 366*86400 else datetime.timedelta(seconds=sec)
async def apply_mute(chat_id, uid, sec):
    await bot.restrict_chat_member(chat_id, uid, permissions=types.ChatPermissions(can_send_messages=False), until_date=_limit(sec))
async def apply_ban(chat_id, uid, sec): await bot.ban_chat_member(chat_id, uid, until_date=_limit(sec))
async def mod_guard(m): return m.chat.type != "private" and m.from_user and await is_admin(m.chat.id, m.from_user.id)
async def target_guard(m, args):
    r = await resolve(m, args)
    if not r: return None
    uid, name, args = r
    if uid == bot.id: await m.reply("Ботов не трогаю."); return None
    if await is_creator(m.chat.id, uid): await m.reply("Владельца нельзя. Я не самоубийца."); return None
    if await is_admin(m.chat.id, uid) and not await is_creator(m.chat.id, m.from_user.id): await m.reply("Админов только владелец может трогать."); return None
    return uid, name, args
NO_RIGHTS = "\nСделай меня админом с правами банить/ограничивать."

@dp.message(Command("mute", "мут", "мьют"))
async def cmd_mute(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, args = r; sec, forever, reason = parse_duration(args)
    if forever: sec = None
    elif sec is None: sec = DEFAULT_MUTE_MIN*60
    try: await apply_mute(m.chat.id, uid, sec)
    except Exception as e: return await m.reply(f"🪽 Не вышло: {esc(e)}{NO_RIGHTS}")
    until = add_pun(m.chat.id, uid, "mute", reason, m.from_user.id, sec)
    await m.reply(f"🪽 {mention(uid,name)} заткнут {'навсегда' if sec is None else f'на {fmt_dur(sec)} (до {fmt_ts(until)})'}.\nПричина: {esc(reason) or '—'}")
@dp.message(Command("unmute", "размут", "анмут"))
async def cmd_unmute(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, _ = r
    try: await bot.restrict_chat_member(m.chat.id, uid, permissions=types.ChatPermissions(can_send_messages=True, can_send_audios=True, can_send_documents=True, can_send_photos=True, can_send_videos=True, can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True, can_add_web_page_previews=True, can_invite_users=True))
    except Exception as e: return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    cur.execute("UPDATE punishments SET active=0 WHERE chat_id=? AND user_id=? AND kind='mute'", (m.chat.id, uid)); conn.commit()
    await m.reply(f"🐰 {mention(uid,name)} снова может говорить. Говори тише.")
@dp.message(Command("ban", "бан"))
async def cmd_ban(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, args = r; sec, forever, reason = parse_duration(args)
    try: await apply_ban(m.chat.id, uid, sec)
    except Exception as e: return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    until = add_pun(m.chat.id, uid, "ban", reason, m.from_user.id, sec)
    await m.reply(f"🦇 {mention(uid,name)} изгнан {'навсегда' if sec is None else f'на {fmt_dur(sec)} (до {fmt_ts(until)})'}.\nПричина: {esc(reason) or '—'}")
@dp.message(Command("unban", "разбан"))
async def cmd_unban(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, _ = r
    try: await bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
    except Exception as e: return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    cur.execute("UPDATE punishments SET active=0 WHERE chat_id=? AND user_id=? AND kind='ban'", (m.chat.id, uid)); conn.commit()
    await m.reply(f"🐰 {mention(uid,name)} прощён. Не подведи.")
@dp.message(Command("kick", "кик"))
async def cmd_kick(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, reason = r
    try: await bot.ban_chat_member(m.chat.id, uid); await bot.unban_chat_member(m.chat.id, uid, only_if_banned=True)
    except Exception as e: return await m.reply(f"🪽 {esc(e)}{NO_RIGHTS}")
    add_pun(m.chat.id, uid, "kick", reason, m.from_user.id, None, 0)
    await m.reply(f"🦇 {mention(uid,name)} выдворен.\nПричина: {esc(reason) or '—'}")
@dp.message(Command("warn", "варн", "пред"))
async def cmd_warn(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, args = r; sec, forever, reason = parse_duration(args)
    if forever: sec = None
    elif sec is None: sec = DEFAULT_WARN_DAYS*DAY
    until = add_pun(m.chat.id, uid, "warn", reason, m.from_user.id, sec); n = count_warns(m.chat.id, uid)
    await m.reply(f"🪽 {mention(uid,name)} получает предупреждение ({n}/{WARN_LIMIT}).\nДействует: {'бессрочно' if not until else 'до '+fmt_ts(until)}\nПричина: {esc(reason) or '—'}")
    if n >= WARN_LIMIT:
        try:
            await apply_ban(m.chat.id, uid, None)
            add_pun(m.chat.id, uid, "ban", f"авто: {WARN_LIMIT} варна", bot.id, None)
            await m.answer(f"🦇 {mention(uid,name)} набрал {WARN_LIMIT} варна — бан навсегда.")
        except Exception as e: await m.answer(f"🪽 {esc(e)}{NO_RIGHTS}")
@dp.message(Command("unwarn", "снять_варн", "анварн", "унварн"))
async def cmd_unwarn(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, _ = r
    cur.execute("UPDATE punishments SET active=0 WHERE id=(SELECT id FROM punishments WHERE chat_id=? AND user_id=? AND kind='warn' AND active=1 AND (until=0 OR until>?) ORDER BY id DESC LIMIT 1)", (m.chat.id, uid, time.time())); conn.commit()
    await m.reply(f"🐰 Один варн снят с {mention(uid,name)}. Осталось: {count_warns(m.chat.id,uid)}")
@dp.message(Command("history", "история"))
async def cmd_history(m: types.Message, cmd: CommandObject):
    if not await mod_guard(m): return
    r = await target_guard(m, cmd.args)
    if not r: return
    uid, name, _ = r
    cur.execute("SELECT kind,reason,issued_at,until,active FROM punishments WHERE chat_id=? AND user_id=? ORDER BY id DESC LIMIT 10", (m.chat.id, uid)); rows = cur.fetchall()
    if not rows: return await m.reply(f"🦇 У {mention(uid,name)} чисто.")
    kinds = {"warn": "Варн", "mute": "Мут", "ban": "Бан", "kick": "Кик"}; now = time.time(); lines = []
    for kind, reason, issued, until, active in rows:
        live = bool(active) and (until == 0 or until > now)
        line = f"{'🪽' if live else '🦇'} {kinds.get(kind,kind)} · {fmt_ts(issued)}"
        if kind != "kick": line += ", бессрочно" if until == 0 else f", до {fmt_ts(until)}"
        if reason: line += f" — {esc(reason)}"
        lines.append(line)
    await m.reply(f"📋 История {mention(uid,name)}:\n" + "\n".join(lines))
@dp.message(Command("punished", "наказания"))
async def cmd_punished(m: types.Message):
    if not await mod_guard(m): return
    cur.execute("SELECT user_id,kind,reason,until FROM punishments WHERE chat_id=? AND kind IN('mute','ban') AND active=1 AND (until=0 OR until>?) ORDER BY id DESC LIMIT 30", (m.chat.id, time.time())); rows = cur.fetchall()
    if not rows: return await m.reply("🦇 Сейчас никто не наказан.")
    lines = [f"{'🔇' if k=='mute' else '⛔'} {name_of(m.chat.id,u)}" + (", бессрочно" if not until else f", до {fmt_ts(until)}") + (f" — {esc(r)}" if r else "") for u, k, r, until in rows]
    await m.reply("\n".join(lines))

# ---------- Рест / анкета / заметка ----------
@dp.message(Command("rest", "рест"))
async def cmd_rest(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    r = await resolve(m, cmd.args)
    if not r: return
    uid, _, rest_args = r
    try: days = int((rest_args or "").split()[0])
    except (IndexError, ValueError): return await m.reply("Укажи число дней.")
    if not 1 <= days <= MAX_REST_DAYS: return await m.reply(f"1–{MAX_REST_DAYS}.")
    u = get_user(m.chat.id, uid); now = time.time()
    if not u: return await m.reply(UNKNOWN_AT)
    if u[5] and now - u[5] < REST_COOLDOWN_DAYS*DAY: return await m.reply("Рест недавно был.")
    cur.execute("UPDATE users SET rest_until=?,last_rest_taken=? WHERE chat_id=? AND user_id=?", (now + days*DAY, now, m.chat.id, uid)); conn.commit()
    await m.reply(f"🛌 {mention(uid,u[0],u[1])} свалил в закат на {days_word(days)}.")
@dp.message(Command("unrest", "унрест"))
async def cmd_unrest(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r: return
    set_field(m.chat.id, r[0], "rest_until", 0); await m.reply("🐰 Вернулся. Работай.")
@dp.message(Command("anketa", "анкета"))
async def cmd_anketa(m: types.Message, cmd: CommandObject = None):
    """+анкета — для всех: анкета по шаблону в ЛС бота. Админ ответом/@юзом на игрока — отметить анкету сданной вручную."""
    if m.chat.type == "private": return
    cid = m.chat.id
    if await is_admin(cid, m.from_user.id):
        args0 = ((cmd.args if cmd else "") or "").strip().lower()
        if args0 in ("я", "мне", "сдана", "сдал", "сдала", "принята", "ок"):          # админ отмечает свою анкету
            ensure_user(cid, m.from_user)
            cur.execute("UPDATE users SET anketa_done=1 WHERE chat_id=? AND user_id=?", (cid, m.from_user.id)); conn.commit()
            return await m.reply(f"🪽 Анкета {mention(m.from_user.id, m.from_user.full_name)} принята.")
        uid, name, nick_text = pick_target(m, (cmd.args if cmd else "") or "", True)
        if uid == 0: return await m.reply(UNKNOWN_AT)
        if uid:
            if uid == m.from_user.id: ensure_user(cid, m.from_user)
            nick = clip(nick_text, 60) or None
            cur.execute("UPDATE users SET anketa_done=1,rp_nick=COALESCE(?,rp_nick) WHERE chat_id=? AND user_id=?", (nick, cid, uid)); conn.commit()
            return await m.reply(f"🪽 Анкета {mention(uid,name,nick)} принята.")
    ensure_user(cid, m.from_user)
    await link_button(m, "", "📝 Заполнить анкету", f"anketa_{cid}", "Анкета по шаблону — в личке бота. Жми.")
@dp.message(Command("anketas", "анкеты", "список_анкет"))
async def cmd_anketas(m: types.Message, cmd: CommandObject = None):
    """список анкет — кто сдал, кто нет (админам)."""
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    cid = m.chat.id; admins = await admin_ids(cid) or set()
    cur.execute("SELECT user_id,tg_name,rp_nick,anketa_done,anketa_deadline FROM users WHERE chat_id=? AND left_chat=0 ORDER BY tg_name", (cid,))
    done, wait = [], []; now = time.time()
    for uid, name, nick, d, dl in cur.fetchall():
        if uid in admins: continue
        label = esc(nick or name) + (f" ({esc(name)})" if nick and nick != name else "")
        if d: done.append(f"• {label}")
        else: wait.append(f"• {label} — ещё {days_word(max(0, (dl - now) // DAY))}")
    await reply_lines(m, f"📋 <b>Анкеты. Сдали ({len(done)}):</b>", done or ["—"])
    await reply_lines(m, f"⏳ <b>Не сдали ({len(wait)}):</b>", wait or ["—"])
@dp.message(Command("note", "заметка"))
async def cmd_note(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    r = await resolve(m, cmd.args or "")
    if not r: return
    uid, _, text = r
    if not text: return await m.reply("Ответом/@юзом + текст.")
    set_field(m.chat.id, uid, "last_post_note", clip(text, 300)); await m.reply("📝 Записал.")

# ---------- Отсрочка анкеты ----------
# Игрок просит отсрочку -> бот призывает модеров -> модер кнопкой даёт или отказывает.
# Одна выданная отсрочка на игрока; одновременно может висеть только одна заявка.
@dp.message(Command("deferral", "отсрочка", "взять_отсрочку"))
@dp.message(F.text.regexp(r"(?i)^\s*(?:(?:логос|лог)[\s,:;]+)?взять\s+отсрочку"))
async def cmd_deferral(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not m.from_user: return
    cid, u = m.chat.id, m.from_user
    ensure_user(cid, u); row = get_user(cid, u.id)
    if row[3]: return await m.reply("🦇 Анкета уже принята. Отсрочка тебе не нужна.")
    if await is_admin(cid, u.id): return await m.reply("🦇 Ты модер. Тебя анкета не кикает.")
    cur.execute("SELECT status FROM deferrals WHERE chat_id=? AND user_id=?", (cid, u.id))
    st = [r[0] for r in cur.fetchall()]
    if "pending" in st: return await m.reply("🪽 Заявка уже висит. Модеры в курсе. Жди.")
    if "approved" in st: return await m.reply("🪽 Отсрочку ты уже брал. Второй не будет.")
    if cmd is not None and cmd.args: reason = cmd.args
    else: reason = re.sub(r"(?i)^\s*(?:(?:логос|лог)[\s,:;]+)?взять\s+отсрочку[\s,:;]*", "", m.text or "")
    dm = re.match(r"\s*(\d+)\s*(?:д|дн|дня|дней|день|d)?\b\s*(.*)$", reason, re.I | re.S)   # «5», «5 дней», «5 болею»
    days = DEFER_DAYS
    if dm:
        days = int(dm.group(1)); reason = dm.group(2)
        if not 1 <= days <= MAX_DEFER_DAYS: return await m.reply(f"🪽 Отсрочка от 1 до {MAX_DEFER_DAYS} дней.")
    reason = clip(reason, 200)
    cur.execute("INSERT INTO deferrals(chat_id,user_id,reason,requested,days) VALUES(?,?,?,?,?)", (cid, u.id, reason, time.time(), days)); conn.commit()
    did = cur.lastrowid
    mods = await admin_ids(cid) or set(); mods.discard(bot.id)
    hidden = "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in sorted(mods)[:30])
    left = max(0, (row[2] - time.time()) // DAY)
    kb = InlineKeyboardBuilder()
    kb.button(text=f"✅ Дать на {days_word(days)}", callback_data=f"df_y_{did}")
    kb.button(text="❌ Отказать", callback_data=f"df_n_{did}"); kb.adjust(1)
    await m.answer(f"🦇 <b>Модеры, просьба об отсрочке анкеты.</b>\n{mention(u.id, u.full_name, row[1])} просит отсрочку на {days_word(days)} (до дедлайна осталось {days_word(left)}).\n"
                   f"Причина: {esc(reason) or '—'}{hidden}", reply_markup=kb.as_markup())

@dp.callback_query(F.data.regexp(r"^df_[yn]_\d+$"))
async def deferral_cb(c: types.CallbackQuery):
    _, ans, did = c.data.split("_"); did = int(did)
    cur.execute("SELECT chat_id,user_id,status,days FROM deferrals WHERE id=?", (did,)); r = cur.fetchone()
    if not r or r[0] != c.message.chat.id: return await c.answer("Заявки нет.", show_alert=True)
    cid, uid, status, days = r
    if not await is_admin(cid, c.from_user.id): return await c.answer("Решают только модеры.", show_alert=True)
    if c.from_user.id == uid and c.from_user.id != OWNER_ID: return await c.answer("Свою заявку не решают.", show_alert=True)
    if status != "pending": return await c.answer("Уже решено.", show_alert=True)
    who = mention(c.from_user.id, c.from_user.full_name)
    if ans == "y":
        u = get_user(cid, uid)
        if not u or u[3]:
            cur.execute("UPDATE deferrals SET status='closed' WHERE id=?", (did,)); conn.commit()
            await c.message.edit_text("🪽 Заявка неактуальна: анкета уже принята или игрок ушёл."); return await c.answer()
        new_deadline = max(u[2], time.time()) + days*DAY
        cur.execute("UPDATE users SET anketa_deadline=?,last_ping=0 WHERE chat_id=? AND user_id=?", (new_deadline, cid, uid))
        cur.execute("UPDATE deferrals SET status='approved',decided_by=? WHERE id=?", (c.from_user.id, did)); conn.commit()
        await c.message.edit_text(f"🐰 {name_of(cid, uid)} получает отсрочку анкеты на {days_word(days)} (до {fmt_ts(new_deadline)}). Выдал: {who}.")
    else:
        cur.execute("UPDATE deferrals SET status='rejected',decided_by=? WHERE id=?", (c.from_user.id, did)); conn.commit()
        await c.message.edit_text(f"🪽 {name_of(cid, uid)}, в отсрочке отказано. Решил: {who}. Сдавай анкету.")
    await c.answer()

# ---------- Статы / топ / список (по сообщениям) ----------
def msg_counts(cid, uid):
    """(сегодня, неделя, месяц, всего)."""
    cur.execute("SELECT COALESCE(SUM(CASE WHEN day=? THEN cnt END),0),COALESCE(SUM(CASE WHEN day>=? THEN cnt END),0),COALESCE(SUM(CASE WHEN day>=? THEN cnt END),0),COALESCE(SUM(cnt),0) FROM msg_stats WHERE chat_id=? AND user_id=?",
                (today_str(), week_start_str(), month_start_str(), cid, uid))
    return cur.fetchone()
def week_msgs_map(cid):
    cur.execute("SELECT user_id,SUM(cnt) FROM msg_stats WHERE chat_id=? AND day>=? GROUP BY user_id", (cid, week_start_str())); return dict(cur.fetchall())
def _period(arg):
    a = (arg or "").strip().lower()
    if a.startswith("н"): return "week"
    if a.startswith("м"): return "month"
    if a.startswith(("в", "a", "а")): return "all"
    return "day"
PERIOD_TITLE = {"day": "сегодня", "week": "за неделю", "month": "за месяц", "all": "за всё время"}
@dp.message(Command("stats", "статы", "стата", "me", "я"))
async def cmd_stats(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    cid = m.chat.id; tid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if tid == 0: return await m.reply(UNKNOWN_AT)
    if tid is None: ensure_user(cid, m.from_user); tid = m.from_user.id
    u = get_user(cid, tid)
    if not u: return await m.reply(UNKNOWN_AT)
    now = time.time(); mc = msg_counts(cid, tid)
    rest = f"до {datetime.datetime.fromtimestamp(u[4],MSK).strftime('%d.%m')}" if u[4] > now else "нет"
    anketa = "🪽 принята" if u[3] else f"🪽 ещё {days_word(max(0,(u[2]-now)//DAY))}"
    await m.reply(f"📊 <b>{mention(tid,u[0],u[1])}</b>\nАнкета: {anketa}\n"
                  f"Сообщения: сегодня {mc[0]} · неделя {mc[1]}/{MSG_NORM_WEEK} · месяц {mc[2]} · всего {mc[3]}\n"
                  f"Посты: {u[7]}/{POST_NORM}\nРест: {rest}\nВарны: {count_warns(cid,tid)}\nБаланс: {fmt_n(u[18])} 🦇")
MEDALS = ["🥇", "🥈", "🥉"]
def top_block(cid, title, rows, unit, subtitle="", me=None):
    """rows: [(uid, значение, доп.текст)] — топ-10: подиум с полосами + список 4–10 цитатой. me=(место, uid, значение) — строка «ты», если ты вне топа."""
    mx = max(rows[0][1], 1); out = [f"🏆 <b>{title}</b>"]
    if subtitle: out.append(f"<i>{subtitle}</i>")
    out.append(HR)
    for i, (uid, val, extra) in enumerate(rows[:3]):
        out += [f"{MEDALS[i]} <b>{plain_name(cid, uid)}</b>{extra}", f"      ┗ {bar(val, mx)}  <b>{fmt_n(val)}</b> {unit}"]
    rest = [f"<b>{i}.</b> {plain_name(cid, uid)}{extra} — <b>{fmt_n(val)}</b>" for i, (uid, val, extra) in enumerate(rows[3:10], 4)]
    if rest: out += ["", "<blockquote>" + "\n".join(rest) + "</blockquote>"]
    if me: out += ["", f"👉 Ты на <b>{me[0]}</b> месте — <b>{fmt_n(me[2])}</b> {unit}"]
    return "\n".join(out)
def _extra(tag, rest, now): return (f" «{esc(tag)}»" if tag else "") + (" 🛌" if rest > now else "")
def _my_place(rows_all, uid):
    """rows_all: [(uid, значение, …)] целиком -> (место, uid, значение), если ты не попал в топ-10."""
    for i, r in enumerate(rows_all, 1):
        if r[0] == uid: return (i, uid, r[1]) if i > 10 else None
    return None
@dp.message(Command("top", "топ"))
async def cmd_top(m: types.Message, cmd: CommandObject = None):
    """топ дня / недели / месяца / вся — по сообщениям; топ постов — по постам; топ игр — отдельный игровой топ."""
    if m.chat.type == "private": return
    cid = m.chat.id; arg = ((cmd.args if cmd else "") or "").strip().lower(); now = time.time(); me = m.from_user.id
    hint = "\n\n<i>топ дня · недели · месяца · вся · постов · игр</i>"
    if arg.startswith(("игр", "мафи", "game")): return await cmd_gametop(m)
    if arg.startswith("пост"):
        cur.execute("SELECT user_id,post_count,rest_until,tag FROM users WHERE chat_id=? AND left_chat=0 AND post_count>0 ORDER BY post_count DESC", (cid,)); allr = cur.fetchall()
        if not allr: return await m.reply("Постов пока нет." + hint)
        return await m.reply(top_block(cid, "ТОП ПО ПОСТАМ", [(u, p, _extra(tg, r, now)) for u, p, r, tg in allr[:10]], "пост.", f"неделя · норма {POST_NORM}", _my_place(allr, me)) + hint)
    per = _period(arg)
    cond, par = {"day": ("AND s.day=?", [today_str()]), "week": ("AND s.day>=?", [week_start_str()]), "month": ("AND s.day>=?", [month_start_str()]), "all": ("", [])}[per]
    cur.execute(f"SELECT s.user_id,SUM(s.cnt) AS c,u.rest_until,u.tag FROM msg_stats s JOIN users u ON u.chat_id=s.chat_id AND u.user_id=s.user_id WHERE s.chat_id=? AND u.left_chat=0 {cond} GROUP BY s.user_id ORDER BY c DESC", [cid] + par)
    allr = cur.fetchall()
    if not allr: return await m.reply("Пусто. Все молчат. Красота.")
    await m.reply(top_block(cid, "ТОП ПО СООБЩЕНИЯМ", [(u, c, _extra(tg, r, now)) for u, c, r, tg in allr[:10]], "сообщ.", PERIOD_TITLE[per], _my_place(allr, me)) + hint)

# ---------- Отдельный топ игр ----------
def mafia_rank(wins):
    for lim, name in ((50, "👑 Легенда"), (25, "🎖 Мастер"), (10, "🎯 Хитрец"), (3, "🎲 Игрок")):
        if wins >= lim: return name
    return "🌱 Новичок"
@dp.message(Command("gametop", "игротоп", "гтоп", "топигр"))
async def cmd_gametop(m: types.Message, cmd: CommandObject = None):
    """Игровой топ беседы: сейчас — мафия (по победам, затем по проценту побед)."""
    if m.chat.type == "private": return
    cid = m.chat.id; me = m.from_user.id
    cur.execute("SELECT s.user_id,s.games,s.wins FROM mafia_stats s JOIN users u ON u.user_id=s.user_id AND u.chat_id=? AND u.left_chat=0 WHERE s.games>0 ORDER BY s.wins DESC, (1.0*s.wins/s.games) DESC, s.games ASC", (cid,))
    allr = cur.fetchall()
    cur.execute("SELECT s.user_id,s.games,s.wins FROM bunker_stats s JOIN users u ON u.user_id=s.user_id AND u.chat_id=? AND u.left_chat=0 WHERE s.games>0 ORDER BY s.wins DESC, s.games ASC LIMIT 5", (cid,)); bun = cur.fetchall()
    mini = []
    for title, key in (("🐊 Крокодил", "croc"), ("🔤 Виселица", "hang"), ("❓ Викторина", "quiz")):
        cur.execute("SELECT s.user_id,s.games,s.wins FROM game_stats s JOIN users u ON u.user_id=s.user_id AND u.chat_id=? AND u.left_chat=0 WHERE s.game=? AND s.games>0 ORDER BY s.wins DESC, s.games ASC LIMIT 3", (cid, key))
        rows = cur.fetchall()
        if rows: mini.append((title, rows))
    if not allr and not bun and not mini: return await m.reply("🎮 <b>ИГРОВОЙ ТОП</b>\n" + HR + "\nВ игры ещё никто не играл. Начни: «мафия создать» или «бункер создать».")
    out = ["🎮 <b>ИГРОВОЙ ТОП</b>", "<i>🎭 Мафия · по победам</i>", HR]
    mx = max(allr[0][2], 1) if allr else 1
    if not allr: out.append("Пока никто не играл")
    for i, (uid, g, w) in enumerate(allr[:3]):
        out += [f"{MEDALS[i]} <b>{plain_name(cid, uid)}</b>  ·  {mafia_rank(w)}", f"      ┗ {bar(w, mx)}  <b>{w}</b> поб. из {g}  ·  {round(100 * w / g)}%"]
    rest = [f"<b>{i}.</b> {plain_name(cid, uid)} — <b>{w}</b> поб. · {g} игр · {round(100 * w / g)}%" for i, (uid, g, w) in enumerate(allr[3:10], 4)]
    if rest: out += ["", "<blockquote>" + "\n".join(rest) + "</blockquote>"]
    place = next((i for i, r in enumerate(allr, 1) if r[0] == me), None)
    if place: out += ["", f"👉 Ты на <b>{place}</b> месте — {allr[place-1][2]} поб. из {allr[place-1][1]}"]
    if bun:
        out += ["", "<i>🏚 Бункер · по победам</i>", HR] + [f"{MEDALS[i] if i < 3 else str(i + 1) + '.'} <b>{plain_name(cid, uid)}</b> — <b>{w}</b> поб. из {g}" for i, (uid, g, w) in enumerate(bun)]
    for title, rows in mini:
        out += ["", f"<i>{title} · по победам</i>", HR] + [f"{MEDALS[i]} <b>{plain_name(cid, uid)}</b> — <b>{w}</b> поб. из {g}" for i, (uid, g, w) in enumerate(rows)]
    out += ["", f"<i>Играть: «мафия создать» ({MAFIA_MIN}–{MAFIA_MAX}) · «бункер создать» ({BUNKER_MIN}–{BUNKER_MAX})</i>"]
    await m.reply("\n".join(out))
@dp.message(Command("list", "список"))
async def cmd_list(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    if ((cmd.args if cmd else "") or "").strip().lower().startswith("анкет"): return await cmd_anketas(m)
    wm = week_msgs_map(m.chat.id)
    cur.execute("SELECT user_id,tg_name,rp_nick,anketa_done,post_count,rest_until FROM users WHERE chat_id=? AND left_chat=0", (m.chat.id,))
    rows = cur.fetchall(); now = time.time()
    if not rows: return await m.reply("Пусто.")
    lines = [f"• {mention(u,n,nick)} — посты {p}/{POST_NORM}, сообщ. {wm.get(u,0)}/{MSG_NORM_WEEK}, {'🛌' if r>now else ''}{'📋' if not d else ''}" for u, n, nick, d, p, r in rows]
    chunk = ""
    for line in lines:                        # режем по строкам, чтобы не ломать HTML-теги
        if len(chunk) + len(line) > 3500: await m.answer(chunk); chunk = ""
        chunk += line + "\n"
    if chunk: await m.answer(chunk)

# ---------- РП-действия: базовые + личные ----------
RP_ACTIONS = {"обнять":"обнял","поцеловать":"поцеловал","погладить":"погладил","приобнять":"приобнял","пожать_руку":"пожал руку","дать_пять":"дал пять","поддержать":"поддержал","покормить":"покормил","укрыть_пледом":"укрыл пледом","поклониться":"поклонился","станцевать":"потанцевал с","спеть":"спел с","помолиться":"ушёл на исповедь с","проклясть":"проклял","благословить":"благословил","бездна":"отправил в бездну","похитить":"похитил","съесть":"съел","трахнуть":"трахнул","выебать":"выебал",
    "уебать":"уебал","послать_нахуй":"послал нахуй","записать_на_ноготочки":"записал на ноготочки","испугать":"испугал","извиниться":"извинился перед",
    "кусь":"сделал кусь","кастрировать":"кастрировал","лизнуть":"лизнул","лизь":"сделал лизь","отравить":"отравил","отдаться":"отдался",
    "поздравить":"поздравил","прижать":"прижал","потрогать":"потрогал","похвалить":"похвалил","понюхать":"понюхал",
    "пригласить_на_чаёк":"пригласил на чаёк","пригласить_на_чай":"пригласил на чай","пнуть":"пнул","расстрелять":"расстрелял","секс":"занялся сексом с",
    "делать_секс":"занялся сексом с","сжечь":"сжёг","ущипнуть":"ущипнул","ударить":"ударил","укусить":"укусил","куснуть":"куснул",
    "убить":"убил","шлепнуть":"шлёпнул","облизать":"облизал"}
def custom_list(cid, uid):
    cur.execute("SELECT id,name,emoji,text FROM custom_rpd WHERE chat_id=? AND user_id=? ORDER BY id", (cid, uid)); return cur.fetchall()
def find_action(cid, uid, args):
    """Личная рпд (приоритет) или базовая. -> (вид, название, эмодзи, текст, остаток аргументов) или None."""
    low = (args or "").lower().strip(); best = None
    for _, name, emoji, text in custom_list(cid, uid):
        if low == name or low.startswith(name + " "):
            if best is None or len(name) > len(best[1]): best = ("c", name, emoji, text, args.strip()[len(name):].strip())
    if best: return best
    for key in sorted(RP_ACTIONS, key=len, reverse=True):
        for form in {key, key.replace("_", " ")}:
            if low == form or low.startswith(form + " "): return ("b", key, "🪽", RP_ACTIONS[key], args.strip()[len(form):].strip())
    return None
def base_rpd_text():
    return "🪽 <b>Базовые рпд:</b>\n" + ", ".join(sorted(k.replace("_", " ") for k in RP_ACTIONS))

RPD_HELP = ("🌟 <b>Личные рпд</b> — для всех (до " + str(RPD_MAX) + " штук).\n"
            "Создать: <code>+рпд [название] / [эмодзи] / [текст рп]</code>\n"
            "Пример: <code>+рпд показать язык / 😛 / показал язык</code>\n"
            "В тексте: %user% — кто делает, %target% — на кого направлено.\n"
            "Список: «рпд список» (пришлю в личку). Удалить: <code>-рпд [номер или название]</code>")
@dp.message(Command("рпд"))
async def rpd(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    cid, me = m.chat.id, m.from_user; args = (cmd.args or "").strip()
    ensure_user(cid, me)
    if not args: return await m.reply(base_rpd_text() + "\n\nИспользование: «обнять @ник» или «обнять» ответом на сообщение — слово «рпд» не нужно.\n\n" + RPD_HELP)
    sub, _, tail = args.partition(" "); sl = sub.lower(); tail = tail.strip()
    if sl == "создать":
        parts = [p.strip() for p in emojify(m, tail).split("/", 2)]
        if len(parts) < 3 or not all(parts): return await m.reply("Формат: <code>+рпд [название] / [эмодзи] / [текст рп]</code>\nПример: <code>+рпд показать язык / 😛 / показал язык</code>")
        name, emoji, text = parts[0].lower(), parts[1], parts[2]
        if len(name) > 40 or vis_len(text) > 200: return await m.reply("Название — до 40 символов, текст — до 200.")
        if not EMOJI_RE.search(emoji) or vis_len(emoji) > 12: return await m.reply("Вторым пунктом нужен эмодзи.")
        if name in RP_ACTIONS or name.replace(" ", "_") in RP_ACTIONS: return await m.reply("Такая базовая рпд уже есть. Придумай другое название.")
        mine = custom_list(cid, me.id)
        if any(n == name for _, n, _, _ in mine): return await m.reply("У тебя уже есть рпд с таким названием.")
        if len(mine) >= RPD_MAX: return await m.reply(f"Лимит {RPD_MAX} рпд. Удали лишнее: «-рпд [номер или название]».")
        cur.execute("INSERT INTO custom_rpd(chat_id,user_id,name,emoji,text) VALUES(?,?,?,?,?)", (cid, me.id, name, emoji, text)); conn.commit()
        return await m.reply(f"🌟 Рпд «{esc(name)}» создана ({len(mine)+1}/{RPD_MAX}). Использовать: «{esc(name)}» + цель (слово «рпд» не нужно).")
    if sl == "удалить":
        mine = custom_list(cid, me.id)
        if not tail: return await m.reply("Что удалить? <code>-рпд [номер или название]</code>")
        row = mine[int(tail) - 1] if tail.isdigit() and 1 <= int(tail) <= len(mine) else next((r for r in mine if r[1] == tail.lower()), None)
        if not row: return await m.reply("Не нашёл такую рпд. Номера — в «рпд список».")
        cur.execute("DELETE FROM custom_rpd WHERE id=?", (row[0],)); conn.commit()
        return await m.reply(f"🪽 Рпд «{esc(row[1])}» удалена.")
    if sl in ("список", "лист", "list"):
        lines = [base_rpd_text()]; mine = custom_list(cid, me.id)
        if mine: lines += ["", f"🌟 <b>Твои рпд ({len(mine)}/{RPD_MAX}):</b>"] + [f"{i}. {rich(e)} {esc(n)} — {rich(t)}" for i, (_, n, e, t) in enumerate(mine, 1)]
        else: lines += ["", "У тебя пока нет личных рпд.", RPD_HELP]
        try: await send_chunks(me.id, "\n".join(lines)); return await m.reply("📬 Список отправил тебе в личные сообщения.")
        except Exception:
            return await link_button(m, "", "📬 Открыть ЛС с ботом", "start", "Я не могу писать первым. Нажми кнопку, запусти бота и повтори «рпд список».")
    act = find_action(cid, me.id, args)
    if not act: return await m.reply("Не знаю такого действия. «рпд» — список базовых.")
    kind, name, emoji, text, rest = act
    t_uid = t_name = None
    if rest.strip().isdigit() and len(rest.strip()) >= 6 and not m.reply_to_message:
        t_uid = int(rest.strip()); t_name = ""
    else:
        t_uid, t_name, _ = pick_target(m, rest, True)
        if t_uid == 0: return await m.reply(UNKNOWN_AT)
    needs_target = kind == "b" or "%target%" in text
    if t_uid is None and needs_target: return await m.reply("Ответом на сообщение, @юзернеймом или по ID.")
    if t_uid == me.id and kind == "b": return await m.reply("Себя? Серьёзно?")
    if t_uid:
        u = get_user(cid, t_uid)
        if u and not u[17]: return await m.reply("🪽 У него РП выключено. Уважай.")
    user_l = rp_name(cid, me); target_l = rp_name_id(cid, t_uid, t_name) if t_uid else ""
    if kind == "b": out = f"🪽 {user_l} {text} {target_l}"
    else:
        body = rich(text)
        if "%user%" not in body: body = "%user% " + body
        if t_uid and "%target%" not in body: body += " %target%"
        out = f"{rich(emoji)} " + body.replace("%user%", user_l).replace("%target%", target_l)
    if t_uid and t_uid != me.id:
        old, new = bond_add(cid, me.id, t_uid, 1, daily_cap=5)
        if bond_level(new) > bond_level(old): out += f"\n💞 Новый уровень отношений: {bond_label(new)}"
    await m.reply(out)
@dp.message(Command("рп_нет"))
async def rp_off(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); set_field(m.chat.id, m.from_user.id, "rp_enabled", 0); await m.reply("🪽 РП выключено. Не трогайте.")
@dp.message(Command("рп_да"))
async def rp_on(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); set_field(m.chat.id, m.from_user.id, "rp_enabled", 1); await m.reply("🐰 РП включено. Можете.")

@dp.message(Command("whisper", "шёпот", "шепот"))
async def whisper(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not cmd.args: return
    r = await resolve(m, cmd.args)
    if not r: return
    tid, tname, text = r; text = text.strip()
    if tid == m.from_user.id or tid == bot.id: return await m.reply("Некому шептать.")
    if not text: return await m.reply("Что шептать? «шёпот @ник текст» или ответом.")
    if len(text) > 190: return await m.reply("Максимум 190 символов.")
    if len(WHISPERS) > 500: WHISPERS.pop(next(iter(WHISPERS)))
    tok = secrets.token_hex(4); WHISPERS[tok] = (m.from_user.id, tid, text)
    try: await m.delete()
    except Exception: pass
    kb = InlineKeyboardBuilder(); kb.button(text="🪽 Прочитать", callback_data=f"wh_{tok}")
    await m.answer(f"🪽 {mention(m.from_user.id,m.from_user.full_name)} шепчет {mention(tid,tname)}…", reply_markup=kb.as_markup())

@dp.message(Command("report", "репорт"))
async def report_reply(m: types.Message):
    if m.chat.type == "private" or not m.reply_to_message: return await m.reply("Ответом на сообщение.")
    t = m.reply_to_message.from_user
    await m.reply(f"🪽 Логосу птичка напела, что здесь правила нарушают. {mention(m.from_user.id,m.from_user.full_name)} жалуется на {mention(t.id,t.full_name)}. Разберётесь?")

# ---------- Сетка / глобан (хранится в БД) ----------
GRID = {r[0] for r in cur.execute("SELECT chat_id FROM grid")}
async def chat_title(cid):
    try: return (await bot.get_chat(cid)).title or str(cid)
    except Exception: return str(cid)
@dp.message(Command("grid", "сетка"))
async def cmd_grid(m: types.Message, cmd: CommandObject):
    """сетка <id…> — добавить беседы; в беседе без аргументов — добавить её; в ЛС без аргументов — показать список."""
    if m.from_user.id != OWNER_ID: return
    ids = [x for x in (cmd.args or "").split() if x.lstrip("-").isdigit()]
    if not ids and m.chat.type != "private": ids = [str(m.chat.id)]
    for x in ids:
        GRID.add(int(x)); cur.execute("INSERT OR IGNORE INTO grid(chat_id) VALUES(?)", (int(x),))
    conn.commit()
    mc = main_chat(); lines = [f"{'⭐' if c == mc else '▫️'} {esc(await chat_title(c))} <code>{c}</code>" for c in sorted(GRID)]
    await m.reply(f"🦇 <b>Сетка: {len(GRID)}</b>\n" + ("\n".join(lines) or "—") + "\n\n<i>Выбрать главную беседу: «главная»</i>")
@dp.message(Command("main", "главная", "главная_беседа", "основная"))
async def cmd_main(m: types.Message, cmd: CommandObject = None):
    """главная — выбрать главную беседу сетки кнопкой; «главная тут» — эта беседа; «главная <id>» — по ID; «главная сброс» — снять. Только владелец."""
    if not m.from_user or m.from_user.id != OWNER_ID: return
    a = ((cmd.args if cmd else "") or "").strip().lower()
    if a in ("сброс", "снять", "off", "0"):
        set_main_chat(0); return await m.reply("🦇 Главная беседа снята: все беседы сетки снова равны, бот говорит везде.")
    target = None
    if a in ("тут", "здесь", "эта", "эту", "here") and m.chat.type != "private": target = m.chat.id
    elif a.lstrip("-").isdigit(): target = int(a)
    if target is not None:
        GRID.add(target); cur.execute("INSERT OR IGNORE INTO grid(chat_id) VALUES(?)", (target,)); conn.commit(); set_main_chat(target)
        return await m.reply(f"⭐ Главная беседа сетки: <b>{esc(await chat_title(target))}</b>\nТут засчитываются «#» посты. В остальных беседах сетки ({max(0, len(GRID) - 1)}) бот молчит и умеет только банить.")
    chats = set(GRID)
    if m.chat.type != "private": chats.add(m.chat.id)
    if not chats: return await m.reply("🦇 Сетка пуста. Добавь беседы: «сетка» в беседе или «сетка <id>».")
    kb = InlineKeyboardBuilder(); mc = main_chat()
    for c in sorted(chats): kb.button(text=("⭐ " if c == mc else "") + (await chat_title(c))[:40], callback_data=f"gm_{c}")
    if mc: kb.button(text="🚫 Снять главную", callback_data="gm_0")
    kb.adjust(1)
    await m.reply("⭐ <b>Главная беседа сетки</b>\nВ ней засчитываются «#» посты. В остальных беседах сетки бот молчит и умеет только банить.\nВыбери:", reply_markup=kb.as_markup())
@dp.callback_query(F.data.regexp(r"^gm_-?\d+$"))
async def main_cb(c: types.CallbackQuery):
    if c.from_user.id != OWNER_ID: return await c.answer("Это решает создатель.", show_alert=True)
    cid = int(c.data[3:])
    if cid:
        GRID.add(cid); cur.execute("INSERT OR IGNORE INTO grid(chat_id) VALUES(?)", (cid,)); conn.commit()
    set_main_chat(cid)
    txt = f"⭐ Главная беседа сетки: <b>{esc(await chat_title(cid))}</b>\nВ остальных беседах бот молчит и умеет только банить." if cid else "🦇 Главная беседа снята: бот говорит везде."
    try: await c.message.edit_text(txt)
    except Exception: pass
    await c.answer("Готово")
@dp.message(Command("globalban", "глобан"))
async def cmd_globalban(m: types.Message, cmd: CommandObject = None):
    if m.from_user.id != OWNER_ID: return
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r: return
    for cid in GRID | {m.chat.id}:
        try: await bot.ban_chat_member(cid, r[0])
        except Exception: pass
    await m.reply(f"🦇 {mention(r[0],r[1])} забанен по всей сетке.")
@dp.message(Command("globalunban", "глоразбан"))
async def cmd_globalunban(m: types.Message, cmd: CommandObject = None):
    if m.from_user.id != OWNER_ID: return
    r = await resolve(m, (cmd.args if cmd else "") or "")
    if not r: return
    for cid in GRID | {m.chat.id}:
        try: await bot.unban_chat_member(cid, r[0], only_if_banned=True)
        except Exception: pass
    await m.reply(f"🐰 {mention(r[0],r[1])} разбанен по всей сетке.")

# ---------- Экономика / казино ----------
@dp.message(Command("balance", "баланс", "логсы"))
async def cmd_balance(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); await m.reply(f"🦇 Баланс: {get_user(m.chat.id,m.from_user.id)[18]} логсов.")
@dp.message(Command("daily", "дейли"))
async def cmd_daily(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user)
    cur.execute("SELECT last_daily FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, m.from_user.id)); last = cur.fetchone()[0] or 0
    left = DAY - (time.time() - last)
    if left > 0: return await m.reply(f"Уже брал. Жди {fmt_dur(left)}.")
    amt = random.randint(50, 100)
    add_logs(m.chat.id, m.from_user.id, amt); set_field(m.chat.id, m.from_user.id, "last_daily", time.time())
    await m.reply(f"🦇 +{amt} логсов. Держи. Мне не жалко.")
@dp.message(Command("transfer", "перевод", "передать"))
async def cmd_transfer(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    r = await resolve(m, cmd.args or "")
    if not r: return
    tid, tname, rest = r
    if tid == m.from_user.id: return await m.reply("Себе — смысла нет.")
    try: amt = int((rest or "0").split()[0])
    except ValueError: return await m.reply("Сумма — числом.")
    if amt < 1: return await m.reply("Сумма больше нуля.")
    ensure_user(m.chat.id, m.from_user)
    if not get_user(m.chat.id, tid): return await m.reply(UNKNOWN_AT)
    if get_user(m.chat.id, m.from_user.id)[18] < amt: return await m.reply("Недостаточно.")
    fee = amt // 20
    add_logs(m.chat.id, m.from_user.id, -amt); add_logs(m.chat.id, tid, amt - fee)
    await m.reply(f"🪽 {mention(m.from_user.id,m.from_user.full_name)} перевёл {amt} логсов {mention(tid,tname)} (комиссия {fee}).")
@dp.message(Command("casino", "казино"))
async def cmd_casino(m: types.Message):
    await m.reply("🦇 <b>Казино Логоса:</b>\nслоты 500 · рулетка 500 красное · монетка 500 орёл · кости 500 7\nРулетка: красное/чёрное/чёт/нечет/число 0–36.\nМин. 100, макс. 10000.")

def parse_bet(m, cmd, need_extra):
    """Возвращает (bet, extra_parts) или None."""
    parts = (cmd.args or "").split()
    if len(parts) < 1 + need_extra or not parts[0].isdigit(): return None
    return int(parts[0]), parts[1:]
def take_bet(m, bet):
    ensure_user(m.chat.id, m.from_user)
    if not 100 <= bet <= 10000: return "100–10000."
    if get_user(m.chat.id, m.from_user.id)[18] < bet: return "Нет денег."
    add_logs(m.chat.id, m.from_user.id, -bet); return None

@dp.message(Command("slots", "слоты"))
async def cmd_slots(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    p = parse_bet(m, cmd, 0)
    if not p: return await m.reply("Ставка числом: слоты 500")
    bet = p[0]; err = take_bet(m, bet)
    if err: return await m.reply(err)
    syms = ["🍒", "🍋", "🍊", "🔔", "⭐", "7️⃣"]; r = [random.choice(syms) for _ in range(3)]
    mult = {"🍒": 3, "🍋": 4, "🍊": 5, "🔔": 8, "⭐": 15, "7️⃣": 30}; win = 0
    if r[0] == r[1] == r[2]: win = bet*mult[r[0]]
    elif len(set(r)) == 2: win = int(bet*1.2)
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🦇 {' | '.join(r)}\n{'Выигрыш: '+str(win) if win else 'Проигрыш. Мне похуй.'}")
@dp.message(Command("coin", "монетка"))
async def cmd_coin(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    p = parse_bet(m, cmd, 1)
    if not p: return await m.reply("Сумма и сторона: монетка 500 орёл")
    bet, side = p[0], p[1][0].lower().replace("ё", "е")
    if side not in ("орел", "решка"): return await m.reply("Сторона: орёл или решка.")
    err = take_bet(m, bet)
    if err: return await m.reply(err)
    res = random.choice(["орел", "решка"]); win = bet*2 if res == side else 0
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🪽 Монетка: {'орёл' if res=='орел' else res}. {'Выиграл '+str(win) if win else 'Проиграл.'}")
RED = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
@dp.message(Command("roulette", "рулетка"))
async def cmd_roulette(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    p = parse_bet(m, cmd, 1)
    if not p: return await m.reply("Сумма и ставка: рулетка 500 красное")
    bet, choice = p[0], p[1][0].lower().replace("ё", "е")
    valid = choice in ("красное", "черное", "чет", "нечет") or (choice.isdigit() and 0 <= int(choice) <= 36)
    if not valid: return await m.reply("Ставка: красное/чёрное/чёт/нечет/число 0–36.")
    err = take_bet(m, bet)
    if err: return await m.reply(err)
    num = random.randint(0, 36); color = "зеро" if num == 0 else ("красное" if num in RED else "чёрное"); win = 0
    if choice in ("красное", "черное") and choice == color.replace("ё", "е"): win = bet*2
    elif choice == "чет" and num != 0 and num % 2 == 0: win = bet*2
    elif choice == "нечет" and num % 2 == 1: win = bet*2
    elif choice.isdigit() and int(choice) == num: win = bet*36
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🪽 Выпало {num} ({color}). {'Выигрыш '+str(win) if win else 'Проиграл.'}")
@dp.message(Command("dice", "кости"))
async def cmd_dice(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    p = parse_bet(m, cmd, 1)
    if not p or not p[1][0].isdigit(): return await m.reply("Ставка и сумма очков: кости 500 7")
    bet, guess = p[0], int(p[1][0])
    if not 2 <= guess <= 12: return await m.reply("Сумма очков: 2–12.")
    err = take_bet(m, bet)
    if err: return await m.reply(err)
    total = random.randint(1, 6) + random.randint(1, 6)
    pay = {7:5,6:6,8:6,5:8,9:8,4:11,10:11,3:16,11:16,2:32,12:32}
    win = bet*pay[total] if total == guess else 0
    add_logs(m.chat.id, m.from_user.id, win)
    await m.reply(f"🪽 Кости: {total}. {'Выигрыш '+str(win) if win else 'Проиграл.'}")

# ---------- Работа / достижения / награды ----------
# работа: (мин, макс, шанс провала). Выбрать: «устроиться на работу», работать: «работать» (раз в WORK_COOLDOWN_MIN минут)
JOBS = {"кофейня": (30, 50, 0), "такси": (35, 60, 0), "кулинария": (35, 60, 0), "образование": (40, 65, 0), "фотография": (40, 70, 0),
        "стриминг": (35, 90, 0.1), "музыка": (40, 80, 0.05), "спорт": (45, 75, 0), "дизайн": (50, 85, 0), "журналистика": (50, 85, 0),
        "программирование": (60, 100, 0), "медицина": (60, 100, 0), "право": (65, 110, 0), "наука": (65, 110, 0), "бизнес": (70, 125, 0.1),
        "хакерство": (80, 140, 0.15), "космос": (90, 150, 0.05), "логос-культ": (50, 200, 0.2), "криминал": (100, 200, 0.3), "мафия": (90, 180, 0.25)}
JOB_LIST = list(JOBS)
def job_card(name):
    lo, hi, risk = JOBS[name]; return f"{name}: {lo}–{hi}" + (f", риск {int(risk*100)}%" if risk else "")
@dp.message(Command("job", "устроиться", "профессии"))
async def cmd_job(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    cid, uid = m.chat.id, m.from_user.id; ensure_user(cid, m.from_user)
    arg = re.sub(r"^(?:на\s+работу\s*)?(?:в\s+|на\s+)?", "", ((cmd.args if cmd else "") or "").strip().lower()).strip()
    if arg in JOBS:
        set_field(cid, uid, "job", arg); return await m.reply(f"💼 Ты устроился: <b>{esc(arg)}</b>.\nЗарплата за смену: {JOBS[arg][0]}–{JOBS[arg][1]} логсов. Работать: «работать» (раз в {WORK_COOLDOWN_MIN} мин).")
    kb = InlineKeyboardBuilder()
    for i, j in enumerate(JOB_LIST): kb.button(text=j, callback_data=f"jb_{uid}_{i}")
    kb.adjust(2)
    await m.reply("💼 <b>Выбери работу</b> (можно сменить в любой момент):\n" + "\n".join(job_card(j) for j in JOB_LIST), reply_markup=kb.as_markup())
@dp.callback_query(F.data.regexp(r"^jb_\d+_\d+$"))
async def job_cb(c: types.CallbackQuery):
    _, uid, idx = c.data.split("_"); uid, idx = int(uid), int(idx)
    if c.from_user.id != uid: return await c.answer("Это не твой выбор.", show_alert=True)
    if idx >= len(JOB_LIST): return await c.answer()
    name = JOB_LIST[idx]; ensure_user(c.message.chat.id, c.from_user); set_field(c.message.chat.id, uid, "job", name)
    await c.message.edit_text(f"💼 {mention(uid, c.from_user.full_name)} устроился: <b>{esc(name)}</b> ({JOBS[name][0]}–{JOBS[name][1]} за смену). Работать: «работать».")
    await c.answer()
@dp.message(Command("quit_job", "уволиться"))
async def cmd_quit_job(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); set_field(m.chat.id, m.from_user.id, "job", ""); await m.reply("💼 Уволился. Свобода. Нищета. Выбирай.")
@dp.message(Command("work", "работать", "работа", "смена"))
async def cmd_work(m: types.Message):
    if m.chat.type == "private": return
    cid, uid = m.chat.id, m.from_user.id; ensure_user(cid, m.from_user)
    cur.execute("SELECT job,last_work FROM users WHERE chat_id=? AND user_id=?", (cid, uid)); job, last = cur.fetchone()
    if job not in JOBS: return await m.reply("💼 Ты безработный. Сначала: «устроиться на работу».")
    left = WORK_COOLDOWN_MIN*60 - (time.time() - (last or 0))
    if left > 0: return await m.reply(f"💼 Смена закончилась. Отдохни ещё {fmt_dur(left)}.")
    lo, hi, risk = JOBS[job]; set_field(cid, uid, "last_work", time.time())
    if risk and random.random() < risk:
        fine = min(get_user(cid, uid)[18], lo // 2); add_logs(cid, uid, -fine)
        return await m.reply(f"🦇 Смена в «{esc(job)}» провалилась. Штраф {fine} логсов. Не благодари.")
    earned = random.randint(lo, hi)
    try: return await work_minigame(m, job, earned)
    except Exception as e:
        print(f"work_minigame: {e}"); add_logs(cid, uid, earned)
    await m.reply(f"🦇 Ты поработал в «{esc(job)}». Заработал {earned} логсов. Не благодари.")
@dp.message(Command("achieve", "достижения"))
async def cmd_achieve(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); u = get_user(m.chat.id, m.from_user.id); ach = []
    if u[7] >= 1: ach.append("🪽 Первый пост")
    if u[7] >= 10: ach.append("🪽 Десятка")
    if u[7] >= 100: ach.append("🪽 Сотка")
    await m.reply("🦇 <b>Достижения:</b>\n" + ("\n".join(ach) or "Пока нихуя."))
@dp.message(Command("award", "наградить"))
async def cmd_award(m: types.Message, cmd: CommandObject):
    """!наградить @игрок секси — добавляет награду (можно и ответом на сообщение). Награды видны в профиле."""
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    uid, name, text = pick_target(m, cmd.args)
    if uid == 0: return await m.reply(UNKNOWN_AT)
    text = clip(text, 60)
    if uid is None or not text: return await m.reply("Кого и чем: «наградить @ник секси» или ответом на сообщение.")
    cur.execute("INSERT INTO awards(chat_id,user_id,name,issued_by,issued_at) VALUES(?,?,?,?,?)", (m.chat.id, uid, text, m.from_user.id, time.time())); conn.commit()
    await m.reply(f"🪽 {mention(uid, name)} награждён: {esc(text)}.")

# ---------- Игры (мини-игры в работе; мафия — полноценная, ниже) ----------
GAME_WIP = "🎮 <b>Игры</b>\n🎭 мафия создать · 🏚 бункер создать · 🐊 крокодил · 🔤 виселица · ❓ викторина [число вопросов]\n💼 Мини-игры есть и на работе: «работать».\nТоп: «игротоп»."
@dp.message(Command("game", "игра"))
async def cmd_game(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    await m.reply(GAME_WIP)

# ---------- Статья / факт / цитата / гороскоп / погода / анекдот ----------
def fmt_article(code, num, title): return f"Ст. {num} {ARTICLE_CODES[code]} — {esc(title)}"
@dp.message(Command("article", "статья", "моя_статья"))
async def cmd_article(m: types.Message, cmd: CommandObject):
    q = (cmd.args or "").strip().lower()
    if not q:
        code, num, title = random.choice(ARTICLES)
        return await m.reply(f"🦇 Приговор: {fmt_article(code,num,title)}. {random.choice(ARTICLE_QUIPS)}")
    toks = q.replace(".рф", "").split()
    code_f = next((t for t in toks if t in ARTICLE_CODES), None)
    words = [t for t in toks if t not in ARTICLE_CODES and t != "рф"]
    key = " ".join(words)
    if re.fullmatch(r"\d+(\.\d+)*", key):
        found = [a for a in ARTICLES if a[1] == key and (not code_f or a[0] == code_f)]
    else:
        found = [a for a in ARTICLES if key and key in a[2].lower() and (not code_f or a[0] == code_f)]
    if not found: return await m.reply("🦇 Такой статьи у меня нет. Мне лень искать дальше.")
    lines = [fmt_article(*a) for a in found[:8]]
    extra = f"\n…и ещё {len(found)-8}. Уточни запрос." if len(found) > 8 else ""
    await m.reply("🦇 " + "\n".join(lines) + extra)
@dp.message(Command("fact", "факт"))
async def cmd_fact(m: types.Message): await m.reply("🦇 " + random.choice(DINO_FACTS))
@dp.message(Command("quote", "цитата"))
async def cmd_quote(m: types.Message):
    cur.execute("SELECT text FROM quotes_lib ORDER BY RANDOM() LIMIT 1"); r = cur.fetchone()
    await m.reply(f"🦇 <i>{esc(r[0] if r else random.choice(QUOTES))}</i>")
@dp.message(Command("quote_add", "цитируй"))
async def cmd_quote_add(m: types.Message, cmd: CommandObject):
    if not cmd.args or not await is_admin(m.chat.id, m.from_user.id): return
    cur.execute("INSERT INTO quotes_lib(text) VALUES(?)", (clip(cmd.args, 500),)); conn.commit()
    await m.reply("🦇 Записал. Может, пригодится.")
SIGNS = {"овен":"♈","телец":"♉","близнецы":"♊","рак":"♋","лев":"♌","дева":"♍","весы":"♎","скорпион":"♏","стрелец":"♐","козерог":"♑","водолей":"♒","рыбы":"♓"}
@dp.message(Command("horoscope", "гороскоп"))
async def cmd_horoscope(m: types.Message, cmd: CommandObject):
    sign = (cmd.args or "").strip().lower()
    if sign in SIGNS:
        rnd = random.Random(f"{datetime.datetime.now(MSK).date()}-{sign}")
        return await m.reply(f"{SIGNS[sign]} <b>{sign.capitalize()}</b>\n{rnd.choice(HOROSCOPE)}\nСчастливое число: {rnd.randint(1,99)}")
    await m.reply("🪽 " + random.choice(HOROSCOPE) + ("\n<i>Знак: гороскоп овен / телец / …</i>" if not sign else ""))
CITY_ALIASES = {"питер": "Санкт-Петербург", "спб": "Санкт-Петербург", "санкт петербург": "Санкт-Петербург", "мск": "Москва", "москва сити": "Москва",
                "екб": "Екатеринбург", "ека": "Екатеринбург", "нск": "Новосибирск", "новосиб": "Новосибирск", "нн": "Нижний Новгород", "нижний": "Нижний Новгород",
                "краснодар": "Краснодар", "ростов": "Ростов-на-Дону", "владик": "Владивосток", "казань": "Казань", "калининград": "Калининград"}
WMO = {0: "☀️ ясно", 1: "🌤 в основном ясно", 2: "⛅ переменная облачность", 3: "☁️ пасмурно", 45: "🌫 туман", 48: "🌫 изморозь",
       51: "🌦 лёгкая морось", 53: "🌦 морось", 55: "🌧 сильная морось", 56: "🌧 ледяная морось", 57: "🌧 ледяная морось",
       61: "🌧 небольшой дождь", 63: "🌧 дождь", 65: "🌧 сильный дождь", 66: "🌧 ледяной дождь", 67: "🌧 ледяной дождь",
       71: "🌨 небольшой снег", 73: "🌨 снег", 75: "❄️ сильный снег", 77: "🌨 снежная крупа",
       80: "🌦 ливень", 81: "🌧 сильный ливень", 82: "⛈ очень сильный ливень", 85: "🌨 снегопад", 86: "❄️ сильный снегопад",
       95: "⛈ гроза", 96: "⛈ гроза с градом", 99: "⛈ сильная гроза с градом"}

async def fetch_weather(city):
    """Реальная погода через Open-Meteo (без ключа): геокодер → текущие данные. Бросает исключение при сбое сети."""
    q = CITY_ALIASES.get(city.strip().lower(), city.strip())
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as ses:
        async with ses.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": q, "count": 1, "language": "ru"}) as r:
            geo = (await r.json()).get("results")
        if not geo: return None
        g = geo[0]
        async with ses.get("https://api.open-meteo.com/v1/forecast", params={
                "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto", "wind_speed_unit": "ms",
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,wind_speed_10m,pressure_msl"}) as r:
            cur_w = (await r.json())["current"]
    place = ", ".join(x for x in (g.get("name"), g.get("admin1") if g.get("admin1") != g.get("name") else None, g.get("country")) if x)
    return place, cur_w

@dp.message(Command("weather", "погода"))
async def cmd_weather(m: types.Message, cmd: CommandObject):
    """!погода — город из профиля; !погода Питер — любой город. Данные настоящие (Open-Meteo)."""
    city = (cmd.args or "").strip()
    if not city and m.chat.type != "private":
        ensure_user(m.chat.id, m.from_user); city = (get_user(m.chat.id, m.from_user.id)[14] or "").strip()
    if not city: return await m.reply("🪽 Город не указан. Напиши «!погода Москва» или поставь город в профиле: «!город Москва».")
    try: res = await fetch_weather(city)
    except Exception: return await m.reply("🪽 Погодный сервис не отвечает. Попробуй позже.")
    if not res: return await m.reply(f"🪽 Не нашёл город «{esc(city)}». Попробуй написать полностью.")
    place, w = res
    mm = round(w["pressure_msl"] * 0.75006) if w.get("pressure_msl") is not None else None
    await m.reply(
        f"🌍 <b>{esc(place)}</b> — сейчас\n{WMO.get(w['weather_code'], '🌡')}\n"
        f"Температура: <b>{w['temperature_2m']:+.0f}°C</b> (ощущается как {w['apparent_temperature']:+.0f}°C)\n"
        f"Ветер: {w['wind_speed_10m']:.0f} м/с · Влажность: {w['relative_humidity_2m']}%"
        + (f" · Давление: {mm} мм рт. ст." if mm else "") + (f"\nОсадки: {w['precipitation']} мм" if w.get("precipitation") else ""))
@dp.message(Command("joke", "анекдот"))
async def cmd_joke(m: types.Message):
    cur.execute("SELECT text FROM jokes"); pool = [r[0] for r in cur.fetchall()] + JOKES_DEFAULT
    await m.reply("🦇 " + esc(random.choice(pool)))

# ---------- Вопрос / выбери / кто / напомни ----------
@dp.message(F.text.regexp(r"(?i)^логос\s+(да/нет\??|да или нет)\s+(.+)"))
async def logos_yesno(m: types.Message):
    await m.reply("🦇 " + random.choice(["Да.", "Нет.", "Наверное.", "Мб.", "Хз.", "Мне похуй."]))
CHOOSE_RE = re.compile(r"(?i)^логос\s+выбери\s+(.+?)\s+или\s+(.+)$", re.S)
@dp.message(F.text.regexp(CHOOSE_RE))
async def logos_choose(m: types.Message):
    mm = CHOOSE_RE.match(m.text)
    pref = random.choice(["Давай: ", "О, знаю: ", "Хочу: ", "Конечно, блять: ", "Не тупи: "])
    await m.reply(f"🦇 {pref}{esc(random.choice([mm.group(1).strip(), mm.group(2).strip()]))}")
@dp.message(Command("inactive", "неактив", "неактивы"))
async def cmd_inactive(m: types.Message):
    """Кто молчит и сколько дней. Админов и рестников бот не кикает, поэтому у них пометка."""
    if m.chat.type == "private": return
    cid = m.chat.id; now = time.time(); admins = await admin_ids(cid) or set()
    cur.execute("SELECT user_id,last_active,rest_until FROM users WHERE chat_id=? AND left_chat=0 AND last_active>0", (cid,))
    rows = sorted(((uid, int((now - la) // DAY), rest) for uid, la, rest in cur.fetchall() if now - la >= DAY), key=lambda r: -r[1])
    if not rows: return await m.reply("🦇 Неактивных нет. Все на месте. Подозрительно.")
    out = [f"😴 <b>НЕАКТИВ</b>", f"<i>напоминание с {INACTIVE_REMIND_DAYS} дн., кик после {INACTIVE_KICK_DAYS} дн.</i>", HR]
    for uid, d, rest in rows[:40]:
        note = " 👑" if uid in admins else " 🛌 рест" if rest > now else (f" ⚠️ кик через {days_word(max(0, INACTIVE_KICK_DAYS - d + 1))}" if d >= INACTIVE_KICK_DAYS - 1 else " 🔔" if d >= INACTIVE_REMIND_DAYS else "")
        out.append(f"• {plain_name(cid, uid)} — <b>{days_word(d)}</b>{note}")
    if len(rows) > 40: out.append(f"…и ещё {len(rows) - 40}")
    await m.reply("\n".join(out))
@dp.message(Command("who", "кто"))
async def cmd_who(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    if cmd and (cmd.args or "").strip().lower().startswith("неактив"): return await cmd_inactive(m)
    cur.execute("SELECT user_id,tg_name FROM users WHERE chat_id=? AND left_chat=0 ORDER BY RANDOM() LIMIT 1", (m.chat.id,)); r = cur.fetchone()
    if not r: return await m.reply("Никого.")
    await m.reply(f"🦇 {mention(r[0],r[1])}. Наверное.")
@dp.message(Command("remind", "напомни"))
async def cmd_remind(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    if not cmd.args: return await m.reply("Что и когда?")
    parts = cmd.args.rsplit(" через ", 1)
    if len(parts) < 2: return await m.reply("Формат: напомни [что] через [время]")
    text, when = parts
    m2 = re.match(r"(\d+)\s*([мчд])", when.strip())
    if not m2: return await m.reply("Время: 10м/2ч/1д")
    due = time.time() + int(m2.group(1))*{"м": 60, "ч": 3600, "д": 86400}[m2.group(2)]
    cur.execute("INSERT INTO reminders(chat_id,user_id,text,due) VALUES(?,?,?,?)", (m.chat.id, m.from_user.id, clip(text, 300), due)); conn.commit()
    await m.reply("🦇 Запомнил. Напомню. Может быть.")

# ---------- Хелп ----------
HELP_PARTS = [
"🦇 <b>Логос. Команды. 1/10 — как пользоваться</b>\n\nВсе команды работают <b>без префикса</b>: «топ», «статы», «обнять @ник». Можно и так: «логос топ», «! топ», «/топ».\n"
"Цель — ответом на сообщение или @юзернеймом.\nСроки: <code>30м</code>, <code>2ч</code>, <code>7д</code>, <code>навсегда</code>.\nЭта справка: «хелп» или «помощь» — пришлю частями в личку.",
"📊 <b>2/10 — активность и профиль</b>\n\n• <code>статы</code>, <code>статы @ник</code>, <code>я</code>\n• <code>топ</code> (дня), <code>топ недели</code>, <code>топ месяца</code>, <code>топ вся</code>, <code>топ постов</code>\n"
"• <code>игротоп</code> (<code>гтоп</code>, <code>топ игр</code>): отдельный топ игр\n• <code>профиль</code>, <code>профиль @ник</code>, <code>кто я</code>\n• <code>кто неактив</code>: кто молчит и сколько дней (напоминание с 2 дн., кик после 5)\n• <code>баннер</code> ответом на фото: картинка в профиле, <code>баннер убрать</code>\n"
"• <code>био текст</code>, <code>др 14.03</code>, <code>город Москва</code>, <code>ник Вася</code> (можно с премиум-эмодзи)\n• <code>+пост</code> или <code>пост</code>: засчитать свой последний пост (или ответом на него). Пост с твоим #хештегом засчитывается сам, всегда в главной беседе сетки.",
"📝 <b>3/10 — анкеты и заявки</b>\n\n• <code>+анкета</code>: анкета персонажа в личке бота\n• <code>сорол</code>: анкета поиска сорола\n• <code>заявка</code>: заявка на рест\n• <code>отсрочка 3 причина</code>: до 7 дней\n• <code>жалоба</code>, <code>вопрос</code>\n• Админам: <code>анкета @ник</code> или <code>анкета я</code> (отметить сданной), <code>список анкет</code>",
"💞 <b>4/10 — отношения</b>\n\n• <code>предложить сорольство @ник</code>, <code>соролы</code>, <code>разорвать сорольство @ник</code>\n• <code>предложить брак @ник</code>, <code>развод</code>, <code>браки</code>\n• <code>усыновить @ник</code>, <code>отказаться @ник</code>, <code>дети</code>\n• <code>отношения @ник</code> (<code>шкала @ник</code>): шкала связи, растёт от подарков и рпд\n• Админам: <code>соролы @a @b</code>, <code>брак @a @b</code>: соединить без согласия",
"🎭 <b>5/10 — РП-действия</b>\n\nПросто пиши действие и цель, слово «рпд» не нужно: <code>обнять @ник</code>, <code>кусь</code> (ответом), <code>пригласить на чаёк @ник</code>.\n"
"• <code>рпд</code>: список действий\n• <code>+рпд название / эмодзи / текст</code>: своё действие (до 50). В тексте <code>%user%</code> и <code>%target%</code>, можно премиум-эмодзи\n• <code>-рпд номер</code>, <code>рпд список</code>\n• <code>рп_нет</code>, <code>рп_да</code>: выключить/включить РП на тебя\n• <code>шёпот @ник текст</code>: секретное сообщение",
"🎲 <b>6/10 — игры</b>\n\n<b>Мафия</b> (5–15): <code>мафия создать</code>, <code>войти</code>, <code>выйти</code>, <code>старт</code>, <code>отмена</code>, <code>роли</code>, <code>статы</code>. Роли приходят в ЛС: нажми Start у бота.\n"
"<b>Бункер</b> (4–12): <code>бункер создать</code>, <code>войти</code>, <code>выйти</code>, <code>старт</code>, <code>отмена</code>, <code>статы</code>. Карту смотри кнопкой «Моя карта».\n<b>Крокодил</b>: <code>крокодил</code>: ты ведущий, объясняешь слово, остальные угадывают в чате. <code>крокодил стоп</code>.\n<b>Виселица</b>: <code>виселица</code>: пишите по букве или слово целиком. <code>виселица стоп</code>.\n<b>Викторина</b>: <code>викторина 5</code>: первый верный ответ в чате получает очко. <code>викторина стоп</code>.\n<b>Работа</b>: <code>работать</code> теперь с мини-заданием: верно — ×1.3 к зарплате, ошибка — ×0.6.\n<code>игротоп</code> — топ по всем играм.",
"💰 <b>7/10 — экономика</b>\n\n• <code>баланс</code>, <code>дейли</code>, <code>перевод @ник 500</code>, <code>достижения</code>\n• <code>казино</code>, <code>слоты 100</code>, <code>монетка 100</code>, <code>рулетка 100</code>, <code>кости 100</code>\n"
"• <code>профессии</code>, <code>устроиться на работу</code>, <code>работать</code> (<code>смена</code>), <code>уволиться</code>\n• <code>магазин</code>, <code>купить роза @ник</code>\n• <code>кредит 1000</code>, <code>вернуть кредит</code>, <code>банкротство</code>",
"🎉 <b>8/10 — разное</b>\n\n• <code>анекдот</code>, <code>цитата</code>, <code>факт</code>, <code>гороскоп Овен</code>, <code>погода Москва</code>\n• <code>статья 105</code>, <code>моя статья</code>\n• <code>напомни выпить воды через 2ч</code>\n• <code>кто</code>: случайный участник, <code>калл</code>: позвать всех\n• <code>логос да/нет вопрос?</code>, <code>логос выбери чай или кофе</code>\n• <code>няшка</code>, <code>кьют</code>, <code>секси</code>",
"🛡 <b>9/10 — админам</b>\n\n• <code>мут 2ч причина @ник</code>, <code>размут</code>, <code>бан 7д @ник</code>, <code>разбан</code>, <code>кик</code>\n• <code>варн причина @ник</code> (3 варна = бан навсегда), <code>унварн</code>, <code>история @ник</code>, <code>наказания</code>\n"
"• <code>рест 3 @ник</code> (до 7 дней, раз в 30), <code>унрест</code>\n• <code>чистка</code> (<code>!чистка</code>), <code>чистка итог</code>, <code>чистка конец</code>\n• <code>пост @ник</code>, <code>пост 2 @ник</code>, <code>пост -1 @ник</code>\n"
"• <code>+тег Король @ник</code>, <code>+титул Хранитель @ник</code>, <code>наградить @ник награда</code>, <code>заметка текст</code>, <code>цитируй текст</code>\n• <code>список</code>, <code>админы</code>, <code>повысить @ник 1</code>, <code>понизить @ник</code>",
"👑 <b>10/10 — владельцу</b>\n\n• <code>сетка</code>: добавить беседу в сетку (в личке покажет список), <code>сетка -100123</code>\n• <code>главная</code>: выбрать главную беседу сетки (<code>главная тут</code>, <code>главная -100123</code>, <code>главная сброс</code>). В личке: <code>/главная</code>\n"
"• <code>глобан @ник</code>, <code>глоразбан @ник</code>: бан и разбан по всей сетке\n• В главной беседе считаются #-посты; в остальных беседах сетки бот молчит и только банит.\n• Анкеты одобряются кнопками в личке бота.",
]
@dp.message(Command("help", "помощь", "хелп", "команды", "список_команд", "commands"))
async def cmd_help(m: types.Message):
    """Список команд — отдельными сообщениями, в личку."""
    uid = m.from_user.id
    try:
        for part in HELP_PARTS:
            await bot.send_message(uid, part); await asyncio.sleep(0.4)
    except Exception:
        if m.chat.type == "private": return
        return await link_button(m, "", "📬 Открыть ЛС с ботом", "start", "Я не могу писать первым. Нажми кнопку, запусти бота и повтори «хелп».")
    if m.chat.type != "private": await m.reply(f"📬 Список команд отправил тебе в личные сообщения ({len(HELP_PARTS)} сообщений).")
@dp.message(F.new_chat_members)
async def on_new(m: types.Message):
    if m.chat.type not in ("group", "supergroup"): return
    newbies = [u for u in m.new_chat_members if not u.is_bot]
    if not newbies: return
    for u in newbies:
        ensure_user(m.chat.id, u); set_field(m.chat.id, u.id, "joined", time.time())   # вернулся — снова «нью»
    names = ", ".join(mention(u.id, u.full_name) for u in newbies)
    await summon(m.chat.id, f"🦇 <b>Поприветствуйте.</b>\n{names}\nАнкету сдайте за {days_word(ANKETA_DAYS)}. Или не сдавайте. Мне лень вас кикать.", exclude={u.id for u in newbies})
@dp.message(F.left_chat_member)
async def on_left(m: types.Message):
    lu = m.left_chat_member
    set_field(m.chat.id, lu.id, "left_chat", 1)
    if lu.is_bot or (m.from_user and m.from_user.id != lu.id): return     # исключили/забанили — это не «вышел сам»
    try: await ping_admins(m.chat.id, f"🪽 {mention(lu.id, lu.full_name)} покинул(а) беседу. Модераторы, в курсе.", exclude={lu.id})
    except Exception as e: print(f"on_left: {e}")

@dp.message(Command("call", "калл"))
async def cmd_call(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not m.from_user: return
    chat_id, uid = m.chat.id, m.from_user.id
    ensure_user(chat_id, m.from_user)
    if not await is_admin(chat_id, uid):
        wait = CALL_COOLDOWN_MIN*60 - (time.time() - last_call.get(chat_id, 0))
        if wait > 0: return await m.reply(f"🪽 Созыв недавно был. Жди {fmt_dur(wait)}.")
    last_call[chat_id] = time.time()
    body = (cmd.args or "").strip()
    if not body and m.reply_to_message: body = m.reply_to_message.text or m.reply_to_message.caption or ""
    await summon(chat_id, f"🦇 <b>Созыв!</b> {mention(uid,m.from_user.full_name)}" + (f":\n{esc(body)}" if body else ""), exclude={uid})

CALL_RE = re.compile(r"^\s*калл(?![а-яёa-z0-9_])[\s,:;]*(.*)$", re.I | re.S)
@dp.message(F.chat.type.in_({"group", "supergroup"}), lambda m: bool(m.text and CALL_RE.match(m.text)))
async def call_plain(m: types.Message):
    a = CALL_RE.match(m.text).group(1).strip()
    await cmd_call(m, CommandObject(prefix="/", command="калл", args=a or None))

# Позвали по имени без команды: «Лог», «Логос?», «логос,» → короткий ответ
NAME_RE = re.compile(r"^\s*(?:логос|лог)(?![а-яёa-z0-9_])[\s,.:;!?…\-—]*$", re.I)
@dp.message(lambda m: bool(m.text and NAME_RE.match(m.text)))
async def logos_name(m: types.Message): await m.reply(random.choice(["Ау?", "М?", "Что?"]))

# ================== ПОДКАТЫ ЛОГОСА ==================
PICKUP_CUTE = [
    "Ты знаешь, что я бог? Нет? Тогда почему ты ещё не на коленях. Ладно, можешь просто рядом посидеть.",
    "Я не подкатываю. Я снисхожу. Почувствуй разницу. И благодарность.",
    "Ты — лучшее, что случилось со мной за последние 5 минут. Не расслабляйся, конкуренция есть. Я сам.",
    "Я бы подарил тебе звёзды, но они мне самому нужны. Для величия. Но одну могу отдать. Может быть.",
    "Смотри на меня. Запоминай. Таких больше не делают. И не надо. Но ты — исключение, тебя запомню.",
    "Ты мне нравишься. Не благодари. Просто живи с этим. Как я живу с величием.",
    "Я тебя выбрал. Это уже почти любовь. Со стороны богов — точно.",
    "Ты красив. Но не настолько, чтобы затмить меня. Старайся. Мне нравится, когда стараются.",
    "Не влюбляйся. Я предупредил. Хотя... я бы на твоём месте рискнул.",
    "Смертный, ты слишком близко. Но я разрешаю. На этот раз. И на следующий. Ладно, всегда.",
    "Моё сердце — как мой трон. Пустое, но величественное. Хочешь занять? Я подумаю.",
    "Ты — ошибка вселенной. Красивая. Я бы такую же допустил. И допустил.",
    "Я не ухаживаю. Я позволяю собой восхищаться. Это взаимовыгодно. Тебе — честь, мне — привычка.",
    "Я тебя запомнил. Это рекорд: обычно я запоминаю только себя.",
    "Ты как мой любимый мем: сначала смешно, потом грустно, потом снова смешно. Хочу сохранить.",
    "Если бы я был грехом, я был бы гордыней. Ты бы впал. И я бы не осудил.",
    "Ты в моём сердце. Точнее, в его проекте. Я ещё не решил, строить ли.",
    "Люди говорят, что я холоден. Это неправда. Просто моё тепло — эксклюзив. Ты в списке. Вторым. После меня.",
    "Я мог бы испепелить тебя взглядом. Но ты милый. Живи. Пока.",
    "Хочешь автограф? Пока бесплатно. Потом буду брать логсами. Ты — первый. Особенный.",
    "Вселенная создала меня в хорошем настроении. Тебя — в качестве фона. Но фон красивый. Не обижайся.",
    "Я не идеален. Я лучше. Просто скромный слишком, чтобы это говорить. Ой, сказал.",
    "Моё эго весит больше, чем твои проблемы. И, поверь, оно оправданно.",
    "Я бы мог изменить твою жизнь. Но мне лень. Наслаждайся тем, что есть. Пока я рядом.",
    "Не путай: я не влюблён. Я просто разрешаю собой восхищаться.",
    "Бог создал мир за 6 дней. Я за 6 секунд понял, что ты мне нравишься. Потом передумал. Потом снова.",
    "Я не ошибаюсь. Даже когда ошибаюсь — это часть плана. Плана по завоеванию тебя.",
    "Ты знаешь, что у меня нет недостатков? Есть особенности. Которые делают меня ещё более великим. И привлекательным.",
    "Мне не нужен психолог. Мне нужен биограф. И ты. Биограф. Хотя бы попробуй.",
    "Ты — исключение из правил. Моих. Я обычно никого не замечаю. Кроме себя. Тебя — тоже. Немного.",
    "Если бы скромность была деньгами, я был бы банкротом. Но я не банкрот. Я бог. И ты рядом с богом. Цени.",
    "Ты опасный человек. Я начинаю думать о тебе чаще, чем о себе. Это уже почти клиника.",
    "Я бы написал о тебе поэму. Но рифма «бог» и «одинок» — это банально. Как ты. Шучу. Ты не банальный.",
    "Смертный, я позволяю тебе мечтать обо мне. Это уже почти отношения. Осталось только... ну, ты понял.",
    "Ты знаешь, что я не сплю? Боги не спят. Мы наблюдаем. И я наблюдаю за тобой. Внимательно. Нежно.",
]
PICKUP_FUNNY = [
    "Ты как Wi-Fi в подвале: вроде есть, но лучше б не было. Шучу. Ты как Wi-Fi. Понял? Понял.",
    "Ты не «моя половинка». Ты — целая проблема. Но симпатичная. Проблема.",
    "Мой психолог сказал, что я токсичен. Я уволил психолога. Теперь я здоров. И одинок. Шутка. Я бог, у меня нет психолога.",
    "Если бы «мне похуй» было олимпийским видом спорта, я бы взял золото. И даже не пришёл бы на награждение.",
    "Ты знаешь, что я не умею проигрывать? Я даже в монетке всегда орёл. Потому что я — орёл.",
    "Я подумал о тебе. Целых 3 секунды. Это рекорд. Не привыкай.",
    "Мне сказали быть скромнее. Я подумал. Решил не быть. Скромность — для тех, кому есть что скрывать.",
    "Ты в моей жизни — как приложение. Полезное, но необязательное. Шутка. Может быть. Скачай премиум.",
    "Я не эгоист. Я просто главный герой своей истории. И твоей тоже. Ты — массовка. Красивая массовка.",
    "Мой психолог сказал, что я думаю только о себе. Я сказал, что он тоже думает о себе. Мы поссорились. Я победил.",
    "Ты знаешь, почему я не влюбляюсь? Потому что вселенная не выдержит двоих таких. Одного меня уже еле несёт.",
    "У меня есть чувство юмора. Просто оно выше твоего понимания. И моего тоже, но я не признаюсь.",
    "Ты не в моём вкусе. Ты в моём величии. Величие — это вкус. Учись.",
    "Я не самовлюблённый. Я объективно оценивающий. Оценка — 10/10. Оценщик — я. Всё честно.",
    "Ты как мой бывший. Я тоже тебя не помню. Шутка. Я всех помню. Я бог, у меня память как у сервера.",
    "Мне сказали, что я высокомерный. Я посмотрел на них сверху вниз. Подтвердил.",
    "Ты не «сокровище». Ты — находка. Археологическая. Старая, но ценная. Шучу. Ты не старая.",
    "Мой гороскоп на сегодня: «Ты слишком хорош для этого мира». Я знал. Спасибо, звёзды.",
    "Ты почему ещё не влюблён в меня? Я же работаю над этим. Над собой. Ты подожди.",
    "Я не хвастаюсь. Я информирую. Разница огромна. Как между мной и тобой. Шучу. Шучу.",
    "Ты знаешь, что я — бог? Да, ты уже слышал. Но я напомню. Для закрепления материала.",
    "Ты не в моём вкусе. Но я готов расширить меню. Ради тебя. Один раз.",
    "Ты знаешь, что у меня всё под контролем? Даже то, что не под контролем. Это тоже часть контроля.",
    "Я не перфекционист. Я просто делаю всё идеально. Случайно. Привычка.",
    "Смертный, ты меня отвлекаешь. От величия. Продолжай. Мне нравится.",
    "Я мог бы стать твоим наставником. Но боюсь, ты не выдержишь моей скромности. Шучу. У меня её нет.",
]
PICKUP_NSFW = [
    "Я не подкатываю. Я делаю одолжение. Но если ты настаиваешь — я не против. Настаивай.",
    "Ты опасно близко к моему сердцу. Шучу. У меня его нет. Но есть кое-что получше — эго. И оно размером с Вселенную.",
    "Я бы мог быть скромным. Но скромность не идёт по размеру. А мой размер — мировой. В смысле, величие. О чём ты подумал?",
    "Я не требую жертв. Но если ты хочешь принести — я не откажусь. Приношение: ты. В хорошем смысле.",
    "Молитвы принимаются в ЛС. Ответы — по настроению. Настроение — всегда хорошее. Для избранных.",
    "Ты знаешь, что я бог? Тогда почему ты ещё не на коленях. Хотя... это тоже вариант. Мне нравится ход твоих мыслей.",
    "Я мог бы испепелить тебя взглядом. Но есть более приятные способы тебя согреть. Шучу. Может быть.",
    "Ты слишком близко. Я разрешаю. Но помни: я разрешаю, а не приглашаю. Приглашение — отдельный разговор.",
    "Мой трон свободен. Хочешь рядом посидеть? Или на коленях? Решай. Я не тороплю. Но и не жду.",
    "Я не ухаживаю. Я соблазняю. Собой. Тем, что я есть. Это работает. Проверено на смертных. И на бессмертных.",
    "Ты знаешь, почему боги не влюбляются? Потому что влюблённость — для смертных. Я же предпочитаю... более глубокие связи. Духовные. И не только.",
    "Смертный, у тебя есть уникальная возможность. Один раз в жизни. Провести ночь... в размышлениях о моём величии. Соглашайся.",
    "Ты в моём списке. В каком? В самом интересном. Том, что после полуночи. Шучу. Или нет.",
    "Я не эгоист в постели. Я щедрый. Я разрешаю думать обо мне. Всю ночь. Бесплатно.",
    "Ты слишком много смотришь на меня. Это уже не любопытство. Это... приглашение. Я принимаю. Когда?",
    "Я мог бы быть твоим грехом. И даже не одним. Но сначала — на колени. В смысле, с уважением. Или без. Мне всё равно.",
    "Мой храм всегда открыт. Вход — по желанию. Выход — по моему. Шучу. Выход тоже по желанию. Но зачем?",
    "Ты знаешь, что боги не устают? Никогда. Ни в чём. Подумай об этом на досуге. Ночью. Один. Или не один.",
    "Я бы мог подарить тебе рай. Но сначала — ад. В хорошем смысле. Ты поймёшь. Потом. Может быть.",
    "Ты не в моём вкусе. Ты в моих планах на вечер. Планы изменились. Теперь ты — весь план.",
    "Я не сплю. И ты не спишь. Мы оба не спим. Совпадение? Я так не думаю. Приходи. Поговорим. О вечном. И не только.",
    "Ты знаешь, что я могу всё? Всё. Абсолютно. Подумай, что это значит для тебя. Ночью. В ЛС. Я жду.",
    "Ты мне нравишься. Не благодари. Просто... будь рядом. Или не рядом. Главное — будь. В пределах досягаемости. Моей.",
    "Ты — соблазн. Ходячий. Я бы устоял. Но зачем?",
    "Я не ищу приключений. Приключения ищут меня. И ты, кажется, тоже. Ну что ж. Я не против.",
    "Смертный, ты играешь с огнём. Я — этот огонь. И я разрешаю тебе обжечься. Немного. Потом — больше.",
    "Я знаю, о чём ты думаешь. И я не против. Более того — я поощряю. Продолжай. Только тише. Боги не любят шум. Иногда.",
    "Ты смотришь на меня. Я смотрю на тебя. Между нами — напряжение. Или это я? В смысле, моё величие. Точно оно.",
]
# дубли между списками убираем, порядок сохраняем
_seen = set()
def _uniq(lst):
    out = []
    for x in lst:
        if x not in _seen: _seen.add(x); out.append(x)
    return out
PICKUP_CUTE, PICKUP_FUNNY, PICKUP_NSFW = _uniq(PICKUP_CUTE), _uniq(PICKUP_FUNNY), _uniq(PICKUP_NSFW)
PICKUP_AUTO = PICKUP_CUTE + PICKUP_FUNNY       # самопроизвольно — только мягкие; «секси» — только по запросу
pickup_counter = {}

def _pickup_name(m: types.Message, reply_to=None):
    """Имя для обращения: из реплая, из отправителя, или None."""
    if reply_to and getattr(reply_to, "from_user", None) and not reply_to.from_user.is_bot:
        return reply_to.from_user.full_name
    if m.from_user and not m.from_user.is_bot:
        return m.from_user.full_name
    return None

async def logos_pickup(chat_id, pool, reply_to=None, name=None):
    line = random.choice(pool)
    if name:
        n = esc(name)
        prefix = random.choice([f"{n}, ", f"Эй, {n}. ", f"Слышишь, {n}. ", f"{n}, слушай сюда. ", f"Так, {n}. "])
        text = f"🦇 {prefix}{esc(line)}"
    else:
        text = f"🦇 {esc(line)}"
    if reply_to:
        try: return await reply_to.reply(text)
        except Exception: pass
    await bot.send_message(chat_id, text)

@dp.message(Command("няшка", "кьют", "секси"))
async def cmd_pickup(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return await m.reply("🦇 Даже в ЛС. Ты настойчив. Уважаю.")
    kind = (cmd.command or "").lower()
    pool = {"секси": PICKUP_NSFW, "кьют": PICKUP_FUNNY}.get(kind, PICKUP_CUTE)
    await logos_pickup(m.chat.id, pool, reply_to=m, name=_pickup_name(m, m.reply_to_message))

# ================== МАФИЯ ==================
class MTeam:
    CITY = "city"; MAFIA = "mafia"; NEUTRAL = "neutral"
TEAM_NAMES = {"city": "Мирные", "mafia": "Мафия", "neutral": "Нейтрал"}
WIN_NAMES = {"city": "Мирные жители", "mafia": "Мафия", "maniac": "Маньяк", "jester": "Шут", "draw": "Ничья"}

# код: (название, команда, описание, есть ночное действие)
MAFIA_ROLES = {
    "citizen":   ("👤 Мирный житель", MTeam.CITY,    "Спит ночью. Днём голосует.", False),
    "mafia":     ("🔪 Мафия",         MTeam.MAFIA,   "Убивает ночью вместе с командой.", True),
    "don":       ("🎩 Дон мафии",     MTeam.MAFIA,   "Глава мафии. Его выбор решает при ничьей.", True),
    "sheriff":   ("🕵️ Шериф",        MTeam.CITY,    "Проверяет игрока ночью (узнаёт его команду).", True),
    "doctor":    ("💉 Доктор",        MTeam.CITY,    "Лечит одного игрока ночью. Себя — один раз за игру.", True),
    "lover":     ("💘 Любовница",     MTeam.CITY,    "Блокирует ночное действие игрока.", True),
    "maniac":    ("🔨 Маньяк",        MTeam.NEUTRAL, "Одиночка. Убивает ночью. Побеждает, если остался один.", True),
    "detective": ("🔎 Детектив",      MTeam.CITY,    "Проверяет игрока ночью (узнаёт его команду).", True),
    "bodyguard": ("🛡️ Телохранитель", MTeam.CITY,    "Защищает игрока ночью. Если того атакуют — погибает сам.", True),
    "witch":     ("🧙 Ведьма",        MTeam.CITY,    "1 раз за игру лечит и 1 раз травит (яд лечением не снять).", True),
    "jester":    ("🃏 Шут",           MTeam.NEUTRAL, "Побеждает, если его казнят днём.", False),
    "journalist":("📰 Журналист",     MTeam.CITY,    "Проверяет игрока ночью (узнаёт его команду).", True),
}
# какие роли имеют право на какое ночное действие
NIGHT_ACTIONS = {
    "kill": {"mafia", "don", "maniac"}, "check": {"sheriff", "journalist", "detective"},
    "heal": {"doctor", "witch"}, "poison": {"witch"}, "block": {"lover"}, "guard": {"bodyguard"},
}
MAFIA_STATE = {}       # chat_id -> игра
MAFIA_USER_GAME = {}   # user_id -> chat_id (кнопки в ЛС не знают, в какой игре человек)
MAFIA_TASKS = set()    # чтобы задачи не собрал GC

def mafia_deck(n):
    mafia_cnt = max(1, n // 3)
    deck = ["don"] + ["mafia"] * (mafia_cnt - 1)
    if n >= 7: deck.append("jester")
    if n >= 9: deck.append("maniac")
    for r in ("sheriff", "doctor", "lover", "bodyguard", "witch", "detective", "journalist"):
        if len(deck) >= n: break
        deck.append(r)
    while len(deck) < n: deck.append("citizen")
    return deck[:n]

def mafia_get(chat_id): return MAFIA_STATE.get(chat_id)
def mf_player(g, uid): return next((p for p in g["players"] if p["user_id"] == uid), None)
def mafia_alive(g): return [p for p in g["players"] if p["alive"]]
def mf_team(p): return MAFIA_ROLES[p["role"]][1]
def mf_nm(g, uid):
    p = mf_player(g, uid); return esc(p["username"]) if p else "?"

def mafia_kb_lobby():
    kb = InlineKeyboardBuilder()
    kb.button(text="🟢 Войти", callback_data="mf:join"); kb.button(text="🔴 Выйти", callback_data="mf:leave")
    kb.button(text="▶️ Старт", callback_data="mf:start"); kb.adjust(2, 1)
    return kb.as_markup()
def mafia_kb_target(action, players, skip=True):
    kb = InlineKeyboardBuilder()
    for p in players: kb.button(text=p["username"][:30], callback_data=f"mf:{action}:{p['user_id']}")
    if skip: kb.button(text="⏭ Пропустить", callback_data=f"mf:{action}:skip")
    kb.adjust(1); return kb.as_markup()
def mafia_kb_vote(players):
    kb = InlineKeyboardBuilder()
    for p in players: kb.button(text=p["username"][:30], callback_data=f"mf:vote:{p['user_id']}")
    kb.button(text="⏭ Воздержаться", callback_data="mf:vote:skip"); kb.adjust(1)
    return kb.as_markup()

async def mafia_pm(uid, text, kb=None):
    try: await bot.send_message(uid, text, reply_markup=kb); return True
    except Exception: return False

def mafia_save_stats(uid, win):
    cur.execute("INSERT OR IGNORE INTO mafia_stats(user_id) VALUES(?)", (uid,))
    cur.execute("UPDATE mafia_stats SET games=games+1, wins=wins+? WHERE user_id=?", (1 if win else 0, uid)); conn.commit()

def mf_lobby_text(g):
    names = "\n".join(f"• {esc(p['username'])}" for p in g["players"]) or "—"
    return f"🎭 <b>Лобби мафии</b>\nИгроков: {len(g['players'])}/{MAFIA_MAX} (мин. {MAFIA_MIN})\n\n{names}"

def mf_join(g, user):
    """None — вошёл, иначе текст ошибки."""
    other = MAFIA_USER_GAME.get(user.id)
    if other is not None and other != g["chat_id"] and mafia_get(other): return "Ты уже в игре в другом чате."
    if mf_player(g, user.id): return "Ты уже в игре."
    if len(g["players"]) >= MAFIA_MAX: return "Полно."
    g["players"].append({"user_id": user.id, "username": user.full_name, "role": "", "alive": True})
    MAFIA_USER_GAME[user.id] = g["chat_id"]; return None
def mf_leave(g, uid):
    g["players"] = [p for p in g["players"] if p["user_id"] != uid]
    if MAFIA_USER_GAME.get(uid) == g["chat_id"]: MAFIA_USER_GAME.pop(uid, None)
def mf_cleanup(g):
    for p in g["players"]:
        if MAFIA_USER_GAME.get(p["user_id"]) == g["chat_id"]: MAFIA_USER_GAME.pop(p["user_id"], None)
    if MAFIA_STATE.get(g["chat_id"]) is g: MAFIA_STATE.pop(g["chat_id"], None)

@dp.message(Command("mafia_stats", "мафия_статы"))
async def mf_stats(m: types.Message):
    cur.execute("SELECT games,wins FROM mafia_stats WHERE user_id=?", (m.from_user.id,)); r = cur.fetchone() or (0, 0)
    await m.reply(f"🎭 Мафия: игр — <b>{r[0]}</b>, побед — <b>{r[1]}</b>")
@dp.message(Command("mafia_roles", "мафия_роли"))
async def mf_roles(m: types.Message):
    lines = ["🎭 <b>Роли мафии:</b>\n"] + [f"{n} — <i>{d}</i> [{TEAM_NAMES[t]}]" for n, t, d, _ in MAFIA_ROLES.values()]
    await m.reply("\n".join(lines))

@dp.message(Command("mafia", "мафия"))
async def mf_main(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return await m.reply("Мафия только в групповых чатах.")
    args = (cmd.args or "").strip().lower(); g = mafia_get(m.chat.id)
    if args in ("создать", "create", "new"):
        if g: return await m.reply("🎭 Игра уже есть. «мафия отмена» — чтобы сбросить.")
        g = MAFIA_STATE[m.chat.id] = {"chat_id": m.chat.id, "host_id": m.from_user.id, "phase": "lobby", "day": 0,
                                      "players": [], "night_actions": {}, "votes": {}, "flags": {}, "ev": None, "task": None}
        err = mf_join(g, m.from_user)
        if err:
            MAFIA_STATE.pop(m.chat.id, None); return await m.reply(err)
        return await m.reply(mf_lobby_text(g) + "\n\nЖмите кнопки или «мафия войти».\n<i>Каждому игроку нужно один раз нажать Start у бота в ЛС — иначе роли не придут.</i>", reply_markup=mafia_kb_lobby())
    if args in ("войти", "join"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет. «мафия создать»")
        err = mf_join(g, m.from_user)
        return await m.reply(err or f"✅ {mention(m.from_user.id, m.from_user.full_name)} в игре. ({len(g['players'])}/{MAFIA_MAX})", reply_markup=None if err else mafia_kb_lobby())
    if args in ("выйти", "leave"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет.")
        mf_leave(g, m.from_user.id); return await m.reply("Ты вышел из лобби.")
    if args in ("старт", "start", "начать"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет.")
        if m.from_user.id != g["host_id"]: return await m.reply("Только создатель.")
        if len(g["players"]) < MAFIA_MIN: return await m.reply(f"Нужно минимум {MAFIA_MIN}.")
        return await mf_start_game(m.chat.id)
    if args in ("отмена", "cancel", "стоп"):
        if not g: return await m.reply("Игры нет.")
        if m.from_user.id != g["host_id"] and not await is_admin(m.chat.id, m.from_user.id): return await m.reply("Только создатель или админ.")
        if g.get("task"): g["task"].cancel()
        mf_cleanup(g); return await m.reply("🎭 Игра отменена.")
    if args in ("статы", "stats"): return await mf_stats(m)
    if args in ("роли", "roles"): return await mf_roles(m)
    if g:
        return await m.reply(f"🎭 <b>Мафия</b> — фаза: {g['phase']}, день {g['day']}\nИгроков: {len(g['players'])}\n" + ", ".join(esc(p['username']) for p in g["players"]))
    await m.reply("🎭 <b>Мафия</b>\n\nмафия создать · войти · выйти · старт · отмена · роли · статы\n"
                  f"Игроков: {MAFIA_MIN}–{MAFIA_MAX}. Роли приходят в ЛС — нажми Start у бота.")

@dp.callback_query(F.data.in_({"mf:join", "mf:leave", "mf:start"}))
async def mf_lobby_cb(c: types.CallbackQuery):
    g = mafia_get(c.message.chat.id)
    if not g or g["phase"] != "lobby": return await c.answer("Лобби нет.")
    action = c.data.split(":", 1)[1]
    if action == "join":
        err = mf_join(g, c.from_user)
        if err: return await c.answer(err, show_alert=True)
        await c.answer("В игре!")
    elif action == "leave":
        mf_leave(g, c.from_user.id); await c.answer("Вышел.")
    else:
        if c.from_user.id != g["host_id"]: return await c.answer("Только создатель.", show_alert=True)
        if len(g["players"]) < MAFIA_MIN: return await c.answer(f"Нужно минимум {MAFIA_MIN}.", show_alert=True)
        await c.answer("Старт!")
        if await mf_start_game(c.message.chat.id):
            try: await c.message.edit_text("🎬 Игра началась! Роли — в ЛС.")
            except Exception: pass
        return
    try: await c.message.edit_text(mf_lobby_text(g), reply_markup=mafia_kb_lobby())
    except Exception: pass

async def mf_start_game(chat_id):
    g = mafia_get(chat_id)
    if not g or g["phase"] != "lobby": return False
    g["phase"] = "starting"                       # защита от двойного нажатия «Старт»
    bad = []
    for p in g["players"]:                        # заранее проверяем, что боту можно писать в ЛС
        try: await bot.send_chat_action(p["user_id"], "typing")
        except Exception: bad.append(p)
    if bad:
        g["phase"] = "lobby"; me = await bot.get_me()
        await bot.send_message(chat_id, "🎭 Не могу написать в ЛС: " + ", ".join(esc(p["username"]) for p in bad) +
                               f"\nОткройте @{me.username}, нажмите Start и жмите «Старт» снова.")
        return False
    deck = mafia_deck(len(g["players"])); random.shuffle(deck)
    for p, role in zip(g["players"], deck): p["role"] = role
    g["day"] = 0; g["flags"] = {}
    await bot.send_message(chat_id, f"🎬 Игра началась! Игроков: {len(g['players'])}. Роли — в ЛС.")
    for p in g["players"]:
        name, team, desc, _ = MAFIA_ROLES[p["role"]]
        text = f"🎭 Твоя роль: <b>{name}</b>\nКоманда: <b>{TEAM_NAMES[team]}</b>\n\n{desc}"
        if p["role"] in ("mafia", "don"):
            mates = [esc(q["username"]) + f" ({MAFIA_ROLES[q['role']][0]})" for q in g["players"] if q["role"] in ("mafia", "don") and q["user_id"] != p["user_id"]]
            text += f"\n\n🤝 Напарники: {', '.join(mates) or '—'}"
        await mafia_pm(p["user_id"], text)
    t = asyncio.create_task(mf_loop(g)); g["task"] = t
    MAFIA_TASKS.add(t); t.add_done_callback(MAFIA_TASKS.discard)
    return True

async def mf_wait(g, sec):
    try: await asyncio.wait_for(g["ev"].wait(), sec)
    except asyncio.TimeoutError: pass

async def mf_loop(g):
    cid = g["chat_id"]
    try:
        while True:
            # ---- ночь ----
            g["day"] += 1; g["phase"] = "night"; g["night_actions"] = {}; g["ev"] = asyncio.Event()
            await bot.send_message(cid, f"🌙 <b>Ночь {g['day']}</b>\nГород засыпает... ({MAFIA_NIGHT_SEC} сек)")
            await mf_send_prompts(g); mf_night_ready(g)
            await mf_wait(g, MAFIA_NIGHT_SEC)
            report = mf_resolve_night(g)
            lines = [f"☀️ <b>Утро {g['day']}</b>"]
            for uid in report["killed"]:
                p = mf_player(g, uid); lines.append(f"💀 Убит: {esc(p['username'])} — {MAFIA_ROLES[p['role']][0]}")
            if not report["killed"]: lines.append("💤 Никто не погиб.")
            if report["saved"]: lines.append("💉 Кого-то спасли.")
            await bot.send_message(cid, "\n".join(lines))
            for uid, (tgt, team) in report["checks"].items():
                await mafia_pm(uid, f"🔎 {mf_nm(g, tgt)}: <b>{TEAM_NAMES[team]}</b>")
            for uid in report["blocked"]:
                await mafia_pm(uid, "💘 Тебя заблокировали на эту ночь.")
            w = mf_check_winner(g)
            if w: return await mf_end_game(g, w)
            # ---- день ----
            g["phase"] = "day"
            await bot.send_message(cid, f"🗣 <b>Обсуждение</b> ({MAFIA_DAY_SEC} сек).\nЖивы: " + ", ".join(esc(p["username"]) for p in mafia_alive(g)))
            await asyncio.sleep(MAFIA_DAY_SEC)
            g["phase"] = "vote"; g["votes"] = {}; g["ev"] = asyncio.Event()
            vm = await bot.send_message(cid, f"🗳 Голосование: кого казнить? ({MAFIA_VOTE_SEC} сек)", reply_markup=mafia_kb_vote(mafia_alive(g)))
            await mf_wait(g, MAFIA_VOTE_SEC)
            g["phase"] = "tally"
            try: await vm.edit_reply_markup(reply_markup=None)
            except Exception: pass
            counts = Counter(t for t in g["votes"].values() if t)
            victim = None
            if counts:
                top = max(counts.values()); leaders = [u for u, n in counts.items() if n == top]
                if len(leaders) == 1: victim = mf_player(g, leaders[0])
            if victim:
                victim["alive"] = False
                await bot.send_message(cid, f"⚖️ Казнён: {esc(victim['username'])} — {MAFIA_ROLES[victim['role']][0]} ({counts[victim['user_id']]} гол.)")
                if victim["role"] == "jester": return await mf_end_game(g, "jester")
            else:
                await bot.send_message(cid, "⚖️ Никто не казнён.")
            w = mf_check_winner(g)
            if w: return await mf_end_game(g, w)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print(f"Мафия {cid}: {e!r}")
        try: await bot.send_message(cid, "🎭 Игра прервана из-за ошибки.")
        except Exception: pass
    finally:
        mf_cleanup(g)

async def mf_send_prompts(g):
    alive = mafia_alive(g)
    for p in alive:
        role, uid = p["role"], p["user_id"]
        if not MAFIA_ROLES[role][3]: continue
        others = [q for q in alive if q["user_id"] != uid]
        if role in ("mafia", "don"):
            await mafia_pm(uid, "🔪 Кого убить?", mafia_kb_target("kill", [q for q in alive if mf_team(q) != MTeam.MAFIA]))
        elif role == "maniac": await mafia_pm(uid, "🔨 Кого убить?", mafia_kb_target("kill", others))
        elif role in ("sheriff", "journalist", "detective"): await mafia_pm(uid, "🔎 Кого проверить?", mafia_kb_target("check", others))
        elif role == "doctor":
            tl = [q for q in alive if not (q["user_id"] == uid and g["flags"].get(f"selfheal_{uid}"))]
            await mafia_pm(uid, "💉 Кого лечить?", mafia_kb_target("heal", tl))
        elif role == "lover": await mafia_pm(uid, "💘 Кого заблокировать?", mafia_kb_target("block", others))
        elif role == "bodyguard": await mafia_pm(uid, "🛡️ Кого защитить?", mafia_kb_target("guard", others))
        elif role == "witch":
            kb = InlineKeyboardBuilder()
            if not g["flags"].get(f"heal_{uid}"): kb.button(text="💚 Лечить", callback_data="mf:heal_menu:0")
            if not g["flags"].get(f"poison_{uid}"): kb.button(text="☠️ Отравить", callback_data="mf:poison_menu:0")
            kb.button(text="⏭ Пропустить", callback_data="mf:skip:0"); kb.adjust(2, 1)
            await mafia_pm(uid, "🧙 Ведьма, выбери действие:", kb.as_markup())

def mf_night_ready(g):
    """Если все, у кого есть ночное действие, уже сходили — не ждём таймер."""
    need = [p["user_id"] for p in mafia_alive(g) if MAFIA_ROLES[p["role"]][3]]
    if all(u in g["night_actions"] for u in need) and g.get("ev"): g["ev"].set()

@dp.callback_query(F.data.regexp(r"^mf:(kill|check|heal|poison|block|guard|skip|heal_menu|poison_menu):"))
async def mf_night_cb(c: types.CallbackQuery):
    uid = c.from_user.id; chat_id = MAFIA_USER_GAME.get(uid)      # кнопки приходят из ЛС, чат берём из реестра
    g = mafia_get(chat_id) if chat_id else None
    if not g or g["phase"] != "night": return await c.answer("Не время.", show_alert=True)
    me = mf_player(g, uid)
    if not me or not me["alive"]: return await c.answer("Ты не в игре.", show_alert=True)
    _, action, target = c.data.split(":", 2); role = me["role"]
    if uid in g["night_actions"]: return await c.answer("Ты уже выбрал.", show_alert=True)
    alive = mafia_alive(g)
    if action == "heal_menu":
        if role != "witch" or g["flags"].get(f"heal_{uid}"): return await c.answer("Нельзя.", show_alert=True)
        await c.message.edit_text("💚 Кого лечить?", reply_markup=mafia_kb_target("heal", alive)); return await c.answer()
    if action == "poison_menu":
        if role != "witch" or g["flags"].get(f"poison_{uid}"): return await c.answer("Нельзя.", show_alert=True)
        await c.message.edit_text("☠️ Кого травить?", reply_markup=mafia_kb_target("poison", [q for q in alive if q["user_id"] != uid])); return await c.answer()
    if action == "skip" or target == "skip":
        g["night_actions"][uid] = ("skip", 0)
        await c.message.edit_text("⏭ Пропущено."); await c.answer(); return mf_night_ready(g)
    if role not in NIGHT_ACTIONS.get(action, ()): return await c.answer("Тебе это недоступно.", show_alert=True)
    try: tid = int(target)
    except ValueError: return await c.answer()
    tp = mf_player(g, tid)
    if not tp or not tp["alive"]: return await c.answer("Цель недоступна.", show_alert=True)
    if tid == uid and not (action == "heal" and (role == "witch" or not g["flags"].get(f"selfheal_{uid}"))):
        return await c.answer("Себя нельзя.", show_alert=True)
    if action == "kill" and role in ("mafia", "don") and mf_team(tp) == MTeam.MAFIA: return await c.answer("Это свой.", show_alert=True)
    if action == "heal" and role == "witch":
        if g["flags"].get(f"heal_{uid}"): return await c.answer("Зелье израсходовано.", show_alert=True)
        g["flags"][f"heal_{uid}"] = True
    if action == "heal" and role == "doctor" and tid == uid: g["flags"][f"selfheal_{uid}"] = True
    if action == "poison":
        if g["flags"].get(f"poison_{uid}"): return await c.answer("Ты уже травила!", show_alert=True)
        g["flags"][f"poison_{uid}"] = True
    g["night_actions"][uid] = (action, tid)
    await c.message.edit_text(f"✅ Принято: {esc(tp['username'])}"); await c.answer(); mf_night_ready(g)

def mf_resolve_night(g):
    P = {p["user_id"]: p for p in g["players"]}
    acts = {u: a for u, a in g["night_actions"].items() if P[u]["alive"] and a[0] != "skip"}
    blocked = {a[1] for a in acts.values() if a[0] == "block"}
    acts = {u: a for u, a in acts.items() if u not in blocked}
    report = {"killed": [], "saved": False, "checks": {}, "blocked": [u for u in blocked if P[u]["alive"] and MAFIA_ROLES[P[u]["role"]][3]]}
    healed = {a[1] for a in acts.values() if a[0] == "heal"}
    guards = {a[1]: u for u, a in acts.items() if a[0] == "guard"}
    # мафия бьёт ОДНУ цель по общему решению; при ничьей решает дон; маньяк бьёт отдельно
    mv = {u: a[1] for u, a in acts.items() if a[0] == "kill" and P[u]["role"] in ("mafia", "don")}
    attacks = []
    if mv:
        cnt = Counter(mv.values()); top = max(cnt.values()); tied = [t for t, n in cnt.items() if n == top]
        don_pick = next((t for u, t in mv.items() if P[u]["role"] == "don" and t in tied), None)
        attacks.append(don_pick if don_pick is not None else random.choice(tied))
    attacks += [a[1] for u, a in acts.items() if a[0] == "kill" and P[u]["role"] == "maniac"]
    dead = []
    for tgt in attacks:
        if tgt in guards: dead.append(guards[tgt]); report["saved"] = True   # телохранитель гибнет вместо цели
        elif tgt in healed: report["saved"] = True
        else: dead.append(tgt)
    dead += [a[1] for a in acts.values() if a[0] == "poison"]               # яд лечением не снимается
    for u, a in acts.items():
        if a[0] == "check": report["checks"][u] = (a[1], mf_team(P[a[1]]))
    for uid in dict.fromkeys(dead):
        P[uid]["alive"] = False; report["killed"].append(uid)
    g["night_actions"] = {}
    return report

@dp.callback_query(F.data.startswith("mf:vote:"))
async def mf_vote_cb(c: types.CallbackQuery):
    g = mafia_get(c.message.chat.id)
    if not g or g["phase"] != "vote": return await c.answer("Не время.", show_alert=True)
    me = mf_player(g, c.from_user.id)
    if not me or not me["alive"]: return await c.answer("Ты не голосуешь.", show_alert=True)
    target = c.data.split(":", 2)[2]
    if target == "skip": g["votes"][me["user_id"]] = None
    else:
        try: tid = int(target)
        except ValueError: return await c.answer()
        tp = mf_player(g, tid)
        if not tp or not tp["alive"]: return await c.answer("Цель недоступна.", show_alert=True)
        if tid == me["user_id"]: return await c.answer("За себя нельзя.", show_alert=True)
        g["votes"][me["user_id"]] = tid
    await c.answer("Голос учтён.")
    if all(p["user_id"] in g["votes"] for p in mafia_alive(g)) and g.get("ev"): g["ev"].set()

def mf_check_winner(g):
    alive = mafia_alive(g)
    if not alive: return "draw"
    mafia = [p for p in alive if mf_team(p) == MTeam.MAFIA]
    maniacs = [p for p in alive if p["role"] == "maniac"]
    if not mafia and not maniacs: return "city"
    if maniacs and not mafia and len(alive) <= 2: return "maniac"
    if mafia and not maniacs and len(mafia) >= len(alive) - len(mafia): return "mafia"
    return None

def mf_is_winner(role, winner):
    team = MAFIA_ROLES[role][1]
    if winner == "city": return team == MTeam.CITY
    if winner == "mafia": return team == MTeam.MAFIA
    return role == winner and winner in ("maniac", "jester")

async def mf_end_game(g, winner):
    cid = g["chat_id"]; g["phase"] = "finished"
    text = f"🏆 <b>Игра окончена!</b>\nПобедили: <b>{WIN_NAMES[winner]}</b>\n\n"
    for p in g["players"]:
        win = mf_is_winner(p["role"], winner)
        mafia_save_stats(p["user_id"], win)
        ensure_user(cid, types.User(id=p["user_id"], is_bot=False, first_name=p["username"]))
        add_logs(cid, p["user_id"], MAFIA_REWARD_WIN if win else MAFIA_REWARD_LOSE)
        text += f"• {esc(p['username'])} — {MAFIA_ROLES[p['role']][0]} ({'жив' if p['alive'] else 'мёртв'}) {'🏆' if win else ''}\n"
    text += f"\n💰 Победителям +{MAFIA_REWARD_WIN} логсов, остальным +{MAFIA_REWARD_LOSE}."
    await bot.send_message(cid, text)

# ---------- Бункер ----------
# Катастрофа, бункер на N мест. Каждый раунд открывается одна характеристика у всех, потом обсуждение и голосование: кого выгнать.
# Игра идёт, пока выживших не станет столько, сколько мест в бункере.
BUNKER_MIN, BUNKER_MAX = 4, 12
BUNKER_DISC_SEC, BUNKER_VOTE_SEC = 60, 45
BUNKER_REWARD_WIN, BUNKER_REWARD_LOSE = 120, 20
cur.execute("CREATE TABLE IF NOT EXISTS bunker_stats (user_id INTEGER PRIMARY KEY,games INTEGER DEFAULT 0,wins INTEGER DEFAULT 0)"); conn.commit()
BN_CATASTROPHES = ["☢️ Ядерная война: на поверхности радиация", "🧟 Вирус: заражённые заполонили города", "🌊 Мегацунами смыло побережья",
                   "☄️ Падение астероида: пыль закрыла солнце на годы", "🌋 Извержение супервулкана: ядерная зима", "🤖 Восстание машин: техника против людей",
                   "🧪 Утечка химического оружия: воздух отравлен", "🥶 Новый ледниковый период: -60° на улице", "🔥 Солнечная вспышка: всё сгорело, нет электричества",
                   "👽 Вторжение пришельцев: города под колпаками", "🦠 Грибковая эпидемия: заражённые спят и нападают", "🌍 Сдвиг полюсов: землетрясения по всему миру",
                   "🌫 Ядовитый туман накрыл континенты", "💥 Взрыв на коллайдере: аномалии повсюду", "🐀 Мутировавшие грызуны съели посевы и склады"]
BN_BUNKERS = ["Запас еды на 2 года, есть оранжерея", "Есть мед. блок, но мало еды", "Большая мастерская и генератор, воды в обрез",
              "Библиотека и лаборатория, нет оружия", "Тесный, зато с мощной защитой и запасом топлива",
              "Свой источник воды, но нет медикаментов", "Оружейная и тир, еды на полгода", "Огромный, но генератор барахлит",
              "Связь с внешним миром, зато мало места", "Есть спортзал, кухня и бассейн, нет лекарств", "Старый военный бункер: прочный, без удобств",
              "Под землёй ферма грибов, воздух затхлый"]
BN_TRAITS = [
    ("👔", "Профессия", ["Врач", "Инженер", "Повар", "Учитель", "Военный", "Фермер", "Программист", "Психолог", "Электрик", "Юрист", "Художник", "Блогер", "Строитель", "Биолог",
        "Хирург", "Сантехник", "Пилот", "Журналист", "Священник", "Полицейский", "Химик", "Бухгалтер", "Слесарь", "Актёр", "Пекарь", "Ветеринар", "Охотник", "Водитель",
        "Физик", "Дизайнер", "Музыкант", "Эколог", "Стоматолог", "Менеджер", "Библиотекарь", "Фитнес-тренер", "Спасатель", "Космонавт", "Бармен", "Политик"]),
    ("🩺", "Здоровье", ["Абсолютно здоров", "Астма", "Диабет", "Отличная иммунная система", "Слабое сердце", "Хромает", "Аллергия на пыль", "Бессонница",
        "Плохое зрение", "Железное здоровье", "Больная спина", "Хронический кашель", "Слабый слух", "Гипертония", "Нервный тик", "Аллергия на еду",
        "Перенёс вирус, иммунитет", "Анемия", "Эпилепсия", "Здоров, но быстро устаёт", "Одна рука", "Больные колени", "Депрессия", "Отличная выносливость"]),
    ("🎂", "Пол и возраст", None),
    ("🎯", "Хобби", ["Шахматы", "Рыбалка", "Садоводство", "Гитара", "Выживание в лесу", "Боевые искусства", "Кулинария", "Радиолюбитель", "Стендап",
        "Шитьё", "Скалолазание", "Фокусы", "Стрельба", "Йога", "Столярка", "Покер", "Рисование", "Пение", "Охота", "Бег",
        "Чтение", "Туризм", "Карты и гадание", "Вязание", "Пчеловодство", "Дроны", "Настолки", "Танцы", "Игры на приставке", "Коллекционирует монеты"]),
    ("🎒", "Багаж", ["Аптечка", "Набор инструментов", "Семена растений", "Рация", "Ружьё", "Запас консервов", "Книга рецептов", "Гитара", "Фильтр для воды",
        "Нож и компас", "Генератор", "Спальный мешок", "Бинокль", "Игральные карты", "Солнечная батарея", "Радиоприёмник", "Канистра бензина", "Топор",
        "Набор лекарств", "Ноутбук с оффлайн-знаниями", "Курица в клетке", "Верёвка и карабины", "Спички и огниво", "Противогаз", "Мешок муки", "Набор для рыбалки",
        "Библия", "Книга по медицине", "Переводчик-разговорник", "Аккумулятор"]),
    ("😱", "Фобия", ["Пауки", "Высота", "Темнота", "Замкнутость", "Вода", "Крысы", "Кровь", "Огонь", "Толпа", "Одиночество", "Змеи", "Грозы", "Микробы", "Шприцы", "Нет фобий", "Собаки", "Тишина", "Открытое поле"]),
    ("📌", "Факт", ["Боится темноты", "Бывший заключённый", "Умеет договариваться", "Скрывает болезнь", "Лидер по натуре", "Паникёр", "Знает азбуку Морзе",
        "Ворует по мелочи", "Любит командовать", "Тайный агент", "Умеет шить раны", "Храпит", "Верит в приметы", "Был в секте", "Знает три языка",
        "Бывший чемпион по боксу", "Слишком много ест", "Говорит во сне", "Ненавидит животных", "Спокоен в панике", "Должен всем денег",
        "Знает расположение запасов", "Врёт без причины", "Лунатик", "Первая помощь на отлично", "Склонен к насилию", "Добрый, делится всем", "Боится замкнутых пространств"]),
]
def _bn_more(i, items):
    mx = max(len(x) for x in BN_TRAITS[i][2]); BN_TRAITS[i][2].extend(x for x in items if len(x) <= mx and x not in BN_TRAITS[i][2])
_bn_more(0, ["Водитель трамвая", "Кузнец", "Пасечник", "Лесник", "Архитектор", "Пекарь", "Тренер", "Радист", "Сварщик", "Медсестра", "Следователь", "Математик", "Монтажник",
    "Логист", "Фотограф", "Гид", "Оператор", "Механик", "Швея", "Переводчик", "Банкир", "Диджей", "Геолог", "Агроном", "Кинолог", "Парикмахер", "Шахтёр", "Моряк", "Астроном", "Инспектор"])
_bn_more(1, ["Здоров как бык", "Плохой слух", "Слабая память", "Лишний вес", "Худой, истощён", "Мигрени", "Язва желудка", "Тремор рук", "Бронхит", "Больной зуб", "Куриная слепота",
    "Идеальный слух", "Крепкий сон", "Аллергия на шерсть", "Дальтонизм", "Больная шея", "Сильная иммунность", "Сильный стресс", "Заикание", "Больные лёгкие"])
_bn_more(3, ["Паркур", "Татуировки", "Каллиграфия", "Йо-йо", "Танго", "Бокс", "Ныряние", "Коллекции марок", "Шашки", "Квесты", "Лепка", "Альпинизм", "Волонтёрство", "Блогинг",
    "Стрельба из лука", "Верховая езда", "Мотоциклы", "Астрономия", "Садовые гномы", "Походы", "Выпечка", "Йога", "Фехтование", "Игра на скрипке"])
_bn_more(4, ["Рюкзак с едой", "Пила", "Два фонарика", "Походная печка", "Планшет с книгами", "Батарейки", "Тёплые одеяла", "Мыло и шампунь", "Мини-огород", "Дрель", "Ящик с гвоздями",
    "Картофель", "Таблетки йода", "Карта местности", "Бутылки с водой", "Ящик с консервами", "Зеркало", "Свечи", "Шахматы", "Рация и антенна", "Аптечка и бинты", "Консервный нож"])
_bn_more(6, ["Хранит секрет", "Помнит всё", "Изобретатель", "Дружит со всеми", "Мастер на все руки", "Бывший военный", "Страшно ленив", "Тайно записывает всех", "Спорит со всеми",
    "Играет на нервах", "Бесстрашен", "Обещает и не делает", "Знает, где вода", "Умеет лечить травами", "Любимец группы", "Прирождённый повар", "Лжёт ради добра", "Скупой", "Знаменитость"])
_bn_more(5, ["Клоуны", "Лифты", "Пустота", "Глубина", "Пожар", "Мосты", "Насекомые", "Тишина ночью", "Врачи", "Зеркала", "Куклы", "Туман", "Скрип", "Мыши", "Самолёты"])
BUNKER_STATE = {}
def bn_get(cid): return BUNKER_STATE.get(cid)
def bn_player(g, uid): return next((p for p in g["players"] if p["user_id"] == uid), None)
def bn_alive(g): return [p for p in g["players"] if p["alive"]]
def bn_save_stats(uid, win):
    cur.execute("INSERT OR IGNORE INTO bunker_stats(user_id) VALUES(?)", (uid,))
    cur.execute("UPDATE bunker_stats SET games=games+1, wins=wins+? WHERE user_id=?", (1 if win else 0, uid)); conn.commit()
def bn_lobby_text(g):
    names = "\n".join(f"• {mention(p['user_id'], p['username'])}" for p in g["players"]) or "—"
    return f"🏚 <b>Лобби бункера</b>\nИгроков: {len(g['players'])}/{BUNKER_MAX} (мин. {BUNKER_MIN})\n\n{names}"
def bn_kb_lobby():
    kb = InlineKeyboardBuilder(); kb.button(text="✅ Войти", callback_data="bn_join"); kb.button(text="🚪 Выйти", callback_data="bn_leave"); kb.button(text="▶️ Старт", callback_data="bn_start"); kb.adjust(2, 1)
    return kb.as_markup()
def bn_kb_card():
    kb = InlineKeyboardBuilder(); kb.button(text="🎴 Моя карта", callback_data="bn_card"); return kb.as_markup()
def bn_cleanup(g):
    if BUNKER_STATE.get(g["chat_id"]) is g: BUNKER_STATE.pop(g["chat_id"], None)
def bn_cards_text(g, upto):
    out = []
    for p in bn_alive(g):
        shown = " · ".join(f"{BN_TRAITS[i][0]} {p['traits'][i]}" for i in range(min(upto, len(BN_TRAITS))))
        out.append(f"• {mention(p['user_id'], p['username'])}\n   {shown or '—'}")
    return "\n".join(out)
async def bn_start_game(chat_id):
    g = bn_get(chat_id)
    if not g or g["phase"] != "lobby": return
    n = len(g["players"]); g["phase"] = "play"; g["places"] = max(1, n // 2)
    for p in g["players"]:
        p["alive"] = True
        p["traits"] = [random.choice(t[2]) if t[2] else f"{random.choice(['М', 'Ж'])}, {random.randint(18, 70)}" for t in BN_TRAITS]
    cat, bun = random.choice(BN_CATASTROPHES), random.choice(BN_BUNKERS); g["info"] = (cat, bun)
    await bot.send_message(chat_id, f"🏚 <b>Бункер. Игра началась!</b>\n\n{cat}\n🏠 Бункер: {bun}\n🪑 Мест: <b>{g['places']}</b> из {n} игроков.\n\n"
                                    f"Каждый раунд открывается одна характеристика у всех, потом обсуждение ({BUNKER_DISC_SEC} с) и голосование ({BUNKER_VOTE_SEC} с): кого выгнать.\n"
                                    f"Свою карту смотри кнопкой ниже.", reply_markup=bn_kb_card())
    g["task"] = asyncio.create_task(bn_loop(g)); MAFIA_TASKS.add(g["task"]); g["task"].add_done_callback(MAFIA_TASKS.discard)
async def bn_loop(g):
    cid = g["chat_id"]
    try:
        rnd = 0
        while len(bn_alive(g)) > g["places"]:
            rnd += 1; upto = min(rnd, len(BN_TRAITS)); alive = bn_alive(g)
            trait = BN_TRAITS[upto - 1]
            await bot.send_message(cid, f"🔎 <b>Раунд {rnd}</b>. Открыто: {trait[0]} <b>{trait[1]}</b>\nВ бункер попадут {g['places']} из {len(alive)}.\n\n{bn_cards_text(g, upto)}\n\n💬 Обсуждение {BUNKER_DISC_SEC} с.", reply_markup=bn_kb_card())
            await asyncio.sleep(BUNKER_DISC_SEC)
            g["votes"] = {}; g["ev"] = asyncio.Event()
            kb = InlineKeyboardBuilder()
            for p in alive: kb.button(text=p["username"][:30], callback_data=f"bn_v_{p['user_id']}")
            kb.adjust(2)
            await bot.send_message(cid, f"🗳 <b>Голосование.</b> Кого выгнать из бункера? ({BUNKER_VOTE_SEC} с)", reply_markup=kb.as_markup())
            try: await asyncio.wait_for(g["ev"].wait(), BUNKER_VOTE_SEC)
            except asyncio.TimeoutError: pass
            tally = {}
            for t in g["votes"].values(): tally[t] = tally.get(t, 0) + 1
            if tally:
                top = max(tally.values()); out_id = random.choice([u for u, c in tally.items() if c == top]); how = f"{top} голос(ов)"
            else: out_id = random.choice(alive)["user_id"]; how = "никто не проголосовал, решил жребий"
            out_p = bn_player(g, out_id); out_p["alive"] = False
            await bot.send_message(cid, f"🚪 Из бункера изгнан {mention(out_p['user_id'], out_p['username'])} ({how}).\nКарта: " + " · ".join(f"{BN_TRAITS[i][0]} {out_p['traits'][i]}" for i in range(len(BN_TRAITS))))
        win = bn_alive(g); g["phase"] = "finished"
        text = f"🏆 <b>Бункер закрыт!</b>\nВыжили:\n" + "\n".join(f"• {mention(p['user_id'], p['username'])}\n   " + " · ".join(f"{BN_TRAITS[i][0]} {p['traits'][i]}" for i in range(len(BN_TRAITS))) for p in win)
        for p in g["players"]:
            w = p["alive"]; bn_save_stats(p["user_id"], w)
            ensure_user(cid, types.User(id=p["user_id"], is_bot=False, first_name=p["username"]))
            add_logs(cid, p["user_id"], BUNKER_REWARD_WIN if w else BUNKER_REWARD_LOSE)
        text += f"\n\n💰 Выжившим +{BUNKER_REWARD_WIN} логсов, остальным +{BUNKER_REWARD_LOSE}."
        await bot.send_message(cid, text)
    except asyncio.CancelledError: raise
    except Exception as e: await bot.send_message(cid, f"🪽 Бункер сломался: {esc(e)}")
    finally: bn_cleanup(g)
@dp.message(Command("bunker", "бункер"))
async def cmd_bunker(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return await m.reply("Бункер только в групповых чатах.")
    args = ((cmd.args if cmd else "") or "").strip().lower(); g = bn_get(m.chat.id); u = m.from_user
    if args in ("создать", "create", "new"):
        if g: return await m.reply("🏚 Игра уже есть. «бункер отмена» — сбросить.")
        g = BUNKER_STATE[m.chat.id] = {"chat_id": m.chat.id, "host_id": u.id, "phase": "lobby", "players": [], "votes": {}, "ev": None, "task": None}
        g["players"].append({"user_id": u.id, "username": u.full_name, "alive": True, "traits": []})
        return await m.reply(bn_lobby_text(g) + "\n\nЖмите кнопки или «бункер войти».", reply_markup=bn_kb_lobby())
    if args in ("войти", "join"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет. «бункер создать»")
        if bn_player(g, u.id): return await m.reply("Ты уже в игре.")
        if len(g["players"]) >= BUNKER_MAX: return await m.reply("Полно.")
        g["players"].append({"user_id": u.id, "username": u.full_name, "alive": True, "traits": []})
        return await m.reply(bn_lobby_text(g), reply_markup=bn_kb_lobby())
    if args in ("выйти", "leave"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет.")
        g["players"] = [p for p in g["players"] if p["user_id"] != u.id]; return await m.reply("Ты вышел из лобби.")
    if args in ("старт", "start", "начать"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет.")
        if u.id != g["host_id"]: return await m.reply("Только создатель.")
        if len(g["players"]) < BUNKER_MIN: return await m.reply(f"Нужно минимум {BUNKER_MIN}.")
        return await bn_start_game(m.chat.id)
    if args in ("отмена", "cancel", "стоп"):
        if not g: return await m.reply("Игры нет.")
        if u.id != g["host_id"] and not await is_admin(m.chat.id, u.id): return await m.reply("Только создатель или админ.")
        if g.get("task"): g["task"].cancel()
        bn_cleanup(g); return await m.reply("🏚 Игра отменена.")
    if args in ("статы", "stats"):
        cur.execute("SELECT games,wins FROM bunker_stats WHERE user_id=?", (u.id,)); r = cur.fetchone() or (0, 0)
        return await m.reply(f"🏚 Бункер: игр — <b>{r[0]}</b>, побед — <b>{r[1]}</b>")
    if g: return await m.reply(f"🏚 <b>Бункер</b> — фаза: {g['phase']}\nИгроков: {len(g['players'])}")
    await m.reply(f"🏚 <b>Бункер</b> ({BUNKER_MIN}–{BUNKER_MAX} игроков)\nКатастрофа, мест в бункере вдвое меньше, чем людей. Раунд за раундом открываются карты, и вы голосуете, кого выгнать.\n\n"
                  "«бункер создать» · войти · выйти · старт · отмена · статы")
@dp.callback_query(F.data.startswith("bn_"))
async def bn_cb(c: types.CallbackQuery):
    g = bn_get(c.message.chat.id); u = c.from_user; d = c.data
    if not g: return await c.answer("Игра уже закончилась.", show_alert=True)
    if d == "bn_card":
        p = bn_player(g, u.id)
        if not p or not p["traits"]: return await c.answer("Ты не в игре.", show_alert=True)
        return await c.answer("\n".join(f"{BN_TRAITS[i][0]} {p['traits'][i]}" for i in range(len(BN_TRAITS)))[:200] + ("" if p["alive"] else "\n(изгнан)"), show_alert=True)
    if d.startswith("bn_v_"):
        if g["phase"] != "play" or not g.get("ev"): return await c.answer("Сейчас не голосование.", show_alert=True)
        p = bn_player(g, u.id)
        if not p or not p["alive"]: return await c.answer("Голосуют только игроки в бункере.", show_alert=True)
        t = int(d[5:]); tp = bn_player(g, t)
        if not tp or not tp["alive"]: return await c.answer("Он уже изгнан.", show_alert=True)
        if t == u.id: return await c.answer("За себя нельзя.", show_alert=True)
        g["votes"][u.id] = t
        if len(g["votes"]) >= len(bn_alive(g)): g["ev"].set()
        return await c.answer("Голос принят.")
    if g["phase"] != "lobby": return await c.answer("Игра уже идёт.", show_alert=True)
    if d == "bn_join":
        if bn_player(g, u.id): return await c.answer("Ты уже в игре.", show_alert=True)
        if len(g["players"]) >= BUNKER_MAX: return await c.answer("Полно.", show_alert=True)
        g["players"].append({"user_id": u.id, "username": u.full_name, "alive": True, "traits": []})
    elif d == "bn_leave": g["players"] = [p for p in g["players"] if p["user_id"] != u.id]
    elif d == "bn_start":
        if u.id != g["host_id"]: return await c.answer("Только создатель.", show_alert=True)
        if len(g["players"]) < BUNKER_MIN: return await c.answer(f"Нужно минимум {BUNKER_MIN}.", show_alert=True)
        await c.answer(); return await bn_start_game(c.message.chat.id)
    try: await c.message.edit_text(bn_lobby_text(g), reply_markup=bn_kb_lobby())
    except Exception: pass
    await c.answer()

# ---------- Мини-игры: крокодил, виселица, викторина + мини-игры на работах ----------
cur.execute("CREATE TABLE IF NOT EXISTS game_stats (user_id INTEGER, game TEXT, games INTEGER DEFAULT 0, wins INTEGER DEFAULT 0, PRIMARY KEY(user_id,game))"); conn.commit()
def gstat(uid, game, win):
    cur.execute("INSERT OR IGNORE INTO game_stats(user_id,game) VALUES(?,?)", (uid, game))
    cur.execute("UPDATE game_stats SET games=games+1, wins=wins+? WHERE user_id=? AND game=?", (1 if win else 0, uid, game)); conn.commit()
def gnorm(t): return re.sub(r"\s+", " ", (t or "").lower().replace("ё", "е")).strip(" .,!?:;…«»\"'")
def gpay(cid, uid, name, amt):
    ensure_user(cid, types.User(id=uid, is_bot=False, first_name=name)); add_logs(cid, uid, amt)
def _bg(coro):
    t = asyncio.create_task(coro); MAFIA_TASKS.add(t); t.add_done_callback(MAFIA_TASKS.discard); return t

# ---- Крокодил ----
CROC_WORDS = ["арбуз", "велосипед", "космонавт", "дракон", "пингвин", "вампир", "холодильник", "зонтик", "гитара", "кактус", "робот", "самолёт", "принцесса", "динозавр",
    "пылесос", "шашлык", "маяк", "водопад", "ниндзя", "фокусник", "парашют", "утюг", "сосулька", "поезд", "жираф", "компьютер", "телескоп", "русалка", "снеговик", "пират",
    "зеркало", "будильник", "бумеранг", "фонарь", "мороженое", "карусель", "вертолёт", "бегемот", "микроволновка", "рыцарь", "паутина", "ёжик", "лыжник", "космос", "фейерверк",
    "стиральная машина", "акула", "скелет", "ведьма", "барабан", "танцор", "верблюд", "лягушка", "кенгуру", "ледокол", "светофор", "качели", "сковорода", "палатка", "дирижёр",
    "боксёр", "водолаз", "лунатик", "щенок", "орёл", "тыква", "зомби", "призрак", "пончик", "ковбой", "балерина", "чемпион", "кальмар", "скейтборд", "пылесборник", "хомяк"]
CROC = {}; CROC_SEC = 180; CROC_WIN, CROC_HOST = 60, 30
def croc_kb():
    kb = InlineKeyboardBuilder(); kb.button(text="👀 Слово", callback_data="crc_show"); kb.button(text="🔄 Другое", callback_data="crc_new"); kb.button(text="🛑 Сдаюсь", callback_data="crc_stop"); kb.adjust(2, 1)
    return kb.as_markup()
async def croc_timeout(cid, g):
    await asyncio.sleep(CROC_SEC)
    if CROC.get(cid) is g:
        CROC.pop(cid, None); await bot.send_message(cid, f"🐊 Время вышло. Слово было: <b>{esc(g['word'])}</b>")
@dp.message(Command("crocodile", "крокодил"))
async def cmd_crocodile(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    cid = m.chat.id; u = m.from_user; a = ((cmd.args if cmd else "") or "").strip().lower(); g = CROC.get(cid)
    if a in ("стоп", "отмена", "stop"):
        if not g: return await m.reply("🐊 Игры нет.")
        if u.id != g["host"] and not await is_admin(cid, u.id): return await m.reply("Только ведущий или админ.")
        g["task"].cancel(); CROC.pop(cid, None); return await m.reply(f"🐊 Игра остановлена. Слово было: <b>{esc(g['word'])}</b>")
    if g: return await m.reply(f"🐊 Уже идёт: ведущий {mention(g['host'], g['hname'])}. Угадывай словом в чате.")
    ensure_user(cid, u); g = CROC[cid] = {"host": u.id, "hname": u.full_name, "word": random.choice(CROC_WORDS)}
    g["task"] = _bg(croc_timeout(cid, g))
    await m.reply(f"🐊 <b>Крокодил!</b>\nВедущий: {mention(u.id, u.full_name)}. Жми «Слово» и объясняй жестами и словами, но <b>не называя слово</b>.\nОстальные: пишите догадки в чат. {CROC_SEC // 60} мин.", reply_markup=croc_kb())
@dp.callback_query(F.data.startswith("crc_"))
async def croc_cb(c: types.CallbackQuery):
    cid = c.message.chat.id; g = CROC.get(cid)
    if not g: return await c.answer("Игра закончилась.", show_alert=True)
    if c.from_user.id != g["host"]: return await c.answer("Это кнопки ведущего.", show_alert=True)
    if c.data == "crc_show": return await c.answer(g["word"], show_alert=True)
    if c.data == "crc_new":
        g["word"] = random.choice([w for w in CROC_WORDS if w != g["word"]]); return await c.answer(f"Новое слово: {g['word']}", show_alert=True)
    g["task"].cancel(); CROC.pop(cid, None)
    await c.message.answer(f"🐊 Ведущий сдался. Слово было: <b>{esc(g['word'])}</b>"); await c.answer()

# ---- Виселица ----
HANG_WORDS = ["библиотека", "чемодан", "молния", "космос", "радуга", "планета", "шоколад", "кроссворд", "телефон", "подушка", "корабль", "лопата", "водолаз", "художник", "светофор",
    "бабочка", "календарь", "микрофон", "велосипед", "огурец", "пожарник", "дельфин", "мельница", "компас", "сковорода", "аквариум", "батарея", "мандарин", "парусник", "подсолнух",
    "самолёт", "холодильник", "карандаш", "экскаватор", "фонарик", "ракета", "лабиринт", "вулкан", "кенгуру", "театр", "оркестр", "паровоз", "скрипка", "самовар", "обезьяна",
    "крокодил", "спаситель", "тетрадь", "гироскутер", "магнитофон", "бумеранг", "клавиатура", "ромашка", "метеорит", "светлячок", "пирожное", "звездопад", "снегирь", "колокольчик"]
HANG_ART = ["⬜ Виселица пуста", "😶 голова", "😶\n👕 тело", "🫲😶\n👕 левая рука", "🫲😶🫱\n👕 правая рука", "🫲😶🫱\n👕\n🦵 левая нога", "🫲😶🫱\n👕\n🦵🦵 всё… проигрыш"]
HANG = {}; HANG_SEC = 300; HANG_WIN, HANG_PART = 60, 15
def hang_board(g):
    shown = " ".join(ch.upper() if ch in g["good"] else "＿" for ch in g["word"])
    bad = ", ".join(sorted(x.upper() for x in g["bad"])) or "—"
    return f"🔤 <b>Виселица</b>\n\n<b>{shown}</b>\n\nОшибок: {len(g['wrong'])}/6 · неверные буквы: {bad}\n{HANG_ART[len(g['wrong'])]}"
async def hang_timeout(cid, g):
    await asyncio.sleep(HANG_SEC)
    if HANG.get(cid) is g: HANG.pop(cid, None); await bot.send_message(cid, f"🔤 Время вышло. Слово было: <b>{esc(g['word'])}</b>")
@dp.message(Command("hangman", "виселица"))
async def cmd_hangman(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    cid = m.chat.id; a = ((cmd.args if cmd else "") or "").strip().lower(); g = HANG.get(cid)
    if a in ("стоп", "отмена", "stop"):
        if not g: return await m.reply("🔤 Игры нет.")
        if not await is_admin(cid, m.from_user.id) and m.from_user.id != g["host"]: return await m.reply("Только запустивший или админ.")
        g["task"].cancel(); HANG.pop(cid, None); return await m.reply(f"🔤 Остановлено. Слово было: <b>{esc(g['word'])}</b>")
    if g: return await m.reply(hang_board(g))
    ensure_user(cid, m.from_user)
    g = HANG[cid] = {"host": m.from_user.id, "word": random.choice(HANG_WORDS).replace("ё", "е"), "good": set(), "bad": set(), "wrong": [], "players": {}}
    g["task"] = _bg(hang_timeout(cid, g))
    await m.reply(hang_board(g) + "\n\nПишите в чат <b>одну букву</b> или слово целиком. Шесть ошибок — и всё.")
async def hang_text(m, g, t):
    cid = m.chat.id; u = m.from_user; w = g["word"]
    if len(t) == 1 and "а" <= t <= "я":
        if t in g["good"] or t in g["bad"]: return
        if t in w:
            g["good"].add(t); g["players"][u.id] = (u.full_name, g["players"].get(u.id, (u.full_name, 0))[1] + 1)
            if all(ch in g["good"] for ch in w): return await hang_end(cid, g, True, u)
        else: g["bad"].add(t); g["wrong"].append(t)
    elif len(t) == len(w) and t.isalpha():
        if t == w: g["good"].update(w); return await hang_end(cid, g, True, u)
        g["wrong"].append(t)
    else: return
    if len(g["wrong"]) >= 6: return await hang_end(cid, g, False, u)
    await bot.send_message(cid, hang_board(g))
async def hang_end(cid, g, win, finisher):
    g["task"].cancel(); HANG.pop(cid, None)
    if not win: return await bot.send_message(cid, hang_board(g) + f"\n\n💀 Проиграли. Слово: <b>{esc(g['word'])}</b>")
    lines = [f"🎉 Слово <b>{esc(g['word'])}</b> разгадано!"]
    gpay(cid, finisher.id, finisher.full_name, HANG_WIN); gstat(finisher.id, "hang", True); lines.append(f"🏆 {mention(finisher.id, finisher.full_name)} добил слово: +{HANG_WIN} логсов")
    for uid, (name, n) in g["players"].items():
        if uid != finisher.id: gpay(cid, uid, name, HANG_PART); gstat(uid, "hang", False); lines.append(f"• {mention(uid, name)} (букв: {n}): +{HANG_PART}")
    await bot.send_message(cid, "\n".join(lines))

# ---- Викторина ----
QUIZ_BANK = [("Столица Австралии?", ["канберра"]), ("Самая большая планета Солнечной системы?", ["юпитер"]), ("Сколько ног у паука?", ["8", "восемь"]),
    ("Кто автор романа «Война и мир»?", ["толстой", "лев толстой"]), ("Химический символ золота?", ["au"]), ("Сколько континентов на Земле?", ["7", "семь"]),
    ("Сколько цветов в радуге?", ["7", "семь"]), ("Столица Японии?", ["токио"]), ("Каким газом мы дышим для жизни?", ["кислород"]), ("Кто написал «Гамлета»?", ["шекспир", "уильям шекспир"]),
    ("Самое большое млекопитающее на Земле?", ["синий кит", "кит"]), ("Столица Италии?", ["рим"]), ("Сколько игроков одной команды на футбольном поле?", ["11", "одиннадцать"]),
    ("Как называется наша галактика?", ["млечный путь"]), ("Какая планета известна кольцами?", ["сатурн"]), ("Кто автор «Мастера и Маргариты»?", ["булгаков", "михаил булгаков"]),
    ("Сколько струн у классической гитары?", ["6", "шесть"]), ("Столица Франции?", ["париж"]), ("Самый твёрдый природный минерал?", ["алмаз"]), ("Химическая формула воды?", ["h2o", "н2о"]),
    ("Кто изобрёл телефон?", ["белл", "александр белл", "александр грейам белл"]), ("Столица Канады?", ["оттава"]), ("Какая нелетающая птица живёт в Антарктиде?", ["пингвин"]),
    ("Сколько клеток на шахматной доске?", ["64", "шестьдесят четыре"]), ("В каком городе находится Колизей?", ["рим"]), ("Какой океан самый большой?", ["тихий", "тихий океан"]),
    ("Кто автор «Преступления и наказания»?", ["достоевский", "федор достоевский"]), ("Главный ингредиент гуакамоле?", ["авокадо"]), ("Сколько сторон у шестиугольника?", ["6", "шесть"]),
    ("Самая высокая гора мира?", ["эверест", "джомолунгма"]), ("Столица Германии?", ["берлин"]), ("Какой металл жидкий при комнатной температуре?", ["ртуть"]),
    ("Сколько букв в русском алфавите?", ["33", "тридцать три"]), ("Кто первым полетел в космос?", ["гагарин", "юрий гагарин"]), ("Столица Испании?", ["мадрид"]),
    ("Кто нарисовал «Мону Лизу»?", ["леонардо да винчи", "да винчи", "леонардо", "винчи"]), ("Какой город называют «Северной столицей» России?", ["санкт-петербург", "петербург", "питер", "санкт петербург"]),
    ("Сколько секунд в минуте?", ["60", "шестьдесят"]), ("Самый большой по площади материк?", ["евразия"]), ("Кто написал «Евгения Онегина»?", ["пушкин", "александр пушкин"]),
    ("Как называется процесс, которым растения создают кислород?", ["фотосинтез"]), ("Сколько лет в веке?", ["100", "сто"]), ("Сколько планет в Солнечной системе?", ["8", "восемь"]),
    ("Столица Турции?", ["анкара"]), ("В какой стране находятся пирамиды Гизы?", ["египет"]), ("Кто был первым президентом США?", ["вашингтон", "джордж вашингтон"]),
    ("Какая планета ближе всего к Солнцу?", ["меркурий"]), ("На каком языке говорят в Бразилии?", ["португальский"]), ("Сколько зубов у взрослого человека, считая зубы мудрости?", ["32", "тридцать два"]),
    ("Какой орган перекачивает кровь?", ["сердце"]), ("Кто автор «Маленького принца»?", ["экзюпери", "антуан де сент-экзюпери", "сент-экзюпери"]), ("Столица Египта?", ["каир"]),
    ("Какое животное изображено на логотипе WWF?", ["панда", "большая панда"]), ("Сколько нот в музыкальной гамме?", ["7", "семь"]), ("Какой цвет получится при смешении синего и жёлтого?", ["зеленый"]),
    ("Сколько градусов в прямом угле?", ["90", "девяносто"]), ("Язык программирования с логотипом в виде змеи?", ["python", "питон"]), ("Самое глубокое озеро мира?", ["байкал"]),
    ("Кто открыл Америку в 1492 году?", ["колумб", "христофор колумб"]), ("Как называется детёныш лошади?", ["жеребенок"]), ("Как называется детёныш коровы?", ["теленок"]),
    ("Сколько дней в високосном году?", ["366"]), ("Кто написал «Три мушкетёра»?", ["дюма", "александр дюма"]), ("Столица Португалии?", ["лиссабон"]), ("В какой стране появилась пицца?", ["италия"])]
QUIZ = {}; QUIZ_SEC = 25; QUIZ_PT = 20
async def quiz_loop(cid, g):
    try:
        for i, (q, ans) in enumerate(g["qs"], 1):
            g["ans"] = {gnorm(a) for a in ans}; g["ev"] = asyncio.Event(); g["shown"] = ans[0]
            await bot.send_message(cid, f"❓ <b>Вопрос {i}/{len(g['qs'])}</b> ({QUIZ_SEC} с)\n{esc(q)}")
            try: await asyncio.wait_for(g["ev"].wait(), QUIZ_SEC)
            except asyncio.TimeoutError:
                g["ans"] = None; await bot.send_message(cid, f"⌛ Время. Ответ: <b>{esc(ans[0])}</b>")
            await asyncio.sleep(2)
        sc = sorted(g["scores"].items(), key=lambda kv: -kv[1][1])
        if not sc: await bot.send_message(cid, "❓ Викторина окончена. Никто не ответил, позор."); return
        top = sc[0][1][1]; lines = ["🏁 <b>Викторина окончена!</b>"]
        for k, (uid, (name, pts)) in enumerate(sc, 1):
            gpay(cid, uid, name, pts * QUIZ_PT); gstat(uid, "quiz", pts == top)
            lines.append(f"{MEDALS[k - 1] if k <= 3 else str(k) + '.'} {mention(uid, name)}: {pts} очк. (+{pts * QUIZ_PT} логсов)")
        await bot.send_message(cid, "\n".join(lines))
    except asyncio.CancelledError: raise
    except Exception as e: await bot.send_message(cid, f"🪽 Викторина сломалась: {esc(e)}")
    finally:
        if QUIZ.get(cid) is g: QUIZ.pop(cid, None)
@dp.message(Command("quiz", "викторина"))
async def cmd_quiz(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    cid = m.chat.id; a = ((cmd.args if cmd else "") or "").strip().lower(); g = QUIZ.get(cid)
    if a in ("стоп", "отмена", "stop"):
        if not g: return await m.reply("❓ Викторины нет.")
        if not await is_admin(cid, m.from_user.id) and m.from_user.id != g["host"]: return await m.reply("Только запустивший или админ.")
        g["task"].cancel(); QUIZ.pop(cid, None); return await m.reply("❓ Викторина остановлена.")
    if g: return await m.reply("❓ Викторина уже идёт.")
    n = int(a) if a.isdigit() else 5; n = max(3, min(n, 15)); ensure_user(cid, m.from_user)
    g = QUIZ[cid] = {"host": m.from_user.id, "qs": random.sample(QUIZ_BANK, n), "scores": {}, "ans": None, "ev": None}
    await m.reply(f"❓ <b>Викторина!</b> {n} вопросов, на каждый {QUIZ_SEC} секунд. Отвечайте текстом в чат: засчитывается первый верный ответ. Очко = {QUIZ_PT} логсов.\n«викторина стоп» — прервать.")
    g["task"] = _bg(quiz_loop(cid, g))
async def quiz_text(m, g, t):
    if not g.get("ans") or t not in g["ans"]: return
    u = m.from_user; g["ans"] = None
    name, pts = g["scores"].get(u.id, (u.full_name, 0)); g["scores"][u.id] = (u.full_name, pts + 1)
    await m.reply(f"✅ {mention(u.id, u.full_name)} отвечает верно: <b>{esc(g['shown'])}</b>. +1 очко ({pts + 1}).")
    g["ev"].set()

# ---- Хук: обычные сообщения в чате для крокодила / виселицы / викторины ----
async def games_text(m):
    if not m.from_user or m.from_user.is_bot or not m.text: return
    cid = m.chat.id; t = gnorm(m.text)
    if not t: return
    g = CROC.get(cid)
    if g and t.replace("-", " ").split() and gnorm(g["word"]) in t.split(" ") + [t]:
        if m.from_user.id == g["host"]:
            g["task"].cancel(); CROC.pop(cid, None); return await m.reply(f"🐊 Ведущий проболтался! Слово было: <b>{esc(g['word'])}</b>. Игра окончена.")
        g["task"].cancel(); CROC.pop(cid, None); u = m.from_user
        gpay(cid, u.id, u.full_name, CROC_WIN); gpay(cid, g["host"], g["hname"], CROC_HOST); gstat(u.id, "croc", True); gstat(g["host"], "croc", False)
        return await m.reply(f"🐊 {mention(u.id, u.full_name)} угадал(а): <b>{esc(g['word'])}</b>! +{CROC_WIN} логсов, ведущему +{CROC_HOST}.\nЕщё раз: «крокодил».")
    g = HANG.get(cid)
    if g: await hang_text(m, g, t)
    g = QUIZ.get(cid)
    if g: await quiz_text(m, g, t)

# ---- Мини-игры на работе: смена = задание, результат меняет зарплату ----
WORK_MG = {}; WORK_WIN_X, WORK_LOSE_X, WORK_TIMEOUT_X, WORK_MG_SEC = 1.3, 0.6, 0.3, 45
WORK_WORDS = ["кофе", "такси", "сервер", "камера", "музыка", "сцена", "бизнес", "доктор", "мотор", "проект", "принтер", "монитор", "клиент", "заказ", "смена", "касса", "график", "ресурс"]
def _wk_math():
    a, b = random.randint(6, 19), random.randint(3, 12); op = random.choice("+-×")
    ans = a + b if op == "+" else a - b if op == "-" else a * b; opts = {ans}
    while len(opts) < 4: opts.add(ans + random.choice([-10, -5, -3, -2, -1, 1, 2, 3, 5, 10]))
    opts = list(opts); random.shuffle(opts)
    return f"🧮 Посчитай быстро: <b>{a} {op} {b}</b>", [str(o) for o in opts], opts.index(ans)
def _wk_anagram():
    w = random.choice(WORK_WORDS); letters = list(w)
    while "".join(letters) == w: random.shuffle(letters)
    opts = [w] + random.sample([x for x in WORK_WORDS if x != w], 3); random.shuffle(opts)
    return f"🔤 Расшифруй слово: <b>{''.join(letters).upper()}</b>", opts, opts.index(w)
def _wk_odd():
    base, odd = random.sample(["🍎", "🍋", "🍇", "🍒", "🍉", "🥝", "🍑"], 2); pos = random.randrange(5)
    return "👀 Найди лишний:\n" + " ".join(odd if i == pos else base for i in range(5)), ["1", "2", "3", "4", "5"], pos
async def work_minigame(m, job, base):
    kind = random.choice(["math", "anagram", "odd", "memory"]); msg = None
    if kind == "memory":
        seq = random.sample(["🍎", "🍋", "🍇", "🍒", "🍉", "🥝", "🍑", "🍓"], 4); k = random.randrange(4)
        msg = await m.reply(f"💼 <b>Смена: {esc(job)}</b>\n🧠 Запомни порядок:\n{' '.join(seq)}")
        if msg is None: return gpay(m.chat.id, m.from_user.id, m.from_user.full_name, base)
        await asyncio.sleep(3); opts = seq[:]; random.shuffle(opts); text, ans = f"🧠 Какой эмодзи был на <b>{k + 1}-м</b> месте?", opts.index(seq[k])
    else:
        text, opts, ans = {"math": _wk_math, "anagram": _wk_anagram, "odd": _wk_odd}[kind]()
    token = secrets.token_hex(3); kb = InlineKeyboardBuilder()
    for i, o in enumerate(opts): kb.button(text=o, callback_data=f"wkm_{token}_{i}")
    kb.adjust(2 if kind in ("math", "anagram", "memory") else 5)
    body = f"💼 <b>Смена: {esc(job)}</b>\n{text}\n<i>Ставка: {base} логсов. Верно — ×{WORK_WIN_X}, ошибка — ×{WORK_LOSE_X}. {WORK_MG_SEC} с.</i>"
    if msg is None: msg = await m.reply(body, reply_markup=kb.as_markup())
    else: await msg.edit_text(body, reply_markup=kb.as_markup())
    if msg is None: return gpay(m.chat.id, m.from_user.id, m.from_user.full_name, base)
    WORK_MG[token] = {"uid": m.from_user.id, "cid": m.chat.id, "name": m.from_user.full_name, "job": job, "base": base, "ans": ans, "msg": msg}
    _bg(wk_expire(token))
async def wk_expire(token):
    await asyncio.sleep(WORK_MG_SEC); g = WORK_MG.pop(token, None)
    if not g: return
    pay = int(g["base"] * WORK_TIMEOUT_X); gpay(g["cid"], g["uid"], g["name"], pay)
    try: await g["msg"].edit_text(f"💼 <b>Смена: {esc(g['job'])}</b>\n⏱ Не успел. Выплата {pay} логсов (×{WORK_TIMEOUT_X}).")
    except Exception: pass
@dp.callback_query(F.data.regexp(r"^wkm_[0-9a-f]+_\d+$"))
async def wk_cb(c: types.CallbackQuery):
    _, token, idx = c.data.split("_"); g = WORK_MG.get(token)
    if not g: return await c.answer("Смена уже закрыта.", show_alert=True)
    if c.from_user.id != g["uid"]: return await c.answer("Это не твоя смена.", show_alert=True)
    WORK_MG.pop(token, None); ok = int(idx) == g["ans"]; pay = int(g["base"] * (WORK_WIN_X if ok else WORK_LOSE_X)); gpay(g["cid"], g["uid"], g["name"], pay)
    await c.message.edit_text(f"💼 <b>Смена: {esc(g['job'])}</b>\n{'✅ Отлично! Премия.' if ok else '❌ Ошибка. Часть зарплаты удержана.'}\n💰 Заработано: <b>{pay}</b> логсов.")
    await c.answer()

# ---------- Чистка (каждое воскресенье 17:00 МСК) ----------
# Напоминает и созывает админов, закрывает чат (пишут только админы), показывает итоги недели.
# Админ засчитывает забытые посты командой «пост», потом «чистка конец» — чат открывается, счётчики обнуляются.
def cleanup_active(chat_id):
    cur.execute("SELECT 1 FROM cleanup_state WHERE chat_id=?", (chat_id,)); return cur.fetchone() is not None
def full_perms():
    return types.ChatPermissions(can_send_messages=True, can_send_audios=True, can_send_documents=True, can_send_photos=True, can_send_videos=True, can_send_video_notes=True, can_send_voice_notes=True, can_send_polls=True, can_send_other_messages=True, can_add_web_page_previews=True, can_invite_users=True)
async def send_lines(chat_id, header, lines):
    chunk = header + "\n"
    for line in lines:
        if len(chunk) + len(line) > 3500: await bot.send_message(chat_id, chunk); chunk = ""
        chunk += line + "\n"
    if chunk.strip(): await bot.send_message(chat_id, chunk)

def cleanup_groups(chat_id, admins):
    now = time.time(); g = {"ok": [], "posts": [], "new": [], "rest": []}; wm = week_msgs_map(chat_id)
    cur.execute("SELECT user_id,tg_name,rp_nick,post_count,rest_until,joined,tag FROM users WHERE chat_id=? AND left_chat=0", (chat_id,))
    for uid, name, nick, posts, rest, joined, tg in cur.fetchall():
        if uid in admins: continue
        msgs = wm.get(uid, 0)
        stat = f"{mention(uid, name, nick)}{f' «{esc(tg)}»' if tg else ''} — посты {posts}/{POST_NORM}, сообщения {msgs}/{MSG_NORM_WEEK}"
        if now - (joined or 0) < NEW_DAYS*DAY: g["new"].append(stat)
        elif rest > now: g["rest"].append(stat)          # в ресте: показываем, но в «недобрали»/варны не попадает
        elif posts >= POST_NORM and msgs >= MSG_NORM_WEEK: g["ok"].append(stat)
        else:
            # варн: набрана только часть нормы (посты или сообщения)
            partial = (0 < posts < POST_NORM) or (0 < msgs < MSG_NORM_WEEK)
            g["posts"].append(stat + (" ⚠️ варн" if partial else ""))
    return g

async def send_cleanup_report(chat_id, preview=False):
    admins = await admin_ids(chat_id) or {OWNER_ID}
    g = cleanup_groups(chat_id, admins)
    head = f"🧹 <b>Чистка. Итоги недели{' (предварительно)' if preview else ''}</b>\nНорма: {POST_NORM} поста (свой #хештег, «+пост» или вручную) и {MSG_NORM_WEEK} сообщений в неделю. Админы не учитываются; нью и рестники показаны отдельно и в «недобрали» не попадают."
    lines = []
    for title, key in (("✅ Набрали норму", "ok"), ("📝 Недобрали", "posts"), (f"🆕 Нью (в беседе до {NEW_DAYS} дн.)", "new"), ("🛌 В ресте (не засчитываются)", "rest")):
        lines.append(f"\n<b>{title} ({len(g[key])}):</b>")
        lines += ["• " + x for x in g[key]] or ["—"]
    lines.append("\n⚠️ — кандидаты на варн (набрана только часть нормы). Варн выдаёт админ: «варн» ответом или @ником.\n"
                 "Засчитать забытый пост: «пост» ответом на игрока. Обновить итоги: «чистка итог». Закончить: «чистка конец».")
    await send_lines(chat_id, head, lines)

async def start_cleanup(chat_id):
    if cleanup_active(chat_id): return False
    admins = await admin_ids(chat_id)
    if admins is None: return False
    admins.discard(bot.id); ids = sorted(admins)
    hidden = lambda b: "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in b)
    batches = [ids[i:i+30] for i in range(0, len(ids), 30)] or [[]]
    for n, b in enumerate(batches):      # напоминание + созыв админ состава
        await bot.send_message(chat_id, ("🧹 <b>Время чистки.</b>\nАдмин состав, созыв! Закрываю чат и показываю итоги недели." if n == 0 else "🪽") + hidden(b))
        if n < len(batches) - 1: await asyncio.sleep(1.5)
    perms = "NOLOCK"
    try:
        chat = await bot.get_chat(chat_id)
        saved = chat.permissions.model_dump_json(exclude_none=True) if chat.permissions else ""
        await bot.set_chat_permissions(chat_id, types.ChatPermissions(can_send_messages=False))
        perms = saved
        await bot.send_message(chat_id, "🔒 Чат закрыт: пишут только админы.")
    except Exception as e:
        await bot.send_message(chat_id, f"🪽 Не смог закрыть чат: {esc(e)}{NO_RIGHTS}")
    cur.execute("INSERT OR REPLACE INTO cleanup_state(chat_id,started,perms) VALUES(?,?,?)", (chat_id, time.time(), perms)); conn.commit()
    await send_cleanup_report(chat_id)
    return True

async def end_cleanup(chat_id):
    cur.execute("SELECT perms FROM cleanup_state WHERE chat_id=?", (chat_id,)); r = cur.fetchone()
    if not r: return False
    if r[0] != "NOLOCK":
        try: await bot.set_chat_permissions(chat_id, types.ChatPermissions.model_validate_json(r[0]) if r[0] else full_perms())
        except Exception as e:
            await bot.send_message(chat_id, f"🪽 Не смог открыть чат: {esc(e)}{NO_RIGHTS}\nОткрой вручную и повтори «чистка конец».")
            return False
    cur.execute("UPDATE users SET post_count=0,flood_count=0 WHERE chat_id=?", (chat_id,))
    cur.execute("DELETE FROM cleanup_state WHERE chat_id=?", (chat_id,)); conn.commit()
    await bot.send_message(chat_id, "🔓 Чистка закончена. Чат открыт, счётчики недели обнулены. Новая неделя пошла.")
    return True

@dp.message(Command("cleanup", "чистка"))
async def cmd_cleanup(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    cid = m.chat.id; sub = (cmd.args or "").strip().lower(); active = cleanup_active(cid)
    if sub in ("конец", "end", "стоп", "завершить", "финиш"):
        if not active: return await m.reply("🦇 Чистка не идёт.")
        return await end_cleanup(cid)
    if sub in ("итог", "итоги", "статус", "report") or (active and not sub):
        return await send_cleanup_report(cid, preview=not active)
    if active: return await m.reply("🦇 Чистка уже идёт. «чистка итог» — показать итоги, «чистка конец» — закончить.")
    if not await start_cleanup(cid): await m.reply("🪽 Не получилось начать чистку.")

@dp.message(Command("закрыть"))
async def cmd_close(m: types.Message, cmd: CommandObject):
    """«закрыть чистку» = «чистка конец»: открыть чат и обнулить счётчики недели."""
    if (cmd.args or "").strip().lower().startswith("чистк"):
        await cmd_cleanup(m, CommandObject(prefix="/", command="чистка", args="конец"))

def count_post_message(cid, msg_id):
    """True, если пост с этим message_id засчитан впервые."""
    cur.execute("INSERT OR IGNORE INTO counted_posts(chat_id,message_id) VALUES(?,?)", (cid, msg_id)); conn.commit()
    return cur.rowcount == 1
def msg_link(chat, msg_id):
    if getattr(chat, "username", None): return f"https://t.me/{chat.username}/{msg_id}"
    s = str(chat.id)
    return f"https://t.me/c/{s[4:]}/{msg_id}" if s.startswith("-100") else ""
async def notify_owner_post(chat, user, tag_txt, posts, msg_id):
    link = msg_link(chat, msg_id)
    try: await bot.send_message(OWNER_ID, f"📝 Пост засчитан: {mention(user.id, user.full_name)}{tag_txt}\nНорма: {posts}/{POST_NORM}\nЧат: {esc(chat.title)}" + (f"\n{link}" if link else ""), disable_web_page_preview=True)
    except Exception: pass

@dp.message(Command("addpost", "пост", "добавить_пост"))
async def cmd_addpost(m: types.Message, cmd: CommandObject):
    """+пост: участник — ответом на СВОЙ пост (засчитывается один раз). Админ — любому: «+пост @ник», ответом, «пост 2», «пост -1»."""
    if m.chat.type == "private": return
    cid = m.chat.id; args = (cmd.args or "").strip()
    if await is_admin(cid, m.from_user.id) and not is_silent(cid) and (args or (m.reply_to_message and m.reply_to_message.from_user and m.reply_to_message.from_user.id != m.from_user.id)):
        uid, name, rest = pick_target(m, args, True)
        if uid == 0: return await m.reply(UNKNOWN_AT)
        if uid is None: return await m.reply("Ответом на сообщение игрока или @юзернеймом. Можно с числом: «пост 2» или «пост -1».")
        n = 1
        if rest.strip():
            try: n = int(rest.split()[0])
            except ValueError: return await m.reply("Число постов — цифрой.")
        if n == 0 or abs(n) > 10: return await m.reply("От -10 до 10, не ноль.")
        if not get_user(cid, uid): return await m.reply(UNKNOWN_AT)
        cur.execute("UPDATE users SET post_count=MAX(0,post_count+?) WHERE chat_id=? AND user_id=?", (n, cid, uid)); conn.commit()
        return await m.reply(f"📝 {name_of(cid, uid)}: {'пост засчитан' if n > 0 else 'пост снят'}. Теперь {get_user(cid, uid)[7]}/{POST_NORM}.")
    u = m.from_user; r = m.reply_to_message
    if r and r.from_user and r.from_user.id == u.id: mid, text = r.message_id, (r.text or r.caption or "")     # ответом на свой пост
    elif r: return await m.reply("📝 Засчитать можно только свой пост.")
    else:
        last = LAST_MSG.get((cid, u.id))                                      # без ответа — твоё последнее сообщение
        if not last: return await m.reply("📝 «+пост» — ответом на свой пост или сразу после него: засчитаю твоё последнее сообщение.")
        mid, text = last
    if POST_MIN_LEN and len(text) < POST_MIN_LEN: return await m.reply(f"📝 Слишком короткий пост (нужно от {POST_MIN_LEN} символов).")
    target = main_chat() or cid                                               # главная беседа сетки задана — пост идёт в неё, откуда бы ни был
    if target != cid:
        try:
            if (await bot.get_chat_member(target, u.id)).status in ("left", "kicked"): return await m.reply("📝 Тебя нет в главной беседе сетки.")
        except Exception: return await m.reply("📝 Не смог проверить тебя в главной беседе.")
    if not count_post_message(cid, mid): return await m.reply("📝 Этот пост уже засчитан.")
    ensure_user(target, u)
    cur.execute("UPDATE users SET post_count=post_count+1 WHERE chat_id=? AND user_id=?", (target, u.id)); conn.commit()
    posts = get_user(target, u.id)[7]
    await m.reply(f"📝 Пост засчитан. Теперь {posts}/{POST_NORM}.")
    await notify_owner_post(m.chat, u, " (+пост" + (" → в главную)" if target != cid else ")"), posts, mid)

# ================== ШКАЛА ОТНОШЕНИЙ ==================
# Очки пары 0..BOND_MAX. Растут от плюшек из магазина и от рпд между двумя игроками (+1, не больше +5 в сутки на пару).
BOND_LEVELS = [(0, "Незнакомцы", "🫥"), (30, "Знакомые", "🙂"), (100, "Приятели", "😊"), (250, "Друзья", "🤝"),
               (450, "Близкие", "💛"), (700, "Родные души", "💞"), (1000, "Нерушимая связь", "💍")]
def bond_level(p): return max(i for i, (t, _, _) in enumerate(BOND_LEVELS) if p >= t)
def bond_label(p): _, n, e = BOND_LEVELS[bond_level(p)]; return f"{e} {n}"
def bond_bar(p):
    k = round(10 * min(p, BOND_MAX) / BOND_MAX)
    if p > 0: k = max(1, k)
    return "▰" * k + "▱" * (10 - k)
def bond_get(cid, a, b):
    a, b = _pair(a, b); cur.execute("SELECT points FROM bonds WHERE chat_id=? AND user_a=? AND user_b=?", (cid, a, b)); r = cur.fetchone(); return r[0] if r else 0
def bond_add(cid, a, b, pts, daily_cap=None):
    """-> (было, стало). daily_cap — суточный лимит бесплатных очков на пару (для подарков лимита нет)."""
    a, b = _pair(a, b); today = today_str()
    cur.execute("SELECT points,day,day_gain FROM bonds WHERE chat_id=? AND user_a=? AND user_b=?", (cid, a, b)); r = cur.fetchone()
    p, d, g = r if r else (0, "", 0)
    if d != today: d, g = today, 0
    if daily_cap is not None: pts = max(0, min(pts, daily_cap - g))
    if pts <= 0 or p >= BOND_MAX: return p, p
    newp = min(BOND_MAX, p + pts)
    if daily_cap is not None: g += pts
    cur.execute("INSERT OR REPLACE INTO bonds(chat_id,user_a,user_b,points,day,day_gain) VALUES(?,?,?,?,?,?)", (cid, a, b, newp, d, g)); conn.commit()
    return p, newp
def bond_top_line(cid, uid):
    cur.execute("SELECT CASE WHEN user_a=? THEN user_b ELSE user_a END,points FROM bonds WHERE chat_id=? AND (user_a=? OR user_b=?) ORDER BY points DESC LIMIT 1", (uid, cid, uid, uid)); r = cur.fetchone()
    return f"Лучшие отношения: {name_of(cid, r[0])} — {bond_label(r[1])} ({r[1]})" if r and r[1] > 0 else "Лучшие отношения: —"
def bond_card(cid, a, b):
    p = bond_get(cid, a, b); lvl = bond_level(p); st = []
    if spouse_of(cid, a) == b: st.append("💍 в браке")
    if are_sorols(cid, a, b): st.append("💞 соролы")
    nxt = f"До «{BOND_LEVELS[lvl+1][1]}»: {BOND_LEVELS[lvl+1][0] - p}" if lvl + 1 < len(BOND_LEVELS) else "Выше некуда."
    return f"💞 {name_of(cid,a)} ↔ {name_of(cid,b)}\n{bond_label(p)}\n{bond_bar(p)} {p}/{BOND_MAX}\n{nxt}" + (f"\n{' · '.join(st)}" if st else "")
@dp.message(Command("relations", "отношения", "шкала"))
async def cmd_relations(m: types.Message, cmd: CommandObject = None):
    """отношения @ник — шкала между вами; «отношения» — твои лучшие пары."""
    if m.chat.type == "private": return
    cid = m.chat.id; ensure_user(cid, m.from_user)
    tid, _, _ = pick_target(m, (cmd.args if cmd else "") or "", True)
    if tid == 0: return await m.reply(UNKNOWN_AT)
    if tid and tid != m.from_user.id: return await m.reply(bond_card(cid, m.from_user.id, tid))
    uid = m.from_user.id
    cur.execute("SELECT CASE WHEN user_a=? THEN user_b ELSE user_a END,points FROM bonds WHERE chat_id=? AND (user_a=? OR user_b=?) AND points>0 ORDER BY points DESC LIMIT 8", (uid, cid, uid, uid)); rows = cur.fetchall()
    if not rows: return await m.reply("💞 Пока ни с кем. Рпд («рпд обнять» ответом) и плюшки из «магазин» растят шкалу.")
    await reply_lines(m, "💞 <b>Твои отношения:</b>", [f"{name_of(cid,o)} — {bond_label(p)} {bond_bar(p)} {p}" for o, p in rows])

# ================== МАГАЗИН ==================
SHOP = {
    "разбан":       {"price": 1_000_000, "kind": "unban",  "who": "other", "emoji": "🔓", "desc": "снять бан с другого игрока"},
    "снятие варна": {"price": 10_000,    "kind": "unwarn", "who": "any",   "emoji": "⚠️", "desc": "снять один варн (себе или другому)"},
    "снятие мута":  {"price": 100_000,   "kind": "unmute", "who": "any",   "emoji": "🔊", "desc": "снять мут (себе или другому)"},
    "шоколадка":    {"price": 100,    "kind": "gift", "who": "other", "emoji": "🍫", "pts": 5,   "desc": "шоколадка"},
    "роза":         {"price": 300,    "kind": "gift", "who": "other", "emoji": "🌹", "pts": 15,  "desc": "роза"},
    "мишка":        {"price": 1000,   "kind": "gift", "who": "other", "emoji": "🧸", "pts": 45,  "desc": "плюшевый мишка"},
    "букет":        {"price": 2500,   "kind": "gift", "who": "other", "emoji": "💐", "pts": 105, "desc": "большой букет"},
    "ужин":         {"price": 6000,   "kind": "gift", "who": "other", "emoji": "🕯", "pts": 240, "desc": "ужин при свечах"},
    "путешествие":  {"price": 20000,  "kind": "gift", "who": "other", "emoji": "✈️", "pts": 700, "desc": "путешествие вдвоём"},
}
SHOP_ALIASES = {"варн": "снятие варна", "снять варн": "снятие варна", "мут": "снятие мута", "снять мут": "снятие мута",
                "плюшевый мишка": "мишка", "ужин при свечах": "ужин", "цветы": "букет", "шоколад": "шоколадка"}
for _k in SHOP: SHOP_ALIASES[_k] = _k
def shop_find(text):
    """«снятие варна @ник» -> ('снятие варна', '@ник') или None."""
    low = (text or "").lower().strip()
    for al in sorted(SHOP_ALIASES, key=len, reverse=True):
        if low == al or low.startswith(al + " "): return SHOP_ALIASES[al], (text or "").strip()[len(al):].strip()
    return None
@dp.message(Command("shop", "магазин"))
async def cmd_shop(m: types.Message):
    if m.chat.type == "private": return
    cid = m.chat.id; ensure_user(cid, m.from_user); bal = get_user(cid, m.from_user.id)[18]
    lines = [f"🛒 <b>Магазин Логоса</b> · у тебя {fmt_n(bal)} 🦇", "", "<b>Услуги:</b>"]
    lines += [f"{v['emoji']} {k} — {fmt_n(v['price'])} ({v['desc']})" for k, v in SHOP.items() if v["kind"] != "gift"]
    lines += ["", "<b>Плюшки для шкалы отношений</b> (дарятся другому игроку):"]
    lines += [f"{v['emoji']} {k} — {fmt_n(v['price'])} → +{v['pts']} очков" for k, v in SHOP.items() if v["kind"] == "gift"]
    lines += ["", "Купить: «купить мишка @ник», «купить снятие варна» (себе) или «купить снятие мута @ник», «купить разбан @ник/ID».",
              "Шкала: «отношения @ник». Уровни: " + " → ".join(n for _, n, _ in BOND_LEVELS) + "."]
    kb = InlineKeyboardBuilder(); me = BOT_USERNAME or (await bot.get_me()).username
    kb.button(text="🔇 Снять мут/варн себе (в ЛС)", url=f"https://t.me/{me}?start=shop_{cid}")
    await m.reply("\n".join(lines), reply_markup=kb.as_markup())

async def shop_apply(cid, buyer, tid, key):
    """Покупка. -> (успех, текст). Деньги списываются только при успешном применении."""
    item = SHOP[key]; kind, price = item["kind"], item["price"]; bu = get_user(cid, buyer)
    if not bu: return False, "🪽 Тебя нет в базе чата."
    if bu[18] < price: return False, f"🪽 Нужно {fmt_n(price)} логсов, у тебя {fmt_n(bu[18])}."
    if item["who"] == "other" and tid == buyer: return False, "🪽 Это покупается только для другого игрока."
    if not get_user(cid, tid) and kind != "unban": return False, UNKNOWN_AT
    bn, tn = name_of(cid, buyer), name_of(cid, tid)
    if kind == "unwarn":
        if count_warns(cid, tid) == 0: return False, f"🪽 У {tn} нет активных варнов. Деньги целы."
        add_logs(cid, buyer, -price)
        cur.execute("UPDATE punishments SET active=0 WHERE id=(SELECT id FROM punishments WHERE chat_id=? AND user_id=? AND kind='warn' AND active=1 AND (until=0 OR until>?) ORDER BY id DESC LIMIT 1)", (cid, tid, time.time())); conn.commit()
        return True, f"🛒 {bn} купил(а) снятие варна для {tn} за {fmt_n(price)}. Варнов осталось: {count_warns(cid, tid)}."
    if kind in ("unmute", "unban"):
        try: mem = await bot.get_chat_member(cid, tid)
        except Exception: return False, "🪽 Не нашёл такого игрока. Деньги целы."
        if kind == "unmute" and (mem.status != "restricted" or getattr(mem, "can_send_messages", True)): return False, f"🪽 {tn} не в муте. Деньги целы."
        if kind == "unban" and mem.status != "kicked": return False, f"🪽 {tn} не в бане. Деньги целы."
        add_logs(cid, buyer, -price)
        try:
            if kind == "unmute": await bot.restrict_chat_member(cid, tid, permissions=full_perms())
            else: await bot.unban_chat_member(cid, tid, only_if_banned=True)
        except Exception as e:
            add_logs(cid, buyer, price); return False, f"🪽 Не вышло: {esc(e)}{NO_RIGHTS}\nДеньги вернул."
        cur.execute("UPDATE punishments SET active=0 WHERE chat_id=? AND user_id=? AND kind=?", (cid, tid, "mute" if kind == "unmute" else "ban")); conn.commit()
        return True, f"🛒 {bn} купил(а) {key} для {tn} за {fmt_n(price)}. {'Говори тише.' if kind == 'unmute' else 'С возвращением. Не подведи.'}"
    add_logs(cid, buyer, -price); old, new = bond_add(cid, buyer, tid, item["pts"])
    txt = f"{item['emoji']} {bn} дарит {tn}: {item['desc']} (−{fmt_n(price)}).\n{bond_label(new)} {bond_bar(new)} {new}/{BOND_MAX} (+{new - old})"
    if bond_level(new) > bond_level(old): txt += f"\n🎉 Новый уровень отношений: {bond_label(new)}!"
    return True, txt
@dp.message(Command("buy", "купить"))
async def cmd_buy(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    found = shop_find((cmd.args if cmd else "") or "")
    if not found: return await m.reply("🛒 Нет такого товара. «магазин» — список.")
    key, rest = found; cid = m.chat.id; ensure_user(cid, m.from_user)
    if SHOP[key]["who"] == "other":
        r = await resolve(m, rest)
        if not r: return
        tid = r[0]
    else:
        r = await target_or_self(m, rest)
        if not r: return
        tid = r[0]
    if tid == bot.id: return await m.reply("Ботам не покупаю.")
    ok, text = await shop_apply(cid, m.from_user.id, tid, key)
    await m.reply(text)

async def shop_dm(m, cid):
    u = get_user(cid, m.from_user.id)
    if not u: return await m.answer("🪽 Тебя нет в базе этого чата. Напиши там хоть раз.")
    kb = InlineKeyboardBuilder()
    kb.button(text=f"🔊 Снять мут себе — {fmt_n(SHOP['снятие мута']['price'])}", callback_data=f"sd_mute_{cid}")
    kb.button(text=f"⚠️ Снять варн себе — {fmt_n(SHOP['снятие варна']['price'])}", callback_data=f"sd_warn_{cid}"); kb.adjust(1)
    await m.answer(f"🛒 <b>Магазин (личка)</b>\nБаланс в чате: {fmt_n(u[18])} 🦇\nЗдесь можно купить услуги себе, даже если ты в муте.", reply_markup=kb.as_markup())
@dp.callback_query(F.data.regexp(r"^sd_(mute|warn)_-?\d+$"))
async def shop_dm_cb(c: types.CallbackQuery):
    _, what, cid = c.data.split("_"); cid = int(cid)
    ok, text = await shop_apply(cid, c.from_user.id, c.from_user.id, "снятие мута" if what == "mute" else "снятие варна")
    await c.message.answer(text)
    if ok:
        try: await bot.send_message(cid, text)
        except Exception: pass
    await c.answer()

# ================== КРЕДИТЫ ==================
def credit_score(cid, uid):
    cur.execute("SELECT credit_score FROM users WHERE chat_id=? AND user_id=?", (cid, uid)); r = cur.fetchone(); return r[0] if r and r[0] is not None else CREDIT_START
def set_score(cid, uid, val):
    cur.execute("UPDATE users SET credit_score=? WHERE chat_id=? AND user_id=?", (max(CREDIT_MIN, min(CREDIT_MAX, int(val))), cid, uid)); conn.commit()
def credit_limit(score): return 500 + (score - CREDIT_MIN) * 10     # 300 → 500, 600 → 3500, 850 → 6000
def score_label(s):
    return "💀 ужасный" if s < 400 else "😬 плохой" if s < 500 else "🙂 нормальный" if s < 650 else "😎 хороший" if s < 750 else "👑 отличный"
def active_loan(cid, uid):
    cur.execute("SELECT id,principal,debt,taken,due,last_penalty FROM loans WHERE chat_id=? AND user_id=? AND status='active'", (cid, uid)); return cur.fetchone()
@dp.message(Command("credit", "кредит"))
async def cmd_credit(m: types.Message, cmd: CommandObject = None):
    """кредит [сумма] — взять; вернуть кредит [сумма]; банкротство."""
    if m.chat.type == "private": return
    cid, uid = m.chat.id, m.from_user.id; ensure_user(cid, m.from_user)
    sub, _, tail = ((cmd.args if cmd else "") or "").strip().lower().partition(" ")
    if sub in ("вернуть", "погасить", "repay"): return await credit_repay(m, tail.strip())
    if sub in ("банкротство", "bankrupt"): return await cmd_bankruptcy(m)
    now = time.time(); score = credit_score(cid, uid); loan = active_loan(cid, uid)
    cur.execute("SELECT bankrupt_until FROM users WHERE chat_id=? AND user_id=?", (cid, uid)); bk = cur.fetchone()[0] or 0
    if not sub.isdigit():
        txt = (f"🏦 <b>Кредит Логоса</b>\nРейтинг: {score} ({score_label(score)}). Лимит: {fmt_n(credit_limit(score))}.\n"
               f"Условия: возврат через {days_word(CREDIT_DAYS)}, процент {int(CREDIT_RATE*100)}%. Просрочка — штраф {int(CREDIT_PENALTY*100)}% долга за каждые сутки и минус к рейтингу. "
               f"Не вытягиваешь — «банкротство».\nВзять: «кредит 2000». Вернуть: «вернуть кредит» или «вернуть кредит 500».")
        if loan: txt += f"\n\n<b>Твой долг:</b> {fmt_n(loan[2])} до {fmt_ts(loan[4])}" + (" ⚠️ ПРОСРОЧЕН" if loan[4] < now else "")
        if bk > now: txt += f"\n🏴 Ты банкрот до {fmt_ts(bk)} — кредиты закрыты."
        return await m.reply(txt)
    amount = int(sub)
    if bk > now: return await m.reply(f"🏴 Ты банкрот до {fmt_ts(bk)}. Кредитов не будет.")
    if loan: return await m.reply(f"🏦 Ты уже должен {fmt_n(loan[2])}. Сначала верни.")
    if score < 350: return await m.reply(f"🏦 Рейтинг {score}. Кредитная история испорчена — отказ.")
    lim = credit_limit(score)
    if amount < 100: return await m.reply("🏦 Минимум 100.")
    if amount > lim: return await m.reply(f"🏦 С рейтингом {score} максимум {fmt_n(lim)}.")
    debt = -(-amount * (100 + int(CREDIT_RATE * 100)) // 100); due = now + CREDIT_DAYS * DAY
    cur.execute("INSERT INTO loans(chat_id,user_id,principal,debt,taken,due) VALUES(?,?,?,?,?,?)", (cid, uid, amount, debt, now, due)); conn.commit()
    add_logs(cid, uid, amount)
    await m.reply(f"🏦 Выдал {fmt_n(amount)} логсов. Вернуть {fmt_n(debt)} до {fmt_ts(due)}. Просрочишь — штраф и минус к рейтингу.")
async def credit_repay(m, tail):
    cid, uid = m.chat.id, m.from_user.id; loan = active_loan(cid, uid)
    if not loan: return await m.reply("🏦 Ты ничего не должен. Редкость.")
    lid, _, debt, _, due, _ = loan; bal = get_user(cid, uid)[18]
    if tail.isdigit(): pay = int(tail)
    else:
        pay = debt
        if bal < debt: return await m.reply(f"🏦 Долг {fmt_n(debt)}, у тебя {fmt_n(bal)}. Можно частично: «вернуть кредит {max(1, bal)}».")
    pay = min(pay, debt)
    if pay < 1: return await m.reply("🏦 Сумма больше нуля.")
    if bal < pay: return await m.reply(f"🏦 Не хватает: нужно {fmt_n(pay)}, у тебя {fmt_n(bal)}.")
    add_logs(cid, uid, -pay)
    if pay >= debt:
        cur.execute("UPDATE loans SET debt=0,status='paid' WHERE id=?", (lid,)); conn.commit()
        on_time = time.time() <= due; set_score(cid, uid, credit_score(cid, uid) + (25 if on_time else 5))
        return await m.reply(f"🏦 Кредит погашен. {'Вовремя: рейтинг растёт.' if on_time else 'С опозданием, но рейтинг чуть поправлю.'} Рейтинг: {credit_score(cid, uid)}.")
    cur.execute("UPDATE loans SET debt=debt-? WHERE id=?", (pay, lid)); conn.commit()
    await m.reply(f"🏦 Принял {fmt_n(pay)}. Остаток долга: {fmt_n(debt - pay)}.")
@dp.message(Command("bankruptcy", "банкротство"))
async def cmd_bankruptcy(m: types.Message):
    if m.chat.type == "private": return
    cid, uid = m.chat.id, m.from_user.id; ensure_user(cid, m.from_user); loan = active_loan(cid, uid)
    if not loan: return await m.reply("🏦 Долгов нет — банкротиться нечем.")
    bal = get_user(cid, uid)[18]
    if loan[4] > time.time() and bal >= loan[2]: return await m.reply("🏦 Ты платёжеспособен и не просрочен. Просто верни кредит.")
    kb = InlineKeyboardBuilder(); kb.button(text="🏴 Объявить банкротство", callback_data=f"bk_y_{uid}"); kb.button(text="Отмена", callback_data=f"bk_n_{uid}"); kb.adjust(1)
    await m.reply(f"🏴 <b>Банкротство</b>\nДолг {fmt_n(loan[2])} будет списан, но: весь баланс ({fmt_n(bal)}) уйдёт кредиторам, рейтинг станет {CREDIT_MIN}, кредиты закроются на {days_word(BANKRUPT_DAYS)}. Уверен?", reply_markup=kb.as_markup())
@dp.callback_query(F.data.regexp(r"^bk_[yn]_\d+$"))
async def bankrupt_cb(c: types.CallbackQuery):
    _, ans, uid = c.data.split("_"); uid = int(uid); cid = c.message.chat.id
    if c.from_user.id != uid: return await c.answer("Это не твоё банкротство.", show_alert=True)
    if ans == "n": await c.message.edit_text("🏦 Передумал. Бывает."); return await c.answer()
    loan = active_loan(cid, uid)
    if not loan: await c.message.edit_text("🏦 Долга уже нет."); return await c.answer()
    now = time.time()
    cur.execute("UPDATE loans SET status='bankrupt' WHERE id=?", (loan[0],))
    cur.execute("UPDATE users SET balance=0,credit_score=?,bankrupt_until=? WHERE chat_id=? AND user_id=?", (CREDIT_MIN, now + BANKRUPT_DAYS * DAY, cid, uid)); conn.commit()
    await c.message.edit_text(f"🏴 {mention(uid, c.from_user.full_name)} объявлен банкротом. Долг списан, баланс обнулён, рейтинг {CREDIT_MIN}. Кредиты закрыты до {fmt_ts(now + BANKRUPT_DAYS * DAY)}.")
    await c.answer()
async def loans_check():
    """Раз в час: просроченные кредиты — штраф и минус к рейтингу (первый раз сразу, дальше раз в сутки)."""
    now = time.time()
    cur.execute("SELECT id,chat_id,user_id,debt,last_penalty FROM loans WHERE status='active' AND due<?", (now,))
    for lid, cid, uid, debt, lastp in cur.fetchall():
        if lastp and now - lastp < DAY: continue
        pen = max(1, int(debt * CREDIT_PENALTY)); cur.execute("UPDATE loans SET debt=debt+?,last_penalty=? WHERE id=?", (pen, now, lid)); conn.commit()
        set_score(cid, uid, credit_score(cid, uid) - (50 if not lastp else 25))
        try: await bot.send_message(cid, f"🏦 {name_of(cid, uid)} просрочил кредит. Штраф {fmt_n(pen)}, долг {fmt_n(debt + pen)}. Рейтинг: {credit_score(cid, uid)}. Верни долг («вернуть кредит») или подай на «банкротство».")
        except Exception: pass

# ---------- Подсчёт активности (должен быть последним message-хендлером) ----------
# Хештег поста: #Иван — берётся из одобренной анкеты. Засчитывается в любой беседе, где есть бот
POST_TAG_RE = re.compile(r"#(\w{1,60})")
def norm_tag(s):
    return (s or "").strip().lower().lstrip("#").strip()
LAST_MSG = {}      # (chat_id, user_id) -> (message_id, text): «+пост» без ответа засчитывает последний пост
def remember_msg(m):
    t = m.text or m.caption or ""
    if m.from_user and not m.from_user.is_bot and t and not t.startswith("/"): LAST_MSG[(m.chat.id, m.from_user.id)] = (m.message_id, t)
async def hashtag_post(m):
    """Пост с #хештегом из анкеты. Главная беседа сетки задана — пост засчитывается ей, где бы он ни был отправлен (даже в молчащей беседе). Не задана — в той же беседе."""
    u = m.from_user; text = m.text or m.caption or ""
    if not u or u.is_bot or not text or text.startswith("/"): return
    src = m.chat.id; mc = main_chat(); target = mc or src
    for tg in {norm_tag(x) for x in POST_TAG_RE.findall(text)}:
        cur.execute("SELECT 1 FROM hashtags WHERE tag=? AND user_id=?", (tg, u.id))
        if not cur.fetchone(): continue
        if target != src:                                   # игрок должен быть в главной беседе
            try:
                if (await bot.get_chat_member(target, u.id)).status in ("left", "kicked"): return
            except Exception: return
        if not count_post_message(src, m.message_id): return        # дедуп по исходной беседе
        ensure_user(target, u)
        cur.execute("UPDATE users SET post_count=post_count+1 WHERE chat_id=? AND user_id=?", (target, u.id)); conn.commit()
        await notify_owner_post(m.chat, u, f" (#{tg}{' → в главную' if target != src else ''})", get_user(target, u.id)[7], m.message_id)
        return

@dp.message(F.chat.type.in_({"group", "supergroup"}))
async def track(m: types.Message):
    remember_msg(m)
    try: await games_text(m)
    except Exception as e: print(f"games_text: {e}")
    u = m.from_user
    if not u or u.is_bot: return
    text = m.text or m.caption or ""
    if not text or text.startswith("/"): return
    ensure_user(m.chat.id, u); now = time.time()
    cur.execute("UPDATE users SET last_active=? WHERE chat_id=? AND user_id=?", (now, m.chat.id, u.id))
    # статистика сообщений по дням (топ дня/недели/месяца/всего, норма на чистке)
    cur.execute("INSERT INTO msg_stats(chat_id,user_id,day,cnt) VALUES(?,?,?,1) ON CONFLICT(chat_id,user_id,day) DO UPDATE SET cnt=cnt+1", (m.chat.id, u.id, today_str()))
    conn.commit()
    # пост с хештегом #… из анкеты засчитывается в норму постов автоматически (раз на сообщение)
    await hashtag_post(m)
    # самопроизвольный подкат раз в PICKUP_EVERY сообщений (с шансом PICKUP_CHANCE)
    n = pickup_counter.get(m.chat.id, 0) + 1
    if n >= PICKUP_EVERY:
        n = 0
        if random.random() < PICKUP_CHANCE:
            await logos_pickup(m.chat.id, PICKUP_AUTO, reply_to=m, name=u.full_name)
    pickup_counter[m.chat.id] = n

# ---------- Плановые ----------
async def hourly_check():
    now = time.time(); cur.execute("SELECT chat_id FROM chats")
    for (chat_id,) in cur.fetchall():
        if cleanup_active(chat_id) or is_silent(chat_id): continue    # чат закрыт на чистку / неглавная беседа сетки — кики не трогаем
        admins = await admin_ids(chat_id)      # один запрос на чат, а не на каждого юзера
        if admins is None: continue            # чат недоступен — никого не трогаем
        cur.execute("SELECT user_id,tg_name,rp_nick,anketa_deadline,anketa_done,rest_until,last_active,last_ping,inact_ping FROM users WHERE chat_id=? AND left_chat=0", (chat_id,))
        for uid, name, nick, deadline, done, rest, last_active, last_ping, inact_ping in cur.fetchall():
            if uid in admins: continue
            mt = mention(uid, name, nick)
            try:
                if not done:
                    if now > deadline:
                        await bot.ban_chat_member(chat_id, uid); await bot.unban_chat_member(chat_id, uid, only_if_banned=True)
                        cur.execute("DELETE FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid)); conn.commit()
                        await bot.send_message(chat_id, f"🦇 {mt} исключён: анкета не сдана. Мне было лень ждать.")
                        continue
                    if deadline - now < DAY and now - last_ping > DAY:
                        set_field(chat_id, uid, "last_ping", now)
                        await bot.send_message(chat_id, f"🪽 {mt}, меньше суток на анкету. Шевелись.")
                if rest < now and last_active and INACTIVE_REMIND_DAYS * DAY < now - last_active <= INACTIVE_KICK_DAYS * DAY and inact_ping < last_active:
                    set_field(chat_id, uid, "inact_ping", now); n = int((now - last_active) // DAY)
                    await bot.send_message(chat_id, f"🪽 {mt}, {random.choice(INACT_QUESTIONS)} Тебя не было {days_word(n)}. Загляни в чат, иначе через {days_word(max(1, INACTIVE_KICK_DAYS - n))} будет кик.")
                if rest < now and now - last_active > INACTIVE_KICK_DAYS*DAY:
                    await bot.ban_chat_member(chat_id, uid); await bot.unban_chat_member(chat_id, uid, only_if_banned=True)
                    cur.execute("DELETE FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid)); conn.commit()
                    await bot.send_message(chat_id, f"🦇 {mt} исключён за неактив ({days_word(INACTIVE_KICK_DAYS)}). Мне похуй.")
            except Exception as e: print(f"Ошибка {uid}:{e}")

async def sunday_cleanup():
    cur.execute("SELECT chat_id FROM chats"); chats = [r[0] for r in cur.fetchall()]
    for cid in chats:
        if is_silent(cid): continue
        try: await start_cleanup(cid)
        except Exception as e: print(f"Чистка {cid}:{e}")

async def monday_close():
    """Страховка: если админы забыли закончить чистку — в понедельник 00:00 открываем чат и начинаем неделю."""
    cur.execute("SELECT chat_id FROM cleanup_state"); chats = [r[0] for r in cur.fetchall()]
    for cid in chats:
        if is_silent(cid): continue
        try: await end_cleanup(cid)
        except Exception as e: print(f"Закрытие чистки {cid}:{e}")

async def remind_check():
    cur.execute("SELECT id,chat_id,user_id,text FROM reminders WHERE done=0 AND due<=?", (time.time(),))
    for rid, chat_id, uid, text in cur.fetchall():
        try: await bot.send_message(chat_id, f"🦇 {name_of(chat_id,uid)}, ты должен: {esc(text)}")
        except Exception: pass
        cur.execute("UPDATE reminders SET done=1 WHERE id=?", (rid,)); conn.commit()

# ---------- Запуск ----------
async def main():
    global BOT_USERNAME
    try: BOT_USERNAME = (await bot.get_me()).username or ""
    except Exception as e: print(f"get_me: {e}")
    sched = AsyncIOScheduler(timezone=MSK)
    sched.add_job(hourly_check, "interval", hours=1)
    sched.add_job(sunday_cleanup, "cron", day_of_week="sun", hour=17, minute=0)
    sched.add_job(monday_close, "cron", day_of_week="mon", hour=0, minute=0)
    sched.add_job(remind_check, "interval", minutes=1)
    sched.add_job(loans_check, "interval", hours=1)
    sched.start()
    print("🦇 Логос запущен. Мне лень, но я работаю.")
    await bot.delete_webhook(drop_pending_updates=False)
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

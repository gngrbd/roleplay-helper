import aiohttp, asyncio, datetime, html, os, random, re, secrets, sqlite3, time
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
INACTIVE_KICK_DAYS, MAX_REST_DAYS, REST_COOLDOWN_DAYS = 3, 7, 30
WARN_LIMIT, WARN_LIMIT_MUTE_HOURS, DEFAULT_WARN_DAYS, DEFAULT_MUTE_MIN = 3, 24, 30, 60
CALL_COOLDOWN_MIN = 10
TAG_SELF = False        # True — любой участник может ставить тег себе сам; False — тег выдают только модеры
DEFER_DAYS = 3          # отсрочка по умолчанию, если игрок не указал дни
MAX_DEFER_DAYS = 7      # максимум дней, которые можно попросить
# Мафия
MAFIA_MIN, MAFIA_MAX = 5, 15
MAFIA_NIGHT_SEC, MAFIA_DAY_SEC, MAFIA_VOTE_SEC = 60, 90, 45
MAFIA_REWARD_WIN, MAFIA_REWARD_LOSE = 150, 30
# Игры
HANG_LIVES, HANG_REWARD_LETTER, HANG_REWARD_WIN, HANG_EXPIRE_MIN = 7, 5, 50, 15
CROC_SEC, CROC_REWARD, CROC_HOST_REWARD, CROC_REROLLS = 180, 60, 25, 2
QUIZ_ROUNDS_DEFAULT, QUIZ_ROUNDS_MAX, QUIZ_SEC, QUIZ_REWARD = 5, 10, 20, 25
BUNKER_MIN, BUNKER_MAX = 4, 12
BUNKER_OPEN_SEC, BUNKER_DISCUSS_SEC, BUNKER_VOTE_SEC = 60, 90, 45
BUNKER_REWARD_WIN, BUNKER_REWARD_LOSE = 120, 20
# Работа и ДР
WORK_COOLDOWN_MIN = 30
BDAY_HOUR, BDAY_GIFT = 9, 200      # во сколько (МСК) поздравляем и сколько логсов дарим
# Подкаты
PICKUP_EVERY, PICKUP_CHANCE = 75, 0.85
MSK = ZoneInfo("Europe/Moscow"); DAY = 86400

bot = Bot(token=TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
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
# баннер профиля (file_id картинки), работа (кулдаун/счётчик), ДР (когда последний раз поздравляли)
_cols = {r[1] for r in cur.execute("PRAGMA table_info(users)")}
for _c, _t in (("banner", "TEXT DEFAULT ''"), ("last_work", "REAL DEFAULT 0"), ("work_count", "INTEGER DEFAULT 0")):
    if _c not in _cols: cur.execute(f"ALTER TABLE users ADD COLUMN {_c} {_t}")
cur.executescript("""
CREATE TABLE IF NOT EXISTS game_stats (chat_id INTEGER,user_id INTEGER,game TEXT,games INTEGER DEFAULT 0,wins INTEGER DEFAULT 0,PRIMARY KEY (chat_id,user_id,game));
CREATE TABLE IF NOT EXISTS bday_sent (chat_id INTEGER,user_id INTEGER,year INTEGER,PRIMARY KEY (chat_id,user_id,year));
""")
conn.commit()

# миграция: старые пары из users.partner_id считаем соролами (брак и сорольство раньше были смешаны)
for _cid, _a, _b in cur.execute("SELECT chat_id,user_id,partner_id FROM users WHERE partner_id>0").fetchall():
    _x, _y = (_a, _b) if _a < _b else (_b, _a)
    cur.execute("INSERT OR IGNORE INTO rp_sorols(chat_id,user_a,user_b,created) VALUES(?,?,?,?)", (_cid, _x, _y, time.time()))
cur.execute("UPDATE users SET partner_id=0 WHERE partner_id>0"); conn.commit()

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
def mention(uid, name, nick=None):
    d = f"{esc(nick)} ({esc(name)})" if nick else esc(name)
    return f'<a href="tg://user?id={uid}">{d}</a>'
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

def pick_target(m, args):
    """Цель команды: упоминание без @ (text_mention) → «@ник» из базы → автор реплая.
    Возвращает (uid, имя, остаток текста). uid=None — цели нет, uid=0 — «@ник» не найден в базе."""
    args = (args or "").strip()
    for e in (m.entities or []):
        if e.type == "text_mention" and e.user and not e.user.is_bot:
            try: frag = e.extract_from(m.text or "")
            except Exception: frag = ""
            ensure_user(m.chat.id, e.user)
            return e.user.id, e.user.full_name, (args.replace(frag, "", 1).strip() if frag else args)
    mm = re.search(r"@([A-Za-z0-9_]{3,32})", args)
    if mm:
        rest = (args[:mm.start()] + " " + args[mm.end():]).strip()
        cur.execute("SELECT user_id,tg_name FROM users WHERE chat_id=? AND username=?", (m.chat.id, mm.group(1).lower())); r = cur.fetchone()
        return (r[0], r[1], rest) if r else (0, mm.group(0), rest)
    t = reply_target(m)
    if t: ensure_user(m.chat.id, t); return t.id, t.full_name, args
    return None, None, args
UNKNOWN_AT = "🪽 Не знаю такого в этом чате. Пусть хоть раз напишет сюда или ответь на его сообщение."

def rp_name(chat_id, user):
    """Имя для РП-действий: ник, если задан, иначе имя из Телеграма."""
    cur.execute("SELECT rp_nick FROM users WHERE chat_id=? AND user_id=?", (chat_id, user.id)); r = cur.fetchone()
    return f'<a href="tg://user?id={user.id}">{esc((r[0] if r else "") or user.full_name)}</a>'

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

# ---------- Обращение без слэша: «логос статы», «лог мут 1ч», «! топ» ----------
LOGOS_RE = re.compile(r"^\s*(?:(?:логос|лог)(?![а-яёa-z0-9_])[\s,:;]*|!\s*)(\S*)\s*(.*)$", re.I | re.S)
KNOWN_CMDS = set("""сорол заявка рест_заявка жалоба жб вопрос соролы браки развод брак сорольство усыновить удочерить ребёнок отказаться дети
профиль инфо кто_ты о_себе описание др город ник титул админы модеры повысить понизить снять_админа
мут мьют размут анмут бан разбан кик варн пред унварн анварн снять_варн история наказания
рест унрест анкета заметка статы я топ список рпд рп_нет рп_да шёпот шепот репорт сетка глобан глоразбан
баланс логсы дейли перевод передать казино слоты монетка рулетка кости работа работать достижения наградить
игра мафия мафия_статы мафия_роли бункер крокодил викторина статья моя_статья факт цитата цитируй гороскоп погода анекдот кто напомни помощь калл
няшка кьют секси хелп help виселица баннер работы дни_рождения именинники отсрочка взять_отсрочку чистка пост добавить_пост закрыть тег""".split())
PLUS_RE = re.compile(r"^\s*\+\s*(ньютег|тег|ник|титул)(?![а-яёa-z0-9_])\s*(.*)$", re.I | re.S)   # «+тег …», «+ник …», «+титул …»
class LogosPrefix(BaseMiddleware):
    @staticmethod
    def _rewrite(event, cmd, rest, rest_pos):
        """Переписывает «логос cmd rest» в «/cmd rest»; сдвигает entities, чтобы упоминания не поехали."""
        head = f"/{cmd.lower()} "; shift = rest_pos - len(head)
        ents = [e.model_copy(update={"offset": e.offset - shift}) for e in (event.entities or []) if e.offset >= rest_pos]
        return event.model_copy(update={"text": (head + rest).strip(), "entities": ents or None})
    async def __call__(self, handler, event, data):
        t = event.text
        if t and event.chat.type != "private":
            mm = LOGOS_RE.match(t); pm = PLUS_RE.match(t)
            if mm and mm.group(1).lower() in KNOWN_CMDS and not t.lower().lstrip().startswith("логос кто я"):
                event = self._rewrite(event, mm.group(1), mm.group(2), mm.start(2))
            elif pm:
                event = self._rewrite(event, pm.group(1), pm.group(2), pm.start(2))
        return await handler(event, data)
dp.message.outer_middleware(LogosPrefix())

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
            return await m.answer("🦇 <b>Анкета сорола.</b> (/cancel — отмена)\n\n<b>1. Твоя роль:</b>")
        if len(a) > 1 and a[1].startswith("rest_"):
            await state.clear(); await state.update_data(chat_id=int(a[1].split("_", 1)[1])); await state.set_state(RestForm.role)
            return await m.answer("🪽 <b>Заявка на рест.</b> (/cancel — отмена)\n\n<b>1. Роль:</b>")
        if len(a) > 1 and a[1].startswith("report_"):
            await state.clear(); await state.update_data(chat_id=int(a[1].split("_", 1)[1])); await state.set_state(ReportForm.target)
            return await m.answer("🪽 <b>Жалоба.</b> (/cancel — отмена)\n\n<b>1. На кого жалуешься? (ID или @юзернейм)</b>")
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

# Анкета сорола
@dp.message(SorolForm.role)
async def s1(m, state): await state.update_data(role=m.text); await state.set_state(SorolForm.age_gender); await m.answer("<b>2. Возраст и пол:</b>")
@dp.message(SorolForm.age_gender)
async def s2(m, state):
    await state.update_data(age_gender=m.text); await state.set_state(SorolForm.post_size)
    kb = InlineKeyboardBuilder()
    for x in ("Малострочник", "Среднестрочник", "Многострочник", "Разнострочник"): kb.button(text=x, callback_data=f"ps_{x}")
    kb.adjust(1); await m.answer("<b>3. Размер постов:</b>", reply_markup=kb.as_markup())
async def ask_criteria(state, size, send):
    await state.update_data(post_size=size); await state.set_state(SorolForm.criteria)
    await send("<b>4. Критерии, дополнительно:</b>\n<i>Что важно в соролe: пожелания, табу, жанры, активность. Если нет — напиши «нет».</i>")
@dp.callback_query(SorolForm.post_size, F.data.startswith("ps_"))
async def s3b(c: types.CallbackQuery, state: FSMContext):
    size = c.data.split("_", 1)[1]
    await c.message.edit_text(f"<b>3. Размер постов:</b> {esc(size)}")
    await ask_criteria(state, size, c.message.answer); await c.answer()
@dp.message(SorolForm.post_size)
async def s3t(m, state): await ask_criteria(state, m.text or "", m.answer)
@dp.message(SorolForm.criteria)
async def s4(m, state):
    d = await state.get_data(); u = m.from_user
    await bot.send_message(OWNER_ID, f"📩 <b>Поиск сорола</b>\nОт: {mention(u.id,u.full_name)}\nРоль: {esc(d.get('role'))}\nВозраст/пол: {esc(d.get('age_gender'))}\nРазмер постов: {esc(d.get('post_size'))}\nКритерии, дополнительно: {esc(m.text)}")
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

async def offer(m: types.Message, kind):
    if m.chat.type == "private" or not m.reply_to_message: return await m.reply("Ответом на сообщение игрока. Или никак.")
    p, t = m.from_user, m.reply_to_message.from_user; cid = m.chat.id
    if p.id == t.id or t.is_bot: return await m.reply("Себе и боту — нельзя. Мне лень объяснять почему.")
    ensure_user(cid, p); ensure_user(cid, t)
    if kind == "s":
        if are_sorols(cid, p.id, t.id): return await m.reply("Вы и так соролы.")
        if len(sorols_of(cid, p.id)) >= MAX_SOROLS: return await m.reply(f"У тебя уже {MAX_SOROLS} соролов. Хватит с тебя.")
        if len(sorols_of(cid, t.id)) >= MAX_SOROLS: return await m.reply(f"У него уже {MAX_SOROLS} соролов.")
        text = f"💞 {mention(p.id,p.full_name)} предлагает {mention(t.id,t.full_name)} стать соролами. Примешь?"
    else:
        if spouse_of(cid, p.id): return await m.reply("Ты уже в браке. Сначала разведись.")
        if spouse_of(cid, t.id): return await m.reply("Он уже в браке.")
        text = f"💍 {mention(p.id,p.full_name)} делает предложение {mention(t.id,t.full_name)}: вступить в брак. Согласие?"
    kb = InlineKeyboardBuilder()
    kb.button(text="🐰 Да", callback_data=f"{kind}y_{p.id}_{t.id}"); kb.button(text="🪽 Нет", callback_data=f"{kind}n_{p.id}_{t.id}")
    await m.answer(text, reply_markup=kb.as_markup())

@dp.message(Command("sorol_offer", "сорольство"))
@dp.message(F.text.lower().startswith(("предложить сорольство", "стать соролами")))
async def propose_sorol(m: types.Message): await offer(m, "s")
@dp.message(Command("marry", "брак"))
@dp.message(F.text.lower().startswith(("предложить брак", "вступить в брак")))
async def propose_marry(m: types.Message): await offer(m, "m")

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
    t = reply_target(m); tid = t.id if t else None
    if tid is None and cmd and (cmd.args or "").strip().isdigit(): tid = int(cmd.args.strip())
    if tid is None and len(mine) == 1: tid = mine[0]
    if tid is None: return await m.reply("С кем? Ответом на сообщение сорола или ID.")
    if tid not in mine: return await m.reply("Это не твой сорол.")
    del_sorol(cid, uid, tid); await m.reply(f"💔 Сорольство с {name_of(cid,tid)} разорвано. Живи дальше.")

# Списки
@dp.message(Command("sorols", "соролы"))
async def list_sorols(m: types.Message):
    if m.chat.type == "private": return
    cur.execute("SELECT user_a,user_b FROM rp_sorols WHERE chat_id=?", (m.chat.id,)); rows = cur.fetchall()
    if not rows: return await m.reply("Соролов нет. Пусто, как в моей душе.")
    await reply_lines(m, "💞 <b>Соролы:</b>", [f"{name_of(m.chat.id,a)} + {name_of(m.chat.id,b)}" for a, b in rows])
@dp.message(Command("marriages", "браки"))
async def list_marriages(m: types.Message):
    if m.chat.type == "private": return
    cur.execute("SELECT user_a,user_b FROM rp_marriages WHERE chat_id=?", (m.chat.id,)); rows = cur.fetchall()
    if not rows: return await m.reply("Браков нет. Любовь умерла. Или не рождалась.")
    await reply_lines(m, "💍 <b>Браки:</b>", [f"{name_of(m.chat.id,a)} + {name_of(m.chat.id,b)}" for a, b in rows])

# Принудительно (только владелец)
@dp.message(Command("sorol_force"))
async def force_sorol(m: types.Message, cmd: CommandObject):
    if not await is_creator(m.chat.id, m.from_user.id): return
    ids = [int(x) for x in (cmd.args or "").split() if x.isdigit()]
    if len(ids) < 2: return await m.reply("Два ID.")
    add_sorol(m.chat.id, ids[0], ids[1])
    await m.reply(f"💞 {name_of(m.chat.id,ids[0])} и {name_of(m.chat.id,ids[1])} теперь соролы. Без согласия. Мне похуй.")
@dp.message(Command("marry_force"))
async def force_marry(m: types.Message, cmd: CommandObject):
    if not await is_creator(m.chat.id, m.from_user.id): return
    ids = [int(x) for x in (cmd.args or "").split() if x.isdigit()]
    if len(ids) < 2: return await m.reply("Два ID.")
    del_marriage(m.chat.id, ids[0]); del_marriage(m.chat.id, ids[1]); add_marriage(m.chat.id, ids[0], ids[1])
    await m.reply(f"💍 {name_of(m.chat.id,ids[0])} и {name_of(m.chat.id,ids[1])} теперь в браке. Без согласия. Мне похуй.")

# ---------- Семья ----------
@dp.message(Command("adopt", "усыновить", "удочерить", "ребёнок"))
async def adopt(m: types.Message):
    if m.chat.type == "private" or not m.reply_to_message: return await m.reply("Ответом на сообщение.")
    p, c = m.from_user, m.reply_to_message.from_user
    if p.id == c.id or c.is_bot: return await m.reply("Нет.")
    cur.execute("INSERT OR IGNORE INTO family(chat_id,parent,child) VALUES(?,?,?)", (m.chat.id, p.id, c.id)); conn.commit()
    await m.reply(f"🪽 {mention(p.id,p.full_name)} теперь родитель {mention(c.id,c.full_name)}. Поздравляю. Наверное.")
@dp.message(Command("disown", "отказаться"))
async def disown(m: types.Message):
    if m.chat.type == "private" or not m.reply_to_message: return
    cur.execute("DELETE FROM family WHERE chat_id=? AND parent=? AND child=?", (m.chat.id, m.from_user.id, m.reply_to_message.from_user.id)); conn.commit()
    await m.reply("🪽 Связь разорвана.")
@dp.message(Command("children", "дети"))
async def children(m: types.Message):
    if m.chat.type == "private": return
    cur.execute("SELECT child FROM family WHERE chat_id=? AND parent=?", (m.chat.id, m.from_user.id)); rows = cur.fetchall()
    if not rows: return await m.reply("Детей нет. Свобода.")
    await m.reply("🪽 <b>Твои дети:</b>\n" + "\n".join(name_of(m.chat.id, r[0]) for r in rows))

# ---------- Профиль ----------
def game_totals(chat_id, uid):
    cur.execute("SELECT COALESCE(SUM(games),0),COALESCE(SUM(wins),0) FROM game_stats WHERE chat_id=? AND user_id=?", (chat_id, uid)); g, w = cur.fetchone()
    cur.execute("SELECT games,wins FROM mafia_stats WHERE user_id=?", (uid,)); r = cur.fetchone() or (0, 0)
    return g + r[0], w + r[1]
def banner_of(chat_id, uid):
    cur.execute("SELECT banner FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid)); r = cur.fetchone(); return (r[0] if r else "") or ""
@dp.message(Command("profile", "профиль", "info", "инфо", "кто_ты"))
@dp.message(F.text.lower().startswith(("логос кто я", "кто я")))
async def profile(m: types.Message):
    if m.chat.type == "private": return
    target = m.reply_to_message.from_user if m.reply_to_message else m.from_user
    if target.is_bot: return await m.reply("Я не веду досье на ботов.")
    ensure_user(m.chat.id, target); u = get_user(m.chat.id, target.id); now = time.time()
    rest = f"до {fmt_ts(u[4])}" if u[4] > now else "нет"
    aw = awards_of(m.chat.id, target.id); gp, gw = game_totals(m.chat.id, target.id)
    text = (
        f"🦇 <b>Профиль</b>\n{mention(target.id, u[0], u[1])}\n"
        f"Био: {esc(u[12]) or '—'}\nДР: {esc(u[13]) or '—'} · Город: {esc(u[14]) or '—'}\n"
        f"Титул: {esc(u[15]) or '—'} · Тег: {esc(tag_of(m.chat.id, target.id)) or '—'} · Ранг: {esc(u[16]) or '—'}\n"
        f"Награды: {' · '.join(esc(a) for a in aw) or '—'}\n"
        f"Баланс: {u[18]} 🦇 · Репутация: {u[19]}\n"
        f"Игры: {gp} · Победы: {gw}\n"
        f"Посты: {u[7]}/{POST_NORM}\nРест: {rest} · Варны: {count_warns(m.chat.id,target.id)}\n{rel_line(m.chat.id,target.id)}")
    bn = banner_of(m.chat.id, target.id)
    if bn:
        try:
            if len(text) <= 1000: return await m.reply_photo(bn, caption=text)      # лимит подписи к фото — 1024
            await m.reply_photo(bn, caption=f"🖼 {mention(target.id, u[0], u[1])}")
        except Exception: pass                                                       # file_id протух — покажем без картинки
    await m.reply(text)

@dp.message(Command("banner", "баннер"))
async def cmd_banner(m: types.Message, cmd: CommandObject = None):
    """Баннер профиля: ответом на картинку — «баннер», либо фото с подписью /баннер. «баннер снять» — убрать."""
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user)
    arg = ((cmd.args if cmd else "") or "").strip().lower()
    if arg in ("снять", "убрать", "удалить", "off"):
        set_field(m.chat.id, m.from_user.id, "banner", ""); return await m.reply("🦇 Баннер убрал. Пустота тебе идёт.")
    src = None
    for msg in (m, m.reply_to_message):
        if msg and msg.photo: src = msg; break
    if not src:
        if banner_of(m.chat.id, m.from_user.id): return await m.reply("🖼 Баннер уже стоит. Новый — ответь на картинку командой «баннер». Убрать — «баннер снять».")
        return await m.reply("🖼 Ответь на картинку командой «баннер» (или пришли фото с подписью /баннер) — она станет баннером твоего профиля.")
    set_field(m.chat.id, m.from_user.id, "banner", src.photo[-1].file_id)
    await m.reply("🖼 Баннер поставлен. Смотри в «профиль».")
# Поля профиля: храним сырой текст, экранируем при выводе (раньше экранировалось дважды)
async def set_profile(m, cmd, field, limit, ok, default=None):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user)
    set_field(m.chat.id, m.from_user.id, field, clip(cmd.args or default or "", limit)); await m.reply(ok)
@dp.message(Command("bio", "о_себе", "описание"))
async def bio(m: types.Message, cmd: CommandObject): await set_profile(m, cmd, "bio", 300, "🦇 Записал. Наверное, это важно. Или нет.")
MONTHS_RU = {"января":1,"февраля":2,"марта":3,"апреля":4,"мая":5,"июня":6,"июля":7,"августа":8,"сентября":9,"октября":10,"ноября":11,"декабря":12}
MONTH_NAMES = ["", "января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
def parse_bday(text):
    """«05.03», «5.3.2001», «5 марта», «5 марта 2001» → (день, месяц, год|None) или None."""
    t = (text or "").strip().lower().replace("/", ".").replace("-", ".").rstrip(".")
    mm = re.match(r"^(\d{1,2})[.\s]+(\d{1,2})(?:[.\s]+(\d{4}))?(?:\s*г(?:ода|\.)?)?$", t)
    if mm: d, mo, y = int(mm.group(1)), int(mm.group(2)), int(mm.group(3)) if mm.group(3) else None
    else:
        mm = re.match(r"^(\d{1,2})\s+([а-яё]+)(?:\s+(\d{4}))?(?:\s*г(?:ода|\.)?)?$", t)
        if not mm or mm.group(2) not in MONTHS_RU: return None
        d, mo, y = int(mm.group(1)), MONTHS_RU[mm.group(2)], int(mm.group(3)) if mm.group(3) else None
    if y is not None and not 1900 <= y <= datetime.datetime.now(MSK).year: return None
    try: datetime.date(y or 2000, mo, d)            # 2000 — високосный, 29.02 допустим
    except ValueError: return None
    return d, mo, y
def fmt_bday(d, mo, y): return f"{d:02d}.{mo:02d}" + (f".{y}" if y else "")
@dp.message(Command("birthday", "др"))
async def bday(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); arg = (cmd.args or "").strip()
    if not arg:
        cur_b = get_user(m.chat.id, m.from_user.id)[13]
        return await m.reply(f"🎂 Твой ДР: {esc(cur_b) or 'не указан'}.\nУказать: «др 05.03» или «др 5 марта 2001». Убрать: «др снять».")
    if arg.lower() in ("снять", "убрать", "удалить"):
        set_field(m.chat.id, m.from_user.id, "birthday", ""); return await m.reply("🦇 ДР стёр. Поздравлять не буду. Мне легче.")
    p = parse_bday(arg)
    if not p: return await m.reply("🦇 Не понял дату. Пример: «др 05.03» или «др 5 марта 2001».")
    set_field(m.chat.id, m.from_user.id, "birthday", fmt_bday(*p))
    await m.reply(f"🎂 ДР записан: <b>{fmt_bday(*p)}</b>. В этот день созову всех поздравить. И подарю {BDAY_GIFT} логсов.")
@dp.message(Command("birthdays", "дни_рождения", "именинники"))
async def cmd_birthdays(m: types.Message):
    if m.chat.type == "private": return
    today = datetime.datetime.now(MSK).date(); rows = []
    cur.execute("SELECT user_id,birthday FROM users WHERE chat_id=? AND left_chat=0 AND birthday!=''", (m.chat.id,))
    for uid, b in cur.fetchall():
        p = parse_bday(b)
        if not p: continue
        d, mo, y = p
        for yr in (today.year, today.year + 1):
            try: nxt = datetime.date(yr, mo, d)
            except ValueError: nxt = datetime.date(yr, 2, 28)
            if nxt >= today: break
        rows.append(((nxt - today).days, uid, d, mo))
    rows.sort()
    if not rows: return await m.reply("🎂 Ни у кого не указан ДР. «др 05.03» — и я запомню.")
    await m.reply("🎂 <b>Ближайшие ДР:</b>\n" + "\n".join(
        f"• {name_of(m.chat.id, uid)} — {d} {MONTH_NAMES[mo]}" + (" <b>(сегодня!)</b>" if n == 0 else f" (через {days_word(n)})")
        for n, uid, d, mo in rows[:10]))
@dp.message(Command("city", "город"))
async def city(m: types.Message, cmd: CommandObject): await set_profile(m, cmd, "city", 60, "🦇 Город записан.")
@dp.message(Command("nick", "ник"))
async def nick_cmd(m: types.Message, cmd: CommandObject):
    """+ник Текст — свой ник (он показывается в РП-действиях). Модер: +ник @игрок Текст / ответом. «+ник» без текста — сбросить."""
    if m.chat.type == "private": return
    cid = m.chat.id; ensure_user(cid, m.from_user); admin = await is_admin(cid, m.from_user.id)
    uid, text = m.from_user.id, clip(cmd.args, 60)
    if admin:
        t_uid, _, rest = pick_target(m, cmd.args)
        if t_uid == 0: return await m.reply(UNKNOWN_AT)
        if t_uid: uid, text = t_uid, clip(rest, 60)
    set_field(cid, uid, "rp_nick", text)
    await m.reply(f"🦇 Ник: {esc(text)}. Теперь в РП-действиях он." if text else "🦇 Ник сброшен.")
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

@dp.message(Command("newtag", "ньютег"))
async def newtag_cmd(m: types.Message, cmd: CommandObject):
    """+ньютег @ник Тег (или ответом) — выдаёт тег, созывает всех и приветствует новичка."""
    if m.chat.type == "private": return
    cid = m.chat.id; ensure_user(cid, m.from_user)
    if not await is_admin(cid, m.from_user.id): return await m.reply("Тег новичку выдаёт модер.")
    uid, name, text = pick_target(m, cmd.args)
    if uid == 0: return await m.reply(UNKNOWN_AT)
    text = text.strip()
    if not uid or not text: return await m.reply("🪽 «+ньютег @ник Тег» (или ответом на сообщение: «+ньютег Тег»). До 16 символов, без эмодзи.")
    if len(text) > 16: return await m.reply(f"🪽 Тег — до 16 символов, у тебя {len(text)}.")
    if EMOJI_RE.search(text): return await m.reply("🪽 Эмодзи в теге нельзя — Телеграм не пропускает.")
    set_field(cid, uid, "tag", text); warn = ""
    try: await tg_set_tag(cid, uid, text)
    except Exception as e:
        warn = f"\n⚠️ В Телеграме тег не встал ({esc(str(e)[:150])}). В топе он будет. Боту нужны права админа с «Управление тегами»."
    await summon(cid, f"🦇 Поприветствуем <b>{esc(text)}</b>! Добро пожаловать, как вы? Я Логос - страж этого чата.\n{mention(uid, name)}", exclude={uid})
    if warn: await m.answer(warn)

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
    t = reply_target(m)
    if not t: return await m.reply("Ответом на сообщение.")
    try: level = int((cmd.args or "1").split()[0])
    except ValueError: level = 1
    if level not in (1, 2, 3): return await m.reply("1/2/3.")
    cur.execute("INSERT OR REPLACE INTO admins(chat_id,user_id,level) VALUES(?,?,?)", (m.chat.id, t.id, level)); conn.commit()
    await m.reply(f"🪽 {mention(t.id,t.full_name)} повышен до уровня {level}. Теперь может пользоваться командами модерации.")
@dp.message(Command("demote", "понизить", "снять_админа"))
async def demote(m: types.Message):
    if m.chat.type == "private" or not await is_creator(m.chat.id, m.from_user.id): return await m.reply("Только владелец.")
    t = reply_target(m)
    if not t: return await m.reply("Ответом на сообщение.")
    cur.execute("DELETE FROM admins WHERE chat_id=? AND user_id=?", (m.chat.id, t.id)); conn.commit()
    await m.reply(f"🪽 {mention(t.id,t.full_name)} лишён полномочий бота.")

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
    args = (args or "").strip(); reply = m.reply_to_message
    if reply and reply.from_user:
        t = reply.from_user
        if t.is_bot: await m.reply("Ботов не трогаю."); return None
        uid, name = t.id, t.full_name
    else:
        first, _, rest = args.partition(" ")
        if not first.isdigit(): await m.reply("Ответом или ID."); return None
        uid, args = int(first), rest.strip()
        cur.execute("SELECT tg_name FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, uid)); r = cur.fetchone()
        name = r[0] if r else str(uid)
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
            await apply_mute(m.chat.id, uid, WARN_LIMIT_MUTE_HOURS*3600)
            add_pun(m.chat.id, uid, "mute", f"авто: {WARN_LIMIT} варна", bot.id, WARN_LIMIT_MUTE_HOURS*3600)
            await m.answer(f"🦇 {mention(uid,name)} набрал {WARN_LIMIT} варна — мут на {WARN_LIMIT_MUTE_HOURS}ч.")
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
    t = reply_target(m)
    if not t: return await m.reply("Ответом на сообщение игрока.")
    try: days = int(cmd.args)
    except (TypeError, ValueError): return await m.reply("Укажи число дней.")
    if not 1 <= days <= MAX_REST_DAYS: return await m.reply(f"1–{MAX_REST_DAYS}.")
    ensure_user(m.chat.id, t); u = get_user(m.chat.id, t.id); now = time.time()
    if u[5] and now - u[5] < REST_COOLDOWN_DAYS*DAY: return await m.reply("Рест недавно был.")
    cur.execute("UPDATE users SET rest_until=?,last_rest_taken=? WHERE chat_id=? AND user_id=?", (now + days*DAY, now, m.chat.id, t.id)); conn.commit()
    await m.reply(f"🛌 {mention(t.id,u[0],u[1])} свалил в закат на {days_word(days)}.")
@dp.message(Command("unrest", "унрест"))
async def cmd_unrest(m: types.Message):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    t = reply_target(m)
    if not t: return
    set_field(m.chat.id, t.id, "rest_until", 0); await m.reply("🐰 Вернулся. Работай.")
@dp.message(Command("anketa", "анкета"))
async def cmd_anketa(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    t = reply_target(m)
    if not t: return await m.reply("Ответом на сообщение игрока.")
    ensure_user(m.chat.id, t); nick = clip(cmd.args, 60) or None
    cur.execute("UPDATE users SET anketa_done=1,rp_nick=COALESCE(?,rp_nick) WHERE chat_id=? AND user_id=?", (nick, m.chat.id, t.id)); conn.commit()
    await m.reply(f"🪽 Анкета {mention(t.id,t.full_name,nick)} принята.")
@dp.message(Command("note", "заметка"))
async def cmd_note(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    t = reply_target(m)
    if not t or not cmd.args: return await m.reply("Ответом + текст.")
    ensure_user(m.chat.id, t); set_field(m.chat.id, t.id, "last_post_note", clip(cmd.args, 300)); await m.reply("📝 Записал.")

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

# ---------- Статы / топ / список ----------
def rank_by(chat_id, uid, col):
    cur.execute(f"SELECT COUNT(*)+1 FROM users WHERE chat_id=? AND left_chat=0 AND {col} > (SELECT {col} FROM users WHERE chat_id=? AND user_id=?)", (chat_id, chat_id, uid))
    return cur.fetchone()[0]
def gstat(chat_id, uid, game):
    cur.execute("SELECT games,wins FROM game_stats WHERE chat_id=? AND user_id=? AND game=?", (chat_id, uid, game)); return cur.fetchone() or (0, 0)
def game_stat_add(chat_id, uid, game, win):
    cur.execute("INSERT OR IGNORE INTO game_stats(chat_id,user_id,game) VALUES(?,?,?)", (chat_id, uid, game))
    cur.execute("UPDATE game_stats SET games=games+1, wins=wins+? WHERE chat_id=? AND user_id=? AND game=?", (1 if win else 0, chat_id, uid, game)); conn.commit()
@dp.message(Command("stats", "статы", "me", "я"))
async def cmd_stats(m: types.Message):
    if m.chat.type == "private": return
    t = reply_target(m) or m.from_user
    ensure_user(m.chat.id, t); u = get_user(m.chat.id, t.id); now = time.time()
    rest = f"до {datetime.datetime.fromtimestamp(u[4],MSK).strftime('%d.%m')}" if u[4] > now else "нет"
    anketa = "🪽 принята" if u[3] else f"🪽 ещё {days_word(max(0,(u[2]-now)//DAY))}"
    gp, gw = game_totals(m.chat.id, t.id)
    cur.execute("SELECT work_count,joined FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, t.id)); wc, joined = cur.fetchone()
    lines = [f"📊 <b>{mention(t.id,u[0],u[1])}</b>",
             f"Анкета: {anketa}", f"Посты: {u[7]}/{POST_NORM} (№{rank_by(m.chat.id,t.id,'post_count')} в топе)",
             f"Рест: {rest} · Варны: {count_warns(m.chat.id,t.id)}",
             f"Баланс: {u[18]} 🦇 (№{rank_by(m.chat.id,t.id,'balance')} по богатству)",
             f"Работал: {wc} раз · Игр: {gp} · Побед: {gw}" + (f" ({gw*100//gp}%)" if gp else "")]
    det = []
    for key, label in GAME_LABELS.items():
        g_, w_ = gstat(m.chat.id, t.id, key)
        if g_: det.append(f"{label} {w_}/{g_}")
    cur.execute("SELECT games,wins FROM mafia_stats WHERE user_id=?", (t.id,)); mr = cur.fetchone()
    if mr and mr[0]: det.append(f"🎭 мафия {mr[1]}/{mr[0]}")
    if det: lines.append("Победы/игры: " + " · ".join(det))
    if joined: lines.append(f"В беседе: {days_word((now - joined)//DAY)}")
    await m.reply("\n".join(lines))

GAME_LABELS = {"hangman": "🔤 виселица", "croc": "🐊 крокодил", "quiz": "🧠 викторина", "bunker": "☢️ бункер"}
TOP_KINDS = {"posts": "📝 Посты", "balance": "💰 Баланс", "wins": "🏆 Победы", "mafia": "🎭 Мафия",
             "hangman": "🔤 Виселица", "croc": "🐊 Крокодил", "quiz": "🧠 Викторина", "bunker": "☢️ Бункер"}
TOP_ALIASES = {"посты": "posts", "постам": "posts", "баланс": "balance", "богатые": "balance", "логсы": "balance", "деньги": "balance",
               "победы": "wins", "игры": "wins", "мафия": "mafia", "виселица": "hangman", "крокодил": "croc",
               "викторина": "quiz", "бункер": "bunker"}
def build_top(chat_id, kind):
    now = time.time()
    if kind == "posts":
        cur.execute("SELECT user_id,post_count,rest_until,tag FROM users WHERE chat_id=? AND left_chat=0 ORDER BY post_count DESC LIMIT 10", (chat_id,))
        rows = [(u, f"{p} постов", r, tg) for u, p, r, tg in cur.fetchall()]
    elif kind == "balance":
        cur.execute("SELECT user_id,balance,rest_until,tag FROM users WHERE chat_id=? AND left_chat=0 ORDER BY balance DESC LIMIT 10", (chat_id,))
        rows = [(u, f"{b} 🦇", r, tg) for u, b, r, tg in cur.fetchall()]
    elif kind == "mafia":
        cur.execute("SELECT u.user_id,ms.wins,ms.games,u.rest_until,u.tag FROM users u JOIN mafia_stats ms ON ms.user_id=u.user_id WHERE u.chat_id=? AND u.left_chat=0 AND ms.games>0 ORDER BY ms.wins DESC,ms.games ASC LIMIT 10", (chat_id,))
        rows = [(u, f"{w} побед из {g}", r, tg) for u, w, g, r, tg in cur.fetchall()]
    elif kind == "wins":
        cur.execute("SELECT u.user_id,COALESCE((SELECT SUM(wins) FROM game_stats g WHERE g.chat_id=u.chat_id AND g.user_id=u.user_id),0)+COALESCE((SELECT wins FROM mafia_stats m WHERE m.user_id=u.user_id),0) AS w,u.rest_until,u.tag FROM users u WHERE u.chat_id=? AND u.left_chat=0 ORDER BY w DESC LIMIT 10", (chat_id,))
        rows = [(u, f"{w} побед", r, tg) for u, w, r, tg in cur.fetchall() if w > 0]
    else:
        cur.execute("SELECT u.user_id,g.wins,g.games,u.rest_until,u.tag FROM users u JOIN game_stats g ON g.chat_id=u.chat_id AND g.user_id=u.user_id WHERE u.chat_id=? AND u.left_chat=0 AND g.game=? AND g.games>0 ORDER BY g.wins DESC,g.games ASC LIMIT 10", (chat_id, kind))
        rows = [(u, f"{w} побед из {g}", r, tg) for u, w, g, r, tg in cur.fetchall()]
    if not rows: return f"🦇 <b>{TOP_KINDS[kind]}</b>\nПусто. Никто ещё не отметился."
    medals = ["🥇", "🥈", "🥉"]
    return f"🦇 <b>Топ: {TOP_KINDS[kind]}</b>\n" + "\n".join(
        f"{medals[i] if i < 3 else str(i+1)+'.'} {name_of(chat_id,u)}{f' «{esc(tg)}»' if tg else ''}{' [РЕСТ]' if r > now else ''} — {val}"
        for i, (u, val, r, tg) in enumerate(rows))
def top_kb(active):
    kb = InlineKeyboardBuilder()
    for k, label in TOP_KINDS.items(): kb.button(text=("• " if k == active else "") + label, callback_data=f"top:{k}")
    kb.adjust(2, 2, 2, 2); return kb.as_markup()
@dp.message(Command("top", "топ", "топы"))
async def cmd_top(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    kind = TOP_ALIASES.get(((cmd.args if cmd else "") or "").strip().lower().split(" ")[0], "posts")
    await m.reply(build_top(m.chat.id, kind), reply_markup=top_kb(kind))
@dp.callback_query(F.data.startswith("top:"))
async def top_cb(c: types.CallbackQuery):
    kind = c.data.split(":", 1)[1]
    if kind not in TOP_KINDS: return await c.answer()
    try: await c.message.edit_text(build_top(c.message.chat.id, kind), reply_markup=top_kb(kind))
    except Exception: pass
    await c.answer()
@dp.message(Command("list", "список"))
async def cmd_list(m: types.Message):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    cur.execute("SELECT user_id,tg_name,rp_nick,anketa_done,post_count,rest_until FROM users WHERE chat_id=? AND left_chat=0", (m.chat.id,))
    rows = cur.fetchall(); now = time.time()
    if not rows: return await m.reply("Пусто.")
    lines = [f"• {mention(u,n,nick)} — посты {p}/{POST_NORM}, {'🛌' if r>now else ''}{'📋' if not d else ''}" for u, n, nick, d, p, r in rows]
    chunk = ""
    for line in lines:                        # режем по строкам, чтобы не ломать HTML-теги
        if len(chunk) + len(line) > 3500: await m.answer(chunk); chunk = ""
        chunk += line + "\n"
    if chunk: await m.answer(chunk)

# ---------- РП-действия ----------
RP_ACTIONS = {"обнять":"обнял","поцеловать":"поцеловал","погладить":"погладил","приобнять":"приобнял","пожать_руку":"пожал руку","дать_пять":"дал пять","поддержать":"поддержал","покормить":"покормил","укрыть_пледом":"укрыл пледом","поклониться":"поклонился","станцевать":"потанцевал с","спеть":"спел с","помолиться":"ушёл на исповедь с","проклясть":"проклял","благословить":"благословил","бездна":"отправил в бездну","похитить":"похитил","съесть":"съел","трахнуть":"трахнул","выебать":"выебал"}
@dp.message(Command("рпд"))
async def rpd(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not cmd.args: return
    parts = cmd.args.split(maxsplit=1); act = parts[0].lower(); rest = parts[1] if len(parts) > 1 else ""
    if act not in RP_ACTIONS: return await m.reply("Не знаю такого действия.")
    if m.reply_to_message: t = m.reply_to_message.from_user
    elif rest.strip().isdigit():
        try: t = (await bot.get_chat_member(m.chat.id, int(rest.strip()))).user
        except Exception: return await m.reply("Кого?")
    else: return await m.reply("Ответом или по ID.")
    if t.id == m.from_user.id: return await m.reply("Себя? Серьёзно?")
    u = get_user(m.chat.id, t.id)
    if u and not u[17]: return await m.reply("🪽 У него РП выключено. Уважай.")
    await m.reply(f"🪽 {rp_name(m.chat.id,m.from_user)} {RP_ACTIONS[act]} {rp_name(m.chat.id,t)}")
@dp.message(Command("рп_нет"))
async def rp_off(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); set_field(m.chat.id, m.from_user.id, "rp_enabled", 0); await m.reply("🪽 РП выключено. Не трогайте.")
@dp.message(Command("рп_да"))
async def rp_on(m: types.Message):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user); set_field(m.chat.id, m.from_user.id, "rp_enabled", 1); await m.reply("🐰 РП включено. Можете.")

# ---------- Шёпот (текст видит только адресат и отправитель) ----------
WHISPERS = {}
@dp.message(Command("whisper", "шёпот", "шепот"))
async def whisper(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not cmd.args: return
    if m.reply_to_message: t, text = m.reply_to_message.from_user, cmd.args
    else:
        p = cmd.args.split(maxsplit=1)
        if len(p) < 2 or not p[0].isdigit(): return await m.reply("Ответом: шёпот текст. Или: шёпот ID текст.")
        try: t = (await bot.get_chat_member(m.chat.id, int(p[0]))).user
        except Exception: return await m.reply("Кого?")
        text = p[1]
    if t.is_bot or t.id == m.from_user.id: return await m.reply("Некому шептать.")
    if len(text) > 190: return await m.reply("Максимум 190 символов.")
    if len(WHISPERS) > 500: WHISPERS.pop(next(iter(WHISPERS)))
    tok = secrets.token_hex(4); WHISPERS[tok] = (m.from_user.id, t.id, text)
    try: await m.delete()
    except Exception: pass
    kb = InlineKeyboardBuilder(); kb.button(text="🪽 Прочитать", callback_data=f"wh_{tok}")
    await m.answer(f"🪽 {mention(m.from_user.id,m.from_user.full_name)} шепчет {mention(t.id,t.full_name)}…", reply_markup=kb.as_markup())
@dp.callback_query(F.data.startswith("wh_"))
async def whisper_cb(c: types.CallbackQuery):
    w = WHISPERS.get(c.data[3:])
    if not w: return await c.answer("Шёпот забыт (бот перезапускался).", show_alert=True)
    if c.from_user.id not in (w[0], w[1]): return await c.answer("Это не тебе.", show_alert=True)
    await c.answer(w[2], show_alert=True)

@dp.message(Command("report", "репорт"))
async def report_reply(m: types.Message):
    if m.chat.type == "private" or not m.reply_to_message: return await m.reply("Ответом на сообщение.")
    t = m.reply_to_message.from_user
    await m.reply(f"🪽 Логосу птичка напела, что здесь правила нарушают. {mention(m.from_user.id,m.from_user.full_name)} жалуется на {mention(t.id,t.full_name)}. Разберётесь?")

# ---------- Сетка / глобан (хранится в БД) ----------
GRID = {r[0] for r in cur.execute("SELECT chat_id FROM grid")}
@dp.message(Command("grid", "сетка"))
async def cmd_grid(m: types.Message, cmd: CommandObject):
    if m.from_user.id != OWNER_ID: return
    if not cmd.args: return await m.reply("ID чатов через пробел.")
    for x in cmd.args.split():
        if x.lstrip("-").isdigit():
            GRID.add(int(x)); cur.execute("INSERT OR IGNORE INTO grid(chat_id) VALUES(?)", (int(x),))
    conn.commit(); await m.reply(f"🦇 Сетка: {len(GRID)} чатов.")
@dp.message(Command("globalban", "глобан"))
async def cmd_globalban(m: types.Message):
    if m.from_user.id != OWNER_ID: return
    t = reply_target(m)
    if not t: return await m.reply("Ответом.")
    for cid in GRID | {m.chat.id}:
        try: await bot.ban_chat_member(cid, t.id)
        except Exception: pass
    await m.reply(f"🦇 {mention(t.id,t.full_name)} забанен по всей сетке.")
@dp.message(Command("globalunban", "глоразбан"))
async def cmd_globalunban(m: types.Message):
    if m.from_user.id != OWNER_ID: return
    t = reply_target(m)
    if not t: return await m.reply("Ответом.")
    for cid in GRID | {m.chat.id}:
        try: await bot.unban_chat_member(cid, t.id, only_if_banned=True)
        except Exception: pass
    await m.reply(f"🐰 {mention(t.id,t.full_name)} разбанен по всей сетке.")

# ---------- Экономика / казино ----------
@dp.message(Command("balance", "баланс", "логсы"))
async def cmd_balance(m: types.Message):
    if m.chat.type == "private": return
    t = reply_target(m) or m.from_user; ensure_user(m.chat.id, t)
    bal = get_user(m.chat.id, t.id)[18]; me = t.id == m.from_user.id
    cur.execute("SELECT last_daily,last_work FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, t.id)); ld, lw = cur.fetchone(); now = time.time()
    txt = f"🦇 {'Баланс' if me else 'Баланс ' + name_of(m.chat.id, t.id)}: <b>{bal}</b> логсов. Место в топе богатых: №{rank_by(m.chat.id, t.id, 'balance')}."
    if me:
        dl = DAY - (now - (ld or 0)); wl = WORK_COOLDOWN_MIN * 60 - (now - (lw or 0))
        txt += f"\n🎁 Дейли: {'можно забрать' if dl <= 0 else 'через ' + fmt_dur(dl)} · 💼 Работа: {'можно' if wl <= 0 else 'через ' + fmt_dur(wl)}"
    await m.reply(txt)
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
    t = reply_target(m)
    if not t: return await m.reply("Ответом на сообщение игрока и суммой.")
    if t.id == m.from_user.id: return await m.reply("Себе — смысла нет.")
    try: amt = int(cmd.args or 0)
    except ValueError: return await m.reply("Сумма — числом.")
    if amt < 1: return await m.reply("Сумма больше нуля.")
    ensure_user(m.chat.id, m.from_user); ensure_user(m.chat.id, t)
    if get_user(m.chat.id, m.from_user.id)[18] < amt: return await m.reply("Недостаточно.")
    fee = amt // 20
    add_logs(m.chat.id, m.from_user.id, -amt); add_logs(m.chat.id, t.id, amt - fee)
    await m.reply(f"🪽 {mention(m.from_user.id,m.from_user.full_name)} перевёл {amt} логсов {mention(t.id,t.full_name)} (комиссия {fee}).")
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
# название: (эмодзи, мин, макс, шанс провала %, что случилось при провале)
JOBS = {
    "кофейня":          ("☕", 30, 60, 0,  ""),
    "такси":            ("🚕", 35, 75, 5,  "клиент сбежал, не заплатив"),
    "кулинария":        ("🍳", 35, 70, 5,  "пригорело всё, включая репутацию"),
    "образование":      ("📚", 40, 70, 0,  ""),
    "фотография":       ("📷", 40, 80, 10, "карта памяти сдохла"),
    "дизайн":           ("🎨", 45, 85, 10, "заказчик сказал «сделайте красиво» и исчез"),
    "журналистика":     ("📰", 45, 85, 10, "статью не взяли"),
    "музыка":           ("🎸", 40, 90, 15, "зал был пуст, гонорара нет"),
    "спорт":            ("🏋️", 50, 90, 10, "растяжение. Лечение за твой счёт"),
    "стриминг":         ("🎮", 20, 130, 25, "стрим на 0 зрителей"),
    "медицина":         ("💉", 60, 100, 5, "дежурство впустую"),
    "право":            ("⚖️", 60, 110, 10, "дело проиграно"),
    "программирование": ("💻", 60, 110, 10, "прод упал. Премии нет"),
    "наука":            ("🔬", 55, 105, 15, "эксперимент взорвался"),
    "бизнес":           ("📈", 40, 160, 30, "сделка сорвалась"),
    "космос":           ("🚀", 80, 150, 20, "запуск отложили"),
    "хакерство":        ("🕶", 70, 160, 35, "засекли. Штраф"),
    "криминал":         ("🔫", 80, 200, 45, "поймали. Штраф"),
    "логос-культ":      ("🦇", 30, 100, 10, "Логос не одобрил. Мне лень объяснять"),
    "мафия":            ("🎩", 90, 180, 35, "семья недовольна. Штраф"),
}
def find_job(q):
    q = (q or "").strip().lower().replace("ё", "е")
    if not q: return None
    for n in JOBS:
        if n.replace("ё", "е") == q: return n
    for n in JOBS:
        if n.replace("ё", "е").startswith(q): return n
    return None
@dp.message(Command("jobs", "работы", "профессии"))
async def cmd_jobs(m: types.Message):
    lines = [f"{e} <b>{n}</b> — {lo}–{hi} логсов" + (f" · риск {f}%" if f else "") for n, (e, lo, hi, f, _) in JOBS.items()]
    await m.reply("💼 <b>Работы Логоса</b> (раз в " + str(WORK_COOLDOWN_MIN) + " мин):\n" + "\n".join(lines) +
                  "\n\nУстроиться: «логос работа кофейня». Без названия — случайная. Чем больше платят, тем выше риск остаться ни с чем.")
@dp.message(F.text.regexp(r"(?i)^\s*(?:логос|лог)[\s,:;]+какие\s+(?:есть\s+)?(?:работы|профессии)"))
async def jobs_phrase(m: types.Message): await cmd_jobs(m)
@dp.message(Command("work", "работать", "работа"))
async def cmd_work(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return
    ensure_user(m.chat.id, m.from_user)
    arg = (cmd.args if cmd else "") or ""
    job = find_job(arg) if arg.strip() else random.choice(list(JOBS))
    if not job: return await m.reply("🦇 Такой работы нет. Список: «логос работы».")
    cur.execute("SELECT last_work FROM users WHERE chat_id=? AND user_id=?", (m.chat.id, m.from_user.id)); last = cur.fetchone()[0] or 0
    left = WORK_COOLDOWN_MIN * 60 - (time.time() - last)
    if left > 0: return await m.reply(f"🦇 Ты уже устал. Отдыхай ещё {fmt_dur(left)}.")
    e, lo, hi, fail, fail_text = JOBS[job]
    set_field(m.chat.id, m.from_user.id, "last_work", time.time())
    cur.execute("UPDATE users SET work_count=work_count+1 WHERE chat_id=? AND user_id=?", (m.chat.id, m.from_user.id)); conn.commit()
    if fail and random.random() * 100 < fail:
        bal = get_user(m.chat.id, m.from_user.id)[18]; fine = min(bal, lo // 2) if "Штраф" in fail_text else 0
        if fine: add_logs(m.chat.id, m.from_user.id, -fine)
        return await m.reply(f"{e} «{job}»: {fail_text}." + (f" −{fine} логсов." if fine else " Заработка нет.") + " Бывает.")
    earned = random.randint(lo, hi); add_logs(m.chat.id, m.from_user.id, earned)
    await m.reply(f"{e} Ты поработал в «{job}». Заработал {earned} логсов. Не благодари.")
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
@dp.message(Command("who", "кто"))
async def cmd_who(m: types.Message):
    if m.chat.type == "private": return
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
HELP_PLAYERS = (
    "🦇 <b>Логос. Команды. Читай. Мне лень повторять.</b>\n\n"
    "<b>Игрокам:</b>\n"
    "статы · топ · профиль · достижения · баланс · дейли · перевод [сумма] · анекдот · цитата · факт · статья [номер или слово] · гороскоп [знак] · погода [город]\n"
    "био · др · город · баннер · дети · усыновить · именинники\n"
    "+ник [текст] — ник в РП-действиях (без текста — сбросить)\n"
    "<b>Соролы</b> (до " + str(MAX_SOROLS) + "): предложить сорольство · разорвать сорольство · соролы\n"
    "<b>Браки</b> (один супруг): предложить брак · развод · браки\n"
    "отсрочка [дни] [причина] — отсрочка анкеты, напр. «логос взять отсрочку 5» (решает модер)\n"
    "сорол · заявка · жалоба · вопрос · репорт · шёпот [текст] (ответом)\n"
    "рпд [действие] — РП · рп_нет / рп_да\n"
    "няшка · кьют · секси — подкаты Логоса\n"
    "напомни [что] через [время]\n\n"
    "<b>💼 Работы:</b> «логос работы» — список, «логос работа [название]» — пойти работать (раз в " + str(WORK_COOLDOWN_MIN) + " мин)\n"
    "<b>🖼 Баннер профиля:</b> ответь на картинку командой «баннер» или пришли фото с подписью /баннер. «баннер снять» — убрать\n"
    "<b>🎂 ДР:</b> «др 05.03» или «др 5 марта 2001» — в день рождения Логос созовёт всех поздравить и подарит " + str(BDAY_GIFT) + " логсов\n"
    "<b>🏆 Топы:</b> «топ» (кнопки: посты · баланс · победы · мафия · виселица · крокодил · викторина · бункер), «топ баланс» и т.д."
)
HELP_GAMES = (
    "🎮 <b>Игры и казино</b>\n"
    "«логос игра» — список игр.\n"
    "🎭 <b>Мафия</b> (" + str(MAFIA_MIN) + "–" + str(MAFIA_MAX) + "): мафия создать · войти · выйти · старт · отмена · роли · статы\n"
    "☢️ <b>Бункер</b> (" + str(BUNKER_MIN) + "–" + str(BUNKER_MAX) + "): бункер создать · войти · старт · отмена · карта · правила\n"
    "🔤 <b>Виселица</b>: виселица · виселица стоп — буквы кнопками или текстом, слово целиком тоже можно\n"
    "🐊 <b>Крокодил</b>: крокодил · крокодил стоп — ведущий объясняет слово, остальные угадывают\n"
    "🧠 <b>Викторина</b>: викторина [раундов до " + str(QUIZ_ROUNDS_MAX) + "] · викторина стоп\n"
    "🎰 казино · слоты · рулетка · монетка · кости"
)
HELP_ADMINS = (
    "<b>Админам:</b>\n"
    "мут [срок] [причина] · размут · бан [срок] [причина] · разбан · кик · варн · унварн · история · наказания\n"
    "рест [дни] · унрест · анкета [ник] · заметка [текст] · список · админы · повысить 1/2/3 · понизить\n"
    f"чистка [итог|конец] · закрыть чистку · пост [N] (ответом — засчитать пост). Норма недели: {POST_NORM} поста (только вручную); чистка — вс 17:00 МСК\n"
    "наградить @игрок [награда] (или ответом) · +титул [текст] (в профиле) · +тег [текст] (тег в Телеграме и в топе; «+тег снять») · цитируй [текст]\n"
    "<b>Владельцу:</b> сетка [id...] · глобан · глоразбан\n\n"
    "<b>Обращение:</b> «логос …», «лог …», «! …» без слэша. Просто «Лог» — отзовусь.\n"
    "<b>Помощь:</b> /help · «логос хелп» · «хелп логос» · «логос помощь»\n"
    "<b>Срок:</b> 30м, 2ч, 7д, 1н, 1мес, навсегда.\n"
    "<b>Без срока:</b> мут 60м, варн 30д, бан навсегда.\n"
    f"{WARN_LIMIT} варна = авто-мут {WARN_LIMIT_MUTE_HOURS}ч."
)
@dp.message(Command("help", "помощь", "хелп"))
async def cmd_help(m: types.Message):
    for part in (HELP_PLAYERS, HELP_GAMES, HELP_ADMINS):     # три сообщения — лимит Телеграма 4096 символов
        await m.answer(part)
# «хелп логос», «помощь лог», «help логос» — порядок слов наоборот (прямой порядок ловит LogosPrefix)
@dp.message(F.text.regexp(r"(?i)^\s*(?:хелп|help|помощь|команды)[\s,:;!]+(?:логос|лог)(?![а-яёa-z0-9_])\s*[!?.]*\s*$"))
async def help_reversed(m: types.Message): await cmd_help(m)
@dp.message(F.text.regexp(r"(?i)^\s*(?:логос|лог)[\s,:;!]+(?:help|команды|что\s+умеешь)\s*[!?.]*\s*$"))
async def help_en(m: types.Message): await cmd_help(m)

# ---------- Добавление бота ----------
@dp.my_chat_member(ChatMemberUpdatedFilter(member_status_changed=IS_NOT_MEMBER >> (MEMBER | ADMINISTRATOR)))
async def bot_added(e: types.ChatMemberUpdated):
    if e.chat.type not in ("group", "supergroup"): return
    cur.execute("INSERT OR IGNORE INTO chats(chat_id) VALUES(?)", (e.chat.id,)); conn.commit()
    await bot.send_message(e.chat.id, "🦇 <b>С этого дня эта беседа моя.</b>\nОбращайся уважительно. Я Логос. Или не обращайся. Мне похуй.")

# ---------- Приветствие / созыв ----------
last_call = {}
async def summon(chat_id, text, exclude=()):
    cur.execute("SELECT user_id FROM users WHERE chat_id=? AND left_chat=0", (chat_id,))
    ids = {r[0] for r in cur.fetchall()}
    try:
        for a in await bot.get_chat_administrators(chat_id):
            if not a.user.is_bot: ids.add(a.user.id)
    except Exception: pass
    ids -= set(exclude); ids.discard(bot.id); ids = sorted(ids)
    hidden = lambda batch: "".join(f'<a href="tg://user?id={i}">\u200b</a>' for i in batch)
    batches = [ids[i:i+30] for i in range(0, len(ids), 30)] or [[]]
    for n, b in enumerate(batches):
        await bot.send_message(chat_id, (text if n == 0 else "🪽") + hidden(b))
        if n < len(batches) - 1: await asyncio.sleep(1.5)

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
    u = m.left_chat_member
    set_field(m.chat.id, u.id, "left_chat", 1)
    if u.is_bot: return
    ensure_user(m.chat.id, u); set_field(m.chat.id, u.id, "left_chat", 1)   # ensure_user сбрасывает флаг — ставим снова
    label = tag_of(m.chat.id, u.id) or u.full_name
    await m.answer(f"🦇 <b>{esc(label)}</b> покинул нас. Жаль, наверное?")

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
        if await busy_reply(m): return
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
    now = time.time(); g = {"ok": [], "posts": [], "new": [], "rest": []}
    cur.execute("SELECT user_id,tg_name,rp_nick,post_count,rest_until,joined FROM users WHERE chat_id=? AND left_chat=0", (chat_id,))
    for uid, name, nick, posts, rest, joined in cur.fetchall():
        if uid in admins: continue
        stat = f"{mention(uid, name, nick)} — {posts}/{POST_NORM} постов"
        if now - (joined or 0) < NEW_DAYS*DAY: g["new"].append(stat)
        elif rest > now: g["rest"].append(stat)
        elif posts >= POST_NORM: g["ok"].append(stat)
        else:
            # варн: набрал только часть постов (напр. 1/2)
            g["posts"].append(stat + (" ⚠️ варн" if posts > 0 else ""))
    return g

async def send_cleanup_report(chat_id, preview=False):
    admins = await admin_ids(chat_id) or {OWNER_ID}
    g = cleanup_groups(chat_id, admins)
    head = f"🧹 <b>Чистка. Итоги недели{' (предварительно)' if preview else ''}</b>\nНорма: {POST_NORM} поста (считаются вручную). Админы не учитываются."
    lines = []
    for title, key in (("✅ Набрали норму", "ok"), ("📝 Недобрали посты", "posts"), (f"🆕 Нью (в беседе до {NEW_DAYS} дн.)", "new"), ("🛌 В ресте", "rest")):
        lines.append(f"\n<b>{title} ({len(g[key])}):</b>")
        lines += ["• " + x for x in g[key]] or ["—"]
    lines.append("\n⚠️ — кандидаты на варн (набрана только часть постов). Варн выдаёт админ: «логос варн» ответом.\n"
                 "Засчитать забытый пост: «логос пост» ответом на игрока. Обновить итоги: «логос чистка итог». Закончить: «логос чистка конец».")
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

@dp.message(Command("addpost", "пост", "добавить_пост"))
async def cmd_addpost(m: types.Message, cmd: CommandObject):
    if m.chat.type == "private" or not await is_admin(m.chat.id, m.from_user.id): return
    t = reply_target(m)
    if not t: return await m.reply("Ответом на сообщение игрока. Можно с числом: «пост 2» или «пост -1».")
    n = 1
    if (cmd.args or "").strip():
        try: n = int(cmd.args.split()[0])
        except ValueError: return await m.reply("Число постов — цифрой.")
    if n == 0 or abs(n) > 10: return await m.reply("От -10 до 10, не ноль.")
    ensure_user(m.chat.id, t)
    cur.execute("UPDATE users SET post_count=MAX(0,post_count+?) WHERE chat_id=? AND user_id=?", (n, m.chat.id, t.id)); conn.commit()
    await m.reply(f"📝 {name_of(m.chat.id, t.id)}: {'пост засчитан' if n > 0 else 'пост снят'}. Теперь {get_user(m.chat.id, t.id)[7]}/{POST_NORM}.")

# ================== ИГРЫ: ВИСЕЛИЦА · КРОКОДИЛ · ВИКТОРИНА · БУНКЕР ==================
# В чате одновременно идёт только одна игра (мафия / бункер / виселица / крокодил / викторина).
GAME_STATE = {}          # chat_id -> виселица / крокодил / викторина
BUNKER_STATE = {}        # chat_id -> бункер
GAME_TASKS = set()       # чтобы фоновые задачи не собрал GC
GAME_TITLES = {"hangman": "виселица", "croc": "крокодил", "quiz": "викторина", "bunker": "бункер", "mafia": "мафия"}
GAME_MENU = (
    "🎮 <b>Игры Логоса</b>\n\n"
    "🎭 <b>Мафия</b> — «логос мафия создать»\n"
    "☢️ <b>Бункер</b> — «логос бункер создать» (правила: «бункер правила»)\n"
    "🔤 <b>Виселица</b> — «логос виселица»\n"
    "🐊 <b>Крокодил</b> — «логос крокодил»\n"
    "🧠 <b>Викторина</b> — «логос викторина 5»\n"
    "🎰 Казино — «логос казино»\n\n"
    "За победы и угаданное капают логсы, а статы видно в «логос топ» и «логос статы».")

def spawn(coro):
    t = asyncio.create_task(coro); GAME_TASKS.add(t); t.add_done_callback(GAME_TASKS.discard); return t
def norm(t): return (t or "").strip().lower().replace("ё", "е")
def touch(m):
    """Игровые хендлеры стоят раньше track — отмечаем активность сами, чтобы игрока не кикнуло за неактив."""
    if m.from_user: cur.execute("UPDATE users SET last_active=? WHERE chat_id=? AND user_id=?", (time.time(), m.chat.id, m.from_user.id)); conn.commit()
def pay(chat_id, user, amt): ensure_user(chat_id, user); add_logs(chat_id, user.id, amt)
def get_game(chat_id, kind):
    g = GAME_STATE.get(chat_id)
    if not g or g["type"] != kind: return None
    if kind == "hangman" and time.time() - g["started"] > HANG_EXPIRE_MIN * 60:   # забытая виселица протухает сама
        GAME_STATE.pop(chat_id, None); return None
    return g
def active_game(chat_id):
    g = GAME_STATE.get(chat_id)
    if g and get_game(chat_id, g["type"]): return g["type"]
    if chat_id in BUNKER_STATE: return "bunker"
    if mafia_get(chat_id): return "mafia"
    return None
async def busy_reply(m):
    a = active_game(m.chat.id)
    if a: await m.reply(f"🦇 В чате уже идёт игра: <b>{GAME_TITLES[a]}</b>. Дождитесь конца или остановите её («{GAME_TITLES[a]} стоп»)."); return True
    return False
async def can_stop(m, host_id): return m.from_user.id == host_id or await is_admin(m.chat.id, m.from_user.id)

@dp.message(Command("game", "игра", "игры"))
async def cmd_game(m: types.Message): await m.reply(GAME_MENU)

# ---------------------------------------------------------------- ВИСЕЛИЦА
HANG_WORDS = {
    "🐾 Животные": "крокодил динозавр жираф пингвин бегемот носорог хамелеон попугай черепаха скорпион леопард кенгуру тираннозавр стегозавр мамонт страус дельфин осьминог верблюд фламинго".split(),
    "🍎 Еда": "бутерброд картошка шоколад мороженое пельмени огурец апельсин сметана макароны баранка чебурек шашлык пирожное арбуз мармелад солянка".split(),
    "🌍 Места": "москва париж токио австралия швейцария исландия египет камчатка байкал лондон мадрид стамбул антарктида эверест сахара".split(),
    "💻 Техника": "компьютер клавиатура телефон интернет программа монитор наушники процессор роутер телеграм алгоритм пароль браузер видеокарта".split(),
    "⚔️ Фэнтези": "бессмертие приключение подземелье заклинание чародей рыцарь дракон сокровище пророчество гладиатор алхимик вампир оборотень призрак".split(),
    "🌌 Природа": "галактика вулкан ураган радуга метеорит комета океан водопад пустыня созвездие землетрясение айсберг джунгли".split(),
}
RU_LETTERS = "абвгдежзийклмнопрстуфхцчшщъыьэюя"
def gallows(n):
    head = "X" if n >= 7 else ("O" if n >= 1 else " ")
    la, bd, ra = ("/" if n >= 3 else " "), ("|" if n >= 2 else " "), ("\\" if n >= 4 else " ")
    ll, rl = ("/" if n >= 5 else " "), ("\\" if n >= 6 else " ")
    return f"  +---+\n  |   |\n  |   {head}\n  |  {la}{bd}{ra}\n  |  {ll} {rl}\n  |\n========="
def hg_render(g, result=""):
    word = g["word"]; show = " ".join((ch.upper() if (ch in g["guessed"] or g["over"]) else "_") for ch in word)
    wrong = ", ".join(c.upper() for c in sorted(g["wrong"])) or "—"
    return (f"🔤 <b>Виселица</b> · {g['cat']}\n<pre>{gallows(g['mistakes'])}</pre>\n<code>{show}</code>\n"
            f"Ошибки ({g['mistakes']}/{HANG_LIVES}): {wrong}\nБукв в слове: {len(word)}\n"
            + (result or "<i>Жми буквы или пиши букву / слово целиком в чат.</i>"))
def hg_kb(g):
    kb = InlineKeyboardBuilder()
    for ch in RU_LETTERS:
        if ch not in g["guessed"] and ch not in g["wrong"]: kb.button(text=ch.upper(), callback_data=f"hg:{ch}")
    kb.adjust(8); return kb.as_markup()
async def hg_refresh(g, result=""):
    over = GAME_STATE.get(g["chat_id"]) is not g
    try: await bot.edit_message_text(hg_render(g, result), chat_id=g["chat_id"], message_id=g["msg_id"], reply_markup=None if over else hg_kb(g))
    except Exception: pass
async def hg_finish(g, winner):
    cid = g["chat_id"]
    if GAME_STATE.get(cid) is g: GAME_STATE.pop(cid, None)
    g["over"] = True
    for uid in g["players"]: game_stat_add(cid, uid, "hangman", bool(winner) and uid == winner.id)
    if winner:
        pay(cid, winner, HANG_REWARD_WIN)
        res = f"🏆 {mention(winner.id, winner.full_name)} угадал слово <b>«{g['word'].upper()}»</b>! +{HANG_REWARD_WIN} логсов."
    else:
        res = f"☠️ Повесили. Слово было <b>«{g['word'].upper()}»</b>. Ну что вы, как дети."
    await hg_refresh(g, res)
    await bot.send_message(cid, res)
async def hg_apply(g, user, guess):
    """Возвращает короткий текст-реакцию или None, если сообщение не похоже на попытку."""
    cid, word, guess = g["chat_id"], g["word"], norm(guess)
    if len(guess) == 1 and guess not in RU_LETTERS: return None
    if len(guess) > 1 and len(guess) != len(word): return None
    ensure_user(cid, user); g["players"][user.id] = user.full_name
    if len(guess) == 1:
        if guess in g["guessed"] or guess in g["wrong"]: return "Эту букву уже называли."
        if guess in word:
            g["guessed"].add(guess); pay(cid, user, HANG_REWARD_LETTER)
            note = f"✅ Есть «{guess.upper()}»! +{HANG_REWARD_LETTER}"
            if all(ch in g["guessed"] for ch in word): await hg_finish(g, user)
            return note
        g["wrong"].add(guess); g["mistakes"] += 1; note = f"❌ Нет буквы «{guess.upper()}»."
    else:
        if guess == word: g["guessed"] |= set(word); await hg_finish(g, user); return "🎯 Слово угадано!"
        g["mistakes"] += 1; note = f"❌ Слово не «{guess.upper()}»."
    if g["mistakes"] >= HANG_LIVES: await hg_finish(g, None)
    return note

@dp.message(Command("hangman", "виселица"))
async def cmd_hangman(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return await m.reply("Виселица — только в групповых чатах.")
    arg = ((cmd.args if cmd else "") or "").strip().lower(); g = get_game(m.chat.id, "hangman")
    if arg in ("стоп", "отмена", "stop"):
        if not g: return await m.reply("Виселицы нет.")
        if not await can_stop(m, g["host"]): return await m.reply("Остановить может запустивший или админ.")
        GAME_STATE.pop(m.chat.id, None); g["over"] = True; await hg_refresh(g)
        return await m.reply(f"🔤 Остановлено. Слово было «{g['word'].upper()}».")
    if g: return await m.reply("🔤 Виселица уже идёт — смотри сообщение с доской выше.")
    if await busy_reply(m): return
    ensure_user(m.chat.id, m.from_user); cat = random.choice(list(HANG_WORDS))
    g = {"type": "hangman", "chat_id": m.chat.id, "host": m.from_user.id, "word": random.choice(HANG_WORDS[cat]), "cat": cat,
         "guessed": set(), "wrong": set(), "mistakes": 0, "players": {}, "started": time.time(), "over": False, "msg_id": 0}
    GAME_STATE[m.chat.id] = g
    g["msg_id"] = (await m.answer(hg_render(g), reply_markup=hg_kb(g))).message_id

@dp.callback_query(F.data.startswith("hg:"))
async def hg_cb(c: types.CallbackQuery):
    g = get_game(c.message.chat.id, "hangman")
    if not g or g["msg_id"] != c.message.message_id: return await c.answer("Эта игра уже закончена.")
    note = await hg_apply(g, c.from_user, c.data[3:])
    await c.answer(note or ""); await hg_refresh(g)

def hg_guess_filter(m: types.Message):
    if not m.text or not m.from_user or m.from_user.is_bot: return False
    g = get_game(m.chat.id, "hangman")
    if not g: return False
    t = norm(m.text)
    return bool(re.fullmatch(r"[а-я]+", t)) and (len(t) == 1 or len(t) == len(g["word"]))
@dp.message(F.chat.type.in_({"group", "supergroup"}), hg_guess_filter)
async def hg_text_guess(m: types.Message):
    g = get_game(m.chat.id, "hangman")
    if not g: return
    touch(m); note = await hg_apply(g, m.from_user, m.text)
    if note: await m.reply(note)
    await hg_refresh(g)

# ---------------------------------------------------------------- КРОКОДИЛ
CROC_WORDS = """велосипед холодильник пылесос зонтик будильник самолёт паук робот вампир русалка кактус футбол балерина гитара мороженое банан пингвин
космонавт ниндзя пират привидение снеговик фотоаппарат телескоп вулкан динозавр рыбалка парашют скакалка утюг чайник шахматы карусель жираф медведь водолаз
фокусник дирижёр лыжник боксёр экскаватор светофор маяк корабль подушка очки ножницы расчёска зубная_щётка телевизор микрофон барабан скрипка
стриптиз_нет цирк клоун акробат садовник повар пожарный доктор полицейский учитель тракторист ковёр ёлка подарок фейерверк радуга молния гроза""".split()
CROC_WORDS = [w.replace("_", " ") for w in CROC_WORDS if "нет" not in w]
def croc_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="👀 Слово", callback_data="cr:see"); kb.button(text="🔄 Другое слово", callback_data="cr:new"); kb.button(text="🏳 Сдаюсь", callback_data="cr:giveup")
    kb.adjust(2, 1); return kb.as_markup()
def croc_match(word, text):
    w = norm(word)
    for tok in re.findall(r"[а-я0-9]+", norm(text)):
        if tok == w or (len(w) >= 5 and " " not in w and tok.startswith(w[:-1]) and abs(len(tok) - len(w)) <= 2): return True
    return " " in w and w in norm(text)
def croc_close(g):
    if GAME_STATE.get(g["chat_id"]) is g: GAME_STATE.pop(g["chat_id"], None)
    t = g.get("task")
    if t and t is not asyncio.current_task(): t.cancel()
async def croc_timer(g):
    try: await asyncio.sleep(CROC_SEC)
    except asyncio.CancelledError: return
    if GAME_STATE.get(g["chat_id"]) is g:
        croc_close(g); game_stat_add(g["chat_id"], g["host"], "croc", False)
        await bot.send_message(g["chat_id"], f"⏰ Время вышло. Слово было «<b>{esc(g['word'])}</b>». Никто не угадал.")
async def croc_begin(chat_id, host):
    ensure_user(chat_id, host)
    g = {"type": "croc", "chat_id": chat_id, "host": host.id, "host_name": host.full_name, "word": random.choice(CROC_WORDS), "rerolls": 0, "started": time.time()}
    GAME_STATE[chat_id] = g
    await bot.send_message(chat_id,
        f"🐊 <b>Крокодил!</b>\nВедущий: {mention(host.id, host.full_name)}\n\n"
        f"Ведущий жмёт «👀 Слово» (покажет только ему) и объясняет — жестами, описанием, как угодно, но <b>нельзя называть само слово</b>.\n"
        f"Остальные пишут догадки прямо в чат. Время: {CROC_SEC} сек.", reply_markup=croc_kb())
    g["task"] = spawn(croc_timer(g))
@dp.message(Command("crocodile", "крокодил"))
async def cmd_crocodile(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return await m.reply("Крокодил — только в групповых чатах.")
    arg = ((cmd.args if cmd else "") or "").strip().lower(); g = get_game(m.chat.id, "croc")
    if arg in ("стоп", "отмена", "stop"):
        if not g: return await m.reply("Крокодила нет.")
        if not await can_stop(m, g["host"]): return await m.reply("Остановить может ведущий или админ.")
        croc_close(g); return await m.reply(f"🐊 Остановлено. Слово было «{esc(g['word'])}».")
    if g: return await m.reply("🐊 Крокодил уже идёт — смотри сообщение выше.")
    if await busy_reply(m): return
    await croc_begin(m.chat.id, m.from_user)

@dp.callback_query(F.data.startswith("cr:"))
async def cr_cb(c: types.CallbackQuery):
    parts = c.data.split(":"); act = parts[1]; cid = c.message.chat.id
    if act == "next":                                                  # победитель хочет вести следующий раунд
        if c.from_user.id != int(parts[2]): return await c.answer("Эта кнопка не для тебя.", show_alert=True)
        if active_game(cid): return await c.answer("В чате уже идёт игра.", show_alert=True)
        try: await c.message.edit_reply_markup(reply_markup=None)
        except Exception: pass
        await c.answer(); return await croc_begin(cid, c.from_user)
    g = get_game(cid, "croc")
    if not g: return await c.answer("Игра закончена.")
    if c.from_user.id != g["host"]: return await c.answer("Ты не ведущий.", show_alert=True)
    if act == "see": return await c.answer(f"Твоё слово: {g['word'].upper()}", show_alert=True)
    if act == "new":
        if g["rerolls"] >= CROC_REROLLS: return await c.answer(f"Менять слово можно только {CROC_REROLLS} раза.", show_alert=True)
        g["rerolls"] += 1; g["word"] = random.choice([w for w in CROC_WORDS if w != g["word"]])
        return await c.answer(f"Новое слово: {g['word'].upper()}", show_alert=True)
    if act == "giveup":
        croc_close(g); game_stat_add(cid, g["host"], "croc", False)
        await c.answer(); await bot.send_message(cid, f"🏳 Ведущий сдался. Слово было «<b>{esc(g['word'])}</b>».")

def croc_filter(m: types.Message):
    if not m.text or not m.from_user or m.from_user.is_bot: return False
    g = get_game(m.chat.id, "croc")
    return bool(g and not m.text.startswith("/") and croc_match(g["word"], m.text))
@dp.message(F.chat.type.in_({"group", "supergroup"}), croc_filter)
async def croc_guess(m: types.Message):
    g = get_game(m.chat.id, "croc"); cid = m.chat.id
    if not g: return
    touch(m)
    if m.from_user.id == g["host"]:                                    # ведущий проболтался
        croc_close(g); game_stat_add(cid, g["host"], "croc", False)
        return await m.reply(f"🙊 Ведущий назвал слово «<b>{esc(g['word'])}</b>»! Раунд сгорел. Позор.")
    croc_close(g); ensure_user(cid, m.from_user)
    game_stat_add(cid, m.from_user.id, "croc", True); game_stat_add(cid, g["host"], "croc", True)
    add_logs(cid, m.from_user.id, CROC_REWARD); add_logs(cid, g["host"], CROC_HOST_REWARD)
    kb = InlineKeyboardBuilder(); kb.button(text="🎤 Хочу вести", callback_data=f"cr:next:{m.from_user.id}")
    await m.reply(f"🎉 {mention(m.from_user.id, m.from_user.full_name)} угадал: <b>{esc(g['word'])}</b>! +{CROC_REWARD} логсов.\n"
                  f"Ведущему {esc(g['host_name'])} +{CROC_HOST_REWARD} за актёрство.\nХочешь вести следующий раунд?", reply_markup=kb.as_markup())

# ---------------------------------------------------------------- ВИКТОРИНА
# (вопрос, верный ответ, неверные...) — варианты перемешиваются при показе
QUIZ_BANK = [
 ("Столица Австралии?", "Канберра", "Сидней", "Мельбурн", "Перт"),
 ("Сколько планет в Солнечной системе?", "8", "7", "9", "10"),
 ("Самая большая планета Солнечной системы?", "Юпитер", "Сатурн", "Нептун", "Земля"),
 ("Самая маленькая планета Солнечной системы?", "Меркурий", "Марс", "Венера", "Плутон"),
 ("Какая планета известна своими кольцами?", "Сатурн", "Марс", "Венера", "Меркурий"),
 ("Химический символ золота?", "Au", "Ag", "Go", "Fe"),
 ("Формула воды?", "H2O", "CO2", "O2", "NaCl"),
 ("Какой металл жидкий при комнатной температуре?", "Ртуть", "Свинец", "Олово", "Цинк"),
 ("Какой газ преобладает в атмосфере Земли?", "Азот", "Кислород", "Углекислый газ", "Водород"),
 ("Из чего в основном состоит Солнце?", "Водород", "Кислород", "Железо", "Азот"),
 ("Что измеряют в амперах?", "Силу тока", "Напряжение", "Мощность", "Сопротивление"),
 ("Сколько хромосом у человека?", "46", "23", "48", "44"),
 ("Сколько костей в теле взрослого человека?", "206", "186", "250", "300"),
 ("Самое большое животное на Земле?", "Синий кит", "Слон", "Белая акула", "Жираф"),
 ("Самое быстрое животное на суше?", "Гепард", "Лев", "Антилопа", "Лошадь"),
 ("Самая крупная нелетающая птица?", "Страус", "Пингвин", "Эму", "Киви"),
 ("Как называется наука о насекомых?", "Энтомология", "Орнитология", "Ихтиология", "Герпетология"),
 ("Что в переводе с греческого означает слово «динозавр»?", "Ужасный ящер", "Древний зверь", "Большая птица", "Каменный дракон"),
 ("В какую эру жили динозавры?", "Мезозой", "Палеозой", "Кайнозой", "Архей"),
 ("Какой динозавр известен тремя рогами на морде?", "Трицератопс", "Стегозавр", "Диплодок", "Велоцираптор"),
 ("Кто из динозавров носил спинные пластины и шипы на хвосте?", "Стегозавр", "Тираннозавр", "Брахиозавр", "Спинозавр"),
 ("Кто ближайшие ныне живущие родственники динозавров?", "Птицы", "Крокодилы", "Ящерицы", "Черепахи"),
 ("Какой язык программирования назван в честь комик-группы?", "Python", "Java", "Ruby", "Swift"),
 ("Основатель Microsoft?", "Билл Гейтс", "Стив Джобс", "Илон Маск", "Марк Цукерберг"),
 ("Автор «Мастера и Маргариты»?", "Булгаков", "Достоевский", "Чехов", "Гоголь"),
 ("Автор «Преступления и наказания»?", "Достоевский", "Толстой", "Тургенев", "Лермонтов"),
 ("Автор «Войны и мира»?", "Толстой", "Пушкин", "Чехов", "Горький"),
 ("Автор «Евгения Онегина»?", "Пушкин", "Лермонтов", "Некрасов", "Тютчев"),
 ("Автор «Тихого Дона»?", "Шолохов", "Паустовский", "Бунин", "Платонов"),
 ("Автор книг о Гарри Поттере?", "Дж. К. Роулинг", "Дж. Р. Р. Толкин", "Стивен Кинг", "Нил Гейман"),
 ("Кто написал картину «Мона Лиза»?", "Леонардо да Винчи", "Рафаэль", "Микеланджело", "Ван Гог"),
 ("В каком году Гагарин полетел в космос?", "1961", "1957", "1969", "1965"),
 ("В каком году началась Вторая мировая война?", "1939", "1941", "1914", "1936"),
 ("Сколько лет длилась Столетняя война?", "116", "100", "99", "121"),
 ("Первый президент США?", "Джордж Вашингтон", "Авраам Линкольн", "Томас Джефферсон", "Бенджамин Франклин"),
 ("Какая страна подарила США Статую Свободы?", "Франция", "Англия", "Италия", "Испания"),
 ("Какой город был столицей России до 1918 года?", "Санкт-Петербург", "Москва", "Киев", "Нижний Новгород"),
 ("Столица Канады?", "Оттава", "Торонто", "Ванкувер", "Монреаль"),
 ("Столица Турции?", "Анкара", "Стамбул", "Измир", "Анталья"),
 ("Столица Италии?", "Рим", "Милан", "Венеция", "Неаполь"),
 ("Какая гора самая высокая в мире?", "Эверест", "Эльбрус", "Килиманджаро", "Монблан"),
 ("Какой океан самый большой?", "Тихий", "Атлантический", "Индийский", "Северный Ледовитый"),
 ("Самая глубокая впадина Мирового океана?", "Марианская", "Пуэрто-Рико", "Зондская", "Филиппинская"),
 ("Самая длинная река Европы?", "Волга", "Дунай", "Рейн", "Днепр"),
 ("Самый большой материк?", "Евразия", "Африка", "Северная Америка", "Антарктида"),
 ("Какая валюта в Японии?", "Иена", "Юань", "Вона", "Рупия"),
 ("Какого цвета «чёрный ящик» самолёта?", "Оранжевого", "Чёрного", "Красного", "Белого"),
 ("Сколько клеток на шахматной доске?", "64", "36", "81", "100"),
 ("Сколько струн у классической гитары?", "6", "4", "5", "7"),
 ("Сколько секунд в часе?", "3600", "360", "6000", "1800"),
 ("Сколько игроков одной команды на поле в футболе (с вратарём)?", "11", "10", "9", "12"),
 ("Основатель психоанализа?", "Зигмунд Фрейд", "Карл Юнг", "Иван Павлов", "Эрик Берн"),
 ("Что в переводе с греческого означает слово «логос»?", "Слово, смысл", "Тень", "Камень", "Дом"),
]
def quiz_kb(opts):
    kb = InlineKeyboardBuilder()
    for i, o in enumerate(opts): kb.button(text=o[:40], callback_data=f"qz:{i}")
    kb.adjust(2); return kb.as_markup()
async def quiz_loop(g):
    cid = g["chat_id"]
    try:
        qs = random.sample(QUIZ_BANK, min(g["rounds"], len(QUIZ_BANK)))
        for n, (q, right, *wrong) in enumerate(qs, 1):
            opts = [right] + list(wrong); random.shuffle(opts)
            cu = g["cur"] = {"opts": opts, "correct": opts.index(right), "blocked": set(), "ev": asyncio.Event(), "winner": None, "closed": False}
            msg = await bot.send_message(cid, f"🧠 <b>Вопрос {n}/{len(qs)}</b>\n\n{esc(q)}\n\nПервый верный ответ забирает очко. Ошибся — выбываешь из раунда. ({QUIZ_SEC} сек)", reply_markup=quiz_kb(opts))
            try: await asyncio.wait_for(cu["ev"].wait(), QUIZ_SEC)
            except asyncio.TimeoutError: pass
            cu["closed"] = True
            try: await msg.edit_reply_markup(reply_markup=None)
            except Exception: pass
            w = cu["winner"]
            if w:
                g["scores"][w.id][1] += 1
                await bot.send_message(cid, f"✅ {mention(w.id, w.full_name)} — верно: <b>{esc(right)}</b>! (+1 очко)")
            else:
                await bot.send_message(cid, f"⏰ Никто не ответил. Правильно: <b>{esc(right)}</b>.")
            await asyncio.sleep(2.5)
        await quiz_finish(g)
    except asyncio.CancelledError: raise
    except Exception as e:
        print(f"Викторина {cid}: {e!r}")
        try: await bot.send_message(cid, "🧠 Викторина прервана из-за ошибки.")
        except Exception: pass
    finally:
        if GAME_STATE.get(cid) is g: GAME_STATE.pop(cid, None)
async def quiz_finish(g):
    cid = g["chat_id"]; board = sorted(g["scores"].items(), key=lambda kv: -kv[1][1])
    best = board[0][1][1] if board else 0
    lines = ["🏁 <b>Викторина окончена!</b>\n"]; medals = ["🥇", "🥈", "🥉"]
    for i, (uid, (name, pts)) in enumerate(board):
        reward = pts * QUIZ_REWARD
        if reward: add_logs(cid, uid, reward)
        game_stat_add(cid, uid, "quiz", best > 0 and pts == best)
        lines.append(f"{medals[i] if i < 3 else str(i+1)+'.'} {mention(uid, name)} — {pts} оч." + (f" (+{reward} логсов)" if reward else ""))
    if not board: lines.append("Никто не играл. Скучные вы.")
    await bot.send_message(cid, "\n".join(lines))
@dp.message(Command("quiz", "викторина"))
async def cmd_quiz(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return await m.reply("Викторина — только в групповых чатах.")
    arg = ((cmd.args if cmd else "") or "").strip().lower(); g = get_game(m.chat.id, "quiz")
    if arg in ("стоп", "отмена", "stop"):
        if not g: return await m.reply("Викторины нет.")
        if not await can_stop(m, g["host"]): return await m.reply("Остановить может запустивший или админ.")
        if g.get("task"): g["task"].cancel()
        GAME_STATE.pop(m.chat.id, None); return await m.reply("🧠 Викторина остановлена. Очки сгорели.")
    if g: return await m.reply("🧠 Викторина уже идёт.")
    if await busy_reply(m): return
    rounds = int(arg) if arg.isdigit() else QUIZ_ROUNDS_DEFAULT
    rounds = max(1, min(rounds, QUIZ_ROUNDS_MAX)); ensure_user(m.chat.id, m.from_user)
    g = {"type": "quiz", "chat_id": m.chat.id, "host": m.from_user.id, "rounds": rounds, "scores": {}, "cur": None, "started": time.time()}
    GAME_STATE[m.chat.id] = g
    await m.reply(f"🧠 <b>Викторина!</b> Вопросов: {rounds}. На каждый — {QUIZ_SEC} сек. Очко = {QUIZ_REWARD} логсов. Поехали.")
    g["task"] = spawn(quiz_loop(g))
@dp.callback_query(F.data.startswith("qz:"))
async def quiz_cb(c: types.CallbackQuery):
    g = get_game(c.message.chat.id, "quiz"); cu = g and g["cur"]
    if not cu or cu["closed"]: return await c.answer("Раунд уже закончился.")
    u = c.from_user
    if u.id in cu["blocked"]: return await c.answer("Ты уже ответил в этом раунде.")
    ensure_user(c.message.chat.id, u); g["scores"].setdefault(u.id, [u.full_name, 0])
    if int(c.data[3:]) == cu["correct"]:
        cu["winner"] = u; cu["closed"] = True; cu["ev"].set(); return await c.answer("✅ Верно!")
    cu["blocked"].add(u.id); await c.answer("❌ Мимо. Ждёшь следующий вопрос.")

# ---------------------------------------------------------------- БУНКЕР
BK_CATS = [("prof", "💼 Профессия"), ("bio", "🧬 Биология"), ("health", "❤️ Здоровье"), ("hobby", "🎯 Хобби"),
           ("bag", "🎒 Багаж"), ("phobia", "😱 Фобия"), ("trait", "🎭 Характер"), ("fact", "📌 Факт")]
BK_LABEL = dict(BK_CATS)
BK_CATASTROPHES = [
 ("☄️ Падение астероида", "Поверхность покрыта пылью и огнём. Выходить наружу нельзя минимум несколько лет."),
 ("☢️ Ядерная война", "Радиация снаружи убивает за часы. Бункер — единственное безопасное место."),
 ("🧟 Вирус-зомби", "Снаружи орды заражённых. Бункер герметичен, но припасов мало."),
 ("🌊 Мировой потоп", "Суша под водой. Бункер на холме — последний сухой остров."),
 ("🧊 Ядерная зима", "Вечная мерзлота и тьма. Нужны тепло, еда и люди, которые не сойдут с ума."),
 ("🤖 Восстание машин", "Роботы выкашивают людей. В бункере нет электроники, зато есть шанс."),
 ("🌋 Супервулкан", "Пепел закрыл солнце. Урожаев не будет много лет."),
 ("👽 Вторжение пришельцев", "Они охотятся за тёплыми. Бункер экранирован, но места немного."),
]
BK_PROF = ["Врач-хирург", "Повар", "Инженер-строитель", "Учитель", "Программист", "Фермер", "Электрик", "Полицейский", "Психолог", "Биолог", "Военный",
           "Журналист", "Юрист", "Сантехник", "Музыкант", "Блогер", "Астроном", "Священник", "Фармацевт", "Механик", "Пекарь", "Эколог", "Таксист", "Актёр"]
BK_HEALTH = ["Абсолютно здоров", "Астма", "Диабет", "Отличная иммунная система", "Слабое зрение", "Хромота", "Аллергия на пыль", "Больное сердце",
             "Железное здоровье", "Бессонница", "Бесплодие", "Гипертония", "Здоров, но курит", "Мигрени", "Скоро проявится хроническая болезнь"]
BK_HOBBY = ["Рыбалка", "Шахматы", "Готовка", "Вязание", "Стрельба", "Садоводство", "Игра на гитаре", "Йога", "Радиолюбительство", "Выживание в лесу",
            "Рисование", "Альпинизм", "Коллекционирование монет", "Танцы", "Покер", "Столярное дело"]
BK_BAG = ["Аптечка", "Набор семян", "Ружьё с патронами", "Гитара", "Ящик консервов", "Книга «Как выжить»", "Радиоприёмник", "Генератор",
          "Фильтр для воды", "Набор инструментов", "Тёплый спальник", "Колода карт", "Ящик водки", "Кошка в переноске", "Ноутбук без зарядки", "Рация"]
BK_PHOBIA = ["Клаустрофобия", "Боязнь темноты", "Боязнь крови", "Боязнь замкнутых людей", "Боязнь микробов", "Боязнь тишины", "Боязнь собак",
             "Боязнь огня", "Боязнь высоты", "Боязнь толпы", "Боязнь пауков", "Фобий нет"]
BK_TRAIT = ["Лидер", "Паникёр", "Добряк", "Эгоист", "Хладнокровный", "Болтун", "Скрытный", "Конфликтный", "Оптимист", "Пессимист", "Хитрец", "Трудяга", "Ленивец"]
BK_FACT = ["Умеет принимать роды", "Сидел в тюрьме", "Знает три языка", "Был в армии", "Скрывает от всех, что он агент", "Умеет чинить что угодно",
           "Не любит людей", "Любимец детей", "Имеет детей, оставшихся снаружи", "Выиграл в лотерею, но это уже неважно", "Верит в теории заговора", "Ему снятся вещие сны"]
def years_word(n): return f"{n} год" if n % 10 == 1 and n % 100 != 11 else (f"{n} года" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else f"{n} лет")
def bk_deal(n):
    """Карты для n игроков: в каждой категории значения не повторяются."""
    pick = lambda pool: random.sample(pool, n)
    cols = {"prof": pick(BK_PROF), "health": pick(BK_HEALTH), "hobby": pick(BK_HOBBY), "bag": pick(BK_BAG),
            "phobia": pick(BK_PHOBIA), "trait": pick(BK_TRAIT), "fact": pick(BK_FACT)}
    cards = []
    for i in range(n):
        c = {k: v[i] for k, v in cols.items()}
        c["bio"] = f"{random.choice(['Мужчина', 'Женщина'])}, {years_word(random.randint(18, 75))}"; cards.append(c)
    return cards
def bk_get(chat_id): return BUNKER_STATE.get(chat_id)
def bk_player(g, uid): return next((p for p in g["players"] if p["user_id"] == uid), None)
def bk_alive(g): return [p for p in g["players"] if p["alive"]]
def bk_card_text(p, reveal_all=False):
    lines = [f"{label}: {esc(p['card'][k])}" + (" 👁" if k in p["opened"] and not reveal_all else "") for k, label in BK_CATS]
    return "\n".join(lines)
def bk_open_lines(p):
    return "\n".join(f"  {label}: {esc(p['card'][k])}" for k, label in BK_CATS if k in p["opened"]) or "  — ничего не открыто"
def bk_kb_lobby():
    kb = InlineKeyboardBuilder(); kb.button(text="🟢 Войти", callback_data="bk:join"); kb.button(text="🔴 Выйти", callback_data="bk:leave"); kb.button(text="▶️ Старт", callback_data="bk:start")
    kb.adjust(2, 1); return kb.as_markup()
def bk_lobby_text(g):
    return f"☢️ <b>Лобби бункера</b>\nИгроков: {len(g['players'])}/{BUNKER_MAX} (мин. {BUNKER_MIN})\n\n" + ("\n".join(f"• {esc(p['username'])}" for p in g["players"]) or "—")
def bk_join(g, user):
    if bk_player(g, user.id): return "Ты уже в игре."
    if len(g["players"]) >= BUNKER_MAX: return "Мест нет."
    ensure_user(g["chat_id"], user)
    g["players"].append({"user_id": user.id, "username": user.full_name, "card": {}, "opened": set(), "alive": True, "round_open": False}); return None
BK_RULES = (
    "☢️ <b>Бункер — правила</b>\n\n"
    f"Случилась катастрофа. В бункере мест вдвое меньше, чем людей. Каждому раздаётся секретная карта: профессия, биология, здоровье, хобби, багаж, фобия, характер, факт (карта приходит в ЛС).\n\n"
    f"<b>Раунд:</b>\n1. Каждый открывает одну характеристику кнопкой (в 1-м раунде — только профессию). {BUNKER_OPEN_SEC} сек.\n"
    f"2. Обсуждение — {BUNKER_DISCUSS_SEC} сек: убеждайте, что вы полезнее остальных (или врите).\n"
    f"3. Голосование — {BUNKER_VOTE_SEC} сек: кого выгнать. При ничьей выбывает случайный из лидеров.\n\n"
    "Так до тех пор, пока не останется ровно столько людей, сколько мест. Выжившие побеждают.\n"
    f"Игроков: {BUNKER_MIN}–{BUNKER_MAX}. Команды: бункер создать · войти · выйти · старт · карта · отмена")
@dp.message(Command("bunker", "бункер"))
async def cmd_bunker(m: types.Message, cmd: CommandObject = None):
    if m.chat.type == "private": return await m.reply("Бункер — только в групповых чатах.")
    args = ((cmd.args if cmd else "") or "").strip().lower(); g = bk_get(m.chat.id)
    if args in ("правила", "rules", "help"): return await m.reply(BK_RULES)
    if args in ("создать", "create", "new"):
        if g: return await m.reply("☢️ Игра уже есть. «бункер отмена» — сбросить.")
        if await busy_reply(m): return
        g = BUNKER_STATE[m.chat.id] = {"chat_id": m.chat.id, "host_id": m.from_user.id, "phase": "lobby", "players": [], "round": 0, "votes": {}, "ev": None, "task": None, "places": 0}
        bk_join(g, m.from_user)
        return await m.reply(bk_lobby_text(g) + "\n\n<i>Каждому нужно один раз нажать Start у бота в ЛС — туда придёт секретная карта.</i>", reply_markup=bk_kb_lobby())
    if args in ("войти", "join"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет. «бункер создать»")
        err = bk_join(g, m.from_user); return await m.reply(err or f"✅ {mention(m.from_user.id, m.from_user.full_name)} в игре. ({len(g['players'])}/{BUNKER_MAX})", reply_markup=None if err else bk_kb_lobby())
    if args in ("выйти", "leave"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет.")
        g["players"] = [p for p in g["players"] if p["user_id"] != m.from_user.id]; return await m.reply("Ты вышел из лобби.")
    if args in ("старт", "start", "начать"):
        if not g or g["phase"] != "lobby": return await m.reply("Лобби нет.")
        if m.from_user.id != g["host_id"]: return await m.reply("Только создатель.")
        if len(g["players"]) < BUNKER_MIN: return await m.reply(f"Нужно минимум {BUNKER_MIN}.")
        return await bk_start(m.chat.id)
    if args in ("отмена", "стоп", "cancel", "stop"):
        if not g: return await m.reply("Игры нет.")
        if not await can_stop(m, g["host_id"]): return await m.reply("Только создатель или админ.")
        if g.get("task"): g["task"].cancel()
        BUNKER_STATE.pop(m.chat.id, None); return await m.reply("☢️ Игра отменена.")
    if args in ("карта", "card"):
        p = g and bk_player(g, m.from_user.id)
        if not p or not p["card"]: return await m.reply("У тебя нет карты в этой игре.")
        return await m.reply("🃏 Карту отправил в ЛС." if await mafia_pm(p["user_id"], "☢️ <b>Твоя карта</b> (👁 — уже открыто)\n\n" + bk_card_text(p)) else "Не могу написать в ЛС — нажми Start у бота.")
    if g: return await m.reply(f"☢️ <b>Бункер</b> — фаза: {g['phase']}, раунд {g['round']}\nЖивы: " + ", ".join(esc(p["username"]) for p in bk_alive(g)) + (f"\nМест в бункере: {g['places']}" if g["places"] else ""))
    await m.reply("☢️ <b>Бункер</b>\n\nбункер создать · войти · выйти · старт · карта · отмена · правила\n" f"Игроков: {BUNKER_MIN}–{BUNKER_MAX}. Карты приходят в ЛС — нажми Start у бота.")

async def bk_start(chat_id):
    g = bk_get(chat_id)
    if not g or g["phase"] != "lobby": return False
    g["phase"] = "starting"; bad = []
    for p in g["players"]:
        try: await bot.send_chat_action(p["user_id"], "typing")
        except Exception: bad.append(p)
    if bad:
        g["phase"] = "lobby"; me = await bot.get_me()
        await bot.send_message(chat_id, "☢️ Не могу написать в ЛС: " + ", ".join(esc(p["username"]) for p in bad) + f"\nОткройте @{me.username}, нажмите Start и жмите «Старт» снова.")
        return False
    n = len(g["players"]); g["places"] = max(1, n // 2)
    for p, card in zip(g["players"], bk_deal(n)): p["card"] = card
    cat_name, cat_desc = random.choice(BK_CATASTROPHES)
    area, years = random.choice([40, 60, 80, 100, 150, 200]), random.randint(1, 5)
    supplies = random.choice(["полный склад консервов", "оранжерея и запас воды", "мало еды, но есть генератор", "хороший медпункт", "оружейная комната", "библиотека и мастерская"])
    await bot.send_message(chat_id, f"{cat_name}\n{cat_desc}\n\n🚪 <b>Бункер:</b> {area} м², припасов на {years} {'год' if years == 1 else 'года' if years < 5 else 'лет'}, {supplies}.\n"
                                    f"👥 Людей: <b>{n}</b>. Мест в бункере: <b>{g['places']}</b>.\nВыгнать нужно {n - g['places']}. Карты — в ЛС (или кнопка «🃏 Моя карта»).")
    for p in g["players"]:
        await mafia_pm(p["user_id"], "☢️ <b>Твоя карта в бункере</b> (👁 — уже открыто всем)\n\n" + bk_card_text(p) + "\n\nНе показывай её раньше времени — открывай характеристики кнопками в чате.")
    g["task"] = spawn(bk_loop(g)); return True
def bk_check_open_done(g):
    if g["phase"] == "open" and all(p["round_open"] for p in bk_alive(g)) and g["ev"]: g["ev"].set()
async def bk_wait(g, sec):
    try: await asyncio.wait_for(g["ev"].wait(), sec)
    except asyncio.TimeoutError: pass
async def bk_loop(g):
    cid = g["chat_id"]
    try:
        while True:
            g["round"] += 1; alive = bk_alive(g); first = g["round"] == 1
            g["phase"] = "open"; g["ev"] = asyncio.Event()
            for p in alive: p["round_open"] = len(p["opened"]) >= len(BK_CATS)      # всё уже открыто — нечего открывать
            kb = InlineKeyboardBuilder()
            for key, label in BK_CATS:
                if not first or key == "prof": kb.button(text=label, callback_data=f"bk:open:{key}")
            kb.button(text="🃏 Моя карта", callback_data="bk:card"); kb.adjust(2)
            await bot.send_message(cid, f"🚪 <b>Раунд {g['round']}</b> · живы: {len(alive)}, мест: {g['places']}\n"
                                        f"Каждый открывает <b>одну</b> характеристику ({BUNKER_OPEN_SEC} сек)." + (" В первом раунде — профессия." if first else ""), reply_markup=kb.as_markup())
            bk_check_open_done(g); await bk_wait(g, BUNKER_OPEN_SEC)
            for p in alive:                                                       # кто не успел — открываем за него
                if p["round_open"]: continue
                left = [k for k, _ in BK_CATS if k not in p["opened"]]
                key = "prof" if first else random.choice(left)
                p["opened"].add(key); p["round_open"] = True
                await bot.send_message(cid, f"⏱ {esc(p['username'])} промолчал — открываю за него: <b>{BK_LABEL[key]}</b> — {esc(p['card'][key])}")
            await bot.send_message(cid, "📋 <b>Что известно:</b>\n" + "\n".join(f"<b>{esc(p['username'])}</b>\n{bk_open_lines(p)}" for p in alive))
            g["phase"] = "discuss"
            await bot.send_message(cid, f"🗣 <b>Обсуждение</b> ({BUNKER_DISCUSS_SEC} сек). Кто лишний?"); await asyncio.sleep(BUNKER_DISCUSS_SEC)
            g["phase"] = "vote"; g["votes"] = {}; g["ev"] = asyncio.Event()
            vkb = InlineKeyboardBuilder()
            for p in alive: vkb.button(text=p["username"][:30], callback_data=f"bk:vote:{p['user_id']}")
            vkb.adjust(1)
            vm = await bot.send_message(cid, f"🗳 <b>Голосование</b>: кого выгнать из бункера? ({BUNKER_VOTE_SEC} сек)", reply_markup=vkb.as_markup())
            await bk_wait(g, BUNKER_VOTE_SEC); g["phase"] = "tally"
            try: await vm.edit_reply_markup(reply_markup=None)
            except Exception: pass
            counts = Counter(g["votes"].values())
            if counts:
                top = max(counts.values()); leaders = [u for u, c in counts.items() if c == top]
                tie = len(leaders) > 1
            else: leaders, tie = [p["user_id"] for p in alive], True
            out = bk_player(g, random.choice(leaders)); out["alive"] = False
            tally = ", ".join(f"{esc(bk_player(g, u)['username'])} — {c}" for u, c in counts.most_common()) or "голосов нет"
            await bot.send_message(cid, f"⚖️ Итоги: {tally}\n" + ("🎲 Ничья (или никто не голосовал) — решил жребий.\n" if tie else "") +
                                        f"🚪 <b>{esc(out['username'])}</b> выгнан из бункера!\n\n<b>Его карта:</b>\n{bk_card_text(out, True)}")
            if len(bk_alive(g)) <= g["places"]: return await bk_end(g)
    except asyncio.CancelledError: raise
    except Exception as e:
        print(f"Бункер {cid}: {e!r}")
        try: await bot.send_message(cid, "☢️ Игра прервана из-за ошибки.")
        except Exception: pass
    finally:
        if BUNKER_STATE.get(cid) is g: BUNKER_STATE.pop(cid, None)
async def bk_end(g):
    cid = g["chat_id"]; g["phase"] = "finished"; win = bk_alive(g)
    for p in g["players"]:
        w = p["alive"]; game_stat_add(cid, p["user_id"], "bunker", w); add_logs(cid, p["user_id"], BUNKER_REWARD_WIN if w else BUNKER_REWARD_LOSE)
    await bot.send_message(cid, "🏆 <b>Бункер закрыт!</b>\nВыжили: " + ", ".join(mention(p["user_id"], p["username"]) for p in win) +
                                f"\n\n💰 Выжившим +{BUNKER_REWARD_WIN} логсов, остальным +{BUNKER_REWARD_LOSE}.")
    chunk = "📜 <b>Карты выживших:</b>\n"
    for p in win:
        part = f"\n<b>{esc(p['username'])}</b>\n{bk_card_text(p, True)}\n"
        if len(chunk) + len(part) > 3500: await bot.send_message(cid, chunk); chunk = ""
        chunk += part
    if chunk: await bot.send_message(cid, chunk)

@dp.callback_query(F.data.startswith("bk:"))
async def bk_cb(c: types.CallbackQuery):
    g = bk_get(c.message.chat.id); parts = c.data.split(":"); act = parts[1]; u = c.from_user
    if not g: return await c.answer("Игры нет.")
    if act in ("join", "leave", "start"):
        if g["phase"] != "lobby": return await c.answer("Лобби уже закрыто.")
        if act == "join":
            err = bk_join(g, u)
            if err: return await c.answer(err, show_alert=True)
            await c.answer("В игре!")
        elif act == "leave":
            g["players"] = [p for p in g["players"] if p["user_id"] != u.id]; await c.answer("Вышел.")
        else:
            if u.id != g["host_id"]: return await c.answer("Только создатель.", show_alert=True)
            if len(g["players"]) < BUNKER_MIN: return await c.answer(f"Нужно минимум {BUNKER_MIN}.", show_alert=True)
            await c.answer("Старт!")
            if await bk_start(c.message.chat.id):
                try: await c.message.edit_text("🎬 Игра началась! Карты — в ЛС.")
                except Exception: pass
            return
        try: await c.message.edit_text(bk_lobby_text(g), reply_markup=bk_kb_lobby())
        except Exception: pass
        return
    p = bk_player(g, u.id)
    if not p or not p["card"]: return await c.answer("Ты не в этой игре.", show_alert=True)
    if act == "card":
        ok = await mafia_pm(u.id, "☢️ <b>Твоя карта</b> (👁 — уже открыто)\n\n" + bk_card_text(p))
        return await c.answer("Карта в ЛС." if ok else "Не могу написать в ЛС — нажми Start у бота.", show_alert=not ok)
    if not p["alive"]: return await c.answer("Ты выбыл.", show_alert=True)
    if act == "open":
        key = parts[2]
        if g["phase"] != "open": return await c.answer("Сейчас нельзя открывать.")
        if p["round_open"]: return await c.answer("В этом раунде ты уже открывался.", show_alert=True)
        if g["round"] == 1 and key != "prof": return await c.answer("В первом раунде открывается только профессия.", show_alert=True)
        if key not in p["card"] or key in p["opened"]: return await c.answer("Это уже открыто.", show_alert=True)
        p["opened"].add(key); p["round_open"] = True
        await c.answer("Открыто!"); await bot.send_message(c.message.chat.id, f"🔓 {esc(p['username'])} открывает: <b>{BK_LABEL[key]}</b> — {esc(p['card'][key])}")
        return bk_check_open_done(g)
    if act == "vote":
        if g["phase"] != "vote": return await c.answer("Голосование закрыто.")
        tid = int(parts[2]); t = bk_player(g, tid)
        if not t or not t["alive"]: return await c.answer("Он уже выбыл.")
        if tid == u.id: return await c.answer("За себя голосовать нельзя.", show_alert=True)
        g["votes"][u.id] = tid; await c.answer(f"Голос против {t['username']} принят.")
        if len(g["votes"]) >= len(bk_alive(g)) and g["ev"]: g["ev"].set()

# ---------- Подсчёт активности (должен быть последним message-хендлером) ----------
@dp.message(F.chat.type.in_({"group", "supergroup"}))
async def track(m: types.Message):
    u = m.from_user
    if not u or u.is_bot: return
    text = m.text or m.caption or ""
    if not text or text.startswith("/"): return
    ensure_user(m.chat.id, u); now = time.time()
    # посты НЕ считаются автоматически — их засчитывает админ командой «пост»; тут только отметка активности
    cur.execute("UPDATE users SET last_active=? WHERE chat_id=? AND user_id=?", (now, m.chat.id, u.id)); conn.commit()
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
        if cleanup_active(chat_id): continue    # чат закрыт на чистку — кики не трогаем
        admins = await admin_ids(chat_id)      # один запрос на чат, а не на каждого юзера
        if admins is None: continue            # чат недоступен — никого не трогаем
        cur.execute("SELECT user_id,tg_name,rp_nick,anketa_deadline,anketa_done,rest_until,last_active,last_ping FROM users WHERE chat_id=? AND left_chat=0", (chat_id,))
        for uid, name, nick, deadline, done, rest, last_active, last_ping in cur.fetchall():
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
                if rest < now and now - last_active > INACTIVE_KICK_DAYS*DAY:
                    await bot.ban_chat_member(chat_id, uid); await bot.unban_chat_member(chat_id, uid, only_if_banned=True)
                    cur.execute("DELETE FROM users WHERE chat_id=? AND user_id=?", (chat_id, uid)); conn.commit()
                    await bot.send_message(chat_id, f"🦇 {mt} исключён за неактив ({days_word(INACTIVE_KICK_DAYS)}). Мне похуй.")
            except Exception as e: print(f"Ошибка {uid}:{e}")

async def sunday_cleanup():
    cur.execute("SELECT chat_id FROM chats"); chats = [r[0] for r in cur.fetchall()]
    for cid in chats:
        try: await start_cleanup(cid)
        except Exception as e: print(f"Чистка {cid}:{e}")

async def monday_close():
    """Страховка: если админы забыли закончить чистку — в понедельник 00:00 открываем чат и начинаем неделю."""
    cur.execute("SELECT chat_id FROM cleanup_state"); chats = [r[0] for r in cur.fetchall()]
    for cid in chats:
        try: await end_cleanup(cid)
        except Exception as e: print(f"Закрытие чистки {cid}:{e}")

async def remind_check():
    cur.execute("SELECT id,chat_id,user_id,text FROM reminders WHERE done=0 AND due<=?", (time.time(),))
    for rid, chat_id, uid, text in cur.fetchall():
        try: await bot.send_message(chat_id, f"🦇 {name_of(chat_id,uid)}, ты должен: {esc(text)}")
        except Exception: pass
        cur.execute("UPDATE reminders SET done=1 WHERE id=?", (rid,)); conn.commit()

async def birthday_check():
    """Раз в час (с 09:00 МСК): у кого сегодня ДР — созываем всех поздравить и дарим логсы. bday_sent защищает от повторов."""
    now = datetime.datetime.now(MSK)
    if now.hour < BDAY_HOUR: return
    leap = now.year % 4 == 0 and (now.year % 100 != 0 or now.year % 400 == 0)
    cur.execute("SELECT chat_id FROM chats"); chats = [r[0] for r in cur.fetchall()]
    for cid in chats:
        try:
            cur.execute("SELECT user_id,birthday FROM users WHERE chat_id=? AND left_chat=0 AND birthday!=''", (cid,))
            fresh = []
            for uid, b in cur.fetchall():
                p = parse_bday(b)
                if not p: continue
                d, mo, y = p
                today = (d, mo) == (now.day, now.month) or (not leap and (d, mo) == (29, 2) and (now.day, now.month) == (28, 2))
                if not today: continue
                cur.execute("SELECT 1 FROM bday_sent WHERE chat_id=? AND user_id=? AND year=?", (cid, uid, now.year))
                if cur.fetchone(): continue
                cur.execute("INSERT OR IGNORE INTO bday_sent(chat_id,user_id,year) VALUES(?,?,?)", (cid, uid, now.year)); conn.commit()
                fresh.append((uid, now.year - y if y else None))
            if not fresh: continue
            for uid, _ in fresh: add_logs(cid, uid, BDAY_GIFT)
            names = "\n".join(f"🎂 {name_of(cid, uid)}" + (f" — исполняется {years_word(age)}!" if age else "") for uid, age in fresh)
            head = "🎉 <b>Сегодня день рождения!</b>" if len(fresh) == 1 else "🎉 <b>Сегодня сразу несколько именинников!</b>"
            await summon(cid, f"{head}\n{names}\n\n🦇 Созываю всех: быстро пишите поздравления, тёплые слова или хотя бы стикер. "
                              f"От меня подарок: {BDAY_GIFT} логсов. Мне не жалко.", exclude={uid for uid, _ in fresh})
        except Exception as e: print(f"ДР {cid}: {e!r}")

# ---------- Запуск ----------
async def main():
    sched = AsyncIOScheduler(timezone=MSK)
    sched.add_job(hourly_check, "interval", hours=1)
    sched.add_job(sunday_cleanup, "cron", day_of_week="sun", hour=17, minute=0)
    sched.add_job(monday_close, "cron", day_of_week="mon", hour=0, minute=0)
    sched.add_job(remind_check, "interval", minutes=1)
    sched.add_job(birthday_check, "cron", minute=5)      # каждый час в :05, фактически срабатывает после BDAY_HOUR
    sched.start()
    print("🦇 Логос запущен. Мне лень, но я работаю.")
    await bot.delete_webhook(drop_pending_updates=False)
    try: await birthday_check()                           # догоняем, если бот был выключен в момент ДР
    except Exception as e: print(f"ДР при старте: {e!r}")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

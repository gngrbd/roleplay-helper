import psycopg2
from config import DATABASE_URL, CREDIT_START


class PgConn:
    """Обёртка над psycopg2: автопереподключение (важно для Neon) и rollback при ошибке."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self._conn = None
        self._connect()

    def _connect(self):
        self._conn = psycopg2.connect(self.dsn)
        self._conn.autocommit = False

    def ensure(self):
        if self._conn is None or self._conn.closed:
            self._connect()
        return self._conn

    def commit(self):
        try:
            self.ensure().commit()
        except (psycopg2.OperationalError, psycopg2.InterfaceError):
            self._connect()

    def rollback(self):
        try:
            if self._conn and not self._conn.closed:
                self._conn.rollback()
        except Exception:
            pass

    def cursor(self):
        return PgCursor(self)


class PgCursor:
    def __init__(self, pg: PgConn):
        self.pg = pg
        self._cur = pg.ensure().cursor()
        self.rowcount = 0

    def execute(self, sql: str, params=None):
        for attempt in range(2):
            try:
                self._cur = self.pg.ensure().cursor()
                self._cur.execute(sql, params)
                self.rowcount = self._cur.rowcount
                return self
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                if attempt == 0:
                    self.pg._connect()
                    continue
                raise
            except Exception:
                self.pg.rollback()
                raise

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()


conn = PgConn(DATABASE_URL)
cur = conn.cursor()


def init_db():
    """Создаёт все таблицы и аккуратно добавляет новые колонки, не трогая старые данные."""
    schema = [
        f"""CREATE TABLE IF NOT EXISTS users (
            chat_id BIGINT, user_id BIGINT, tg_name TEXT, rp_nick TEXT,
            anketa_deadline DOUBLE PRECISION, anketa_done INTEGER DEFAULT 0,
            rest_until DOUBLE PRECISION DEFAULT 0, last_rest_taken DOUBLE PRECISION DEFAULT 0,
            flood_count INTEGER DEFAULT 0, post_count INTEGER DEFAULT 0,
            last_post_note TEXT DEFAULT 'Нет отметки', last_active DOUBLE PRECISION,
            warns INTEGER DEFAULT 0, partner_id BIGINT DEFAULT 0,
            last_ping DOUBLE PRECISION DEFAULT 0, left_chat INTEGER DEFAULT 0,
            bio TEXT DEFAULT '', birthday TEXT DEFAULT '', city TEXT DEFAULT '',
            title TEXT DEFAULT '', rank TEXT DEFAULT '', rp_enabled INTEGER DEFAULT 1,
            balance INTEGER DEFAULT 0, rep INTEGER DEFAULT 0,
            last_daily DOUBLE PRECISION DEFAULT 0, tag TEXT DEFAULT '',
            username TEXT DEFAULT '', joined DOUBLE PRECISION DEFAULT 0,
            credit_score INTEGER DEFAULT {CREDIT_START}, bankrupt_until DOUBLE PRECISION DEFAULT 0,
            job TEXT DEFAULT '', last_work DOUBLE PRECISION DEFAULT 0,
            inact_ping DOUBLE PRECISION DEFAULT 0,
            PRIMARY KEY (chat_id, user_id)
        )""",
        "CREATE TABLE IF NOT EXISTS chats (chat_id BIGINT PRIMARY KEY)",
        """CREATE TABLE IF NOT EXISTS punishments (
            id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, kind TEXT,
            reason TEXT, issued_by BIGINT, issued_at DOUBLE PRECISION,
            until DOUBLE PRECISION DEFAULT 0, active INTEGER DEFAULT 1
        )""",
        "CREATE TABLE IF NOT EXISTS family (chat_id BIGINT, parent BIGINT, child BIGINT, PRIMARY KEY (chat_id, parent, child))",
        "CREATE TABLE IF NOT EXISTS admins (chat_id BIGINT, user_id BIGINT, level INTEGER, PRIMARY KEY (chat_id, user_id))",
        "CREATE TABLE IF NOT EXISTS jokes (id SERIAL PRIMARY KEY, text TEXT)",
        "CREATE TABLE IF NOT EXISTS quotes_lib (id SERIAL PRIMARY KEY, text TEXT)",
        "CREATE TABLE IF NOT EXISTS reminders (id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, text TEXT, due DOUBLE PRECISION, done INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS grid (chat_id BIGINT PRIMARY KEY, role TEXT DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS rp_sorols (chat_id BIGINT, user_a BIGINT, user_b BIGINT, created DOUBLE PRECISION, PRIMARY KEY (chat_id, user_a, user_b))",
        "CREATE TABLE IF NOT EXISTS rp_marriages (chat_id BIGINT, user_a BIGINT, user_b BIGINT, created DOUBLE PRECISION, PRIMARY KEY (chat_id, user_a, user_b))",
        "CREATE TABLE IF NOT EXISTS deferrals (id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, reason TEXT, status TEXT DEFAULT 'pending', requested DOUBLE PRECISION, decided_by BIGINT DEFAULT 0, days INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS cleanup_state (chat_id BIGINT PRIMARY KEY, started DOUBLE PRECISION, perms TEXT DEFAULT '')",
        "CREATE TABLE IF NOT EXISTS awards (id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, name TEXT, issued_by BIGINT, issued_at DOUBLE PRECISION)",
        "CREATE TABLE IF NOT EXISTS mafia_stats (user_id BIGINT PRIMARY KEY, games INTEGER DEFAULT 0, wins INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS msg_stats (chat_id BIGINT, user_id BIGINT, day TEXT, cnt INTEGER DEFAULT 0, PRIMARY KEY (chat_id, user_id, day))",
        "CREATE TABLE IF NOT EXISTS vips (chat_id BIGINT, user_id BIGINT, until DOUBLE PRECISION DEFAULT 0, PRIMARY KEY (chat_id, user_id))",
        "CREATE TABLE IF NOT EXISTS custom_rpd (id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, name TEXT, emoji TEXT, text TEXT)",
        "CREATE TABLE IF NOT EXISTS loans (id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, principal INTEGER, debt INTEGER, taken DOUBLE PRECISION, due DOUBLE PRECISION, last_penalty DOUBLE PRECISION DEFAULT 0, status TEXT DEFAULT 'active')",
        "CREATE TABLE IF NOT EXISTS bonds (chat_id BIGINT, user_a BIGINT, user_b BIGINT, points INTEGER DEFAULT 0, day TEXT DEFAULT '', day_gain INTEGER DEFAULT 0, PRIMARY KEY (chat_id, user_a, user_b))",
        "CREATE TABLE IF NOT EXISTS anketas (id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, fio TEXT, age TEXT, charac TEXT, role TEXT, bio TEXT, head TEXT, design TEXT DEFAULT '', hashtag TEXT, username TEXT, photos TEXT DEFAULT '[]', status TEXT DEFAULT 'pending', url TEXT DEFAULT '', created DOUBLE PRECISION)",
        "CREATE TABLE IF NOT EXISTS hashtags (chat_id BIGINT, tag TEXT, user_id BIGINT, anketa_id INTEGER, username TEXT DEFAULT '', PRIMARY KEY (chat_id, tag))",
        "CREATE TABLE IF NOT EXISTS counted_posts (chat_id BIGINT, message_id BIGINT, PRIMARY KEY (chat_id, message_id))",
        "CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)",
        "CREATE TABLE IF NOT EXISTS banners (user_id BIGINT PRIMARY KEY, file_id TEXT)",
        "CREATE TABLE IF NOT EXISTS bunker_stats (user_id BIGINT PRIMARY KEY, games INTEGER DEFAULT 0, wins INTEGER DEFAULT 0)",
        "CREATE TABLE IF NOT EXISTS game_stats (user_id BIGINT, game TEXT, games INTEGER DEFAULT 0, wins INTEGER DEFAULT 0, PRIMARY KEY (user_id, game))",
        # Новые таблицы обновления
        """CREATE TABLE IF NOT EXISTS sorol_search (
            id SERIAL PRIMARY KEY, chat_id BIGINT DEFAULT 0, user_id BIGINT,
            tg_name TEXT, username TEXT DEFAULT '', own_role TEXT DEFAULT '',
            want_role TEXT, age_gender TEXT, post_size TEXT, criteria TEXT,
            status TEXT DEFAULT 'active', created DOUBLE PRECISION,
            closed_by BIGINT DEFAULT 0, closed_at DOUBLE PRECISION DEFAULT 0
        )""",
        """CREATE TABLE IF NOT EXISTS anketa_posts (
            id SERIAL PRIMARY KEY, chat_id BIGINT, message_id BIGINT, tag TEXT,
            user_id BIGINT DEFAULT 0, username TEXT DEFAULT '', posted_by BIGINT DEFAULT 0,
            link TEXT DEFAULT '', created DOUBLE PRECISION,
            UNIQUE(chat_id, message_id, tag)
        )""",
        """CREATE TABLE IF NOT EXISTS rest_requests (
            id SERIAL PRIMARY KEY, chat_id BIGINT, user_id BIGINT, role TEXT,
            days INTEGER, reason TEXT, status TEXT DEFAULT 'pending',
            requested DOUBLE PRECISION, decided_by BIGINT DEFAULT 0
        )""",
        """CREATE TABLE IF NOT EXISTS join_roles (
            id SERIAL PRIMARY KEY, game TEXT, name TEXT, user_id BIGINT,
            tg_name TEXT, username TEXT, status TEXT DEFAULT 'pending',
            tag TEXT DEFAULT '', created DOUBLE PRECISION, decided_by BIGINT DEFAULT 0,
            kind TEXT DEFAULT 'join', expires DOUBLE PRECISION DEFAULT 0,
            custom INTEGER DEFAULT 0, sorol_id INTEGER DEFAULT 0
        )""",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_join_role2 ON join_roles(game, name) WHERE status IN ('pending','taken','booked')",
        "CREATE TABLE IF NOT EXISTS bot_users (user_id BIGINT PRIMARY KEY, first DOUBLE PRECISION)",
        # Мягкие миграции для уже существующей базы в Neon
        "ALTER TABLE users ADD COLUMN IF NOT EXISTS inact_ping DOUBLE PRECISION DEFAULT 0",
        "ALTER TABLE anketas ADD COLUMN IF NOT EXISTS design TEXT DEFAULT ''",
        "ALTER TABLE grid ADD COLUMN IF NOT EXISTS role TEXT DEFAULT ''",
        "ALTER TABLE hashtags ADD COLUMN IF NOT EXISTS username TEXT DEFAULT ''",
        # Переводим старые хештеги в общие (chat_id = 0)
        "INSERT INTO hashtags(chat_id, tag, user_id, anketa_id, username) "
        "SELECT 0, tag, user_id, anketa_id, COALESCE(username, '') FROM hashtags WHERE chat_id != 0 "
        "ON CONFLICT (chat_id, tag) DO NOTHING",
        "DELETE FROM hashtags WHERE chat_id != 0",
    ]
    for sql in schema:
        cur.execute(sql)
    conn.commit()

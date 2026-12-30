"""SQLite ombori. Vaqtlar unix soniyalarda saqlanadi."""
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL
);
-- O'qishni tashlagan o'quvchilar: natijalari qoladi, botdan foydalana olmaydi
CREATE TABLE IF NOT EXISTS blocked(
    user_id INTEGER PRIMARY KEY REFERENCES users(id)
);
-- Admin tasdig'ini kutayotganlar; tasdiqlangach users'ga o'tadi
CREATE TABLE IF NOT EXISTS pending(
    user_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    telegram TEXT NOT NULL                    -- Telegram'dagi ismi va @username
);
CREATE TABLE IF NOT EXISTS tests(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    file_id TEXT NOT NULL,
    key TEXT NOT NULL,
    minutes INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'       -- open | closed | deleted
);
CREATE TABLE IF NOT EXISTS attempts(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    test_id INTEGER NOT NULL REFERENCES tests(id),
    started REAL NOT NULL,
    deadline REAL NOT NULL,
    answers TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active',    -- active | finished | expired
    ended REAL,
    score INTEGER,
    UNIQUE(user_id, test_id)
);
-- Bir vaqtda faqat bitta faol test
CREATE UNIQUE INDEX IF NOT EXISTS one_active ON attempts(user_id) WHERE status = 'active';
"""

ATTEMPT = """SELECT a.*, t.title, t.key, t.minutes FROM attempts a
             JOIN tests t ON t.id = a.test_id """


def load(raw: str) -> dict[int, str]:
    return {int(n): a for n, a in json.loads(raw).items()}


class DB:
    def __init__(self, path: str):
        self.con = sqlite3.connect(path, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(SCHEMA)

    def one(self, sql, *args):
        return self.con.execute(sql, args).fetchone()

    def all(self, sql, *args):
        return self.con.execute(sql, args).fetchall()

    # --- foydalanuvchilar
    def user(self, user_id):
        return self.one("SELECT * FROM users WHERE id=?", user_id)

    def save_user(self, user_id, name):
        self.con.execute(
            "INSERT INTO users VALUES(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name",
            (user_id, name),
        )

    def users(self):
        return self.all(
            "SELECT *, id IN (SELECT user_id FROM blocked) AS blocked FROM users ORDER BY name, id"
        )

    def add_pending(self, user_id, name, telegram):
        self.con.execute("INSERT OR REPLACE INTO pending VALUES(?,?,?)", (user_id, name, telegram))

    def pending(self, user_id):
        return self.one("SELECT * FROM pending WHERE user_id=?", user_id)

    def all_pending(self):
        return self.all("SELECT * FROM pending ORDER BY name, user_id")

    def drop_pending(self, user_id):
        self.con.execute("DELETE FROM pending WHERE user_id=?", (user_id,))

    def is_blocked(self, user_id):
        return self.one("SELECT 1 FROM blocked WHERE user_id=?", user_id) is not None

    def block(self, user_id):
        """False: avvaldan bloklangan."""
        return self.con.execute("INSERT OR IGNORE INTO blocked VALUES(?)", (user_id,)).rowcount == 1

    def unblock(self, user_id):
        """False: bloklanmagan edi."""
        return self.con.execute("DELETE FROM blocked WHERE user_id=?", (user_id,)).rowcount == 1

    # --- testlar
    def add_test(self, title, file_id, key, minutes):
        return self.con.execute(
            "INSERT INTO tests(title,file_id,key,minutes) VALUES(?,?,?,?)",
            (title, file_id, json.dumps(key), minutes),
        ).lastrowid

    def test(self, test_id):
        return self.one("SELECT * FROM tests WHERE id=? AND status!='deleted'", test_id)

    def tests(self):
        return self.all("SELECT * FROM tests WHERE status!='deleted' ORDER BY id DESC")

    def available_tests(self, user_id):
        return self.all(
            """SELECT * FROM tests WHERE status='open' AND id NOT IN
               (SELECT test_id FROM attempts WHERE user_id=?) ORDER BY id DESC""",
            user_id,
        )

    def set_minutes(self, test_id, minutes):
        self.con.execute("UPDATE tests SET minutes=? WHERE id=?", (minutes, test_id))

    def set_status(self, test_id, status):
        self.con.execute("UPDATE tests SET status=? WHERE id=?", (status, test_id))

    # --- urinishlar
    def start(self, user_id, test_id, now, deadline):
        """Urinish id'si; test avval ishlangan yoki boshqa faol test bo'lsa None."""
        cur = self.con.execute(
            "INSERT OR IGNORE INTO attempts(user_id,test_id,started,deadline) VALUES(?,?,?,?)",
            (user_id, test_id, now, deadline),
        )
        return cur.lastrowid if cur.rowcount else None

    def set_times(self, attempt_id, started, deadline):
        """False: urinish shu orada yakunlangan."""
        return self.con.execute(
            "UPDATE attempts SET started=?, deadline=? WHERE id=? AND status='active'",
            (started, deadline, attempt_id),
        ).rowcount == 1

    def attempted(self, user_id, test_id):
        return self.one("SELECT 1 FROM attempts WHERE user_id=? AND test_id=?", user_id, test_id) is not None

    def cancel(self, attempt_id):
        self.con.execute("DELETE FROM attempts WHERE id=?", (attempt_id,))

    def active(self, user_id):
        return self.one(ATTEMPT + "WHERE a.user_id=? AND a.status='active'", user_id)

    def last(self, user_id):
        return self.one(ATTEMPT + "WHERE a.user_id=? ORDER BY a.id DESC LIMIT 1", user_id)

    def active_in(self, test_id):
        return self.all(ATTEMPT + "WHERE a.test_id=? AND a.status='active'", test_id)

    def overdue(self, now):
        return self.all(ATTEMPT + "WHERE a.status='active' AND a.deadline<=?", now)

    def save_answers(self, attempt_id, answers):
        self.con.execute(
            "UPDATE attempts SET answers=? WHERE id=? AND status='active'",
            (json.dumps(answers), attempt_id),
        )

    def finish(self, attempt_id, status, now, score):
        """True faqat bir marta qaytadi: natija ikki marta yuborilmaydi."""
        return self.con.execute(
            "UPDATE attempts SET status=?, ended=?, score=? WHERE id=? AND status='active'",
            (status, now, score, attempt_id),
        ).rowcount == 1

    def results(self, test_id):
        return self.all(
            """SELECT a.*, u.name FROM attempts a JOIN users u ON u.id=a.user_id
               WHERE a.test_id=? ORDER BY a.score IS NULL, a.score DESC, a.ended-a.started""",
            test_id,
        )

    def rating(self):
        """Barcha testlardagi ballar yig'indisi; ball teng bo'lsa kam vaqt sarflagan yuqorida.

        total: o'quvchi ishlagan testlardagi savollar soni (foiz uchun)."""
        return self.all(
            """SELECT u.id, u.name, SUM(a.score) AS score, COUNT(*) AS tests,
                      SUM((SELECT COUNT(*) FROM json_each(t.key))) AS total
               FROM attempts a JOIN users u ON u.id=a.user_id JOIN tests t ON t.id=a.test_id
               WHERE a.status!='active' AND t.status!='deleted'
               GROUP BY u.id ORDER BY SUM(a.score) DESC, SUM(a.ended-a.started), u.id"""
        )

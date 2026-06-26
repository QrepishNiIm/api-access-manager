import sqlite3
import hashlib
import secrets
import datetime
import logging
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, jsonify, g

# Убираем лишние сообщения werkzeug
logging.getLogger('werkzeug').setLevel(logging.ERROR)

app = Flask(__name__)
app.secret_key = "секретный_ключ_123"
БАЗА_ДАННЫХ = "база.db"


# ── Подключение к базе данных ─────────────────────────────────

def получить_бд():
    if "бд" not in g:
        g.бд = sqlite3.connect(БАЗА_ДАННЫХ)
        g.бд.row_factory = sqlite3.Row
    return g.бд

@app.teardown_appcontext
def закрыть_бд(e=None):
    бд = g.pop("бд", None)
    if бд:
        бд.close()


# ── Создание таблиц и начальных данных ────────────────────────

def создать_базу():
    бд = sqlite3.connect(БАЗА_ДАННЫХ)

    бд.executescript("""
        CREATE TABLE IF NOT EXISTS администраторы (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            логин    TEXT UNIQUE NOT NULL,
            пароль   TEXT NOT NULL,
            имя      TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS пользователи (
            id          TEXT PRIMARY KEY,
            имя         TEXT NOT NULL,
            email       TEXT NOT NULL,
            создан      TEXT NOT NULL,
            активен     INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS ключи (
            ключ        TEXT PRIMARY KEY,
            пользователь TEXT NOT NULL,
            описание    TEXT,
            создан      TEXT NOT NULL,
            истекает    TEXT NOT NULL,
            активен     INTEGER NOT NULL DEFAULT 1,
            лимит       INTEGER NOT NULL DEFAULT 1000,
            использован INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS журнал (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            время       TEXT NOT NULL,
            действие    TEXT NOT NULL,
            кто         TEXT,
            кому        TEXT,
            ключ        TEXT,
            endpoint    TEXT,
            статус      TEXT NOT NULL,
            причина     TEXT
        );
    """)

    # Создаём администратора если его нет
    пароль = hashlib.sha256("admin123".encode()).hexdigest()
    бд.execute(
        "INSERT OR IGNORE INTO администраторы (логин, пароль, имя) VALUES (?,?,?)",
        ("admin", пароль, "Администратор")
    )

    # Тестовые пользователи
    сейчас = datetime.datetime.now().isoformat(timespec="seconds")
    год    = (datetime.date.today() + datetime.timedelta(days=365)).isoformat()
    месяц  = (datetime.date.today() + datetime.timedelta(days=90)).isoformat()

    бд.execute(
        "INSERT OR IGNORE INTO пользователи VALUES (?,?,?,?,1)",
        ("u001", "Иванов Иван Иванович", "ivanov@example.com", сейчас)
    )
    бд.execute(
        "INSERT OR IGNORE INTO пользователи VALUES (?,?,?,?,1)",
        ("u002", "Петрова Мария Сергеевна", "petrova@example.com", сейчас)
    )

    # Тестовые ключи
    к1 = secrets.token_hex(32)
    к2 = secrets.token_hex(32)
    бд.execute(
        "INSERT OR IGNORE INTO ключи VALUES (?,?,?,?,?,1,500,10)",
        (к1, "u001", "Ключ разработки", сейчас, год)
    )
    бд.execute(
        "INSERT OR IGNORE INTO ключи VALUES (?,?,?,?,?,1,200,3)",
        (к2, "u002", "Тестовый ключ", сейчас, месяц)
    )

    бд.commit()
    бд.close()


# ── Вспомогательные функции ───────────────────────────────────

def нужна_авторизация(функция):
    @wraps(функция)
    def обёртка(*args, **kwargs):
        if "админ" not in session:
            return redirect(url_for("вход"))
        return функция(*args, **kwargs)
    return обёртка

def записать_в_журнал(действие, статус, кто=None, кому=None, ключ=None, endpoint=None, причина=None):
    бд = получить_бд()
    время = datetime.datetime.now().isoformat(timespec="seconds")
    бд.execute(
        "INSERT INTO журнал (время,действие,кто,кому,ключ,endpoint,статус,причина) VALUES (?,?,?,?,?,?,?,?)",
        (время, действие, кто, кому, ключ, endpoint, статус, причина)
    )
    бд.commit()

def скрыть_ключ(к):
    return к[:8] + "********" + к[-4:]


# ── Авторизация ───────────────────────────────────────────────

@app.route("/", methods=["GET", "POST"])
def вход():
    if "админ" in session:
        return redirect(url_for("дашборд"))
    ошибка = None
    if request.method == "POST":
        логин  = request.form["логин"].strip()
        пароль = hashlib.sha256(request.form["пароль"].strip().encode()).hexdigest()
        бд = получить_бд()
        строка = бд.execute(
            "SELECT * FROM администраторы WHERE логин=? AND пароль=?",
            (логин, пароль)
        ).fetchone()
        if строка:
            session["админ"] = строка["имя"]
            записать_в_журнал("ВХОД", "OK", кто=строка["имя"])
            return redirect(url_for("дашборд"))
        ошибка = "Неверный логин или пароль"
    return render_template("вход.html", ошибка=ошибка)

@app.route("/выход")
def выход():
    session.pop("админ", None)
    return redirect(url_for("вход"))


# ── Главная панель (Дашборд) ──────────────────────────────────

@app.route("/дашборд")
@нужна_авторизация
def дашборд():
    бд    = получить_бд()
    сегодня = datetime.date.today().isoformat()
    стат  = {
        "пользователей_всего":   бд.execute("SELECT COUNT(*) FROM пользователи").fetchone()[0],
        "пользователей_активных":бд.execute("SELECT COUNT(*) FROM пользователи WHERE активен=1").fetchone()[0],
        "ключей_всего":          бд.execute("SELECT COUNT(*) FROM ключи").fetchone()[0],
        "ключей_активных":       бд.execute("SELECT COUNT(*) FROM ключи WHERE активен=1 AND истекает>=?", (сегодня,)).fetchone()[0],
        "ключей_заблокировано":  бд.execute("SELECT COUNT(*) FROM ключи WHERE активен=0").fetchone()[0],
        "запросов_всего":        бд.execute("SELECT COALESCE(SUM(использован),0) FROM ключи").fetchone()[0],
        "запросов_ок":           бд.execute("SELECT COUNT(*) FROM журнал WHERE статус='OK'").fetchone()[0],
        "запросов_отказано":     бд.execute("SELECT COUNT(*) FROM журнал WHERE статус='DENIED'").fetchone()[0],
    }
    последние = бд.execute("SELECT * FROM журнал ORDER BY время DESC LIMIT 8").fetchall()
    return render_template("дашборд.html", стат=стат, последние=последние)


# ── Пользователи ──────────────────────────────────────────────

@app.route("/пользователи")
@нужна_авторизация
def пользователи():
    поиск  = request.args.get("поиск", "").strip()
    фильтр = request.args.get("фильтр", "все")
    бд = получить_бд()
    sql = "SELECT п.*, COUNT(к.ключ) as ключей FROM пользователи п LEFT JOIN ключи к ON к.пользователь=п.id"
    params = []
    where  = []
    if поиск:
        where.append("(п.имя LIKE ? OR п.email LIKE ?)")
        params += [f"%{поиск}%", f"%{поиск}%"]
    if фильтр == "активные":
        where.append("п.активен=1")
    elif фильтр == "заблокированные":
        where.append("п.активен=0")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " GROUP BY п.id ORDER BY п.имя"
    список = бд.execute(sql, params).fetchall()
    return render_template("пользователи.html", список=список, поиск=поиск, фильтр=фильтр)

@app.route("/users/add", methods=["POST"])
@нужна_авторизация
def добавить_пользователя():
    имя   = request.form["имя"].strip()
    email = request.form["email"].strip()
    if имя and email:
        uid   = "u" + secrets.token_hex(4)
        сейчас = datetime.datetime.now().isoformat(timespec="seconds")
        бд = получить_бд()
        бд.execute("INSERT INTO пользователи VALUES (?,?,?,?,1)", (uid, имя, email, сейчас))
        бд.commit()
        записать_в_журнал("СОЗДАН_ПОЛЬЗОВАТЕЛЬ", "OK", кто=session["админ"], кому=имя)
    return redirect(url_for("пользователи"))

@app.route("/users/edit/<uid>", methods=["POST"])
@нужна_авторизация
def редактировать_пользователя(uid):
    имя   = request.form["имя"].strip()
    email = request.form["email"].strip()
    if имя and email:
        бд = получить_бд()
        бд.execute("UPDATE пользователи SET имя=?, email=? WHERE id=?", (имя, email, uid))
        бд.commit()
        записать_в_журнал("ИЗМЕНЁН_ПОЛЬЗОВАТЕЛЬ", "OK", кто=session["админ"], кому=имя)
    return redirect(url_for("пользователи"))

@app.route("/users/toggle/<uid>", methods=["POST"])
@нужна_авторизация
def переключить_пользователя(uid):
    бд  = получить_бд()
    сто = бд.execute("SELECT * FROM пользователи WHERE id=?", (uid,)).fetchone()
    if сто:
        новый = 0 if сто["активен"] else 1
        бд.execute("UPDATE пользователи SET активен=? WHERE id=?", (новый, uid))
        if новый == 0:
            бд.execute("UPDATE ключи SET активен=0 WHERE пользователь=?", (uid,))
        бд.commit()
        действие = "ЗАБЛОКИРОВАН_ПОЛЬЗОВАТЕЛЬ" if новый == 0 else "РАЗБЛОКИРОВАН_ПОЛЬЗОВАТЕЛЬ"
        записать_в_журнал(действие, "OK", кто=session["админ"], кому=сто["имя"])
    return redirect(url_for("пользователи"))

@app.route("/users/delete/<uid>", methods=["POST"])
@нужна_авторизация
def удалить_пользователя(uid):
    бд = получить_бд()
    сто = бд.execute("SELECT имя FROM пользователи WHERE id=?", (uid,)).fetchone()
    бд.execute("DELETE FROM ключи WHERE пользователь=?", (uid,))
    бд.execute("DELETE FROM пользователи WHERE id=?", (uid,))
    бд.commit()
    if сто:
        записать_в_журнал("УДАЛЁН_ПОЛЬЗОВАТЕЛЬ", "OK", кто=session["админ"], кому=сто["имя"])
    return redirect(url_for("пользователи"))


# ── API-ключи ─────────────────────────────────────────────────

@app.route("/ключи")
@нужна_авторизация
def ключи():
    поиск  = request.args.get("поиск", "").strip()
    фильтр = request.args.get("фильтр", "все")
    бд = получить_бд()
    сегодня = datetime.date.today().isoformat()
    sql = "SELECT к.*, п.имя as владелец FROM ключи к JOIN пользователи п ON п.id=к.пользователь"
    params = []
    where  = []
    if поиск:
        where.append("(п.имя LIKE ? OR к.ключ LIKE ?)")
        params += [f"%{поиск}%", f"%{поиск}%"]
    if фильтр == "активные":
        where.append(f"к.активен=1 AND к.истекает>='{сегодня}'")
    elif фильтр == "заблокированные":
        where.append("к.активен=0")
    elif фильтр == "истёкшие":
        where.append(f"к.истекает<'{сегодня}'")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY к.создан DESC"
    список = бд.execute(sql, params).fetchall()
    польз  = бд.execute("SELECT * FROM пользователи WHERE активен=1 ORDER BY имя").fetchall()
    return render_template("ключи.html", список=список, польз=польз,
                           сегодня=сегодня, скрыть=скрыть_ключ,
                           поиск=поиск, фильтр=фильтр)

@app.route("/ключи/добавить", methods=["POST"])
@нужна_авторизация
def добавить_ключ():
    uid     = request.form["пользователь"]
    дней    = int(request.form.get("дней", 365))
    лимит   = int(request.form.get("лимит", 1000))
    описание= request.form.get("описание", "").strip()
    сейчас  = datetime.datetime.now().isoformat(timespec="seconds")
    истекает= (datetime.date.today() + datetime.timedelta(days=дней)).isoformat()
    новый_ключ = secrets.token_hex(32)
    бд = получить_бд()
    бд.execute("INSERT INTO ключи VALUES (?,?,?,?,?,1,?,0)",
               (новый_ключ, uid, описание, сейчас, истекает, лимит))
    бд.commit()
    владелец = бд.execute("SELECT имя FROM пользователи WHERE id=?", (uid,)).fetchone()
    записать_в_журнал("ВЫДАН_КЛЮЧ", "OK", кто=session["админ"],
                      кому=владелец["имя"] if владелец else uid, ключ=новый_ключ)
    return redirect(url_for("ключи"))

@app.route("/ключи/переключить/<key>", methods=["POST"])
@нужна_авторизация
def переключить_ключ(key):
    бд  = получить_бд()
    сто = бд.execute("SELECT активен FROM ключи WHERE ключ=?", (key,)).fetchone()
    if сто:
        новый = 0 if сто["активен"] else 1
        бд.execute("UPDATE ключи SET активен=? WHERE ключ=?", (новый, key))
        бд.commit()
        действие = "ЗАБЛОКИРОВАН_КЛЮЧ" if новый == 0 else "АКТИВИРОВАН_КЛЮЧ"
        записать_в_журнал(действие, "OK", кто=session["админ"], ключ=key)
    return redirect(url_for("ключи"))

@app.route("/ключи/продлить/<key>", methods=["POST"])
@нужна_авторизация
def продлить_ключ(key):
    дней = int(request.form.get("дней", 30))
    бд   = получить_бд()
    сто  = бд.execute("SELECT истекает FROM ключи WHERE ключ=?", (key,)).fetchone()
    if сто:
        база    = max(сто["истекает"], datetime.date.today().isoformat())
        новая_д = (datetime.date.fromisoformat(база) + datetime.timedelta(days=дней)).isoformat()
        бд.execute("UPDATE ключи SET истекает=? WHERE ключ=?", (новая_д, key))
        бд.commit()
        записать_в_журнал("ПРОДЛЁН_КЛЮЧ", "OK", кто=session["админ"], ключ=key)
    return redirect(url_for("ключи"))

@app.route("/ключи/удалить/<key>", methods=["POST"])
@нужна_авторизация
def удалить_ключ(key):
    бд = получить_бд()
    бд.execute("DELETE FROM ключи WHERE ключ=?", (key,))
    бд.commit()
    записать_в_журнал("УДАЛЁН_КЛЮЧ", "OK", кто=session["админ"], ключ=key)
    return redirect(url_for("ключи"))


# ── Журнал ────────────────────────────────────────────────────

@app.route("/журнал")
@нужна_авторизация
def журнал_страница():
    бд  = получить_бд()
    все = бд.execute("SELECT * FROM журнал ORDER BY время DESC LIMIT 300").fetchall()
    return render_template("журнал.html", журнал=все)


# ── Тестирование API ──────────────────────────────────────────

@app.route("/тест")
@нужна_авторизация
def тест_апи():
    бд = получить_бд()
    примеры = бд.execute(
        "SELECT к.ключ, п.имя FROM ключи к JOIN пользователи п ON п.id=к.пользователь WHERE к.активен=1 LIMIT 5"
    ).fetchall()
    return render_template("тест.html", примеры=примеры, скрыть=скрыть_ключ)

@app.route("/апи/проверить", methods=["POST"])
@нужна_авторизация
def проверить_доступ():
    данные   = request.get_json() or {}
    ключ_str = данные.get("ключ", "").strip()
    endpoint = данные.get("endpoint", "/api/data").strip()
    бд       = получить_бд()

    строка = бд.execute(
        "SELECT к.*, п.имя as имя_п, п.активен as польз_активен "
        "FROM ключи к JOIN пользователи п ON п.id=к.пользователь WHERE к.ключ=?",
        (ключ_str,)
    ).fetchone()

    def отказ(причина):
        записать_в_журнал("ПРОВЕРКА_ДОСТУПА", "DENIED",
                          кто=session.get("админ"), ключ=ключ_str,
                          endpoint=endpoint, причина=причина)
        return jsonify({"ок": False, "сообщение": причина,
                        "ответ": {"status": "error", "message": "Access denied", "reason": причина}})

    if not строка:
        return отказ("Ключ не найден")
    if not строка["польз_активен"]:
        return отказ("Пользователь заблокирован")
    if not строка["активен"]:
        return отказ("Ключ заблокирован")
    if строка["истекает"] < datetime.date.today().isoformat():
        return отказ("Срок действия ключа истёк")
    if строка["использован"] >= строка["лимит"]:
        return отказ("Превышен лимит запросов")

    бд.execute("UPDATE ключи SET использован=использован+1 WHERE ключ=?", (ключ_str,))
    бд.commit()
    записать_в_журнал("ПРОВЕРКА_ДОСТУПА", "OK",
                      кто=session.get("админ"), ключ=ключ_str, endpoint=endpoint)
    return jsonify({
        "ок": True,
        "сообщение": "Доступ разрешён",
        "ответ": {
            "status": "success",
            "user": строка["имя_п"],
            "endpoint": endpoint,
            "requests_remaining": строка["лимит"] - строка["использован"] - 1
        }
    })


# ── Запуск ────────────────────────────────────────────────────

if __name__ == "__main__":
    создать_базу()
    print("Сервер запущен.")
    print("http://127.0.0.1:5000")
    app.run(debug=False, port=5000)

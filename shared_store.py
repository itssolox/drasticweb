"""Data exchanged by the Railway Telegram worker and Render web service."""

import asyncio
import base64
import hashlib
import hmac
import io
import logging
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from PIL import Image, ImageOps

from d1_database import connect, statement as sql
from web_payments import check, field

COOKIE = "hm_session"
PENDING = "hm_login"
SESSION_SECONDS = 7 * 86400
LOGIN_SECONDS = 300


async def initialize():
    async with connect() as db:
        await db.batch(
            [
                sql("""CREATE TABLE IF NOT EXISTS store_logins(
                challenge TEXT PRIMARY KEY, browser TEXT UNIQUE NOT NULL,
                origin TEXT NOT NULL, expires INTEGER NOT NULL, user_id INTEGER,
                digest TEXT, attempts INTEGER DEFAULT 0, used INTEGER DEFAULT 0)"""),
                sql("CREATE INDEX IF NOT EXISTS store_login_limit ON store_logins(user_id,expires)"),
                sql("CREATE INDEX IF NOT EXISTS store_login_expiry ON store_logins(expires)"),
                sql("""CREATE TABLE IF NOT EXISTS store_sessions(
                digest TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires INTEGER NOT NULL)"""),
                sql("CREATE INDEX IF NOT EXISTS store_session_expiry ON store_sessions(expires)"),
                sql("""CREATE TABLE IF NOT EXISTS store_messages(
                id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                message TEXT NOT NULL, retry_at INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0)"""),
                sql("""CREATE TABLE IF NOT EXISTS store_artwork(
                product_id INTEGER PRIMARY KEY, jpeg TEXT NOT NULL)"""),
            ]
        )


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def code_digest(key, challenge, code):
    return hmac.new(key.encode(), f"store-otp:{challenge}:{code}".encode(), "sha256").hexdigest()


async def issue_code(token, uid):
    invalid = "This sign-in link expired or was used. Request a new code on the website."
    if not re.fullmatch(r"[A-Za-z0-9_-]{32}", token):
        return invalid
    challenge = hashed(token)
    code = f"{secrets.randbelow(1000000):06}"
    now = int(time.time())
    async with connect() as db:
        # One private Telegram account may claim each browser request once.
        result = await db.execute(
            """
            UPDATE store_logins SET user_id=?,digest=?
            WHERE challenge=? AND user_id IS NULL AND expires>? AND used=0
            AND (SELECT COUNT(*) FROM store_logins WHERE user_id=? AND expires>?)<5
            AND EXISTS(SELECT 1 FROM users WHERE user_id=? AND COALESCE(banned,0)=0)
            RETURNING origin
        """,
            (uid, code_digest(db.token, challenge, code), challenge, now, uid, now, uid),
        )
        row = await result.fetchone()
    if not row:
        return invalid + " If you requested several codes, wait five minutes."
    return (
        f"Hidden Marketplace sign-in code\n\n{code}\n\n"
        f"Enter this only at {row[0]}. It expires five minutes after the request. "
        "Never share the code. Ignore this message if you didn't request it."
    )


async def revoke(uid):
    async with connect() as db:
        await db.batch(
            [
                sql("DELETE FROM store_sessions WHERE user_id=?", (uid,)),
                sql("UPDATE store_logins SET used=1,digest=NULL WHERE user_id=?", (uid,)),
            ]
        )


async def user(request):
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    async with connect() as db:
        row = await (
            await db.execute(
                """
            SELECT u.user_id,u.balance_usd,u.balance_inr,u.banned FROM store_sessions s
            JOIN users u ON u.user_id=s.user_id WHERE s.digest=? AND s.expires>?
        """,
                (hashed(token), int(time.time())),
            )
        ).fetchone()
    check(not row or not row["banned"], "This account is unavailable.", 403)
    return dict(row) if row else None


async def auth(store, request, action, data):
    now = int(time.time())
    browser = hashed(request.cookies.get(PENDING, ""))
    previous = hashed(request.cookies.get(COOKIE, ""))
    store.cleanup()
    async with connect() as db:
        if action == "login":
            store.rate(("login", request.remote), 60)
            # The browser cookie is independent of the public Telegram deep link.
            link = secrets.token_urlsafe(24)
            secret = secrets.token_urlsafe(32)
            await db.batch(
                [
                    sql("DELETE FROM store_logins WHERE expires<=?", (now,)),
                    sql("DELETE FROM store_sessions WHERE expires<=?", (now,)),
                    sql("UPDATE store_logins SET used=1,digest=NULL WHERE browser=?", (browser,)),
                    sql(
                        "INSERT INTO store_logins(challenge,browser,origin,expires) VALUES(?,?,?,?)",
                        (hashed(link), hashed(secret), store.origin, now + LOGIN_SECONDS),
                    ),
                ]
            )
            response = web.json_response({"url": f"https://t.me/{store.h.BOT_USERNAME}?start=login_{link}"})
            store.cookie(response, PENDING, secret, LOGIN_SECONDS)
            return response
        if action == "logout":
            await db.batch(
                [
                    sql("DELETE FROM store_sessions WHERE digest=?", (previous,)),
                    sql("UPDATE store_logins SET used=1,digest=NULL WHERE browser=?", (browser,)),
                ]
            )
            response = web.json_response({})
            store.cookie(response, COOKIE, "", 0)
            store.cookie(response, PENDING, "", 0)
            return response

        code = field(data, "code", 6)
        login = await (
            await db.execute(
                """
            SELECT challenge,user_id,digest FROM store_logins
            WHERE browser=? AND origin=? AND used=0 AND attempts<5 AND expires>?
        """,
                (browser, store.origin, now),
            )
        ).fetchone()
        check(login, "Sign-in expired. Request another code.")
        check(login["user_id"], "Open Telegram and press Start to get your code.")
        expected = code_digest(db.token, login["challenge"], code)
        if not hmac.compare_digest(login["digest"], expected):
            await db.execute(
                "UPDATE store_logins SET attempts=attempts+1 WHERE browser=? AND used=0 AND attempts<5",
                (browser,),
            )
            check(False, "Incorrect code. Request a new one after five attempts.")
        session = secrets.token_urlsafe(32)
        # A failed claim rolls back session creation and the previous logout too.
        await db.batch(
            [
                sql(
                    """UPDATE store_logins SET used=1,digest=NULL
                WHERE browser=? AND used=0 AND digest=? AND expires>? AND attempts<5
                AND EXISTS(SELECT 1 FROM users u WHERE u.user_id=store_logins.user_id AND COALESCE(u.banned,0)=0)""",
                    (browser, expected, int(time.time())),
                    1,
                ),
                sql("DELETE FROM store_sessions WHERE digest=?", (previous,)),
                sql(
                    "INSERT INTO store_sessions(digest,user_id,expires) VALUES(?,?,?)",
                    (hashed(session), login["user_id"], now + SESSION_SECONDS),
                ),
            ]
        )
    response = web.json_response({"signed_in": True})
    store.cookie(response, PENDING, "", 0)
    store.cookie(response, COOKIE, session, SESSION_SECONDS)
    return response


async def web_settings(store):
    async with connect() as db:
        settings = await (
            await db.execute(
                "SELECT key,value FROM settings WHERE key IN ('store_bot_username','maintenance')"
            )
        ).fetchall()
    config = dict((row[0], row[1]) for row in settings)
    store.h.MAINTENANCE = config.get("maintenance") == "1"
    store.h.BOT_USERNAME = config.get("store_bot_username") or store.h.BOT_USERNAME


async def register_bot(store, username):
    await store.h.set_setting("store_bot_username", username)
    await refresh_origin(store)


async def refresh_origin(store):
    if store.configured_origin:
        return
    url = await store.h.get_setting("store_origin")
    if not url:
        return
    parsed = urlsplit(url)
    if (
        parsed.scheme == "https"
        and parsed.hostname
        and not (parsed.username or parsed.query or parsed.fragment or parsed.path)
    ):
        store.origin = url


async def enqueue(user_ids, message):
    # Telegram delivery must never turn an already-committed sale into an HTTP error.
    try:
        async with connect() as db:
            await db.batch(
                [
                    sql("INSERT INTO store_messages(user_id,message) VALUES(?,?)", (uid, message[:4000]))
                    for uid in user_ids
                ]
            )
    except Exception as exc:
        logging.error("Could not queue Telegram notification (%s)", type(exc).__name__)


async def relay_once(store, client):
    now = int(time.time())
    async with connect() as db:
        messages = await (
            await db.execute(
                "SELECT * FROM store_messages WHERE retry_at<=? AND attempts<8 ORDER BY id LIMIT 25", (now,)
            )
        ).fetchall()
    for item in messages:
        async with connect() as db:
            lease = await db.execute(
                "UPDATE store_messages SET retry_at=?,attempts=attempts+1 WHERE id=? AND retry_at<=?",
                (now + min(900, 60 * 2 ** item["attempts"]), item["id"], now),
            )
        if lease.rowcount != 1:
            continue
        try:
            await client.send_message(item["user_id"], item["message"], parse_mode=None)
        except Exception as exc:
            logging.warning("Telegram notification deferred (%s)", type(exc).__name__)
            continue
        async with connect() as db:
            await db.execute("DELETE FROM store_messages WHERE id=?", (item["id"],))


async def relay_loop(store, client):
    tick = 0
    while True:
        try:
            if tick % 6 == 0:
                await refresh_origin(store)
            await relay_once(store, client)
        except Exception as exc:
            logging.warning("Store sync deferred (%s)", type(exc).__name__)
        tick += 1
        await asyncio.sleep(10)


def product_jpeg(path):
    # Bound image size for both the Worker JSON request and D1 row.
    with Image.open(path) as image:
        if image.width * image.height > 25000000:
            raise ValueError("Image too large")
        image.thumbnail((1100, 700))
        out = io.BytesIO()
        ImageOps.exif_transpose(image).convert("RGB").save(out, "JPEG", quality=84, optimize=True)
    return base64.b64encode(out.getvalue()).decode("ascii")


async def save_artwork(pid, path):
    jpeg = await asyncio.to_thread(product_jpeg, path) if path else None
    async with connect() as db:
        await db.batch(
            [
                sql("DELETE FROM store_artwork WHERE product_id=?", (pid,)),
                *([sql("INSERT INTO store_artwork VALUES(?,?)", (pid, jpeg))] if jpeg else []),
                sql(
                    "UPDATE products SET image_file_id=? WHERE id=?",
                    (f"d1/{pid}.jpg" if jpeg else None, pid),
                    1,
                ),
            ]
        )
    # A new upload supersedes any locally cached copy of this D1 image.
    _artwork_cache(pid).unlink(missing_ok=True)


async def artwork(pid):
    async with connect() as db:
        row = await (
            await db.execute("SELECT jpeg FROM store_artwork WHERE product_id=?", (pid,))
        ).fetchone()
    return base64.b64decode(row[0]) if row else None


def _artwork_cache(pid):
    # Keep D1 photos separate from the legacy pictures shipped in each release.
    return Path(__file__).resolve().parent / "product_images" / "d1" / f"{int(pid)}.jpg"


async def local_artwork(pid):
    path = _artwork_cache(pid)
    image = await artwork(pid)
    if not image:
        return ""
    if not path.is_file() or path.read_bytes() != image:
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(image)
    return str(path)

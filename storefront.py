"""HTTP storefront for the standalone Render service or combined local process."""

import asyncio
import base64
import binascii
import io
import json
import logging
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import web
from PIL import Image
import deployment
import shared_store
from binance_pay import BinancePayError
from d1_database import connect, Conflict, IntegrityError, D1Error, statement as sql
from suppliers import SupplierError
from web_payments import Payments, Problem, amount, check, field, integer, now, qr_image, rows

ROOT = Path(__file__).resolve().parent
PUBLIC = ROOT / "store"
SESSION = "hm_session"
TTL = 7 * 86400


def public_product(p):
    item = {
        k: p.get(k)
        for k in (
            "id",
            "name",
            "description",
            "category_id",
            "price_usd",
            "price_inr",
            "stock",
            "active",
            "fulfillment",
            "warranty_days",
            "learn_more",
        )
    }
    item["supplier"] = bool(p.get("supplier_id"))
    item["on_demand"] = item["fulfillment"] == "manual" or (
        item["supplier"] and p.get("supplier_stock") is None and item["stock"] > 0
    )
    if p.get("image_file_id") and (
        str(p["image_file_id"]).startswith("d1/") or (ROOT / "product_images" / f"{p['id']}.jpg").is_file()
    ):
        item["image"] = f"/images/{p['id']}.jpg"
    return item


class Storefront:
    def __init__(self, host, origin=None, *, shared=False):
        self.shared = shared
        self.h = host
        self.payments = Payments(host)
        self.origin = (
            (origin or deployment.setting("STORE_URL") or deployment.setting("RENDER_EXTERNAL_URL"))
            .strip()
            .rstrip("/")
        )
        self.configured_origin = self.origin
        url = urlsplit(self.origin)
        if self.origin and (
            not url.hostname
            or url.username
            or url.path
            or url.query
            or url.fragment
            or not (
                url.scheme == "https"
                or (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1"))
            )
        ):
            raise ValueError("STORE_URL must be an HTTPS origin without a path.")
        self.secure = url.scheme == "https"
        self.sessions = {}
        self.challenges = {}
        self.limits = {}
        self.settings_lock = asyncio.Lock()

    async def telegram_code(self, token, uid):
        if self.shared:
            return await shared_store.issue_code(token, uid)
        return self.issue_code(token, uid)

    async def revoke(self, uid):
        if self.shared:
            await shared_store.revoke(uid)
            return
        for cache in (self.sessions, self.challenges):
            for key in list(cache):
                if cache[key].get("uid") == uid:
                    del cache[key]

    def cleanup(self):
        t = time.monotonic()
        for cache in (self.sessions, self.challenges, self.limits):
            for key in list(cache):
                if cache[key]["expires"] <= t:
                    del cache[key]

    def rate(self, key, max_count, seconds=60):
        item = self.limits.setdefault(key, dict(expires=time.monotonic() + seconds, count=0))
        item["count"] += 1
        check(item["count"] <= max_count, "Too many attempts. Please wait and try again.", 429)

    def issue_code(self, token, uid):
        self.cleanup()
        item = self.challenges.get(token)
        if not item or item.get("uid"):
            return "This link is expired or already used. Start a new sign-in on the website."
        try:
            self.rate(("otp", uid), 5, 300)
        except Problem as exc:
            return str(exc)
        code = f"{secrets.randbelow(1000000):06}"
        item.update(uid=uid, code=code)
        return (
            f"Hidden Marketplace sign-in code\n\n{code}\n\n"
            f"Enter this code only at {self.origin}. It expires five minutes after you start sign-in. "
            "Never share this code. If you didn't request it, ignore this message."
        )

    def cookie(self, response, name, value, age):
        response.set_cookie(
            name, value, httponly=True, secure=self.secure, samesite="Lax", path="/", max_age=age
        )

    async def auth(self, request, action, data):
        if self.shared:
            return await shared_store.auth(self, request, action, data)
        self.cleanup()
        if action == "login":
            self.rate(("login", request.remote), 60)
            check(len(self.challenges) < 4000, "Sign-in is busy. Please try again shortly.", 429)
            self.challenges.pop(request.cookies.get("hm_login"), None)
            token = secrets.token_urlsafe(24)
            self.challenges[token] = dict(expires=time.monotonic() + 300, attempts=0)
            response = web.json_response({"url": f"https://t.me/{self.h.BOT_USERNAME}?start=login_{token}"})
            self.cookie(response, "hm_login", token, 300)
            return response
        if action == "logout":
            self.sessions.pop(request.cookies.get(SESSION), None)
            self.challenges.pop(request.cookies.get("hm_login"), None)
            response = web.json_response({})
            self.cookie(response, SESSION, "", 0)
            self.cookie(response, "hm_login", "", 0)
            return response
        token = request.cookies.get("hm_login")
        item = self.challenges.get(token)
        check(item, "Sign-in expired. Request another code.")
        check(item.get("uid"), "Open Telegram and press Start to receive your code.")
        code = field(data, "code", 6)
        item["attempts"] += 1
        if item["attempts"] >= 5:
            del self.challenges[token]
        check(
            re.fullmatch("[0-9]{6}", code) and secrets.compare_digest(code, item["code"]),
            "Incorrect code. Request a new one after five attempts.",
        )
        self.challenges.pop(token, None)
        user = await self.h.get_user(item["uid"])
        check(user and not user["banned"], "This account is unavailable.", 403)
        self.sessions.pop(request.cookies.get(SESSION), None)
        session = secrets.token_urlsafe(32)
        self.sessions[session] = dict(uid=item["uid"], expires=time.monotonic() + TTL)
        response = web.json_response({"signed_in": True})
        self.cookie(response, SESSION, session, TTL)
        self.cookie(response, "hm_login", "", 0)
        return response

    async def user(self, request):
        if self.shared:
            return await shared_store.user(request)
        item = self.sessions.get(request.cookies.get(SESSION))
        if not item or item["expires"] <= time.monotonic():
            return None
        user = await self.h.get_user(item["uid"])
        check(user and not user["banned"], "This account is unavailable.", 403)
        return user

    async def application(self):
        @web.middleware
        async def headers(request, handler):
            try:
                response = await handler(request)
            except Problem as exc:
                response = web.json_response({"error": str(exc)}, status=exc.status)
            except Conflict:
                response = web.json_response(
                    {
                        "error": "Update could not be applied. Check current stock, balance or duplicate entries."
                    },
                    status=409,
                )
            except IntegrityError:
                response = web.json_response(
                    {"error": "Already submitted. Check your orders and balance."}, status=409
                )
            except (BinancePayError, self.h.DepositError):
                response = web.json_response(
                    {
                        "error": "Payment could not be verified. Check the network, amount and reference, then retry."
                    },
                    status=400,
                )
            except (D1Error, SupplierError, asyncio.TimeoutError):
                response = web.json_response(
                    {"error": "Service unavailable. Check your orders and balance before trying again."},
                    status=503,
                )
            except web.HTTPException:
                raise
            except Exception as exc:
                logging.error("Store request failed: %s (%s)", request.path, type(exc).__name__)
                response = web.json_response(
                    {"error": "Could not complete this request. Check your account or contact support."},
                    status=500,
                )
            response.headers.update(
                {
                    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'",
                    "Referrer-Policy": "no-referrer",
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "no-store" if request.path.startswith("/api/") else "no-cache",
                }
            )
            return response

        app = web.Application(middlewares=[headers], client_max_size=128 * 1024)
        if not self.origin:
            return app
        await shared_store.initialize()
        if self.shared:
            await shared_store.web_settings(self)
        await self.payments.init()
        for url in ("/", "/orders", "/wallet", "/admin", r"/p/{pid:\d+}"):
            app.router.add_get(url, self.page)
        for name in (
            "store.css", "store.js", "theme.js", "hero.svg", "market.svg", "mark.svg",
            "jakarta.woff2", "FONT-LICENSE.txt",
        ):
            app.router.add_get("/" + name, self.asset)
        app.router.add_get(r"/images/{pid:\d+}.jpg", self.image)
        app.router.add_get("/api/{action}", self.api)
        app.router.add_post("/api/{action}", self.api)
        return app

    async def page(self, request):
        return web.FileResponse(PUBLIC / "index.html")

    async def asset(self, request):
        return web.FileResponse(PUBLIC / request.path[1:])

    async def product_artwork(self, pid):
        return await shared_store.artwork(pid)

    async def image(self, request):
        pid = request.match_info["pid"]
        if len(pid) > 12:
            raise web.HTTPNotFound()
        product = await self.h.get_product(int(pid))
        if not product or not product.get("image_file_id"):
            raise web.HTTPNotFound()
        if not product["active"]:
            user = await self.user(request)
            if not user or user["user_id"] not in self.h.ADMIN_IDS:
                raise web.HTTPNotFound()
        if str(product["image_file_id"]).startswith("d1/"):
            content = await self.product_artwork(int(pid))
            if not content:
                raise web.HTTPNotFound()
            return web.Response(body=content, content_type="image/jpeg")
        return web.FileResponse(ROOT / "product_images" / f"{pid}.jpg")

    async def api(self, request):
        h = self.h
        action = request.match_info["action"]
        post = request.method == "POST"
        if self.shared and action in ("shop", "login", "buy", "start", "submit"):
            await shared_store.web_settings(self)
        data = {}
        if post:
            check(
                request.headers.get("Origin") == self.origin and request.content_type == "application/json",
                "Open the store at its configured address.",
                403,
            )
            try:
                data = await request.json()
            except ValueError:
                raise Problem("Invalid JSON.")
            check(isinstance(data, dict), "Invalid request.")
            if action in ("login", "verify", "logout"):
                return await self.auth(request, action, data)
        user = await self.user(request)
        uid = user["user_id"] if user else None
        admin = uid in h.ADMIN_IDS
        if not post and action == "shop":
            products, categories = await asyncio.gather(h.list_active_products(), h.list_categories())
            return web.json_response(
                dict(
                    products=[public_product(p) for p in products if p["price_usd"] or p["price_inr"]],
                    categories=[dict(id=c["id"], name=c["name"]) for c in categories],
                    user=(
                        dict(
                            id=uid, admin=admin, usd=user["balance_usd"] or 0, inr=user["balance_inr"] or 0
                        )
                        if uid
                        else None
                    ),
                    support="https://t.me/" + h.ADMIN_CONTACT.lstrip("@"),
                    bot="https://t.me/" + h.BOT_USERNAME,
                    methods=self.payments.methods(),
                    maintenance=h.MAINTENANCE and not admin,
                )
            )
        check(uid, "Please sign in with Telegram.", 401)
        if action.startswith("admin"):
            check(admin, "Administrator access required.", 403)
            if not post and action == "admin":
                products, orders, reviews, deposits = await asyncio.gather(
                    h.list_all_products(),
                    h.get_recent_orders(100),
                    self.payments.reviews(),
                    rows(
                        "SELECT id,user_id,token,amount,usd_value,created_at FROM deposits ORDER BY id DESC LIMIT 50"
                    ),
                )
                return web.json_response(
                    dict(
                        products=[public_product(p) for p in products],
                        orders=orders,
                        reviews=reviews,
                        methods=self.payments.methods(True),
                        deposits=deposits,
                    )
                )
            if not post and action == "admin-suppliers":
                suppliers = await rows(
                    """SELECT s.id,s.name,s.wallet_balance,COUNT(p.id) AS listing_count,
                       COALESCE(MAX(p.id),0) AS last_id FROM wholesale_suppliers s
                       LEFT JOIN products p ON p.supplier_id=s.id GROUP BY s.id ORDER BY s.name"""
                )
                payments = await rows("""SELECT d.id,COALESCE(s.name,'Removed supplier #' || d.supplier_id) AS name,
                    s.id IS NOT NULL AS connected,d.request_json,d.data FROM wholesale_deposits d
                    LEFT JOIN wholesale_suppliers s ON s.id=d.supplier_id ORDER BY d.id DESC LIMIT 50""")
                for r in payments:
                    r["amount"] = json.loads(r.pop("request_json"))["amount_usd"]
                    details = json.loads(r.pop("data") or "{}")
                    r["payment"] = {
                        k: details.get(k)
                        for k in (
                            "status",
                            "address",
                            "memo",
                            "network",
                            "pay_currency",
                            "pay_amount",
                            "expires_at",
                            "actually_paid",
                            "fees",
                        )
                    }
                return web.json_response(dict(suppliers=suppliers, payments=payments))
            check(post, "Invalid action.")
            if action == "admin-customer":
                customer = await h.get_user(integer(data.get("user")))
                check(customer, "Customer not found.", 404)
                return web.json_response(
                    {k: customer[k] for k in ("user_id", "balance_usd", "balance_inr", "banned")}
                )
            if action == "admin-networks":
                result = await h.SUPPLIERS.call(integer(data.get("id")), "GET", "/wallet/deposit-methods")
                return web.json_response({"networks": result})
            await self.manage(uid, action, data)
            h.invalidate_shop_cache()
            return web.json_response({"ok": True})

        if not post and action == "account":
            orders, reviews, deposits, current = await asyncio.gather(
                rows(
                    """SELECT o.id,o.product_id,o.created_at,o.status,o.email,o.amount,o.currency,
                        COALESCE(w.product_name,p.name,'Digital product') AS name,
                        CASE WHEN o.status='completed' THEN COALESCE(w.content,i.content) END AS content,
                        p.howto, w.quantity FROM orders o LEFT JOIN products p ON p.id=o.product_id
                        LEFT JOIN product_items i ON o.item_id=i.id AND i.sold_to=o.user_id
                        LEFT JOIN wholesale_orders w ON w.order_id=o.id
                        WHERE o.user_id=? ORDER BY o.id DESC LIMIT 100""",
                    (uid,),
                ),
                self.payments.reviews(uid),
                rows(
                    "SELECT token,amount,usd_value,created_at FROM deposits WHERE user_id=? ORDER BY id DESC LIMIT 30",
                    (uid,),
                ),
                self.payments.current(uid),
            )
            return web.json_response(
                dict(orders=orders, reviews=reviews, deposits=deposits, current=current)
            )
        check(post, "Unknown action.", 404)
        self.cleanup()
        self.rate(("post", uid), 45)
        if action in ("buy", "start", "submit"):
            check(admin or not h.MAINTENANCE, "The store is under maintenance.", 503)
        if action == "buy":
            result = await self.buy(uid, data)
        elif action == "start":
            self.rate(("reserve", uid), 10)
            async with self.settings_lock:
                result = await self.payments.start(uid, data)
            if result.get("qr") or result.get("address") and result["method"] != "binance":
                image = qr_image(result.pop("qr", None) or result["address"])
                result["image"] = "data:image/png;base64," + base64.b64encode(image).decode()
        elif action == "check":
            self.rate(("verify", uid), 12)
            result = await self.payments.verify(uid, data)
        elif action == "submit":
            self.rate(("manual", uid), 5, 600)
            result = await self.payments.submit_manual(uid, data)
            await h.notify_admins(f"Payment review requested by {uid}. Open the website admin panel.")
        elif action == "order":
            oid = integer(data.get("id"))
            order = await h.get_order(oid)
            check(order and order["user_id"] == uid, "Order unavailable.", 404)
            if order["status"] == "delivered":
                await h.mark_order_received(oid, uid)
            elif order["status"] == "awaiting_email":
                email = field(data, "value", 254)
                check(h.EMAIL_RE.fullmatch(email), "Enter a valid email.")
                await h.attach_order_email(oid, uid, email)
                await h.notify_admins(f"Order #{oid} is ready for email delivery.")
            elif order["status"] == "supplier_activation":
                try:
                    await h.SUPPLIERS.activate(oid, uid, field(data, "value", 500))
                except ValueError:
                    raise Problem("Check your activation details and try again.")
            else:
                raise Problem("Refresh to see the current order status.")
            result = {}
        else:
            raise Problem("Unknown action.", 404)
        return web.json_response(result)

    async def buy(self, uid, data):
        h = self.h
        pid = integer(data.get("id"))
        qty = integer(data.get("qty"), 99)
        currency = field(data, "currency")
        check(currency in ("usd", "inr"), "Invalid currency.")
        key = field(data, "receipt", 64)
        check(re.fullmatch(r"[a-f0-9-]{32,64}", key), "Invalid checkout.")
        if await rows("SELECT 1 FROM web_sales WHERE user_id=? AND receipt=?", (uid, key)):
            return {"ordered": True}
        p = await h.get_product(pid)
        check(p and p["active"], "Product unavailable.")
        places = 6 if currency == "usd" else 2
        expected = amount(data.get("total"), places, 10**-places, 1000000000)
        check(
            expected == round((p["price_" + currency] or 0) * qty, places),
            "The price changed. Refresh to review the new price.",
            409,
        )
        if p.get("supplier_id"):
            try:
                quote = await h.SUPPLIERS.checkout(uid, pid, currency, qty)
                check(quote["amount"] == expected, "The price changed. Refresh to review it.", 409)
                await h.SUPPLIERS.confirm(uid, quote["token"], checkout_key=key)
            except ValueError as exc:
                raise Problem(str(exc))
        else:
            email = None
            if p["fulfillment"] == "manual":
                email = field(data, "email", 254)
                check(qty == 1 and h.EMAIL_RE.fullmatch(email), "Enter a valid delivery email.")
            status, payload = await h._D1_WALLET.buy_product(
                uid, pid, currency, qty, checkout_key=key, expected=expected, email=email
            )
            check(
                status in ("ok", "ok_manual"),
                {
                    "out_of_stock": "There isn't enough stock. Any funds added remain in your wallet.",
                    "insufficient": "Add funds to your wallet to complete this purchase.",
                }.get(status, "Product changed. Refresh and try again."),
                409,
            )
            if status == "ok_manual":
                await h.notify_admins(f"Order #{payload['order_id']} is ready for email delivery.")
        h.invalidate_shop_cache()
        await h.notify_user(uid, "Order placed. View your delivery and order status in My Orders.")
        return {"ordered": True}

    async def manage(self, uid, action, data):
        h = self.h
        target = None
        if action == "admin-method":
            async with self.settings_lock:
                note = await self.payments.configure(data)
        elif action == "admin-balance":
            target = integer(data.get("user"))
            currency = field(data, "currency")
            check(currency in ("usd", "inr"), "Unknown currency.")
            delta = amount(data.get("delta"), 6 if currency == "usd" else 2, -10000000)
            check(delta and target != uid, "Enter a nonzero adjustment for a different user.")
            reason = field(data, "reason", 250)
            col = "balance_" + currency
            places = 6 if currency == "usd" else 2
            async with connect() as db:
                await db.batch(
                    [
                        sql(
                            f"UPDATE users SET {col}=ROUND(COALESCE({col},0)+?,{places}) WHERE user_id=? AND COALESCE({col},0)+?>=0",
                            (delta, target, delta),
                            1,
                        ),
                        sql(
                            "INSERT INTO admin_actions(admin_id,target_user,action,amount,note,created_at) VALUES(?,?,?,?,?,?)",
                            (uid, target, "web_balance_" + currency, delta, reason, now()),
                        ),
                    ]
                )
            await h.notify_user(
                target,
                f"Your {currency.upper()} balance was adjusted by {delta:+g}. Open your wallet for details.",
            )
            return
        elif action in ("admin-fund", "admin-supplier-refresh"):
            item = integer(data.get("id"))
            if action == "admin-fund":
                item = await h.SUPPLIERS.create_deposit(item, amount(data.get("amount"), 2, 0.01, 10000))
            note = str(item)
            try:
                await h.SUPPLIERS.refresh_deposit(item)
            except (SupplierError, ValueError):
                raise Problem(
                    f"Refresh supplier request #{item} to retry. Do not create another request.", 409
                )
        elif action == "admin-review":
            target = await self.payments.decide(uid, data)
            note = f"{data['kind']} {data['id']} {data['decision']}"
            await h.notify_user(
                target, f"Your payment was {data['decision']}. Check your wallet on the website."
            )
        elif action == "admin-category":
            note = str(await h.create_category(field(data, "name", 80)))
        elif action in ("admin-delete-product", "admin-delete-all", "admin-remove-supplier"):
            check(data.get("confirmed") is True, "Confirm removal first.")
            try:
                if action == "admin-delete-product":
                    pid = integer(data.get("id"))
                    await h.delete_product(pid)
                    note = f"product={pid}"
                elif action == "admin-delete-all":
                    check(data.get("confirmation") == "DELETE", "Type DELETE to confirm.")
                    count = integer(data.get("count"))
                    await h.SUPPLIERS.delete_all_products(count, integer(data.get("last_id")))
                    note = f"count={count}"
                else:
                    sid = integer(data.get("id"))
                    count = integer(data.get("count"), minimum=0)
                    await h.SUPPLIERS.remove_supplier(sid, count, integer(data.get("last_id"), minimum=0))
                    note = f"supplier={sid} count={count}"
            except ValueError as exc:
                raise Problem(str(exc), 409) from None
        elif action == "admin-product-photo":
            pid = integer(data.get("id"))
            check(await h.get_product(pid), "Product not found.", 404)
            encoded = field(data, "photo", 120000)
            try:
                photo = base64.b64decode(encoded, validate=True)
                await shared_store.save_artwork(pid, io.BytesIO(photo))
            except (binascii.Error, OSError, ValueError, Image.DecompressionBombError):
                raise Problem("Choose a valid product photo.") from None
            note = str(pid)
        elif action == "admin-product":
            pid = integer(data.get("id"), minimum=0)
            name = field(data, "name", 150)
            desc = field(data, "description", 4000, False)
            usd, inr = amount(data.get("usd"), 6), amount(data.get("inr"))
            check(usd or inr, "Enter at least one price.")
            category = integer(data.get("category"), minimum=0) or None
            check(not category or await h.get_category(category), "Category not found.")
            active = int(data.get("active") is True)
            warranty = integer(data.get("warranty"), 36500, 0)
            mode = field(data, "fulfillment")
            async with connect() as db:
                if pid:
                    p = await h.get_product(pid)
                    check(p and p["fulfillment"] == mode, "Product or delivery type changed.")
                    await db.execute(
                        """UPDATE products SET name=?,description=?,price_usd=?,price_inr=?,
                        category_id=?,active=?,warranty_days=? WHERE id=? AND deleted_at IS NULL""",
                        (name, desc, usd, inr, category, active, warranty, pid),
                    )
                else:
                    check(mode in ("instant", "manual"), "Invalid delivery type.")
                    r = await db.execute(
                        """INSERT INTO products(name,description,price_usd,price_inr,
                        category_id,active,warranty_days,fulfillment,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (name, desc, usd, inr, category, active, warranty, mode, now()),
                    )
                    pid = r.lastrowid
            note = str(pid)
        elif action == "admin-stock":
            pid = integer(data.get("id"))
            p = await h.get_product(pid)
            check(p and p["fulfillment"] == "instant" and not p.get("supplier_id"), "Invalid product.")
            items = [i.strip() for i in field(data, "items", 65000).splitlines() if i.strip()]
            check(0 < len(items) <= 100 and len(set(items)) == len(items), "Add up to 100 unique items.")
            async with connect() as db:
                await db.batch(
                    [
                        sql(
                            """INSERT INTO product_items(product_id,content,created_at)
                    SELECT ?,?,? WHERE NOT EXISTS (SELECT 1 FROM product_items WHERE product_id=? AND content=?)""",
                            (pid, item, now(), pid, item),
                            1,
                        )
                        for item in items
                    ]
                )
            note = f"{pid} x {len(items)}"
        elif action in ("admin-refund", "admin-deliver"):
            oid = integer(data.get("id"))
            order = await h.get_order(oid)
            check(order, "Order not found.")
            target = order["user_id"]
            if action == "admin-refund":
                status, _ = await h.refund_order(oid)
                check(status == "ok", "Already refunded or managed by the supplier.")
                await h.notify_user(target, f"Order #{oid} was refunded to your wallet.")
            else:
                check(await h.mark_order_mailed(oid), "Order is no longer awaiting delivery.")
                await h.notify_user(
                    target, f"Your invite for order #{oid} was sent. Please check your email."
                )
            note = str(oid)
        else:
            raise Problem("Unknown action.", 404)
        await h.log_admin_action(uid, target, action, None, note)

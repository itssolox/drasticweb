"""Render HTTP entry point. Never starts a Telegram listener."""

import os

from aiohttp import web

import deployment


async def application(host):
    store = host.STORE
    if not store.origin or not store.secure:
        raise RuntimeError("Set STORE_URL or deploy to Render with RENDER_EXTERNAL_URL.")
    if not deployment.setting("SUPPLIER_ENCRYPTION_KEY"):
        raise RuntimeError("Provide the existing SUPPLIER_ENCRYPTION_KEY on Render.")
    await host.init_db()
    await host.apply_settings_overrides()
    await host.PRODUCT_MONITOR.init_db()
    app = await store.application()

    async def health(request):
        return web.json_response({"status": "ok", "service": "store"})

    app.router.add_get("/healthz", health)
    # Prevent a temporary Render preview deployment from changing production links.
    if os.getenv("IS_PULL_REQUEST", "false").lower() != "true":
        await host.set_setting("store_origin", store.origin)
    return app


def main():
    deployment.role = "render"
    import bot

    web.run_app(application(bot), host="0.0.0.0", port=int(os.getenv("PORT", "10000")))


if __name__ == "__main__":
    main()

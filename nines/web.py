"""Web app + API for 9S. Also starts the Telegram bot when it is configured.

Run everything with:  python -m nines
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import CONVERSATION, Agent
from .config import Settings, load_settings

log = logging.getLogger("nines.web")
STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)


def create_app(settings: Settings | None = None, agent: Agent | None = None,
               start_telegram: bool = True) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.agent = agent or Agent.create(settings)
        app.state.agent.start_indexing()
        bot_task = None
        if start_telegram and settings.telegram_token:
            from .telegram_bot import TelegramBot

            bot = TelegramBot(app.state.agent, settings.telegram_token, settings.telegram_owner_id)
            bot_task = asyncio.create_task(bot.run())
        try:
            yield
        finally:
            if bot_task:
                bot_task.cancel()
            await app.state.agent.aclose()

    app = FastAPI(title="9S", lifespan=lifespan, docs_url=None, redoc_url=None)

    def check_auth(request: Request) -> None:
        if settings.web_token:
            sent = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
            if not secrets.compare_digest(sent.encode(), settings.web_token.encode()):
                raise HTTPException(401, "Wrong or missing password.")
        elif ((request.client.host if request.client else "") not in LOCAL_HOSTS
              or "x-forwarded-for" in request.headers):  # behind a proxy, "local" means nothing
            raise HTTPException(403, "Set WEB_TOKEN in .env to use 9S from other devices.")

    @app.get("/api/status", dependencies=[Depends(check_auth)])
    async def status(request: Request):
        return {"name": "9S", "providers": request.app.state.agent.router.available()}

    @app.get("/api/history", dependencies=[Depends(check_auth)])
    async def history(request: Request):
        return request.app.state.agent.memory.history(CONVERSATION, 60)

    @app.post("/api/chat", dependencies=[Depends(check_auth)])
    async def chat(body: ChatIn, request: Request):
        answer = await request.app.state.agent.reply(body.message, channel="web")
        return {"reply": answer.text, "provider": answer.provider, "tools": answer.tools_used}

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/sw.js")
    async def service_worker():
        return FileResponse(STATIC / "sw.js", media_type="text/javascript")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs URLs, and Telegram's contain the token
    settings = load_settings()
    if settings.host not in LOCAL_HOSTS and not settings.web_token:
        log.warning("HOST is %s but WEB_TOKEN is empty: other devices will be refused.", settings.host)
    print(f"\n  9S web app: http://{'localhost' if settings.host in LOCAL_HOSTS else settings.host}:{settings.port}\n")
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()

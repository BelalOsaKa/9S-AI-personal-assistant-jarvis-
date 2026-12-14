"""Telegram bot for 9S. Only the owner (TELEGRAM_OWNER_ID) can talk to it."""

from __future__ import annotations

import asyncio
import logging

import httpx

from .agent import Agent

log = logging.getLogger("nines.telegram")

MAX_LEN = 4000  # Telegram's limit is 4096 characters per message


def split_message(text: str, limit: int = MAX_LEN) -> list[str]:
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    parts.append(text)
    return [p for p in parts if p.strip()] or ["…"]


class TelegramBot:
    def __init__(self, agent: Agent, token: str, owner_id: str):
        self.agent = agent
        self.owner_id = owner_id.strip()
        self.api = f"https://api.telegram.org/bot{token}"
        self.client = httpx.AsyncClient(timeout=70)
        self.offset = 0

    async def call(self, method: str, **params) -> dict:
        resp = await self.client.post(f"{self.api}/{method}", json=params)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
        return data["result"]

    async def send(self, chat_id: int | str, text: str) -> None:
        for part in split_message(text):
            await self.call("sendMessage", chat_id=chat_id, text=part)

    async def handle(self, message: dict) -> None:
        chat_id = message["chat"]["id"]
        user_id = str(message.get("from", {}).get("id", ""))
        text = message.get("text") or message.get("caption") or ""
        if not self.owner_id:
            await self.send(chat_id, f"Hi! Your Telegram id is {user_id}.\n"
                                     f"Put TELEGRAM_OWNER_ID={user_id} in the .env file and restart 9S.")
            return
        if user_id != self.owner_id:
            log.warning("ignored message from stranger %s", user_id)
            return
        if not text:
            await self.send(chat_id, "I can only read text for now. Voice notes are coming soon.")
            return
        typing = asyncio.create_task(self._keep_typing(chat_id))
        try:
            answer = await self.agent.reply(text, channel="telegram")
        finally:
            typing.cancel()
        await self.send(chat_id, answer.text)

    async def _keep_typing(self, chat_id: int) -> None:
        try:
            while True:
                await self.call("sendChatAction", chat_id=chat_id, action="typing")
                await asyncio.sleep(4)
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def run(self) -> None:
        me = await self.call("getMe")
        log.info("Telegram bot @%s is listening", me.get("username"))
        await self.call("setMyCommands", commands=[
            {"command": "help", "description": "What I can do"},
            {"command": "fast", "description": "Quick answer"},
            {"command": "smart", "description": "Careful answer"},
            {"command": "facts", "description": "What I remember about you"},
            {"command": "docs", "description": "Documents I can search"},
            {"command": "reset", "description": "Fresh conversation"},
        ])
        while True:
            try:
                updates = await self.call("getUpdates", offset=self.offset, timeout=50,
                                          allowed_updates=["message"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Telegram polling error: %s", exc)
                await asyncio.sleep(5)
                continue
            for update in updates:
                self.offset = update["update_id"] + 1
                if "message" in update:
                    try:
                        await self.handle(update["message"])
                    except Exception:
                        log.exception("failed to handle a Telegram message")

    async def aclose(self) -> None:
        await self.client.aclose()


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs URLs, and Telegram's contain the token
    agent = Agent.create()
    if not agent.settings.telegram_token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in the .env file first.")
    agent.start_indexing()
    bot = TelegramBot(agent, agent.settings.telegram_token, agent.settings.telegram_owner_id)
    try:
        await bot.run()
    finally:
        await bot.aclose()
        await agent.aclose()


if __name__ == "__main__":
    asyncio.run(main())

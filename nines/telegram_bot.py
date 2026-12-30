"""Telegram bot for 9S. Only the owner (TELEGRAM_OWNER_ID) can talk to it."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

import httpx

from .agent import Agent
from .reminders import is_arabic
from .safety import yes_or_no

log = logging.getLogger("nines.telegram")

MAX_LEN = 4000  # Telegram's limit is 4096 characters per message
OLD_SECONDS = 600  # a message that waited longer than this isn't carried out before the owner says so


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


def _text(message: dict) -> str:
    return message.get("text") or message.get("caption") or ""


class TelegramBot:
    def __init__(self, agent: Agent, token: str, owner_id: str):
        self.agent = agent
        self.owner = owner_id.strip().lstrip("@")
        self.api = f"https://api.telegram.org/bot{token}"
        self.client = httpx.AsyncClient(timeout=70)
        self.offset = 0
        self.old: list[str] = []  # sent while 9S was off, and waiting for a yes

    async def call(self, method: str, **params) -> dict:
        resp = await self.client.post(f"{self.api}/{method}", json=params)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
        return data["result"]

    @property
    def owner_id(self) -> str:
        """The owner's Telegram number, or "" if it isn't known yet.

        TELEGRAM_OWNER_ID may be a @username. Usernames can change hands, so the first message
        from it links its number, and from then on only that number counts."""
        if not self.owner or self.owner.isdigit():
            return self.owner
        return self.agent.memory.get(self._link_key)

    @property
    def _link_key(self) -> str:
        return f"telegram_owner:{self.owner.lower()}"

    def _is_owner(self, sender: dict) -> bool:
        number = str(sender.get("id", ""))
        if not self.owner_id and number and str(sender.get("username", "")).lower() == self.owner.lower():
            self.agent.memory.set(self._link_key, number)
            log.info("linked the owner's Telegram account")
        return bool(number) and number == self.owner_id

    async def send(self, chat_id: int | str, text: str) -> None:
        for part in split_message(text):
            await self.call("sendMessage", chat_id=chat_id, text=part)

    async def _ask_about_old(self, chat_id: int, messages: list[dict]) -> None:
        """"Volume 100" from last night may be the last thing the owner wants now."""
        self.old += [_text(m) for m in messages]
        lines = [f"• {datetime.fromtimestamp(m['date'], self.agent.tools.tz):%d/%m %H:%M}  {_text(m)[:300]}" for m in messages]
        if is_arabic(" ".join(self.old)):
            await self.send(chat_id, "بعتذر لحضرتك، كنت مقفول لما الرسالة دي وصلت، فمعملتش حاجة منها:\n" + "\n".join(lines) + "\n\nتحب حضرتك أعمله دلوقتي؟ (نعم / لا)")
        else:
            await self.send(chat_id, "I was off when you sent this, sir, so I haven't done it:\n" + "\n".join(lines) + "\n\nShall I do it now? (yes / no)")

    async def handle_all(self, messages: list[dict]) -> None:
        """New messages, oldest first. The old ones from the owner are only asked about."""
        old = [m for m in messages if _text(m) and time.time() - m.get("date", time.time()) > OLD_SECONDS
               and m["chat"].get("type", "private") == "private" and self.owner and self._is_owner(m.get("from", {}))]
        for message in messages:
            if message not in old:
                try:
                    await self.handle(message)
                except Exception:
                    log.exception("failed to handle a Telegram message")
        if old:  # last, so that the owner's next message can be the answer
            await self._ask_about_old(old[0]["chat"]["id"], old)

    async def handle(self, message: dict) -> None:
        chat_id = message["chat"]["id"]
        if message["chat"].get("type", "private") != "private":
            return  # never answer in a group, where others would read it
        user_id = str(message.get("from", {}).get("id", ""))
        text = _text(message)
        if not self.owner:
            await self.send(chat_id, f"Hi! Your Telegram id is {user_id}.\n"
                                     f"Put TELEGRAM_OWNER_ID={user_id} in the .env file and restart 9S.")
            return
        if not self._is_owner(message.get("from", {})):
            log.warning("ignored message from stranger %s", user_id)
            return
        if not text:
            await self.send(chat_id, "I'm afraid I can only read text for now, sir.")
            return
        old, self.old = self.old, []
        wanted = yes_or_no(text) if old else None
        if wanted is False:
            await self.send(chat_id, "حاضر يا فندم، سبته." if is_arabic(text) else "Very good, sir. I shall leave it.")
            return
        for order in old if wanted else [text]:
            typing = asyncio.create_task(self._keep_typing(chat_id))
            try:
                answer = await self.agent.reply(order, channel="telegram")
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

    async def send_outbox(self) -> None:
        """Send reminders that went off. One stays in the outbox until Telegram accepts it."""
        for item in self.agent.reminders.outbox() if self.owner_id else []:
            await self.send(self.owner_id, item["text"])
            self.agent.reminders.outbox_sent(item["id"])

    async def _keep_sending(self) -> None:
        while True:
            try:
                await self.send_outbox()
                await asyncio.sleep(5)
            except Exception as exc:
                log.warning("couldn't send a reminder, trying again soon: %s", exc)
                await asyncio.sleep(30)

    async def run(self) -> None:
        sender = asyncio.create_task(self._keep_sending()) if self.owner else None
        try:
            await self._listen()
        finally:
            if sender:
                sender.cancel()

    async def _connect(self) -> dict:
        while True:  # the internet may not be there yet when the computer starts
            try:
                return await self.call("getMe")
            except Exception as exc:
                log.warning("can't reach Telegram, trying again soon: %s", exc)
                await asyncio.sleep(30)

    async def _listen(self) -> None:
        me = await self._connect()
        log.info("Telegram bot @%s is listening", me.get("username"))
        commands = [
            {"command": "help", "description": "What I can do"},
            {"command": "fast", "description": "Quick answer"},
            {"command": "smart", "description": "Careful answer"},
            {"command": "facts", "description": "What I remember about you"},
            {"command": "briefing", "description": "My day: events, reminders, emails"},
            {"command": "reminders", "description": "What I'll remind you about"},
            {"command": "log", "description": "What I did recently"},
            {"command": "docs", "description": "Documents I can search"},
            {"command": "reset", "description": "Fresh conversation"},
        ]
        try:
            await self.call("setMyCommands", commands=commands)
        except Exception as exc:  # it is only the menu, so it must not stop the bot
            log.warning("couldn't set the menu in Telegram: %s", exc or type(exc).__name__)
        failing = 0
        while True:
            try:
                updates = await self.call("getUpdates", offset=self.offset, timeout=50,
                                          allowed_updates=["message"])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not failing:  # once, not again and again while the internet is away
                    log.warning("Telegram can't be reached: %s", exc or type(exc).__name__)
                failing += 1
                await asyncio.sleep(min(5 * failing, 30))
                continue
            if failing:
                log.info("Telegram is back")
                failing = 0
            if updates:
                self.offset = updates[-1]["update_id"] + 1
                try:
                    await self.handle_all([u["message"] for u in updates if "message" in u])
                except Exception:
                    log.exception("failed to handle Telegram messages")

    async def aclose(self) -> None:
        await self.client.aclose()


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # it logs URLs, and Telegram's contain the token
    agent = Agent.create()
    if not agent.settings.telegram_token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN in the .env file first.")
    agent.start_background()
    bot = TelegramBot(agent, agent.settings.telegram_token, agent.settings.telegram_owner_id)
    try:
        await bot.run()
    finally:
        await bot.aclose()
        await agent.aclose()


if __name__ == "__main__":
    asyncio.run(main())

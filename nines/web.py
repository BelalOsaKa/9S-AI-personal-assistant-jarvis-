"""Web app + API for 9S. Also starts the Telegram bot when it is configured.

Run everything with:  python -m nines
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .study import speaks_arabic
from .agent import CONVERSATION, Agent
from .config import Settings, load_settings
from .speech import MAX_BYTES, SpeechError
from .voice import VoiceError

log = logging.getLogger("nines.web")
STATIC = Path(__file__).parent / "static"
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    spoken: bool = False
    open_mic: bool = False  # 9S wasn't called for this: the microphone stayed on after its answer


class FactIn(BaseModel):
    text: str = Field(min_length=1, max_length=400)


class TopicIn(BaseModel):
    topic: str = Field(min_length=2, max_length=500)


class EveryIn(BaseModel):
    every: int


class OnIn(BaseModel):
    on: bool


class VoiceIn(BaseModel):
    text: str = Field(min_length=1, max_length=1500)
    voice: str = Field(default="", max_length=30)


def from_this_computer(request: Request) -> bool:
    """False if a website in the owner's browser is behind the request. Such a site can point its own name at this
    computer, but the browser still says which name it used."""
    names = [urlsplit(f"//{request.headers.get('host', '')}").hostname]
    if origin := request.headers.get("origin"):
        names.append(urlsplit(origin).hostname)
    return all(name in LOCAL_HOSTS for name in names)


def create_app(settings: Settings | None = None, agent: Agent | None = None,
               start_telegram: bool = True) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.agent = agent or Agent.create(settings)
        app.state.agent.start_background()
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
        elif not from_this_computer(request):
            raise HTTPException(403, "Another website can't talk to 9S.")

    @app.get("/api/status", dependencies=[Depends(check_auth)])
    async def status(request: Request):
        return {"name": "9S", "providers": request.app.state.agent.router.available()}

    @app.get("/api/activity", dependencies=[Depends(check_auth)])
    async def activity(request: Request):
        """What 9S is doing at this moment, for the avatar. In a window also in words, so the owner can follow it."""
        tools = request.app.state.agent.tools
        return {"tool": tools.doing, "driving": tools.turn.driving and bool(tools.doing), "step": tools.step}

    @app.post("/api/stop", dependencies=[Depends(check_auth)])
    async def stop(request: Request):
        """Stop working in the owner's windows."""
        return {"stopped": request.app.state.agent.stop()}

    @app.get("/api/history", dependencies=[Depends(check_auth)])
    async def history(request: Request):
        return request.app.state.agent.memory.history(CONVERSATION, 60)

    @app.get("/api/reminders", dependencies=[Depends(check_auth)])
    async def reminders(request: Request, after: int = 0):
        return request.app.state.agent.memory.reminders_after(CONVERSATION, after)

    @app.post("/api/chat", dependencies=[Depends(check_auth)])
    async def chat(body: ChatIn, request: Request):
        answer = await request.app.state.agent.reply(body.message, channel="web", spoken=body.spoken,
                                                      open_mic=body.spoken and body.open_mic)
        return {"reply": answer.text, "provider": answer.provider, "tools": answer.tools_used,
                "saved": answer.saved, "ignored": answer.ignored, "goodbye": answer.goodbye}

    # ---- for the apps ----
    @app.post("/api/speech", dependencies=[Depends(check_auth)])
    async def speech(request: Request, voice: str = ""):
        """A WAV recording in, the words out. |voice| will read the answer."""
        sound = bytearray()
        async for part in request.stream():
            sound += part
            if len(sound) > MAX_BYTES:
                raise HTTPException(413, "That recording is too long.")
        if sound[:4] != b"RIFF":
            raise HTTPException(400, "That isn't a WAV recording.")
        try:
            text, named = await request.app.state.agent.speech.transcribe(bytes(sound))
            if text and voice:
                request.app.state.agent.voice.warm(voice)
            return {"text": text, "named": named, "arabic": request.app.state.agent.speaks_arabic(text)}
        except SpeechError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.post("/api/voice", dependencies=[Depends(check_auth)])
    async def voice(request: Request, body: VoiceIn):
        """Words in, sound out while it is being made: 24 kHz, 16 bit, one channel, without a header."""
        try:
            sound = await request.app.state.agent.voice.say(body.text, body.voice)
        except VoiceError as exc:
            raise HTTPException(502, str(exc)) from exc
        return StreamingResponse(sound, media_type="application/octet-stream")

    @app.get("/api/sync", dependencies=[Depends(check_auth)])
    async def sync(request: Request, after: int = 0):
        agent = request.app.state.agent
        return {**agent.memory.sync(CONVERSATION, after), "waiting": agent.waiting_for("web")}

    @app.get("/api/reminders/active", dependencies=[Depends(check_auth)])
    async def active_reminders(request: Request):
        keys = ("id", "text", "due", "repeat")
        return [{k: r[k] for k in keys} for r in request.app.state.agent.reminders.active()]

    @app.delete("/api/reminders/{reminder_id}", dependencies=[Depends(check_auth)])
    async def cancel_reminder(reminder_id: int, request: Request, later: BackgroundTasks):
        agent = request.app.state.agent
        if not agent.reminders.cancel(reminder_id):
            raise HTTPException(404, "That reminder is already gone.")
        agent.tools.log.add("app", "cancel_reminder", {"reminder_id": reminder_id}, "done by owner")
        later.add_task(agent.tools.clean_calendar)  # the app doesn't have to wait for Google
        return {"ok": True}

    @app.get("/api/facts", dependencies=[Depends(check_auth)])
    async def facts(request: Request):
        return request.app.state.agent.memory.facts(500)

    @app.put("/api/facts/{fact_id}", dependencies=[Depends(check_auth)])
    async def change_fact(fact_id: int, body: FactIn, request: Request):
        agent = request.app.state.agent
        if not agent.memory.update_fact(fact_id, agent.redactor.clean(body.text), "told"):
            raise HTTPException(404, "That fact is gone.")
        agent.tools.log.add("app", "update_fact", {"fact_id": fact_id}, "done by owner")
        return {"ok": True}

    @app.get("/api/training", dependencies=[Depends(check_auth)])
    async def training(request: Request):
        return request.app.state.agent.trainer.progress()

    @app.delete("/api/facts/{fact_id}", dependencies=[Depends(check_auth)])
    async def delete_fact(fact_id: int, request: Request):
        agent = request.app.state.agent
        if not agent.memory.delete_fact(fact_id):
            raise HTTPException(404, "That fact is already gone.")
        agent.tools.log.add("app", "forget", {"fact_id": fact_id}, "done by owner")
        return {"ok": True}

    def studies(request: Request):
        study = request.app.state.agent.study
        if not study:
            raise HTTPException(404, "Studying is off.")
        return study

    @app.get("/api/topics", dependencies=[Depends(check_auth)])
    async def topics(request: Request):
        study = studies(request)
        return {"topics": study.topics(), "now": study.now}

    @app.post("/api/topics", dependencies=[Depends(check_auth)])
    async def add_topic(body: TopicIn, request: Request):
        agent = request.app.state.agent
        try:
            name, _ = studies(request).add(agent.redactor.clean(body.topic), speaks_arabic(body.topic))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        agent.tools.log.add("app", "study_topic", {"topic": name}, "done by owner")
        return {"name": name}

    @app.put("/api/topics/{topic_id}", dependencies=[Depends(check_auth)])
    async def change_topic(topic_id: int, body: EveryIn, request: Request):
        if not studies(request).set_every(topic_id, body.every):
            raise HTTPException(404, "That topic is gone.")
        return {"ok": True}

    @app.post("/api/topics/{topic_id}/again", dependencies=[Depends(check_auth)])
    async def study_again(topic_id: int, request: Request):
        if not studies(request).again(topic_id):
            raise HTTPException(404, "That topic is gone.")
        return {"ok": True}

    @app.delete("/api/topics/{topic_id}", dependencies=[Depends(check_auth)])
    async def delete_topic(topic_id: int, request: Request):
        if not studies(request).delete(topic_id):
            raise HTTPException(404, "That topic is already gone.")
        request.app.state.agent.tools.log.add("app", "delete_topic", {"topic_id": topic_id}, "done by owner")
        return {"ok": True}

    @app.get("/api/doings", dependencies=[Depends(check_auth)])
    async def doings(request: Request):
        """Routines, work in the background, and warnings."""
        tools = request.app.state.agent.tools
        return {"routines": [{"id": r["id"], "name": r["name"], "enabled": r["enabled"], "at": r["at"],
                              "about": tools.routines.describe(r).removeprefix(r["name"]).strip(" :")} for r in tools.routines.all()],
                "jobs": tools.jobs.list(), "step": tools.jobs.step, "alerts": tools.alerts.settings()}

    @app.post("/api/routines/{routine_id}/run", dependencies=[Depends(check_auth)])
    async def run_routine(routine_id: int, request: Request):
        tools = request.app.state.agent.tools
        r = tools.routines.get(routine_id)
        if not r:
            raise HTTPException(404, "That routine is gone.")
        return {"done": await tools.start_routine(r)}

    @app.put("/api/routines/{routine_id}", dependencies=[Depends(check_auth)])
    async def switch_routine(routine_id: int, body: OnIn, request: Request):
        if not request.app.state.agent.tools.routines.enable(routine_id, body.on):
            raise HTTPException(404, "That routine is gone.")
        return {"ok": True}

    @app.delete("/api/routines/{routine_id}", dependencies=[Depends(check_auth)])
    async def delete_routine(routine_id: int, request: Request):
        if not request.app.state.agent.tools.routines.delete(routine_id):
            raise HTTPException(404, "That routine is already gone.")
        return {"ok": True}

    @app.delete("/api/jobs/{job_id}", dependencies=[Depends(check_auth)])
    async def delete_job(job_id: int, request: Request):
        """Stops it too, if it is running."""
        if not request.app.state.agent.tools.jobs.delete(job_id):
            raise HTTPException(404, "That job is already gone.")
        return {"ok": True}

    @app.put("/api/alerts/{kind}", dependencies=[Depends(check_auth)])
    async def switch_alert(kind: str, body: OnIn, request: Request):
        if not request.app.state.agent.tools.alerts.switch(kind, body.on):
            raise HTTPException(404, "There is no such warning.")
        return {"ok": True}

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

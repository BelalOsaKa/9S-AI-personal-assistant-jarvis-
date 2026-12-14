# 9S — personal AI assistant

9S is your own assistant, built from scratch in Python. It talks Arabic and English,
searches the internet, remembers what you tell it, and is free to run.

**So far:** the brain, memory, web search, your documents, a web app you can install
on your phone or PC, and a Telegram bot.

## How it works

```
 Telegram ─┐
 Web app  ─┼──► agent.py  (thinks, uses tools, answers)
 Terminal ─┘        │
          ┌─────────┼──────────────┐
       llm.py    tools.py       memory.py
   free AI APIs  web search,    SQLite file:
   with automatic read pages,   your facts and
   fallback      remember, time all conversations
```

| File | What it does |
|---|---|
| `nines/llm.py` | Talks to Gemini, Groq, Cerebras, OpenRouter, Ollama. If one fails or hits its free limit, it moves on to the next. |
| `nines/agent.py` | The thinking loop: builds context, asks the AI, runs tools, answers. Commands like `/fast`. |
| `nines/memory.py` | Long-term memory in `data/9s.db`. Arabic search ignores diacritics. |
| `nines/tools.py` | Tools 9S can use: `web_search`, `read_webpage`, `remember`, `forget`, `search_memory`, `get_datetime`. |
| `nines/documents.py` | Searchable index of your files, by words and by meaning. Kept in `data/docs.db`. |
| `nines/readers.py`, `nines/pdf_text.py` | Read PDF, Word, PowerPoint and text files, with correct Arabic order. |
| `nines/persona.py` | 9S's personality and rules (edit this to change how it talks). |
| `nines/web.py` | Web app + API. Also starts the Telegram bot. |
| `nines/telegram_bot.py` | Telegram bot that only answers you. |
| `nines/static/` | The web app page (installable as an app). |

## 1. Get free AI keys (you need at least one)

Sign up on these sites yourself and create a key. Gemini alone is enough to start.

| Provider | Why | Where |
|---|---|---|
| **Google Gemini** | Main brain, strong in Arabic | https://aistudio.google.com/apikey |
| **Groq** | Very fast replies (`/fast`) | https://console.groq.com/keys |
| **Cerebras** | Very fast, big daily limit | https://cloud.cerebras.ai |
| **OpenRouter** | Backup free models | https://openrouter.ai/keys |

> Free tiers may use your messages to improve their models. Don't send passwords or
> anything very private to 9S.

## 2. Set up

In PowerShell, inside this folder:

```powershell
Copy-Item .env.example .env
notepad .env
```

Paste your keys after the `=` signs in `.env` and save. **Never share or upload `.env`**, and never put
keys in `.env.example`: git tracks that file, so they could end up on GitHub.

Free Gemini models are often overloaded. `GEMINI_MODEL` lists several; if one is slow or at its limit,
9S uses the next. A second provider (Groq is quick to set up) makes 9S more reliable still.

(The Python environment `.venv` is already created. On a new machine:
`python -m venv .venv` then `.venv\Scripts\python -m pip install -r requirements.txt`.)

## 3. Run

Web app + Telegram bot:

```powershell
.venv\Scripts\python -m nines
```

Then open http://localhost:8909. In Chrome or Edge you can install it as an app (⊕ icon in the address bar).

Chat in the terminal instead:

```powershell
.venv\Scripts\python -m nines.cli
```

## 4. Telegram bot

1. In Telegram, message **@BotFather**, send `/newbot`, pick a name (e.g. *9S*) and copy the token.
2. Put it in `.env` as `TELEGRAM_BOT_TOKEN=...` and start 9S.
3. Message your bot. It replies with your Telegram id.
4. Put that in `.env` as `TELEGRAM_OWNER_ID=...` and restart. Now 9S answers only you.

## 5. Your documents

9S can search and read PDF, Word (`.docx`), PowerPoint (`.pptx`), `.txt` and `.md` files. Either:

- copy files into the `documents` folder of this project, or
- list your own folders in `.env`, separated by `;`:
  `DOCS_DIRS=D:\University;C:\Users\you\Documents\Notes`

9S checks for new, changed and deleted files every 10 minutes while it runs. It never changes your files.
Then ask things like *"what does my physics lecture say about entropy?"* or *"لخص المحاضرة الثالثة"*.

- **Privacy:** the index and the search run on this computer, but the passages 9S needs for an answer
  are sent to the free AI provider. Don't include folders with very private files.
- Files with names like *password*, *secret* or *كلمة السر* are skipped, and so are hidden folders.
- Scanned PDFs (photos of pages) have no text, so 9S can't read them yet. `/docs` lists them.
- Old `.doc` and `.ppt` files: save them as `.docx` / `.pptx` first.

## Commands (web, Telegram, terminal)

| Command | |
|---|---|
| `/fast <message>` | Quick answer from the fastest model |
| `/smart <message>` | Careful answer from the smartest model |
| `/facts` | What 9S remembers about you |
| `/docs` | Which documents 9S can search, and any it couldn't read |
| `/index` | Check your folders for new documents now |
| `/reset` | Fresh conversation (facts are kept) |
| `/help` | Help |

Tell 9S things like *"my exam is on Sunday"* or *"I prefer short answers"*, and it saves them as facts.
Ask it to forget a wrong fact and it deletes it.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

## Roadmap

- [x] **Phase 1:** brain with free-AI fallback, memory, web search, web app, Telegram
- [x] **Phase 2:** your documents — university files and notes, Arabic and English
- [ ] **Phase 3:** Gmail and Calendar, then reminders and a daily briefing
- [ ] **Phase 4:** move to a free always-on server (Oracle Cloud Always Free) with HTTPS
- [ ] **Phase 5:** WhatsApp (own number, texts + voice notes) and voice ("Hey 9S")
- [ ] **Phase 6:** laptop helper app so 9S can open apps and manage files, with your approval

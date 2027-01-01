# 9S — personal AI assistant

9S is your own assistant, built from scratch in Python. It talks Arabic and English,
searches the internet, remembers what you tell it, and is free to run.

**So far:** the brain, memory, web search, your documents, reminders, Google Calendar, Gmail, a safety layer,
control of your Windows computer, a Windows app, a web page and a Telegram bot.

## How it works

```
 Apps, web ─┐
 Telegram  ─┼──► agent.py  (thinks, uses tools, answers)
 Terminal  ─┘        │
          ┌─────────┼──────────────┐
       llm.py    tools.py       memory.py
   free AI APIs  web search,    SQLite file:
   with automatic read pages,   your facts and
   fallback      remember, time all conversations
```

| File | What it does |
|---|---|
| `nines/llm.py` | Talks to Gemini, Groq, Cerebras, OpenRouter, Ollama. If one fails or hits its free limit, it moves on to the next. |
| `nines/claude_code.py` | Asks Claude for harder work, through Claude Code signed in with your own plan. |
| `nines/think.py` | Decides which messages are hard, doubt an answer, or hold several orders. |
| `nines/calculate.py` | The calculator for sums, dates and counts. It can't reach files, programs or the internet. |
| `nines/exam.py` | The same test questions every time, to see if 9S got smarter. |
| `nines/quick.py` | Makes laptop orders quick: finds and lists files without an AI, and says "done" itself. |
| `nines/agent.py` | The thinking loop: builds context, asks the AI, runs tools, answers. Commands like `/fast`. |
| `nines/memory.py` | Long-term memory in `data/9s.db`. Arabic search ignores diacritics. |
| `nines/tools.py` | Tools 9S can use: `web_search`, `read_webpage`, `remember`, `forget`, `search_memory`, `get_datetime`, reminders and documents. |
| `nines/computer.py` | Apps, websites, volume, media, screenshots, power and files on Windows. It can't run commands. |
| `nines/orders.py` | Simple orders like "volume down", understood without an AI. |
| `nines/safety.py` | Hides secrets from the AI, asks you before risky actions, keeps the action log. |
| `nines/google.py` | Reads Google Calendar and Gmail, and sends email after your yes. |
| `nines/events.py` | Adds, changes and deletes events in Google Calendar. |
| `nines/briefing.py` | The morning briefing. |
| `nines/reminders.py` | Saves reminders and delivers them when they are due. |
| `nines/documents.py` | Searchable index of your files, by words and by meaning. Kept in `data/docs.db`. |
| `nines/readers.py`, `nines/pdf_text.py` | Read PDF, Word, PowerPoint and text files, with correct Arabic order. |
| `nines/persona.py` | 9S's personality and rules (edit this to change how it talks). |
| `nines/web.py` | Web app + API. Also starts the Telegram bot. |
| `nines/telegram_bot.py` | Telegram bot that only answers you. |
| `nines/choose.py` | Which tools fit a message, so the AI gets less to read and answers sooner. |
| `nines/backup.py` | The daily backup, and putting one back. |
| `nines/static/` | The web page. |
| `app/` | The Windows app, later also Android and Linux (Flutter). |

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

### The Windows app

Install it once, and again after an update:

```powershell
powershell -ExecutionPolicy Bypass -File app\install-windows.ps1
```

Then open **9S** from the Start menu. It starts everything by itself, Telegram bot included, so you don't need a
terminal.

- Closing the window keeps 9S next to the clock, so reminders still pop up. To stop it, right-click the icon and
  choose **Quit**.
- Settings → **Start with Windows** starts it quietly when you sign in.
- The same chat shows up in the app, the web page and Telegram.
- If it says 9S didn't start, the reason is in `data\9s.log`.
- Keep this folder: the app runs 9S from here. If you move it, change *9S folder* in Settings.

To build the app yourself: `cd app`, then `flutter build windows` (needs Flutter and the Visual Studio C++ build tools).

### Without the app

Web page + Telegram bot:

```powershell
.venv\Scripts\python -m nines
```

Then open http://localhost:8909.

Chat in the terminal instead:

```powershell
.venv\Scripts\python -m nines.cli
```

## 4. Telegram bot

1. In Telegram, message **@BotFather**, send `/newbot`, pick a name (e.g. *9S*) and copy the token.
2. Put it in `.env` as `TELEGRAM_BOT_TOKEN=...` and start 9S.
3. Put your own Telegram username in `.env` as `TELEGRAM_OWNER_ID=@yourname` and start 9S again.
4. Send your bot any message. That links your account: from then on it answers only you, and can send you
   reminders. (No username? Leave it empty, message the bot, and it tells you the number to put there.)

What you sent while 9S was off isn't carried out late: if it is more than ten minutes old, 9S asks first.

## 5. Your documents

9S can search and read PDF, Word (`.docx`), PowerPoint (`.pptx`), `.txt` and `.md` files. The easiest way: tell it which folder,
such as *"read my Control lectures folder"* or *"وصل فولدر المحاضرات"*. *"Disconnect the Control folder"* makes it forget what it
read; your files stay. It refuses a whole drive, and folders with more than 3,000 files to read. You can also:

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

## 6. Reminders

Just ask: *"remind me tomorrow at 8 pm to study physics"*, *"فكرني كل يوم الساعة ١٠ آخد الدواء"*,
*"move it to 9"*, *"cancel it"*. They can repeat daily or weekly.

- The line starting with **▸ ⏰** is written by 9S's code, not by the AI. If it's there, the reminder is saved.
  If it's missing, nothing was set, whatever the AI says. When the AI promises a reminder without setting it, 9S sends it
  back to do so, and warns you if it still didn't.
- **Appointments:** after "I have the dentist tomorrow at 4, don't let me forget it", it reminds you an hour before, unless you say when.
- They arrive in the Windows app as notifications, on Telegram, and in the open web page (press **Turn on alerts**).
- **9S must be running.** If it was off, you get the reminder late, when it starts again.
- Times use `TIMEZONE` in `.env`.

## 7. Safety

These rules are in the code (`nines/safety.py`), so they don't depend on the AI behaving well.

- **Secrets are hidden** before any text goes to an AI, and from the saved chat: passwords, card numbers,
  login codes, API keys, Egyptian national ID numbers, and the keys in your `.env`. It can miss some, such as a
  password that is an ordinary word ("my password is sunshine"), so still avoid sending secrets.
- **Your order is enough for most things. Only critical ones wait for your "yes"** (or «نعم»): sending an email (you see
  the full text first), restart and shutdown, deleting a folder with more than 20 files, more than five deletions at once or a
  whole series of events. 9S also asks if you didn't clearly order it, or before it changes or deletes something after
  reading a web page, a file or an email. Any other message cancels it.
- **Text from pages and files is marked as untrusted**, and 9S only opens links that came from you or a search.
- **`/log`** shows the last things 9S did.

## 8. Google Calendar and Gmail

Both are optional, and you put the two secrets in `.env` yourself. Use a personal Google account: schools often
block these two features.

> **Privacy:** to answer about your mail or calendar, 9S sends the parts it needs to the free AI provider, which may
> use them to improve its models. Login codes, passwords and links are removed first, the rest is not. If that
> isn't OK for your mail, connect only the calendar.

**Calendar** (with this link alone 9S can read it; with Gmail below he can change it too)

1. On a computer, open [Google Calendar settings](https://calendar.google.com/calendar/r/settings) and click your calendar
   on the left.
2. Under *Integrate calendar*, copy the **Secret address in iCal format**.
3. Put it in `.env` as `GOOGLE_CALENDAR_ICS=...`. Anyone with this link can read your calendar, so never share it.

With Gmail connected on the **same Google account**, 9S also adds, changes and deletes events: *"remind me tomorrow at 5 to call
Ahmed"*, *"ضيف امتحان الكنترول يوم الأحد الساعة 10"*, *"move the dentist to Monday"*, *"gym every Tuesday at 6 until June"*.

- Adding, changing and deleting happen right away. Only deleting a whole series of events waits for your yes.
- Reminders go in the calendar too, so your phone rings even when the laptop is off. Ones less than two hours away stay in 9S only.
- Events with other people in them are left to you, because Google would write to them.
- Without Gmail, 9S gives you a link with everything filled in, and you press Save.

This uses the older way into Google Calendar that still accepts app passwords. Google can close it one day; then 9S goes back to
reading and to the link.

**Gmail**

1. Turn on [2-Step Verification](https://myaccount.google.com/signinoptions/twosv) for your Google account.
2. Create an app password called *9S* at https://myaccount.google.com/apppasswords
3. Put both in `.env`: `GMAIL_ADDRESS=...` and `GMAIL_APP_PASSWORD=...` (the 16 letters, not your normal password).

An app password opens your whole mailbox, so keep it only in `.env`. You can delete it on the same page at any
time, which cuts 9S off at once. 9S never deletes, moves or marks your mail.

To see if it works, run this in the project folder. It shows only counts, not your events or mail:

```powershell
.venv\Scripts\python.exe -m nines --check-google
```

Then restart 9S and ask: *"عندي ايه بكرة؟"*, *"any important emails today?"*, *"reply to Ahmed that I'll be late"*.

## 9. Morning briefing

With Calendar or Gmail connected, 9S sends you your day every morning: events, reminders and emails that need
attention. Set the time with `BRIEFING_TIME=08:00` in `.env` (empty = off), or type `/briefing` at any time.
Without internet at that time, it waits and comes when you are online again, up to four hours later.

## Without internet

9S notices within a few seconds and says so. Your routines, simple orders such as "open Word" or "volume 40", and reminders that
are already set still work when you type or press them. Understanding your voice and answering questions need the internet.

## Claude for harder work (optional)

If you have a paid Claude plan (Pro is enough), 9S can use Claude for the harder things. It starts Claude Code on this computer,
signed in with your own account, and never sees the sign-in. This is for your own 9S only: if you give 9S to other people, they
need their own sign-in or an API key.

1. Install Claude Code in PowerShell: `irm https://claude.ai/install.ps1 | iex`
2. Sign in with the account that has your plan: `claude auth login`
3. Put `CLAUDE_CODE=1` in `.env`.
4. Check it: `.venv\Scripts\python.exe -m nines --check-claude`. This sends Claude one small question.
5. Quit 9S from the tray icon and open it again.

- **What goes to Claude:** background work such as reports, messages that start with `/smart`, typed questions that need thought
  ("explain", "compare", "اشرح", "قارن", or a long message), and anything where you say "ask Claude" or "think carefully"
  ("اسأل كلود", "فكر كويس"), also by voice. Everything else stays with the free services, and so does the voice itself.
- **Your limits:** they are shared with your own work in Claude. 9S stops at Claude's first warning until the limit starts again,
  and after 50 requests a day (`CLAUDE_DAILY`). One report can take about ten. The free services take over meanwhile.
- **Cost:** 9S never uses an API key for this. If you turned on extra paid usage in your Claude account, Claude could charge for
  what goes over the limit, so leave that off to be sure.
- **Safety:** Claude Code's own tools are off. Claude can only ask for 9S's tools, with the same questions before critical actions.
- **Privacy:** these messages, what 9S remembers that fits them, and what its tools find for them go to Anthropic.

## Commands (web, Telegram, terminal)

| Command | |
|---|---|
| `/fast <message>` | Quick answer from the fastest model |
| `/smart <message>` | Careful answer from the smartest model (Claude, if you turned it on) |
| `/facts` | What 9S remembers about you |
| `/briefing` | Your day: events, reminders, new emails |
| `/reminders` | What 9S will remind you about |
| `/log` | What 9S did recently |
| `/docs` | Which documents 9S can search, and any it couldn't read |
| `/index` | Check your folders for new documents now |
| `/interview` | 9S asks you a few questions to know you better |
| `/quiz` | 9S tests how well it knows you |
| `/study <topic>` | 9S studies it on the internet; without a topic, it lists what it studied |
| `/routines` | Your routines, such as study mode |
| `/reset` | Fresh conversation (facts are kept) |
| `/help` | Help |

Tell 9S things like *"my exam is on Sunday"* or *"I prefer short answers"*, and it saves them as facts.
Ask it to forget a wrong fact and it deletes it after you confirm.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

The app's tests: `cd app`, then `flutter test`.

**How smart is it now?** `.venv\Scripts\python.exe -m nines --exam` asks the real AI the same 18 questions every time and compares the
score with last time. It takes a few minutes and uses some of the day's free limits. Your own chats and memory stay out of it.

## Harder questions

- **Thinking first:** for sums, dates and typed questions that need thought ("explain", "compare", "solve", "اشرح", "احسب"), the AI is
  told to think before it answers. That takes some seconds longer. Quick orders stay quick, and `/fast` always skips it.
- **Orders for the laptop are the other way round:** they go to the quickest AI first (the last model in `CEREBRAS_MODEL`, if you have a
  Cerebras key), and after one plain order 9S says itself that it is done. Finding a file, listing a folder and the free space on
  your drives need no AI at all: *"find my control report"*, *"what is in my Downloads folder?"*, *"فاضل كام مساحة؟"*.
- **A calculator:** sums, percentages, dates and counts are worked out by code. If the AI does one in its head, 9S sends it back.
- **A second look:** when you type a hard question, an AI checks the answer before you see it, usually a different one. It is skipped
  for texts it writes for you, and when you have waited long already.
- **Several orders at once:** "open Word, set the volume to 20 and remind me at 5" is checked for parts that were forgotten.
- **"That's wrong":** 9S looks at its answer again. If it really was wrong, it saves a short lesson for next time and tells you. If it was
  right, it says so. You find the lessons on the **Memory** page and can delete them; `LEARN_FROM_CHATS=0` turns this off too.

## Helping 9S know you

- **Interview:** say "interview me" or "اعمل معايا انترفيو", or press the button on the **Memory** page. It asks five questions
  at a time. Say "skip" or "عدي" to pass, "stop" or "كفاية" to end. The next interview goes on where the last one stopped.
- **Test:** say "test yourself" or "اختبر نفسك". 9S says things about you, some of them real guesses, and you say right or
  wrong. What you call wrong is deleted. The Memory page shows the scores.
- **From your chats:** ten minutes after a chat, or one minute after you corrected it, 9S notes what is lasting in your own
  words, at most six times a day. It tells you with your next message. To turn this off: `LEARN_FROM_CHATS=0` in `.env`.
- **Habits:** when it has opened an app or website for you at the same time of day on four different days, it notes that.
- **It is all on the Memory page,** where you can correct or delete it. It is saved on your computer, and the part that fits
  your message goes to the AI with it. 9S isn't meant to note health, religion, politics or passwords from your chats.


## Backup

Every day 9S puts a copy of its memory, what it studied, your keys, the app's settings and the character's pictures in the
folder **9S backup** in your user folder (`C:\Users\you\9S backup`). It keeps the last seven days and one from each of the
months before. Nothing is sent anywhere.

- **That folder is on the same disk.** It helps when something is deleted or damaged, not when the laptop is lost or its disk
  breaks. For that, put a USB stick or another disk in `.env`: `BACKUP_DIR=E:\9S`. It gets a copy whenever it is plugged in.
- **The copies hold your keys,** so don't put them where others can read them.
- **To put one back:** quit 9S from its icon near the clock, then run
  `.venv\Scripts\python.exe -m nines --restore`. It takes the newest one, or the file you name. What 9S remembered until then
  is kept in `data`, and your current keys and settings stay.
- `.venv\Scripts\python.exe -m nines --backup` makes one now. `BACKUP=0` in `.env` turns the daily one off.

## Studying topics on the internet

Say "study how solar cells work" or "ذاكر موضوع مرشح كالمان", or use the **Knowledge** page. You can also give links:
"study https://...". 9S works in the background, usually for less than a minute, and tells you when it is done.

- It reads up to five pages, from encyclopedias, universities and official sites where it can, and writes short notes.
- A note is kept only if the words it is based on are really on that page. This stops most invented facts, not all: for
  important things, open the source.
- Later it answers from these notes and shows the links. The notes are in `data/study.db` on your computer.
- News, software and similar topics are read again every week, slower ones every month, at most one topic a day. You only
  hear about it if something is new. You can change this for each topic on the Knowledge page.
- **Searching:** the free search engines sometimes refuse automatic searches for some hours, and then 9S tries again later.
  A free [Tavily](https://app.tavily.com) key (1,000 searches a month, no card) avoids that: put it in `.env` as
  `TAVILY_API_KEY=...` and restart 9S. The search words then go to Tavily.
- It reads web pages and PDFs, but no videos, scanned PDFs, or pages that need a login. Some sites, such as Wikipedia, may refuse 9S.

## Routines, longer work and warnings

All of it is on the **Routines** page of the app.

**Routines** are steps that run together. Tell 9S once:

- "When I say study mode, set the volume to 20, open Word, no warnings for 50 minutes, and remind me in 50 minutes to rest"
- "كل يوم الساعة 8 الصبح قولي حالة الطقس في القاهرة"

Then say "study mode", or let it start at its time. 9S shows the exact steps when it saves one. A routine can open apps, websites
and files, set the volume, control music, set a reminder, lock the screen, hold warnings, show a message, and find something
out for you. It can't delete, move, send or type anything. Timed routines need the laptop to be on; 9S catches up if it is at
most 30 minutes late.

**Longer work:** "compare the best laptops under 30,000 pounds and write me a report". 9S searches, opens pages and compares in the
background, while you do something else, and tells you when it is done. It opens pages from several websites and checks that the
numbers in its report are really on them. Without internet, it waits and goes on later. Longer results become a Word document in
`Documents\9S`. There it can only look things up and write: nothing is sent, changed or deleted. Check important facts at the links.

**Warnings** come by themselves, once each, and can be switched off one by one:

- the battery is at 20% or 10% and not charging; a drive has less than 5 GB free
- an exam, deadline or trip that 9S remembers, on the day and the day before
- a calendar event in 15 minutes, and emails that Gmail marks as important, if you connected them

From 23:00 to 7:00, only the battery and your calendar may disturb you. To find the dates, 9S sends its saved facts to the AI once a
day.

## Talking to 9S

9S speaks as a refined butler does to the master of the house: formal, calm and brief, with "sir" in English and
«حضرتك» and «يا فندم» in Egyptian Arabic. Texts it writes for others keep the tone that fits them. To change something,
tell it, such as "say sir less often": it saves that as a rule, which you can delete on the Memory page. The manner itself
is in `nines/persona.py`.

It answers in the language you use. To keep it to one, say "always answer in English" or "رد عليا بالعربي دايماً"; "answer in the
language I use" ends that.

In the Windows app, press **Ctrl+Alt+9** anywhere, or the microphone in the chat, and talk in Arabic or English.
It says "Yes, sir" when you call it or click it, and then listens (only a beep if **Read answers aloud** is off).
9S notices when you stop, also over a fan or quiet music, and answers out loud. Press the shortcut again to interrupt it, or
if loud music or people keep it from noticing that you stopped.

**It goes on listening after each answer,** so give the next order without calling it. It stops when you say "thanks, that's
all", "done" or «خلاص شكراً», after five minutes without a word, or when it only hears others five times in a row. Two falling
notes mean that it stopped by itself. Until then, what it hears goes to Google or Groq to become text, also other people's
words. To make it listen only when called, turn off **Keep listening after an answer** in Settings.

To call it by name, turn on **Answer when I say "9S"** in Settings. Say the name the English way, "nine ess".
Then wait for "Yes, sir", or say your question right after the name and it skips that.

- Pause a moment before the name. An Arabic accent is fine. The shortcut never misses.
- It may answer "Yes, sir" by mistake when people talk nearby. If its name isn't in the text of what it heard, the AI decides
  if it was for 9S. If not, it plays two falling notes, ignores the rest, and is stricter for two minutes.
- After "Yes, sir" you can talk more quietly than you called.
- Listening for the name happens on your computer. After that, or after the shortcut, what you say is sent to Google
  or Groq to become text, so don't say passwords. After "Yes, sir" that text also goes to the AI that answers you.
- Critical actions still need your yes. In a conversation you can say it aloud. A much quieter voice, such as a TV further away,
  isn't listened to, but someone next to you could say it too.
- **Hearing you:** your words are written down by Google's speech model, which knows Egyptian Arabic mixed with English. It is
  free for about 300 sentences a day; then Gemini and Groq take over, with more mistakes. To spell names right, it also gets a
  list of them: your apps, routines, studied topics, connected files and the names in 9S's memories.
- **Its voice:** a natural man's voice, in Egyptian Arabic and English. Choose one of four in Settings and hear it at once.
  Google makes it with your Gemini key, so the answers that are read aloud go there, like the chat. If Google is busy,
  offline or your free quota is used up, the voice of Windows takes over by itself; you can also choose it for good.
- Spoken questions go to a quick AI model, in Arabic to the one that writes the best Egyptian. Start a typed message with `/smart`
  for a more careful answer. Which service is asked first is in `.env`: `SMART_ORDER` and `FAST_ORDER`.

## Controlling the computer

Say or type it, in Arabic or English:

| You want | For example |
|---|---|
| Apps and websites | "open Spotify", "افتح يوتيوب ودور على شرح الفيزياء" |
| Sound and media | "وطي الصوت", "volume 40", "pause the music", "next song" |
| Screen and power | "take a screenshot", "اقفل الشاشة", "shut down the laptop" |
| What you see | "what's on my screen?", "what does this error mean?", "اشرحلي اللي على الشاشة" |
| Work in a window | "click Save", "scroll down", "close this window", "open Settings and turn on dark mode", "اكتب في الوورد: ...", "دوس على حفظ" |
| Files, on every drive | "find my physics report and open it", "what is on drive D?", "summarize the lecture in D:\Uni", "move it to the desktop", "how much space is left?", "what are the biggest files on my laptop?" |
| Taking it back | "undo that", "no wait, bring it back", "رجعه مكانه" |

- **It does what you order at once,** also moving, renaming and deleting, and shows what it did. Deleted files go to the Recycle
  Bin, and nothing is ever overwritten. It asks first before restart, shutdown and big deletions.
- **It can take that back.** "Undo that" puts everything from its last order back: moved, renamed, made and deleted files. Say a name,
  such as "bring back my old notes", to get one file, also one that you deleted yourself, as long as it is in the Recycle Bin.
- **A name is enough:** "open my control report" works without the folder. If several files have that name, it asks or takes the likeliest.
- **It can't run commands.** It opens apps from the Start menu only. Programs and scripts among your files are shown in
  their folder, not started.
- **It can use every folder on every disk and USB stick.** It can look at Windows, installed programs and 9S itself, but
  never changes them, because that could break them. It also puts nothing in the Startup folder, and Windows still keeps
  it out of what needs an administrator.
- **What goes to the AI:** the names of files when you ask about files, and the text of a file when you ask about what is
  in it. Passwords it recognises are hidden, but don't count on that for private papers. It doesn't read the text of
  files in `AppData` and folders that start with a dot, where programs keep keys. Screenshots stay on the computer.
- To find files quickly, it keeps a list of their names in memory, about 25 seconds after it starts. The list isn't saved.
- To keep it to Desktop, Documents, Downloads, Pictures, Music, Videos and your `DOCS_DIRS`, set `ALL_DRIVES=0` in `.env`.
- **It looks at your screen only when you ask about it.** Then one picture of that screen goes to Google's AI (or
  OpenRouter), and 9S doesn't keep it. Close anything private first: secrets in a picture can't be hidden the way they
  are in text. Web pages and emails can't make it look.
- Simple orders work without the AI, so they are instant. For the rest, 9S tells you if nothing was really done.
- **It works in your windows only when your own message asks for it.** Text on a page or in an email can't start it. The
  cloud above the character shows each step. **To stop it:** press Esc, click the mouse, click the character, press
  Ctrl+Alt+9 or say "9S".
- **In a window it asks first** before anything that sounds like sending, buying, deleting, installing or agreeing, before it presses
  Enter in a chat or types words into a web page that aren't yours. After your yes it goes on with the job. It never fills
  in passwords, codes or cards, and stays out of terminals, Task Manager, Windows security and password managers.
- While it works in a window, the text of that window goes to the AI, or a picture of the screen if the program tells
  little about itself. Titles of your other windows don't.
- To turn all of this off, set `COMPUTER_CONTROL=0` in `.env`.
- These orders also work from Telegram, for you only.

## The window

The middle of the window is 9S's core: thousands of glowing lines that turn in 3D. It shows what 9S is doing. It builds
itself up while 9S starts, moves with your voice, spins faster while it thinks or works, pulses while it speaks, and
glows dark red without a connection. **Click** it to talk, **drag** it to turn it. In a chat it moves to the side, or
behind the text if the window is narrow.

It draws less often while nothing happens or another window is in front, and stops in the tray. On battery, you can turn
off **Moving core** in Settings.

## The character on the desktop

9S stands on your desktop, above the other windows, with nothing behind it. It listens, thinks and talks with you, and has
an animation for each thing it does: searching the web, reading documents, email, calendar, reminders, remembering,
opening apps, files, deleting, volume, music, screenshots and power. It also reacts when you greet it, thank it, or ask
it to dance or fight.

- **Click** it to talk, **drag** it to move it, **right-click** it for its size, the chat, or to hide it until you call.
- If it asks for a yes or no, a click opens the chat with the question.
- **Notifications**, such as reminders, appear in a thought cloud above its head. Click the cloud to open the chat, or its
  cross to close it. It goes by itself after 30 seconds at the computer. While 9S is hidden, Windows shows them.
- While it has nothing to do, it strolls, runs, practises with its sword, sits, stretches, reads, dances or plays with its
  pod. Its menu can also ask what is on your screen.
- It is always there, also over films. Say or type **"hide"** (اختفي) and it goes away until you call it: say "9S", press
  Ctrl+Alt+9, or type "come back" (ارجع). A switch in Settings turns it off completely.

The pictures aren't in this repository, because the art isn't ours to publish. With the three sheets in `data/avatar-art`,
this cuts the character out and draws the things it carries:

```
.venv\Scripts\python.exe tools\make_avatar.py
```

Without pictures in `data/avatar`, 9S works the same, only without the character.

## Roadmap

![9S roadmap](docs/roadmap.png)

- [x] **Phase 1:** brain with free-AI fallback, memory, web search, web app, Telegram
- [x] **Phase 2:** your documents — university files and notes, Arabic and English
- [x] **Phase 3a:** safety layer and reminders
- [x] **Phase 3b:** Google Calendar, Gmail and the morning briefing
- [x] **Phase 4a: the Windows app** (`app/`)

**Finish the desktop first:**

- [x] **Phase 5: voice.** Say "9S" and talk in Arabic or English, and it answers out loud
- [x] **Phase 6: computer control.** Open apps and websites, find and manage files, volume, media, screenshots.
  Critical actions wait for your yes
- [x] **Phase 7: living avatar.** 9S as an animated pixel character that is always on the screen, with an animation for
  each thing it does. Ask it about what is on your screen
- [x] **Phase 8: uses the screen for you.** When you tell it to, 9S reads the screen and works in it: it clicks, types,
  scrolls and closes apps, step by step. Only on your order, you see every step and can stop it at once, it asks before
  it sends, buys or deletes anything, and it never types passwords
- [x] **Phase 9: better voices.** Natural male voices, above all Egyptian Arabic, that stay free
- [x] **Phase 10: knows you.** 9S interviews you, learns from your corrections and habits, and tests how well it
  knows you. You can see, correct and delete everything it learned
- [x] **Phase 11: learns from the internet.** Give it a topic, and it reads good sources, keeps what it learned with
  links, and keeps it up to date
- [x] **Phase 12: acts by itself.** Routines such as "study mode", longer work in the background with a Word report, and
  useful warnings before you ask

**Only after the desktop is finished:**

- [ ] **Phase 13:** always-on server (Oracle Cloud Always Free) with HTTPS, so 9S works when the laptop is off
- [ ] **Phase 14:** its own WhatsApp and Telegram accounts, on its own phone number
- [ ] **Phase 15:** Android and Linux apps from the same Flutter project, sharing chats, memory and reminders

**The finale:**

- [ ] **Phase 16: 3D interface.** A Tony Stark style hologram screen that you control with your hands through the camera

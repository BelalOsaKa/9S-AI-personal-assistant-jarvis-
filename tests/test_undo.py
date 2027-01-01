"""Tests for taking things back, for opening a file by its name without an AI, the biggest files and the rule about the language."""

import json
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from test_computer import APPS, FakeComputer, agent_with
from test_core import completion, make_agent, run
from test_safety import call

from nines.computer import Computer, ComputerError
from nines.orders import beyond, is_order, ordered, simple_order
from nines.persona import language_rule, sets_language
from nines.quick import lookup
from nines.reminders import before_appointment
from nines.think import disputes
from nines.tools import Toolbox

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="computer control is for Windows")


class WithBin(FakeComputer):
    """Its Recycle Bin is a folder beside the pretend home folder."""

    def _recycle(self, path):
        kept = self.home.parent / "bin" / f"$R{len(self.did)}{path.suffix}"
        kept.parent.mkdir(exist_ok=True)
        path.rename(kept)
        kept.with_name("$I" + kept.name[2:]).write_text(str(path), encoding="utf-8")
        self.did.append(f"recycle {path.name}")

    def _bin(self):
        for note in (self.home.parent / "bin").glob("$I*"):
            yield note.stat().st_mtime_ns, Path(note.read_text(encoding="utf-8")), note.with_name("$R" + note.name[2:]), note


@pytest.fixture
def pc(tmp_path):
    pc = WithBin(tmp_path / "home")
    for name in ("Downloads/lecture 3.pdf", "Downloads/lecture 4.pdf", "Documents/Control Report.docx", "Documents/control plan.txt",
                 "Documents/تقرير الفيزياء.docx", "Desktop/old notes.txt", "Desktop/setup.exe"):
        (tmp_path / "home" / name).write_text("x", encoding="utf-8")
    return pc


def there(pc, *names):
    return [(pc.home / name).exists() for name in names]


# ---------- taking it back ----------

def test_the_last_order_is_taken_back_as_a_whole(pc):
    pc.order = "first"
    pc.move_file("Desktop\\old notes.txt", "Documents", "shopping")
    pc.order = "second"
    pc.create_folder("Downloads\\Lectures")
    for n in (3, 4):
        pc.move_file(f"Downloads\\lecture {n}.pdf", "Downloads\\Lectures")
    assert pc.undo() == [("back", "Downloads\\lecture 4.pdf"), ("back", "Downloads\\lecture 3.pdf"), ("removed", "Downloads\\Lectures")]
    assert there(pc, "Downloads/lecture 3.pdf", "Downloads/lecture 4.pdf", "Downloads/Lectures", "Documents/shopping.txt") == [True, True, False, True]
    assert pc.undo() == [("back", "Desktop\\old notes.txt")]  # and then the one before
    with pytest.raises(ComputerError, match="nothing was moved"):
        pc.undo()


def test_one_file_by_its_name(pc):
    pc.order = "all"
    pc.delete_file("Downloads\\lecture 3.pdf")
    pc.delete_file("Downloads\\lecture 4.pdf")
    assert pc.undo("lecture 3") == [("restored", "Downloads\\lecture 3.pdf")]
    assert there(pc, "Downloads/lecture 3.pdf", "Downloads/lecture 4.pdf") == [True, False]
    (pc.home / "Documents/Control Report.docx").write_text("important")
    pc._recycle(pc.home / "Documents/Control Report.docx")  # deleted by the owner
    assert pc.undo("control report") == [("restored", "Documents\\Control Report.docx")]
    assert (pc.home / "Documents/Control Report.docx").read_text() == "important"
    with pytest.raises(ComputerError, match="nothing called"):
        pc.undo("holiday film")


def test_nothing_is_overwritten_or_lost_when_taking_back(pc):
    pc.move_file("Desktop\\old notes.txt", "", "new notes")
    (pc.home / "Desktop/old notes.txt").write_text("another one")
    with pytest.raises(ComputerError, match="another"):
        pc.undo()
    assert (pc.home / "Desktop/old notes.txt").read_text() == "another one" and there(pc, "Desktop/new notes.txt") == [True]
    pc.order = 2
    pc.create_folder("Desktop\\New")
    (pc.home / "Desktop/New/x.txt").write_text("x")
    with pytest.raises(ComputerError, match="something in"):
        pc.undo()
    assert there(pc, "Desktop/New/x.txt") == [True]


def test_undo_needs_no_ai_right_after_the_change(tmp_path, pc):
    agent = agent_with(tmp_path, pc, [call("delete_file", path="Desktop\\old notes.txt")])
    run(agent.reply("delete my old notes"))
    assert there(pc, "Desktop/old notes.txt") == [False]
    answer = run(agent.reply("no wait, bring it back"))
    assert answer.text.startswith("It is back where it was, sir.") and "Back in its place: “Desktop\\old notes.txt”" in answer.text
    assert there(pc, "Desktop/old notes.txt") == [True] and answer.tools_used == ["undo"]


def test_undo_after_something_else_is_left_to_the_ai(tmp_path, pc):
    agent = agent_with(tmp_path, pc, [call("move_file", path="Desktop\\old notes.txt", to_folder="Documents"),
                                      call("set_reminder", text="tea", in_minutes=30),
                                      call("cancel_reminder", reminder_id=1), completion("The reminder is cancelled, sir.")])
    run(agent.reply("move my old notes to documents"))
    run(agent.reply("remind me in 30 minutes to drink tea"))
    assert "cancelled" in run(agent.reply("undo that")).text
    assert there(pc, "Documents/old notes.txt") == [True]


def test_the_ai_can_take_back_too_and_needs_no_yes(tmp_path, pc):
    agent = agent_with(tmp_path, pc, [call("move_file", path="Desktop\\old notes.txt", to_folder="Documents"), call("undo"),
                                      completion("رجّعته مكانه يا فندم.")])
    run(agent.reply("انقل ملف old notes للمستندات"))
    answer = run(agent.reply("لا انا غلطت، رجع الملف ده زي ما كان من فضلك"))
    assert "رجّعته مكانه يا فندم." in answer.text and "❓" not in answer.text
    assert there(pc, "Desktop/old notes.txt") == [True]


@pytest.mark.parametrize("text", ["undo", "Undo that.", "put it back", "no, wait, bring it back", "please restore the file", "take that back",
                                  "رجعه", "لا، رجعه مكانه", "رجع الملف", "رجعهم زي ما كانوا", "الغي اللي عملته", "رجعها تاني"])
def test_words_for_undo(text):
    class Pc:
        apps = []
    assert simple_order(text, Pc(), None, True) == ("undo", {})
    assert simple_order(text, Pc(), None, False) is None


@pytest.mark.parametrize("text", ["bring back the old volume", "put the milk back on my shopping list", "رجع الصوت", "رجعني لأول الصفحة", "call me back at 5"])
def test_other_things_that_come_back(text):
    class Pc:
        apps = []
    assert (simple_order(text, Pc(), None, True) or ("",))[0] != "undo"


def test_the_real_recycle_bin(tmp_path):
    """One small file of this test goes to the real bin and comes back."""
    name = f"9s-test-{os.getpid()}-{time.time_ns()}.txt"
    folder = tmp_path.resolve() / "Desktop"
    folder.mkdir()
    (folder / name).write_text("hello")
    pc = Computer({"Desktop": folder}, project=tmp_path / "none", drives=[])
    pc.delete_file(f"Desktop\\{name}")
    assert not (folder / name).exists()
    assert pc.undo() == [("restored", f"Desktop\\{name}")]
    assert (folder / name).read_text() == "hello"
    assert not any(old.name == name for _, old, _, _ in pc._bin())


# ---------- opening by name ----------

def test_a_name_is_enough_to_open_or_read(pc):
    assert pc.open_file("control report") == "Opened Documents\\Control Report.docx."
    assert pc.open_file("Downloads\\control report.pdf") == "Opened Documents\\Control Report.docx."  # a path the AI made up
    assert pc.open_file("التقرير الفيزياء") == "Opened Documents\\تقرير الفيزياء.docx."
    assert pc.open_file("Downloads\\lecture 4") == "Opened Downloads\\lecture 4.pdf."
    assert pc.read_file("control plan").endswith("x")
    with pytest.raises(ComputerError, match="several files have that name.*lecture"):
        pc.open_file("lecture")
    for path in ("holiday", "\\\\server\\share\\control report.docx", ""):
        with pytest.raises(ComputerError):
            pc.open_file(path)


def test_changing_still_needs_the_right_path(pc):
    for act in (pc.delete_file, lambda p: pc.move_file(p, "Desktop")):
        with pytest.raises(ComputerError):
            act("control report")
    assert there(pc, "Documents/Control Report.docx") == [True]


@pytest.mark.parametrize("text, path", [
    ("open my control report", "control report"), ("Open the lecture 4 pdf please", "lecture 4 pdf"), ("open the lecture in my downloads", "Downloads\\lecture"),
    ("افتح ملف التقرير", "تقرير"), ("افتحلي محاضرة 4", "محاضره 4"), ("open my downloads folder", "Downloads"), ("افتح الداونلودز", "Downloads"),
    ("افتح فولدر المستندات", "Documents"), ("open drive D", "D:\\"), ("افتح البارتيشن دي", "D:\\"), ("open the D drive", "D:\\"),
])
def test_opening_without_an_ai(text, path):
    look = lookup(text, APPS)
    assert (look.tool, look.args) == ("open_file", {"path": path})


@pytest.mark.parametrize("text", [
    "open Word", "open Visual Studio Code", "open the control report and tell me what it says", "open a new file in Word", "open my last report",
    "open youtube and find a video about reports", "افتح التقرير واقراه", "افتح اليوتيوب", "open the sound settings", "افتح آخر ملف", "open file explorer settings",
])
def test_the_rest_is_for_the_ai_or_the_apps(text):
    look = lookup(text, APPS)
    assert look is None or look.tool != "open_file" or "explorer" in text


def test_open_order_from_start_to_end(tmp_path, pc):
    agent = agent_with(tmp_path, pc, [])  # an AI would have nothing to answer
    assert run(agent.reply("open my control report")).text == "Control Report.docx is open, sir."
    assert run(agent.reply("افتح فولدر المستندات")).text == "تفضل حضرتك، فتحت Documents."
    assert [Path(p).name for p in pc.did] == ["Control Report.docx", "Documents"]


def test_which_one_is_asked_or_chosen_by_the_ai(tmp_path, pc):
    agent = agent_with(tmp_path, pc, [call("open_file", path="Downloads\\lecture 4.pdf")])
    assert "lecture 4.pdf is open" in run(agent.reply("open the lecture")).text


# ---------- what can't be done ----------

def test_a_phone_call_is_refused_at_once(tmp_path, pc):
    agent = agent_with(tmp_path, pc, [completion("I'm afraid I can't place calls, sir. I could open WhatsApp for you.")])
    assert "can't place calls" in run(agent.reply("call my mum")).text  # one request, and no other tools are tried
    assert all(map(beyond, ("call my mum", "please phone the dentist", "اتصل بماما", "كلملي الدكتور")))
    assert not any(map(beyond, ("call it final report", "what do you call this", "open the phone app", "recall the meeting")))


def test_back_is_an_order_to_move():
    assert ordered("move_file", "لا رجعه مكانه") and ordered("move_file", "undo that")
    assert is_order("رجعه مكانه") and is_order("undo that")


# ---------- the biggest files ----------

@pytest.mark.parametrize("text, args", [
    ("what are the biggest files on my laptop?", {}), ("show me the largest videos", {"kind": "video"}), ("What's taking up all my space?", {}),
    ("what is the biggest file in my downloads?", {"folder": "Downloads"}), ("biggest files on drive D", {"folder": "D:\\"}),
    ("ايه اكبر ملف في الداونلودز؟", {"folder": "Downloads"}), ("ايه أكبر ملفات على اللاب", {}), ("ايه اللي واخد المساحة كلها", {}),
    ("اكبر فيديوهات على البارتيشن دي", {"folder": "D:\\", "kind": "video"}),
])
def test_words_for_the_biggest_files(text, args):
    look = lookup(text, APPS)
    assert (look.tool, look.args) == ("find_files", {"biggest": True} | args)


@pytest.mark.parametrize("text", ["what is the biggest city in Egypt?", "who has the largest collection", "delete the biggest file in my downloads", "ايه اكبر دولة في العالم"])
def test_other_big_things(text):
    assert lookup(text, APPS) is None


def test_the_biggest_files(tmp_path, pc):
    (pc.home / "Downloads/holiday film.mp4").write_bytes(b"x" * 90_000)
    (pc.home / "Documents/talk.mp4").write_bytes(b"x" * 2_500_000)
    assert pc.find_files(biggest=True).split("\n")[:3] == ["Biggest first:", "Documents\\talk.mp4  (2 MB)", "Downloads\\holiday film.mp4  (90 KB)"]
    assert pc.find_files(folder="Downloads", kind="video", biggest=True) == "Biggest first:\nDownloads\\holiday film.mp4  (90 KB)"
    agent = agent_with(tmp_path, pc, [])
    assert run(agent.reply("ايه اكبر ملف في الداونلودز؟", spoken=True)).text.startswith("أكبر حاجة يا فندم: holiday film.mp4، 90 KB، في Downloads.")
    with pytest.raises(ComputerError, match="no folder"):
        pc.find_files(folder="Nowhere", biggest=True)


def test_big_files_are_known_from_the_look_through_the_drives(tmp_path, monkeypatch):
    drive = tmp_path / "D"
    (drive / "Games/old").mkdir(parents=True)
    (drive / "Games/old/data.pak").write_bytes(b"x" * 5000)
    (drive / "Games/small.txt").write_text("x")
    monkeypatch.setattr("nines.computer.BIG", 1000)
    pc = FakeComputer(tmp_path / "home", drives=[drive])
    assert "Not everything was looked through" in pc.find_files(biggest=True)
    pc._naming.acquire(timeout=5)
    pc._learn_names()
    assert pc.find_files(biggest=True) == f"Biggest first:\n{drive}\\Games\\old\\data.pak  (5 KB)"
    (drive / "Games/old/data.pak").unlink()
    assert "data.pak" not in pc.find_files(folder=str(drive), biggest=True)


# ---------- the language they always want ----------

def rules(*texts, topic="rule"):
    return [{"id": i, "text": t, "topic": topic} for i, t in enumerate(texts, 1)]


@pytest.mark.parametrize("facts, language", [
    (rules("Reply only in English from now on"), "English"), (rules("رد عليا بالانجليزي بس"), "English"), (rules("Always answer me in Egyptian Arabic"), "Arabic"),
    (rules("Always talk to him in English", topic="preference"), "English"), (rules("Speak English", "Answer in Arabic again"), "Arabic"),
    (rules("Speak English only", "Reply in the language I write in"), ""), (rules("Answer in English when I write in English"), ""),
    (rules("Don't reply in English"), ""), (rules("Write emails to professors in English", "Speak slowly"), ""), (rules("Speaks Arabic and English", topic="about"), ""),
    (rules("Don't say sir so often"), ""), ([], ""),
])
def test_language_rule(facts, language):
    assert language_rule(facts) == language


def test_the_rule_about_the_language_is_kept(tmp_path, pc):
    sent = []

    def answer(request):
        sent.append(json.loads(request.content)["messages"])
        return completion("All is well, sir.")
    agent = make_agent(tmp_path, answer)
    agent.tools = Toolbox(agent.memory, "Africa/Cairo", computer=pc)
    agent.memory.add_fact("Reply only in English from now on", "rule", "told")
    run(agent.reply("ازيك عامل ايه"))
    assert "Answer in: English, always" in sent[0][0]["content"] and "always answer in English" in sent[0][-1]["content"] and "يا فندم" not in sent[0][-1]["content"]
    assert run(agent.reply("افتح Spotify")).text == "Spotify is open, sir."


@pytest.mark.parametrize("text, language", [
    ("from now on speak English with me please", "English"), ("Answer me only in English.", "English"), ("always talk to me in Arabic even if I write in English", "Arabic"),
    ("من هنا ورايح رد عليا بالانجليزي بس", "English"), ("كلمني عربي لو سمحت", "Arabic"), ("عايزك ترد عليا بالعربي دايماً", "Arabic"), ("speak English", "English"),
    ("reply in the language I use", "any"), ("رد عليا بنفس اللغة اللي بكلمك بيها", "any"),
    ("how do I say good morning in English?", ""), ("write an email in English to my professor", ""), ("answer in English: what is a PID controller?", ""),
    ("speak louder", ""), ("ازاي اتكلم انجليزي كويس", ""), ("do you speak Arabic?", ""),
])
def test_words_that_set_the_language(text, language):
    assert sets_language(text) == language


def test_setting_the_language_needs_no_ai_and_replaces_the_old_rule(tmp_path, pc):
    agent = agent_with(tmp_path, pc, [])
    assert run(agent.reply("من هنا ورايح رد عليا بالانجليزي بس")).text == "Certainly, sir. English it shall be from now on."
    assert language_rule(agent.memory.facts()) == "English"
    assert "بالعربي" in run(agent.reply("always answer in Arabic")).text
    assert [f["text"] for f in agent.memory.facts()] == ["Always answer in Arabic, whatever language the owner uses"]
    run(agent.reply("reply in the language I use"))
    assert agent.memory.facts() == []


def test_what_the_ai_saves_about_the_language_counts():
    for text in ("The owner prefers all future responses to be in English.", "The owner wants me to always reply in English, even when he writes in Arabic.",
                 "Respond exclusively in English"):
        assert language_rule(rules(text)) == "English", text
    assert language_rule(rules("All responses should be in English from now on", topic="preference")) == "English"


def test_another_choice_is_no_doubt_about_the_answer():
    assert not disputes("no, I meant number 3") and not disputes("لا، التاني") and not disputes("لا قصدي محاضرة 5")
    assert disputes("no, that's wrong") and disputes("are you sure?") and disputes("لا غلط") and disputes("no, it is 12")


# ---------- a reminder for an appointment ----------

NOW = datetime(2027, 1, 1, 21, 0)


@pytest.mark.parametrize("said, when, early", [
    ("عندي ميعاد مع دكتور السنان بكرة الساعة 4 العصر ما تخلينيش انساه", "2027-01-02 16:00", "2027-01-02 15:00"),
    ("عندي امتحان كنترول بكرة الساعة عشرة الصبح، فكرني", "2027-01-02 10:00", "2027-01-02 09:00"),
    ("فكرني بميعاد الدكتور يوم الاتنين الساعة ٦", "2027-01-04 18:00", "2027-01-04 17:00"),
    ("I have an interview tomorrow at 11 am, don't let me forget it", "2027-01-02 11:00", "2027-01-02 10:00"),
    ("remind me of my dentist appointment tomorrow at four", "2027-01-02 16:00", "2027-01-02 15:00"),
])
def test_an_appointment_is_reminded_of_an_hour_before(said, when, early):
    text, new, starts = before_appointment(said, "Interview", when, NOW)
    assert (new, starts, text) == (early, when[-5:], f"Interview ({when[-5:]})")


@pytest.mark.parametrize("said, when", [
    ("remind me tomorrow at 5 pm to call the doctor", "2027-01-02 17:00"), ("فكرني بكرة الساعة 5 اكلم الدكتور", "2027-01-02 17:00"),
    ("فكرني الساعة 4 بميعاد الدكتور", "2027-01-02 16:00"), ("remind me to prepare for my interview at 5", "2027-01-02 17:00"),
    ("I have an interview tomorrow at 11, don't let me forget it", "2027-01-02 10:00"),  # the AI thought of it itself
    ("عندي ميعاد الساعة 6، فكرني قبلها بنص ساعة", "2027-01-02 17:30"), ("فكرني كل يوم اشرب مية الساعة 4", "2027-01-02 16:00"),
    ("I have a meeting at 10 tonight", "2027-01-01 22:00"[:11] + "22:00"),
])
def test_other_reminders_stay_as_they_are(said, when):
    now = NOW if "tonight" not in said else NOW.replace(hour=21, minute=30)
    assert before_appointment(said, "x", when, now) == ("x", when, "")


def test_the_reminder_for_an_appointment_from_start_to_end(tmp_path, pc):
    day = datetime.now() + timedelta(days=1)
    agent = agent_with(tmp_path, pc, [call("set_reminder", text="ميعاد دكتور الأسنان", when=f"{day:%Y-%m-%d} 16:00"), completion("حاضر يا فندم، هفكر حضرتك الساعة تلاتة.")])
    answer = run(agent.reply("عندي ميعاد مع دكتور السنان بكرة الساعة 4 العصر ما تخلينيش انساه"))
    assert "15:00" in answer.text and "ميعاد دكتور الأسنان (16:00)" in answer.text
    assert f"{datetime.fromtimestamp(agent.tools.reminders.active()[0]['due'], agent.tools.tz):%H:%M}" == "15:00"

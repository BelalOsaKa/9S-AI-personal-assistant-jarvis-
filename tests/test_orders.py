"""Doing what the owner says: at once, without needless questions, and in an open conversation. No real AI."""

import pytest
from fastapi.testclient import TestClient
from test_computer import agent_with, pc  # noqa: F401 (pc is a fixture)
from test_core import completion, run
from test_safety import call, scripted

from nines.orders import is_order, ordered, says_done
from nines.web import create_app


@pytest.mark.parametrize("tool, text", [
    ("delete_file", "delete the old report"), ("delete_file", "امسح الملف القديم"), ("delete_file", "ممكن تمسح التقرير؟"),
    ("move_file", "انقل الملف على سطح المكتب"), ("move_file", "rename it to notes"), ("forget", "forget that I like tea"),
    ("change_calendar_event", "move the exam to 12"), ("delete_calendar_event", "الغي معاد الدكتور"),
    ("computer_power", "put the laptop to sleep")])
def test_an_order_is_a_yes(tool, text):
    assert ordered(tool, text)


@pytest.mark.parametrize("tool, text", [
    ("delete_file", "don't delete the report"), ("delete_file", "متمسحش الملف"), ("delete_file", "should I delete the report?"),
    ("delete_file", "how do I delete a file?"), ("delete_file", "ازاي امسح ملف؟"), ("delete_file", "open the report"),
    ("computer_power", "how was your sleep"), ("forget", "what do you know about me?")])
def test_these_are_no_orders(tool, text):
    assert not ordered(tool, text)


def test_which_orders_and_answers_are_checked():
    assert is_order("write me a poem") and is_order("عايزك تبعت إيميل لأحمد") and not is_order("why is the sky blue?")
    assert says_done("I've sent it.") and says_done("تم، بعته") and not says_done("The sky is blue.")


def test_the_answer_to_which_one_completes_the_order(tmp_path, pc):  # noqa: F811
    path = "Downloads\\Physics Report.pdf"
    agent = agent_with(tmp_path, pc, [completion("Which report do you mean?")] * 2 + [call("delete_file", path=path), completion("Done.")])
    run(agent.reply("delete my report"))
    assert "Not done yet" not in run(agent.reply("the physics one")).text and pc.did == ["recycle Physics Report.pdf"]


def test_a_failed_action_is_tried_in_another_way(tmp_path, pc):  # noqa: F811
    agent = agent_with(tmp_path, pc, [call("delete_file", path="Downloads\\Physik.pdf"), completion("I couldn't find it."),
                                      call("delete_file", path="Downloads\\Physics Report.pdf"), completion("Deleted.")])
    assert "I have deleted Physics Report.pdf, sir." in run(agent.reply("delete the physics report")).text and pc.did == ["recycle Physics Report.pdf"]


def test_it_cannot_say_done_after_a_failure(tmp_path, pc):  # noqa: F811
    missing = [call("delete_file", path="Downloads\\Physik.pdf"), completion("I deleted the report.")]
    agent = agent_with(tmp_path, pc, missing + missing)
    text = run(agent.reply("delete the physics report", spoken=True)).text
    assert text.startswith("My apologies, sir. I tried, but it didn't work.") and "deleted the report" not in text and "⚠️" in text
    agent = agent_with(tmp_path, pc, [missing[0], completion("I couldn't find it, so I deleted nothing.")] * 2)
    assert "I couldn't find it" in run(agent.reply("delete the physics report")).text


def test_an_open_microphone_hears_others_too(tmp_path):
    agent, sent = scripted(tmp_path, [completion("Hi"), completion("IGNORE"), completion("GOODBYE"), completion("IGNORE")])
    run(agent.reply("hello", spoken=True))
    before = len(agent.memory.history("main"))
    answer = run(agent.reply("and now the news", spoken=True, open_mic=True))
    assert answer.ignored and not answer.text and len(agent.memory.history("main")) == before
    assert "microphone only stayed on" in sent[1] and "microphone only stayed on" not in sent[0]
    answer = run(agent.reply("أنا كده تمام هكمل لوحدي", spoken=True, open_mic=True))
    assert answer.goodbye and answer.text == "تحت أمرك يا فندم."
    assert not run(agent.reply("say IGNORE", spoken=True)).ignored  # somebody called it, so it is for 9S


def test_a_question_stays_open_while_others_talk(tmp_path):
    agent, _ = scripted(tmp_path, [call("forget", fact_id=1), completion("I'd forget that."), completion("IGNORE")])
    agent.memory.add_fact("Likes tea")
    assert "Not done yet" in run(agent.reply("I don't care about tea anymore", "web", spoken=True)).text
    assert run(agent.reply("our new phone is here", "web", spoken=True, open_mic=True)).ignored
    assert agent.waiting_for("web") and agent.memory.facts()
    run(agent.reply("yes", "web", spoken=True, open_mic=True))
    assert not agent.memory.facts()


def test_the_app_is_told(tmp_path):
    agent, _ = scripted(tmp_path, [completion("IGNORE"), completion("GOODBYE")])
    with TestClient(create_app(agent.settings, agent=agent, start_telegram=False), base_url="http://localhost",
                    client=("127.0.0.1", 5000)) as client:
        say = lambda text: client.post("/api/chat", json={"message": text, "spoken": True, "open_mic": True}).json()
        first, second = say("buy it now"), say("I can do the rest")
    assert (first["ignored"], first["goodbye"]) == (True, False) and (second["ignored"], second["goodbye"]) == (False, True)

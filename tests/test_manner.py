"""9S speaks as a butler to the master of the house."""

import json

import pytest
from test_computer import pc  # noqa: F401 (a fixture)
from test_core import completion, make_agent, run

from nines.orders import answer as said
from nines.persona import build_system_prompt
from nines.quick import done
from nines.safety import promises_reminder, says_it_cant, without_offers
from nines.tools import Toolbox


def talk(tmp_path, pc, text, *replies, rule=""):  # noqa: F811
    sent, left = [], list(replies)

    def handler(request):
        sent.append(json.loads(request.content)["messages"])
        return completion(left.pop(0))
    agent = make_agent(tmp_path, handler)
    agent.tools = Toolbox(agent.memory, "Africa/Cairo", computer=pc)
    if rule:
        agent.memory.add_fact(rule, "rule", "test")
    return run(agent.reply(text)), sent


def test_the_manner_goes_with_every_message(tmp_path, pc):  # noqa: F811
    _, sent = talk(tmp_path, pc, "what is a transistor?", "A switch, sir.")
    assert "refined butler" in sent[0][0]["content"] and "as my butler" in sent[0][-1]["content"]


def test_the_owners_own_rule_about_it_wins(tmp_path, pc):  # noqa: F811
    _, sent = talk(tmp_path, pc, "what is a transistor?", "A switch.", rule="Don't call me sir")
    assert "as my butler" not in sent[0][-1]["content"] and "Don't call me sir" in sent[0][0]["content"]


def test_arabic_is_courteous_egyptian():
    prompt = build_system_prompt("now", [], message="ازيك")
    assert "«حضرتك», never «إنت»" in prompt and "«يا فندم»" in prompt


@pytest.mark.parametrize("arabic, word", [(False, "sir"), (True, "فندم|حضرتك")])
def test_sentences_said_without_the_ai(arabic, word):
    said_by_code = [
        said("open_app", {"name": "Word"}, "Opened Word.", arabic), said("set_volume", {}, "Volume is 40%.", arabic),
        said("control_media", {}, "ok", arabic), said("open_app", {}, "Error: no such app", arabic),
        done("open_app", {"name": "Word"}, "Opened Word.", arabic), done("set_volume", {}, "Volume is 40%.", arabic)]
    assert all(any(w in s for w in word.split("|")) for s in said_by_code), said_by_code


def test_an_offer_is_no_promise():
    offer = "The exam is at nine, sir. Should you wish, I shall remind you at seven."
    assert promises_reminder(offer) and not promises_reminder(without_offers(offer))
    assert promises_reminder(without_offers("Certainly, sir. I shall remind you at seven."))
    assert promises_reminder("حاضر يا فندم، هفكر حضرتك الساعة خمسة.")
    assert says_it_cant("I am afraid I cannot open that, sir.")


def test_an_offer_is_left_as_it_is(tmp_path, pc):  # noqa: F811
    offer = "I would advise some rest, sir. If you wish, I shall remind you at seven."
    reply, sent = talk(tmp_path, pc, "I am tired", offer)
    assert reply.text == offer and len(sent) == 1


def test_a_message_for_a_friend_is_no_order_for_the_laptop(tmp_path, pc):  # noqa: F811
    draft = "تحت أمر حضرتك يا فندم: «معلش يا علي، هتأخر شوية»"
    reply, sent = talk(tmp_path, pc, "اكتبلي رسالة لصاحبي علي اني هتأخر", draft)
    assert reply.text == draft and len(sent) == 1

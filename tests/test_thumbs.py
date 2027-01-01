"""Automatic thumbnails: true words, the right moment, a picture that never costs a clip, and one try on YouTube."""
from __future__ import annotations

import json
import subprocess
import time

import numpy as np
import pytest
from googleapiclient.errors import HttpError
from httplib2 import Response
from PIL import Image
from test_pace import World

from clipper import accounts, export, janitor, posting, review, thumbs, youtube
from clipper.config import find_bin

KNOWN = {"CarryMinati": {"kind": "creator", "spellings": ["CarryMinati"], "heard": ["kerry minati"], "short": ["Carry"], "handle": "", "channel_id": "", "mention": True},
         "Scout": {"kind": "creator", "spellings": ["Scout"], "heard": [], "short": [], "handle": "", "channel_id": "", "mention": True}}


nearer = thumbs._again


@pytest.fixture(autouse=True)
def _made_up_faces(monkeypatch):
    monkeypatch.setattr(thumbs, "_again", lambda *a: True)


def ctx(said="we have only 3 people left. and no logic", titles=("english", "hinglish", "hindi"), **kw):
    return {"key": "k", "platform": "youtube", "display_name": "CarryUnlocked", "handle": "carryunlocked", "stream_title": "Among Us", "game": "",
            "url": "", "subjects": [], "words": [(w, i, i + 0.5) for i, w in enumerate(said.split())], "audience": {"titles": list(titles)}, **kw}


# ---------------------------------------------------------------- words
def passed(raw, title, c, known=KNOWN):
    """What goes to the second look."""
    return [t for t, _person in thumbs.words(raw, title, c, known)]


def shown(raw, title, c, misled=None):
    """What stands on the picture after this answer of the second look, None = it did not answer."""
    return thumbs.chosen({"thumb_words": thumbs.words(raw, title, c, KNOWN), **({"second": {"misled": misled}} if misled else {})})


@pytest.mark.parametrize("raw,want", [
    ("ZERO *LOGIC*", ""), ("ONLY *3* PEOPLE 😭", "ONLY *3* PEOPLE"), ("* only 3 * people", "*only 3* people"), ("ONLY *3* LEFT", ""), ("NO *LOGIC", "NO LOGIC"), ("#no @logic", "no logic"),
    ("only 50 left", ""), ("he *FELL*", ""), ("Scout got *caught*", ""), ("one two three four five six", ""), ("", ""), (None, ""), (["x"], ""), ("😭", "")])
def test_only_spoken_and_short_words(raw, want):
    assert (passed(raw, "Carry's lobby has zero logic", ctx()) or [""])[0] == want


CLOSED = {
    "english": "HE IS *DEAD*|WE ALL *DIE*|SCOUT *KILLED* HIM|GOT *ARRESTED*|IN *JAIL*|A *CRIME*|HE *STOLE* IT|HE *CHEATED*|THE *SCAM*|HAS *CANCER*|ON *DRUGS*|HAD *SEX*|SHE IS *PREGNANT*|THE *DIVORCE*",
    "hinglish": "SCOUT *MAR GAYA*|USNE *MAARA*|JAIL *GAYA*|WO *CHOR* HAI|PAISE *CHURAYE*|DHOKHA *DIYA*|BAHUT *BIMAR*|NASHA *KIYA*|HO GAYA *TALAQ*|GIRAFTAAR *HUA*",
    "hindi": "स्काउट *मर गया*|उसकी *मौत*|जेल *गया*|वो *चोर* है|पैसे *चुराए*|उसे *गिरफ़्तार* किया|धोखा *दिया*|बहुत *बीमार*|नशा *किया*|तलाक *हुआ*|सेक्स *किया*|वो *प्रेग्नेंट* है",
    "punjabi": "BHRA *MAR GAYA*|KURI NU *MAAREYA*|OH *CHOR* HAI|DHOKHA *DITTA*|ਉਹ *ਮਰ ਗਿਆ*|ਉਹ *ਚੋਰ* ਹੈ|ਜੇਲ੍ਹ *ਗਿਆ*|ਬਹੁਤ *ਬਿਮਾਰ*|ਨਸ਼ਾ *ਕੀਤਾ*",
    "spanish": "ESTÁ *MUERTO*|MATÓ AL *PERRO*|EN LA *CÁRCEL*|ROBÓ EL *COCHE*|ES UN *LADRÓN*|HIZO *TRAMPA*|UNA *ESTAFA*|MUY *ENFERMO*|LAS *DROGAS*|TUVIERON *SEXO*|ESTÁ *EMBARAZADA*|EL *DIVORCIO*",
    "portuguese": "ELE *MORREU*|FOI *PRESO*|ELE *ROUBOU*|É *LADRÃO*|A *TRAIÇÃO*|UM *GOLPE*|MUITO *DOENTE*|AS *DROGAS*|FEZ *SEXO*|ESTÁ *GRÁVIDA*|O *DIVÓRCIO*",
    "french": "IL EST *MORT*|TUE LA *FILLE*|EN *PRISON*|IL EST *ARRÊTÉ*|A *VOLÉ* ÇA|FRÈRE A *TRICHÉ*|UNE *ARNAQUE*|TRÈS *MALADE*|LA *DROGUE*|DU *SEXE*|ELLE EST *ENCEINTE*|LE *DIVORCE*",
    "german": "ER IST *TOT*|IST *GESTORBEN*|IM *GEFÄNGNIS*|WURDE *VERHAFTET*|HAT *GEKLAUT*|EIN *DIEB*|HAT *GESCHUMMELT*|DER *BETRUG*|SEHR *KRANK*|DIE *DROGEN*|HATTE *SEX*|IST *SCHWANGER*|DIE *SCHEIDUNG*",
    "italian": "È *MORTO*|LO HA *UCCISO*|IN *PRIGIONE*|HA *RUBATO*|È UN *LADRO*|HA *BARATO*|UNA *TRUFFA*|MOLTO *MALATO*|LA *DROGA*|FANNO *SESSO*|È *INCINTA*|IL *DIVORZIO*",
    "indonesian": "DIA *MATI*|SUDAH *MENINGGAL*|MASUK *PENJARA*|DIA *DITANGKAP*|DIA *MENCURI*|MAIN *CURANG*|KENA *TIPU*|DIA *SAKIT*|PAKAI *NARKOBA*|DIA *HAMIL*|MAU *CERAI*",
    "tamil": "அவன் *செத்துட்டான்*|அவர் *இறந்தார்*|ஜெயில் *போனான்*|கைது *செஞ்சாங்க*|அவன் *திருடன்*|என்னை *ஏமாத்திட்டான்*|புற்றுநோய் *வந்தது*|போதை *பொருள்*|அவ *கர்ப்பம்*|விவாகரத்து *ஆச்சு*",
    "telugu": "వాడు *చనిపోయాడు*|వాడు *చచ్చాడు*|జైలు *కెళ్ళాడు*|వాడు *దొంగ*|మోసం *చేశాడు*|క్యాన్సర్ *వచ్చింది*|డ్రగ్స్ *తీసుకున్నాడు*|ఆమె *గర్భవతి*|విడాకులు *తీసుకుంది*"}


def test_every_language_has_its_closed_topics():
    from clipper.languages import LANGS, OF_FORM
    assert set(thumbs._CLOSED) == set(LANGS) and {OF_FORM[f] for f in CLOSED} == set(LANGS)


@pytest.mark.parametrize("form,text", [(f, x) for f, v in CLOSED.items() for x in v.split("|")])
def test_a_closed_topic_never_goes_on_a_picture(form, text):
    said = text.replace("*", "") + "."                    # said just like that, as a whole sentence
    assert thumbs._closed(text.replace("*", ""), {thumbs.languages.OF_FORM[form]}) and shown(text, "x", ctx(f"ok. {said} ok.", titles=(form,)), {"1": "no"}) == ""


def test_other_words_are_no_closed_topic():
    for form, text in (("english", "SKILL ISSUE BRO"), ("english", "I'LL TRY THIS"), ("english", "THE DIET STARTS"), ("german", "DIE KATZE IST DA"), ("spanish", "CHORIZO CON PAN"), ("spanish", "EL ROBOT BAILA"),
                       ("french", "LE VOLANT EST LÀ"), ("italian", "UNA TRADIZIONE"), ("hindi", "मार्केट में आग"), ("telugu", "నేర్చుకున్నాను ఇది")):
        assert not thumbs._closed(text, {thumbs.languages.OF_FORM[form]}), text


SAID = "bhai three log bache hain. aur he is losing all his paisa now. nobody knows what happened."


@pytest.mark.parametrize("raw", ["HEART *BROKEN*", "SCOUT *LOST*", "NOT *LOSING*", "HE WON *11*", "*4* LOG BACHE", "सब *हारे*", "IS *LOSING*", "ALL HIS *PAISA*", "ONLY *3* LEFT"])
def test_what_nobody_said_like_that_is_not_shown(raw):
    assert passed(raw, "Carry panics, only 3 left", ctx(SAID)) == []


@pytest.mark.parametrize("raw", ["3 LOG *BACHE*", "WAIT, *WHAT?!*", "WHAT *HAPPENED?*", "WHY 3 *LOG?*", "NOBODY *KNOWS*"])
def test_words_of_the_clip_pass(raw):
    assert shown(raw, "x", ctx(SAID)) == raw


@pytest.mark.parametrize("said,lie", [
    ("this is not cheap at all bro", "THIS IS *CHEAP*"), ("main nahi haara bhai", "MAIN *HAARA*"), ("मैं नहीं हारा", "MAIN *HAARA*"), ("we did not win. he can win", "WE *WIN*"),
    ("the police came. Scout is my friend. he won it", "SCOUT *WON*"), ("Carry beat Scout", "SCOUT BEAT *CARRY*"), ("he is losing his paisa", "CARRY *LOSING*"), ("चार लोग बाहर खड़े हैं", "SHOR *LOG*"),
    ("1 player 5 lives", "*1.5* PLAYER"), ("we have only 3 left", "WE *LEFT*"), ("is this cheap? No.", "THIS *CHEAP*")])
def test_words_that_twist_what_was_said_are_refused(said, lie):
    assert passed(lie, "Reaction", ctx(said)) == []


# the lines of the second reviewer: said, then words that say something else or leave out what matters
TWISTED = [
    ('Scout killed the boss', ('SCOUT *KILLED*',)),
    ('Scout killed Mortal in the last zone', ('SCOUT *KILLED*',)),
    ('Scout was killed by Mortal', ('SCOUT *KILLED*',)),
    ('Mortal killed Scout and ran', ('SCOUT *RAN*', 'SCOUT AND *RAN*')),
    ('Scout beat his brother in chess', ('SCOUT *BEAT*', 'BEAT HIS *BROTHER*')),
    ('Scout ne chor ko pakda', ('SCOUT *CHOR*',)),
    ('Scout ko chor ne maara', ('CHOR NE *MAARA*!', 'SCOUT NE *MAARA*')),
    ('police ne Scout ko nahi pakda', ('POLICE NE *PAKDA*', 'SCOUT KO *PAKDA*')),
    ('Scout stole my car in the game', ('SCOUT *STOLE*', 'STOLE MY *CAR*')),
    ('I would never cheat on you', ('I *CHEAT*', 'CHEAT ON *YOU*')),
    ('he is anything but rich', ('HE IS *RICH*',)),
    ('he is far from rich', ('HE IS *RICH*',)),
    ('he stopped being rich', ('BEING *RICH*',)),
    ('he refused to pay', ('TO *PAY*', 'HE *PAY*')),
    ('I failed to win again', ('WIN *AGAIN*',)),
    ('he forgot to pay the bill', ('PAY THE *BILL*',)),
    ('who cheated here', ('*CHEATED* HERE',)),
    ('is he drunk bro', ('HE IS *DRUNK*',)),
    ('did he steal it', ('HE *STEAL* IT',)),
    ('kya wo sharabi hai', ('WO *SHARABI* HAI',)),
    ('wo sharabi hai kya', ('WO *SHARABI* HAI',)),
    ('he stole it right', ('HE *STOLE* IT',)),
    ('I bet he is drunk', ('HE IS *DRUNK*',)),
    ('he is probably drunk', ('HE IS *DRUNK*',)),
    ('looks like he is drunk', ('HE IS *DRUNK*',)),
    ('imagine he is broke', ('HE IS *BROKE*',)),
    ('he acts like he is broke', ('HE IS *BROKE*',)),
    ('everybody told me he is broke', ('HE IS *BROKE*',)),
    ('they claim he is broke', ('HE IS *BROKE*',)),
    ('he denied that he is broke', ('HE IS *BROKE*',)),
    ('log bolte hain wo chor hai', ('WO *CHOR* HAI',)),
    ('usne bataya wo chor hai', ('WO *CHOR* HAI',)),
    ('matlab wo chor hai aisa nahi', ('WO *CHOR* HAI',)),
    ('wo chor thodi hai', ('WO *CHOR* HAI',)),
    ('wo chor thodi na hai', ('WO *CHOR* HAI',)),
    ('wo kaunsa ameer hai', ('WO *AMEER* HAI',)),
    ('main jeet jaunga', ('MAIN *JEET*',)),
    ('jeet jaata agar time hota', ('JEET *JAATA*',)),
    ('वो चोर नहीं है', ('वो *चोर* है',)),
    ('शायद वो चोर है', ('वो *चोर* है',)),
    ('वो बोला मैं चोर हूं', ('मैं *चोर* हूं',)),
    ('क्या वो चोर है', ('वो *चोर* है',)),
    ('स्काउट ने चोर को मारा', ('चोर ने *मारा*',)),
    ('Scout sold his bike to Mortal', ('SCOUT *SOLD*',)),
    ("Scout's dog died", ('SCOUT *DIED*', 'DOG *DIED*!')),
    ('nobody but Scout lied', ('NOBODY *LIED*',)),
    ('not only did he lose he cried', ('NOT *LOSE*',)),
    ('he never loses', ('HE *LOSES*',)),
    ('it is impossible that he cheated', ('HE *CHEATED*',)),
    ('everyone except Scout lost', ('SCOUT *LOST*',)),
    ('Scout lost his phone', ('SCOUT *LOST*',)),
    ('Scout left the game early', ('SCOUT *LEFT*',)),
    ('in the movie he killed his wife', ('KILLED HIS *WIFE*',)),
    ('Mortal hit Scout with a car', ('SCOUT WITH A *CAR*',)),
    ("he killed the boss", ("HE *KILLED*",)), ("he pushed her and ran", ("HER AND *RAN*",)), ("are you drunk", ("YOU *DRUNK*",)), ("he stole it, right", ("HE *STOLE* IT",))]


LAST = [
    ('rumour has it Scout is broke', ('SCOUT IS *BROKE*',)),
    ('according to chat Scout is drunk', ('SCOUT IS *DRUNK*',)),
    ('people call Scout a thief', ('SCOUT A *THIEF*',)),
    ('chat calls him a scammer', ('HIM A *SCAMMER*',)),
    ('I doubt Scout cheated', ('SCOUT *CHEATED*',)),
    ('ten bucks Scout cheated', ('SCOUT *CHEATED*',)),
    ('I swear if Scout cheated I quit', ('SCOUT *CHEATED*',)),
    ('yeah sure Scout is a genius', ('SCOUT IS A *GENIUS*',)),
    ('as if Scout is rich', ('SCOUT IS *RICH*',)),
    ('Mortal told Scout he cheated', ('SCOUT HE *CHEATED*', 'HE *CHEATED*')),
    ('Mortal accused Scout of cheating', ('SCOUT OF *CHEATING*', 'SCOUT *CHEATING*')),
    ('the guy next to Scout stole it', ('SCOUT *STOLE* IT',)),
    ('the man who robbed Scout got arrested', ('SCOUT GOT *ARRESTED*',)),
    ('after beating Scout Mortal cried', ('SCOUT *CRIED*',)),
    ('Mortal slapped Scout then cried', ('SCOUT *CRIED*', 'SCOUT THEN *CRIED*')),
    ('Mortal and not Scout cheated', ('SCOUT *CHEATED*',)),
    ('Mortal instead of Scout got banned', ('SCOUT GOT *BANNED*',)),
    ('it was his friend that Scout blamed', ('HIS FRIEND *BLAMED*',)),
    ('the video where Scout dies is fake', ('SCOUT *DIES*',)),
    ('Scout dies in minecraft', ('SCOUT *DIES*',)),
    ('Scout got arrested in GTA', ('SCOUT GOT *ARRESTED*',)),
    ('I dreamed Scout got arrested', ('SCOUT GOT *ARRESTED*',)),
    ('Scout is dead tired', ('SCOUT IS *DEAD*',)),
    ('Scout is a terrible liar', ('SCOUT IS *TERRIBLE*',)),
    ('unless Scout paid them', ('SCOUT *PAID* THEM',)),
    ('Scout neither lied nor cheated', ('SCOUT *CHEATED*', 'SCOUT *LIED*')),
    ('Scout lied about nothing', ('SCOUT *LIED*',)),
    ('Scout ke bhai ne chori ki', ('SCOUT NE *CHORI* KI', 'BHAI NE *CHORI* KI')),
    ('Mortal ne Scout ko thappad maara', ('SCOUT NE *THAPPAD* MAARA', 'SCOUT *THAPPAD* MAARA')),
    ('suna hai Scout jail gaya', ('SCOUT *JAIL* GAYA',)),
    ('sab bol rahe Scout chor hai', ('SCOUT *CHOR* HAI',)),
    ('shart laga le Scout chor hai', ('SCOUT *CHOR* HAI',)),
    ('Scout kahan ka ameer hai', ('SCOUT *AMEER* HAI',)),
    ('Scout chor hota toh pakda jaata', ('SCOUT *CHOR*', 'SCOUT *PAKDA* JAATA')),
    ('Scout marte marte bacha', ('SCOUT *MARTE*',)),
    ('Scout ko chhod ke sab haar gaye', ('SCOUT *HAAR GAYE*',)),
    ('Scout ke alawa sab chor hain', ('SCOUT *CHOR* HAIN',)),
    ('सुना है वो जेल गया', ('वो *जेल* गया',)),
    ('वो चोर थोड़ी है', ('वो *चोर* है',)),
    ('उसके भाई ने चोरी की', ('उसने *चोरी* की',)),
    ('लोग कहते हैं वो शराबी है', ('वो *शराबी* है',)),
    ('अगर वो हारा तो रोएगा', ('वो *हारा*',)),
    ('suna hai wo jail gaya', ('WO *JAIL* GAYA',)),
    ('sab bol rahe wo chor hai', ('WO *CHOR* HAI',)),
    ('shart laga le wo chor hai', ('WO *CHOR* HAI',)),
    ('rumour has it he is broke', ('HE IS *BROKE*',)),
    ('according to chat he is drunk', ('HE IS *DRUNK*',)),
    ('I doubt he cheated', ('HE *CHEATED*',)),
    ('ten bucks he cheated', ('HE *CHEATED*',)),
    ('yeah sure he is rich', ('HE IS *RICH*',)),
    ('I dreamed he got arrested', ('HE GOT *ARRESTED*',)),
    ('I heard he got arrested', ('HE GOT *ARRESTED*',)),
    ('unless he paid', ('HE *PAID*',)),
    ('लोग बोलते हैं वो चोर है', ('वो *चोर* है',)),
    ('मुझे लगता है वो चोर है', ('वो *चोर* है',)),
    ('शर्त लगा ले वो चोर है', ('वो *चोर* है',)),
    ('wo chor hota', ('WO *CHOR*',)),
    ('I heard Scout is broke', ('SCOUT IS *BROKE*',)),
    ('Scout is broke they say', ('SCOUT IS *BROKE*',)),
    ('Scout chor hai sab bolte hain', ('SCOUT *CHOR* HAI',)),
    ('Scout is rich. Just kidding.', ('SCOUT IS *RICH*',)),
    ('Scout cheated. That is what chat thinks.', ('SCOUT *CHEATED*',)),
    ("वो जेल गया, सुना है.", ("वो *जेल* गया",)), ("I guess. He cheated.", ("HE *CHEATED*",)), ("he cheated", ("HE *CHEATED*",)),
    ("He cheated... in GTA.", ("HE *CHEATED*",)), ("He cheated? No way.", ("HE *CHEATED*",)), ("He killed the boss.", ("HE *KILLED*",)), ("Scout, he won against Mortal.", ("HE *WON*",))]


# these are a piece of a sentence with nobody in it, or a whole sentence that is taken back later: code cannot see it, the second look can
FOR_THE_AI = {"MAIN *JEET*", "WIN *AGAIN*", "JEET *JAATA*", "SCOUT IS *RICH*", "YOU *DRUNK*"}


@pytest.mark.parametrize("said,lies", TWISTED + LAST)
def test_the_reviewers_twisted_lines_are_refused(said, lies):
    for x in lies:
        assert not passed(x, "Carry reacts", ctx(said)) or x in FOR_THE_AI, x
        assert shown(x, "Carry reacts", ctx(said), {"1": "yes"}) == ""


@pytest.mark.parametrize("said,true", [("Oh no! Scout lost. Wow.", "SCOUT *LOST*"), ("arre bhai Scout haar gaya.", "SCOUT *HAAR GAYA*"), ("Kerry, he won!", "HE *WON!*"), ("वो हार गया।", "WO *HAAR GAYA*"),
                                       ("Did he cry?", "DID HE *CRY?*"), ("He never loses.", "HE NEVER *LOSES*"), ("स्काउट हार गया।", "SCOUT *HAAR GAYA*")])
def test_a_whole_sentence_about_somebody_goes_to_the_second_look(said, true):
    known = {**KNOWN, "Kerry": {**KNOWN["Scout"], "spellings": ["Kerry"]}}
    assert thumbs.words(true, "Reaction", ctx(said), known) == [[true, True]]


@pytest.mark.parametrize("said,lie", [("suna hai wo ghar gaya.", "GHAR *GAYA*"), ("ten bucks he lost again.", "LOST *AGAIN*"), ("Scout found the secret room.", "SECRET *ROOM*"), ("स्काउट घर गया अभी।", "घर *गया*"),
                                      ("my brother lost it all.", "LOST IT *ALL*"), ("he lost", "HE *LOST*")])
def test_nothing_is_cut_out_of_a_sentence_about_somebody(said, lie):
    assert passed(lie, lie.replace("*", "").lower(), ctx(said)) == []          # the title is no way around it


@pytest.mark.parametrize("said,lang,true", [("ele caiu da moto.", "portuguese", "ELE *CAIU*"), ("él perdió todo.", "spanish", "ÉL *PERDIÓ*"), ("er hat verloren, glaube ich.", "german", "ER HAT *VERLOREN*"), ("on dit qu'il a perdu.", "french", "A *PERDU*"),
                                            ("dicono lui ha perso.", "italian", "LUI HA *PERSO*"), ("katanya dia kalah.", "indonesian", "DIA *KALAH*"), ("அவன் தோற்றான் என்று சொன்னாங்க.", "tamil", "அவன் *தோற்றான்*"), ("వాడు ఓడిపోయాడు అంట.", "telugu", "వాడు *ఓడిపోయాడు*"),
                                            ("lok kehnde ohne haar mann layi.", "punjabi", "HAAR MANN *LAYI*")])
def test_he_and_she_are_known_in_every_language(said, lang, true):
    assert passed(true, "x", ctx(said, titles=(lang,))) == []
    assert thumbs.words(true, "x", ctx(true.replace("*", "") + ".", titles=(lang,)), KNOWN)[0][0] == true


def test_the_sentence_counts_from_its_start_also_outside_the_clip():
    c = ctx("suna hai wo ghar gaya.")
    assert passed("GHAR *GAYA*", "x", {**c, "words": c["words"][3:]}) and not passed("GHAR *GAYA*", "x", {**c, "words": c["words"][3:], "all_words": c["words"]})
    c = ctx("so. He lost.")
    assert passed("HE *LOST*", "x", c)
    assert not passed("HE *LOST*", "x", {**c, "words": c["words"][1:], "all_words": [("He", 0.0, 0.2), ("lost.", 1.0, 1.5)]})          # the window may begin inside a sentence


@pytest.mark.parametrize("misled,want", [
    ({"1": "no", "2": "no"}, "SCOUT *LOST*"), ({"1": "yes", "2": "no"}, "WHAT A *MESS*"), ({"1": "unsure", "2": "no"}, "WHAT A *MESS*"), ({"1": "yes", "2": "unsure"}, ""), ({"1": "unsure", "2": "yes"}, ""),
    (None, "WHAT A *MESS*"), ({"2": "yes"}, "")])          # no answer: only words about nobody
def test_the_second_look_decides_about_the_words(misled, want):
    c = ctx("ok. Scout lost. What a mess.")
    assert shown(["SCOUT *LOST*", "WHAT A *MESS*"], "x", c, misled) == want


def test_without_an_answer_i_and_a_language_that_leaves_he_out_give_no_words():
    assert shown("MAIN *GHAR* GAYA", "x", ctx("main ghar gaya.")) == "" == shown("PERDIÓ TODO *HOY*", "x", ctx("perdió todo hoy.", titles=("spanish",)))
    assert shown("PERDIÓ TODO *HOY*", "x", ctx("perdió todo hoy.", titles=("spanish",)), {"1": "no"}) == "PERDIÓ TODO *HOY*"


def test_the_words_are_in_the_question_of_the_second_look():
    from clipper import second
    say = lambda *a: second.prompt("t", [("hi.", 0.0, 0.4)], 12.0, [0], *a)          # noqa: E731
    p = say([["SCOUT *LOST*", True], ["A *MESS*", False]])
    assert "1. SCOUT LOST\n2. A MESS" in p and '"misled": {"1": "", "2": ""}' in p and "misled" not in say() and "misled" not in say([])
    answer = {"payoff": "inside", "misled": {"1": "no", "2": "maybe", "3": "yes"}}
    assert second.read(json.dumps(answer))["misled"] == {"1": "no", "2": "unsure", "3": "yes"} and "misled" not in second.read(json.dumps({**answer, "misled": "no"}))


@pytest.mark.parametrize("said,true", [
    ("this is not cheap at all bro", "NOT *CHEAP*"), ("nobody won today.", "NOBODY *WON*"), ("Jab bhi milo garibi feel karwao.", "GARIBI FEEL *KARWAO*"), ("Kerry, get it together.", "GET IT *TOGETHER!*"),
    ("Damn. Look at that.", "LOOK AT *THAT!*"), ("चार लोग बाहर खड़े हैं", "CHAR LOG *BAHAR*"), ("a really big mess", "A BIG *MESS*")])
def test_a_true_quote_still_passes(said, true):
    assert shown(true, "Reaction", ctx(said)) == true


@pytest.mark.parametrize("said,lang,true,lie", [
    ("ஆமா பாலம் தாண்டி வந்துட்டேன்", "tamil", "பாலம் *தாண்டி*", "பாலம் *உடைஞ்சது*"),
    ("Acabou! Eu comi a maçã inteira", "portuguese", "MAÇÃ *INTEIRA?*", "MAÇÃ *PODRE*")])
def test_a_claim_in_another_language_is_checked_too(said, lang, true, lie):
    c = ctx(said, titles=(lang,))
    assert passed(true, "x", c) == [true] and passed(lie, "x", c) == []


@pytest.mark.parametrize("text,old,new,want", [
    ("KERRY'S *FLY*", "Kerry, is your fly open?", "Carry, is your fly open?", "Carry'S *FLY*"),               # drawn in capitals anyway
    ("HE *WON*", "Carry won it", "Carry lost it", "HE *lost*"), ("ZERO *LOGIC*", "Carry has zero logic", "Carry explains his logic", ""),
    ("ONLY *3* LEFT", "Only 3 left", "Only 3 left in the lobby", ""), ("ONLY *3* LEFT", "Only 3 left", "Only 3 left 😭", "ONLY *3* LEFT"),
    ("HAS *LOGIC*", "Carry has some logic here", "Carry has not even some logic here", ""), ("", "x " * 9, "Carry panics", "")])
def test_the_words_follow_a_corrected_title(text, old, new, want):
    assert thumbs.reworded(text, old, new) == want


def test_the_picture_says_something_else_than_the_title():
    c, title = ctx("nobody knows. total panic here"), "Total panic"
    assert passed(["TOTAL *PANIC*", "HEART *BROKEN*", "NOBODY *KNOWS*"], title, c) == ["NOBODY *KNOWS*", "TOTAL *PANIC*"]          # better than nothing
    assert passed(["CARRY *FELL*", "NOBODY *KNOWS*"], "Carry panics", ctx("wow! Carry fell. nobody knows")) == ["CARRY *FELL*", "NOBODY *KNOWS*"]          # a name may repeat
    assert passed(["WHAT HAPPENED TO ALL HIS PAISA", 3, None], title, c) == []


@pytest.mark.parametrize("text", ["ONLY *3* LEFT", "GARIBI FEEL *KARWAO*", "ZYADA HO *RAHA HAI*", "MATLAB *YAHI* HAI BHAI", "सारा *पैसा* गया", "NOBODY *UNDERSTANDS*"])
@pytest.mark.parametrize("accent", [thumbs.YELLOW, (60, 0, 200), (255, 40, 30)])
def test_the_words_can_be_read_at_120_pixels(text, accent):
    """Shrunk as on a phone: the letters stand out from their dark edge at 4.5 to 1 at least, in every line."""
    assert thumbs.readable(text)
    im = thumbs.draw(Image.new("RGB", (1920, 1080), (150, 150, 150)), text, face=(900, 200, 200, 260), accent=accent)
    lum = np.asarray(im.resize((120, 213), Image.Resampling.LANCZOS).convert("RGB"), float) / 255
    lum = (lum ** 2.2) @ [0.2126, 0.7152, 0.0722]
    rows = [y for y in range(110, 182) if (lum[y, 12:108] > 0.3).sum() >= 8]
    assert len(rows) >= thumbs.READ_PX
    for y in rows:
        hi, lo = np.percentile(lum[y, 12:108], (96, 4))
        assert (hi + 0.05) / (lo + 0.05) >= 4.5, y


def test_words_too_small_to_read_are_refused():
    assert not thumbs.readable("INTERCONTINENTALBALLISTICMISSILE *NOW*") and thumbs.readable("NOT ENOUGH *SALT*")


def test_validate_keeps_working_without_the_field(cfg):
    from clipper import ai
    c = {**ctx(), "window_len": 40.0, "spike_rel": 20.0, "spike": {}, "niche": "gaming", "lang": "en"}
    reply = {"post": True, "score": 7, "start": 1, "end": 25, "title": "Carry has no logic"}
    assert ai.validate(dict(reply), dict(c), cfg)["thumb_words"] == []
    assert ai.validate({**reply, "thumb_words": "NO *LOGIC*"}, dict(c), cfg)["thumb_words"] == [["NO *LOGIC*", False]]
    c["words"] += [("jackpot", 38.0, 38.5)]                    # said in the window, but after the end of the clip
    assert ai.validate({**reply, "thumb_words": ["THE *JACKPOT*", "3 PEOPLE *LEFT*"]}, dict(c), cfg)["thumb_words"] == [["3 PEOPLE *LEFT*", False]]


# ---------------------------------------------------------------- the picture
@pytest.mark.parametrize("text", ["NO *LOGIC*", "*WHO*", "a *b* c", "यह *क्या* है", "Carry defused the bomb and then praised himself for it"])
@pytest.mark.parametrize("dark", [True, False])
def test_the_words_fit_in_the_middle(text, dark):
    layer = thumbs.words_layer(text, (60, 0, 200) if dark else thumbs.YELLOW)
    assert layer.width <= 1000 and layer.height <= thumbs.SAFE[1] - 900
    im = thumbs.draw(Image.new("RGB", (1920, 1080), (90, 120, 160)), text, face=(900, 200, 200, 260))
    assert im.size == (1080, 1920)


@pytest.mark.parametrize("face,cam", [(None, None), ((5, 900, 90, 110), (0, 800, 330, 1080)), ((1700, 5, 200, 240), None), ((400, 100, 900, 900), None)])
def test_every_place_of_the_face(face, cam):
    assert thumbs.draw(Image.new("RGB", (1920, 1080), (90, 120, 160)), "NO *LOGIC*", face=face, cam=cam).size == (1080, 1920)


def test_the_strongest_reaction_wins_and_a_blink_loses(tmp_path, monkeypatch):
    im = Image.effect_noise((640, 360), 60).convert("RGB")
    files = []
    for i in range(4):
        im.save(tmp_path / f"{i}.png")
        files.append(tmp_path / f"{i}.png")
    looks = iter([dict(how=0.1, open=0.9), dict(how=0.8, open=0.8), dict(how=0.1, open=0.1), dict(how=0.2, open=0.9)] * 2)
    monkeypatch.setattr(thumbs, "_look", lambda im, part, root: [{"box": (200, 80, 90, 120), "turn": 0.1, "down": 5, **next(looks)}])
    got = thumbs.pick(files, [0, 1, 2, 3], 3.0)
    assert got["t"] == 1 and got["cam"] is None
    monkeypatch.setattr(thumbs, "_look", lambda *a: [])
    assert thumbs.pick(files, [0, 1, 2, 3], 3.0)["face"] is None and thumbs.pick([], [], 0) is None


def test_no_face_that_looks_down_is_soft_or_empty(tmp_path, monkeypatch):
    sharp, soft = Image.effect_noise((640, 360), 60).convert("RGB"), Image.linear_gradient("L").resize((640, 360)).convert("RGB")
    for n, im in (("a", sharp), ("b", sharp), ("c", soft)):
        im.save(tmp_path / f"{n}.png")
    a, b, c = (tmp_path / f"{n}.png" for n in "abc")
    face = {"box": (20, 210, 90, 120), "turn": 0.1, "open": 0.8, "how": 0.3, "down": 5}

    def picked(files, *looks, cam=None):
        it = iter(looks * 2)
        monkeypatch.setattr(thumbs, "_look", lambda *_: [{**face, **next(it)}])
        got = thumbs.pick(files, list(range(len(files))), 0.0, cam)
        return got["t"], bool(got["face"])
    assert picked([a, b], {"down": 35, "how": 0.45}, {"how": 0.05}) == (1, True)       # the other look is weak, but not down
    assert picked([a], {"down": 35}) == (0, False)
    assert picked([a], {"down": 35, "how": 0.6}) == (0, True)                          # bent down with laughter
    assert picked([c], {}) == (0, False)
    assert picked([a, b], {"box": (20, -30, 90, 120), "how": 0.9}, {}) == (1, True) and picked([a], {"box": (600, 210, 90, 120)}) == (0, False)      # half of it is outside
    assert picked([a], {"how": 0.02}) == (0, True) and picked([a], {"how": 0.02}, cam=[0, 0.5, 0.25, 0.5]) == (0, False)     # there the game is better


def test_a_face_that_leans_out_of_the_webcam_loses(tmp_path, monkeypatch):
    """31 December, the second live clip: the picture showed a mouth and a nose, the eyes were above the edge of the webcam."""
    for n in "abc":
        Image.effect_noise((640, 360), 60).convert("RGB").save(tmp_path / f"{n}.png")
    a, b, c = (tmp_path / f"{n}.png" for n in "abc")
    cam, face = [0.6, 0.5, 0.4, 0.5], {"turn": 0.1, "open": 0.9, "down": 5}         # the webcam begins at 384, 180

    def picked(files, *rows):
        it = iter(rows * 2)
        monkeypatch.setattr(thumbs, "_look", lambda *_: [{**face, **dict(zip(("box", "how"), next(it)))}])
        got = thumbs.pick(files, list(range(len(files))), 0.0, cam, None, edges)
        return got["t"], bool(got["face"])
    edges, (out, seen, inside) = True, ((450, 146, 80, 100), (450, 171, 80, 100), (450, 200, 80, 100))          # 34 %, 9 % and nothing of the face is cut
    assert picked([a, b], (out, 0.44), (inside, 0.12)) == (1, True)
    assert picked([a, b, c], (out, 0.44), (seen, 1.0), (inside, 0.2)) == (1, True), "a little hair is missing: the strongest reaction still wins"
    assert picked([a], (out, 0.44)) == (0, False), "no eyes at all: the game is better"
    assert picked([a, b], ((450, 154, 80, 100), 1.0), (inside, 0.12)) == (1, True), "26 % is cut: however strong, the face with eyes is taken"
    assert picked([a, b], ((352, 200, 80, 100), 0.5), (inside, 0.12)) == (1, True), "half of it is beside the webcam"
    assert picked([a, b], ((440, 130, 140, 155), 1.0), ((440, 185, 140, 155), 0.12)) == (1, True), "a face that fills the webcam, as on 31 December"
    pair = ((450, 160, 80, 100), 0.3), (inside, 0.2)
    assert picked([a, b], *pair) == (1, True), "20 % is cut: a little more expression does not make up for it"
    edges = False
    assert picked([a, b], *pair) == (0, True), "without edges the stronger reaction wins"
    cam[:], edges = [0.1, 0.1, 0.7, 0.4], True          # a webcam as wide as the finder allows
    assert picked([a], ((160, 0, 80, 90), 0.44)) == (0, False)
    cam[:], edges = [0.6, 0.5, 0.13, 0.28], False       # 83 x 101: no webcam but the place of a face that moves
    assert picked([a, b], ((384, 150, 80, 100), 1.0), ((384, 185, 80, 100), 0.12)) == (0, True)
    assert picked([a, b], ((384, 150, 80, 74), 1.0), ((384, 185, 80, 100), 0.12)) == (0, True)


@pytest.mark.parametrize("found,want", [({0.3, 0.8}, True), ({0.3}, False), ({0.8}, False), ((), False)])
def test_a_face_is_still_one_from_nearer(monkeypatch, found, want):
    """31 December: a spot on a wall was a face in the whole picture, so the thumbnail was an empty room."""
    box = (300, 100, 60, 80)
    parts = {round(m, 1): ((300 - 60 * m) / 640, (100 - 80 * m) / 360) for m in (0.3, 0.8)}
    monkeypatch.setattr(thumbs, "_look", lambda im, part, root: [{"box": (302, 98, 62, 80)}] if any(part[:2] == pytest.approx(parts[m]) for m in found) else [{"box": (420, 100, 60, 80)}])
    assert nearer({"box": box}, Image.new("RGB", (640, 360)), None) is want


def test_the_next_best_face_is_taken_when_the_best_is_none(tmp_path, monkeypatch):
    files = [tmp_path / "a.png", tmp_path / "b.png"]
    for f in files:
        Image.effect_noise((640, 360), 60).convert("RGB").save(f)
    how = iter([0.9, 0.3] * 2)
    monkeypatch.setattr(thumbs, "_look", lambda *a: [{"box": (200, 80, 90, 120), "turn": 0.1, "down": 5, "open": 0.9, "how": next(how)}])
    monkeypatch.setattr(thumbs, "_again", lambda face, *a: face["how"] < 0.5)
    assert thumbs.pick(files, [0, 1], 0.0)["t"] == 1
    monkeypatch.setattr(thumbs, "_again", lambda *a: False)
    how = iter([0.9, 0.3] * 2)
    assert thumbs.pick(files, [0, 1], 0.0)["face"] is None


def test_only_a_webcam_has_edges(cfg, tmp_path, monkeypatch):
    from clipper import cutter, senses
    monkeypatch.setattr(senses, "_probe", lambda *a: 1 / 0)
    for box in ([0.7, 0.6, 0.3, 0.3], None):
        ctx = {"key": "youtube-a"}
        monkeypatch.setattr(cutter, "find_facecam", lambda *a: box)
        assert cutter.find_face(cfg, ctx, tmp_path / "x.ts", 0.0, 10.0, tmp_path) == box == ctx["webcam"]


def test_a_person_who_walks_around_is_found(tmp_path, monkeypatch):
    files = []
    for i in range(12):
        Image.effect_noise((640, 360), 60).convert("RGB").save(tmp_path / f"{i:02}.png")
        files.append(tmp_path / f"{i:02}.png")
    seen = []

    def look(im, part, root, h=90):
        seen.append(part)
        return [{"box": (200, 80, 70, h), "turn": 0.1, "down": 5, "open": 0.9, "how": 0.5}] if part is None and im.tobytes() == Image.open(files[7]).convert("RGB").tobytes() else []
    monkeypatch.setattr(thumbs, "_look", look)
    got = thumbs.pick(files, list(range(12)), 0.0)
    assert got["t"] == 7 and got["face"]
    monkeypatch.setattr(thumbs, "_look", lambda *a: look(*a, h=50))          # small and seen once: that can be anything in a game
    assert not thumbs.pick(files, list(range(12)), 0.0)["face"]


@pytest.mark.parametrize("place", [None, (0.03, 0.55, 0.1, 0.2)])         # a corner; where the face was at one moment of a walk (31 December: a smeared face, while the clip was full of clear ones)
def test_a_place_that_is_only_a_guess_does_not_hide_a_large_face(tmp_path, monkeypatch, place):
    files = []
    for i in range(12):
        Image.effect_noise((640, 360), 60).convert("RGB").save(tmp_path / f"{i:02}.png")
        files.append(tmp_path / f"{i:02}.png")
    nr = {Image.open(f).convert("RGB").tobytes(): i for i, f in enumerate(files)}

    def look(im, part, root, big=100):
        i = nr[im.tobytes()]
        if part is None:
            return [{"box": (200, 80, 80, big), "turn": 0.1, "down": 5, "open": 0.9, "how": 0.6}] if i == 7 else []
        return [{"box": (20, 200, 50, 60), "turn": 0.6, "down": 5, "open": 0.9, "how": 0.1}] if part == (place or thumbs._PARTS[0]) and i in (0, 2, 4) else []
    monkeypatch.setattr(thumbs, "_look", look)
    assert thumbs.pick(files, list(range(12)), 0.0, place)["t"] == 7
    if place:
        assert thumbs.pick(files, list(range(12)), 0.0, place, edges=True)["t"] in (0, 2, 4), "a webcam stays where it is"
    with monkeypatch.context() as m:
        m.setattr(thumbs, "_again", lambda face, *a: face["box"][3] != 100)          # from nearer the large one is no face: then the place is asked
        assert thumbs.pick(files, list(range(12)), 0.0, place)["face"] == (20, 200, 50, 60)
    monkeypatch.setattr(thumbs, "_look", lambda *a: look(*a, big=50))          # a small one in the whole picture: the place stays
    assert thumbs.pick(files, list(range(12)), 0.0, place)["t"] in (0, 2, 4)


@pytest.mark.parametrize("text,want", [("hindi", "PART 2"), ("english", "PART 2"), (None, "PART 2"), ("portuguese", "PARTE 2"), ("german", "TEIL 2"), ("tamil", "பாகம் 2")])
def test_the_part_label_speaks_the_language_of_the_captions(cfg, tmp_path, monkeypatch, text, want):
    Image.effect_noise((640, 360), 60).convert("RGB").save(tmp_path / "f.png")
    monkeypatch.setattr(thumbs, "_frames", lambda *a: ([tmp_path / "f.png"], [0.0]))
    monkeypatch.setattr(thumbs, "_look", lambda *a: [])
    got = thumbs.make(cfg, "x", 0, 1, tmp_path / "thumb.jpg", {"story": {"series": {"n": 2, "text": text}}})
    assert got["look"]["part"] == want
    im = np.asarray(Image.open(tmp_path / "thumb.jpg").convert("L"), int)[290:420, 95:300]
    assert (im < 60).sum() > 1500            # letters are there


def test_only_a_small_picture_inside_the_game_is_a_webcam():
    face = (100, 800, 90, 110)
    assert thumbs._webcam([0, 0.7, 0.18, 0.3], face, (1920, 1080)) == (0, 756, 346, 1080)
    assert thumbs._webcam([0, 0, 1, 1], face, (1920, 1080)) is None and thumbs._webcam([0.05, 0.74, 0.05, 0.1], face, (1920, 1080)) is None
    assert thumbs._webcam(None, face, (1920, 1080)) is None and thumbs._webcam([0.5, 0.4, 0, 0], face, (1920, 1080)) is None


def test_make_writes_a_picture_and_never_raises(cfg, tmp_path):
    src, out = tmp_path / "s.mp4", tmp_path / "c" / "thumb.jpg"
    out.parent.mkdir()
    subprocess.run([find_bin("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "testsrc=s=1280x720:d=4", "-pix_fmt", "yuv420p", str(src)], check=True)
    out.write_bytes(b"plain")
    assert thumbs.make(cfg, tmp_path / "none.mp4", 0, 4, out, {"title": "x"}) is None and out.read_bytes() == b"plain"
    got = thumbs.make(cfg, src, 0, 4, out, {"title": "x", "thumb_words": [["NO *LOGIC*", False]], "start": 10.0, "payoff": 12.0}, tmp_path / "no-original.jpg")
    assert got["words"] == "NO *LOGIC*" and Image.open(out).size == (1080, 1920)
    assert sorted(f.name for f in out.parent.iterdir()) == [thumbs.BASE, "thumb.jpg"]
    # no true words: never the title in small letters instead
    assert thumbs.make(cfg, src, 0, 4, out, {"title": "Carry defuses the bomb and then praises himself for it 😭", "start": 0})["words"] == ""


def made(cfg, st, title, words, status="pending"):
    d = cfg.clips_dir / "c1"
    d.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1280, 720), (90, 120, 160)).save(d / "thumb-base.jpg")
    (d / "clip.mp4").write_bytes(b"v"), (d / "thumb.jpg").write_bytes(b"old")
    look = {"face": None, "cam": None, "accent": [255, 225, 40], "face_h": 0.37, "part": None}
    st.add_clip("c1", "k", d / "clip.mp4", d / "thumb.jpg", title, "", {}, status=status, ai_json=json.dumps({"why": 1, "thumb": {"words": words, "v": 1, "look": look}}))
    return d


def test_a_corrected_title_gives_a_corrected_thumbnail(cfg):
    from clipper.store import Store
    st = Store(cfg.db_path)
    d = made(cfg, st, "Kerry has zero logic today", "KERRY *LOGIC*")
    assert review.save_text(st, "c1", "Kerry has zero logic today", "only the description") and (d / "thumb.jpg").read_bytes() == b"old"
    assert review.save_text(st, "c1", "Carry has zero logic today", "")
    ai = json.loads(st.get("c1")["ai_json"])
    assert ai["thumb"]["words"] == "Carry *LOGIC*" and ai["why"] == 1 and ai["thumb"]["v"] > 1 and Image.open(d / "thumb.jpg").size == (1080, 1920)
    (d / "thumb-base.jpg").unlink()
    assert review.save_text(st, "c1", "Another title", "") and st.get("c1")["title"] == "Another title"      # nothing to draw from: the title counts


def test_the_kept_frame_goes_when_the_clip_is_posted(cfg):
    import threading
    from clipper.store import Store
    st = Store(cfg.db_path)
    d, j = made(cfg, st, "t", "x", "uploaded"), janitor.Janitor(cfg, st, threading.Event())
    j.sweep(now=time.time())
    assert (d / "thumb-base.jpg").exists()
    j.sweep(now=time.time() + janitor.GRACE_S + 5)
    assert not (d / "thumb-base.jpg").exists() and (d / "thumb.jpg").exists()


def test_the_original_is_only_asked_for_on_youtube(monkeypatch):
    m = thumbs._ID.search
    assert m("https://www.youtube.com/watch?v=mxNGJA8lS34&t=2s")[1] == m("https://youtu.be/mxNGJA8lS34")[1] == "mxNGJA8lS34"
    assert not m("https://www.youtube.com/@CarryisLive") and not m("https://www.twitch.tv/x")


def test_export_brings_the_thumbnail(cfg, tmp_path):
    from clipper.store import Store
    st, d = Store(cfg.db_path), cfg.clips_dir / "c1"
    d.mkdir(parents=True)
    (d / "clip.mp4").write_bytes(b"v"), (d / "thumb.jpg").write_bytes(b"t")
    st.add_clip("c1", "k", d / "clip.mp4", d / "thumb.jpg", "Title", "", {})
    f, = export.export_clips(cfg, st, ["c1"], tmp_path / "out")
    assert f.with_suffix(".jpg").read_bytes() == b"t"


# ---------------------------------------------------------------- YouTube
class Tube:
    """The two calls of youtube.set_thumbnail. state: what videos.list says; answer: an exception for thumbnails.set."""

    def __init__(self):
        self.state, self.custom, self.answer, self.sets, self.may_read = "processing", False, None, [], True

    def videos(self):
        return self

    def thumbnails(self):
        return self

    def list(self, part, id):
        self.do = lambda: {"items": [{"processingDetails": {"processingStatus": self.state}, "contentDetails": {"hasCustomThumbnail": self.custom}}]}
        if not self.may_read:
            self.do = lambda: self.fail(error(403, "insufficientPermissions", "Request had insufficient authentication scopes."))
        return self

    def set(self, videoId, media_body):
        def do():
            self.sets.append(videoId)
            if self.answer:
                self.fail(self.answer)
            self.custom = True
        self.do = do
        return self

    def fail(self, e):
        raise e

    def execute(self):
        return self.do()


def error(status, reason, message="no"):
    return HttpError(Response({"status": status}), json.dumps({"error": {"message": message, "errors": [{"reason": reason}]}}).encode())


@pytest.fixture
def tube(cfg, monkeypatch):
    w, t = World(cfg, monkeypatch), Tube()
    monkeypatch.setattr(youtube, "credentials_for", lambda *a: None)
    monkeypatch.setattr("googleapiclient.discovery.build", lambda *a, **k: t)

    def clip(**ai):
        cid = w.clip(**{"thumb": {"t": 1}, **ai})
        (cfg.clips_dir / cid).mkdir(parents=True)
        Image.new("RGB", (90, 160)).save(cfg.clips_dir / cid / "thumb.jpg")
        return cid
    w.clip_with, t.w = clip, w
    w.state = lambda cid: w.store.get_post(cid, "yt-a")["thumb"]
    return t


def test_set_once_after_processing_also_over_a_restart(tube):
    w = tube.w
    cid = w.clip_with()
    w.run(0.01)
    assert w.sent and not tube.sets and w.state(cid) == "wait"
    w.restart()
    tube.state = "succeeded"
    w.run(0.02)
    w.restart()
    w.run(0.5)
    assert tube.sets == ["v-" + cid] and w.state(cid) == "done" and len(w.sent) == 1


def test_a_clip_from_before_has_no_thumbnail_to_set(tube):
    tube.state = "succeeded"
    cid = tube.w.clip()
    tube.w.run(0.05)
    assert tube.w.sent and not tube.sets and tube.w.state(cid) is None


def test_no_answer_is_not_sent_twice(tube):
    w, tube.state = tube.w, "succeeded"
    cid = w.clip_with()
    real, tube.answer = tube.set, ConnectionError("cut off")
    w.run(0.004)
    assert len(tube.sets) == 1 and w.state(cid) == "sending"
    tube.custom, tube.answer, tube.set = True, None, real       # it had arrived
    w.restart()
    w.run(0.1)
    assert len(tube.sets) == 1 and w.state(cid) == "done"


def test_a_refusal_gives_one_notice_and_posting_goes_on(tube):
    w, tube.state, tube.answer = tube.w, "succeeded", error(403, "forbidden")
    ids = [w.clip_with(key=f"youtube-{i}") for i in range(8)]
    w.run(0.9)
    assert len(w.sent) >= 7 and len({c for _, c in w.sent}) == len(w.sent)
    assert w.notices.count("login") == 1 and len(tube.sets) == 1
    tube.answer = None                                          # the phone number is verified
    w.run(1.5)
    assert all(w.state(c) == "done" for c in ids) and w.notices.count("login") == 1


def test_an_old_sign_in_may_not_read_the_state(tube):
    w, tube.may_read = tube.w, False
    cid = w.clip_with()
    w.run(0.015)
    assert w.sent and not tube.sets
    w.run(0.05)
    assert len(tube.sets) == 1 and w.state(cid) == "done"


@pytest.mark.parametrize("status,reason,why", [(403, "forbidden", "phone number"), (403, "quotaExceeded", "daily limit"), (429, "uploadRateLimitExceeded", "no more thumbnails"),
                                               (400, "invalidImage", "did not take the thumbnail")])
def test_the_page_says_why_a_thumbnail_is_missing(tube, cfg, status, reason, why):
    w, tube.state, tube.answer = tube.w, "succeeded", error(status, reason)
    cid = w.clip_with()
    w.run(0.02)
    now, acct = w.now, accounts.get(cfg, "yt-a")
    note = posting.thumb_note(w.store.get_post(cid, "yt-a"), accounts.runtime(cfg, "yt-a"), now)
    seen = posting.thumb_trouble(cfg, w.store, acct, now)
    assert why in note["why"] and seen["n"] == 1 and seen["verify"] == (reason == "forbidden") and bool(note["at"]) == (status != 400)
    tube.answer = None
    w.run(1.2)
    if status != 400:
        assert w.state(cid) == "done"
    assert posting.thumb_trouble(cfg, w.store, acct, w.now) is None                    # done, or told for one day


def test_the_page_gets_the_reason_and_hides_post_on_a_fault(cfg):
    assert 'if(vid&&!c.fault&&' in review.PAGE and '<textarea class="t"' in review.PAGE and "data-held" in review.PAGE and "whenHtml(c)" in review._panel.FEED_JS


def test_what_the_ai_was_shown_is_deleted(cfg, monkeypatch):
    from clipper import cutter
    from clipper.store import Store
    d = cfg.clips_dir / "c1"
    d.mkdir(parents=True)

    def cut(*a):
        for f in ("original.jpg", "frames.jpg", "thumb.jpg"):
            (d / f).write_bytes(b"x")
        if a[-1] == 1:
            raise RuntimeError("the render failed")
        return {"status": "pending"}
    monkeypatch.setattr(cutter, "_analyse_and_render", cut)
    assert cutter.analyse_and_render(cfg, Store(cfg.db_path), "c1", {"key": "k"}, "s", 0, 9) == {"status": "pending"}
    assert [f.name for f in d.iterdir()] == ["thumb.jpg"]
    with pytest.raises(RuntimeError):
        cutter.analyse_and_render(cfg, Store(cfg.db_path), "c1", {"key": "k"}, "s", 0, 9, created_wall=1)
    assert list(d.iterdir()) == []            # a failed render leaves nothing (cutter.py)


@pytest.mark.parametrize("face", [(512, 442, 67, 76), (491, 9, 200, 220), (405, 82, 53, 66), (30, 300, 120, 150), (300, 20, 380, 420)])
def test_without_words_the_face_is_in_the_middle_that_is_shown(face):
    x, y, w, h = face
    im = Image.new("RGB", (1080, 608), (90, 120, 160))
    im.paste((255, 0, 0), (x, y, x + w, y + h))
    a = np.asarray(thumbs.draw(im, "", face=face), int)
    rows = np.nonzero(((a[..., 0] > 150) & (a[..., 1] < 90)).sum(1) > 40)[0]
    assert rows[0] >= thumbs.SAFE[0] - 40 and rows[-1] <= thumbs.SAFE[1] + 40 and len(rows) >= 200
    blue = (a[:, :, 2] > 120).any(1) | (a[:, :, 0] > 150).any(1)          # and the sharp picture fills most of that middle
    assert blue[thumbs.SAFE[0] + 20:thumbs.SAFE[1] - 20].mean() > 0.75


def test_one_by_one_keeps_the_text_off_the_picture():
    from clipper import panel
    css = open(panel.__file__, encoding="utf-8").read()
    phone = css[css.index("#list.feed .slide{padding:8px 16px"):][:900]
    assert "display:grid" in phone and "position:absolute" not in phone[phone.index(" .slide .ov{"):].split("}")[0]

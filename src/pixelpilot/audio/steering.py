"""What words said while a task runs mean for that task.

  stops(text)     "No, stop", "Stop doing that", "Stop the task": the same as "Stop"
  holds(text)     "Wait", "Don't send it", "Not this one": it must stop now, and
                  what to do instead is still to come
  corrects(text)  "No, the blue one", "Use my work email instead", "I meant the
                  second one": it goes on, but differently
  adds(text)      "And tell him I will be late": the rest of the request before it

Nothing here looks at the task. The caller asks only while one runs, waits for
an answer or was stopped a moment ago: with nothing running the same words are
a request like any other. "Stop the timer" and "pause the music" are never
about the task, because they name something of their own.

English, as the unfinished-sentence rule (hands_free.py); a stop word may be
in any language utterance.py knows. The on-device recognizer often leaves the
comma out ("No use Gmail."), so no rule needs one where the words are enough.
"""

from __future__ import annotations

import re

from .utterance import _STOP_WORDS, _norm, clean_transcript

MAX_WORDS = 10  # a longer sentence says more than "stop"

# In front of the words that count. "ну", "nu": the recognizer's Indian English "No, stop." is "Ну, стоп." or "Nu stop.".
_LEAD = (
    r"(?:(?:no|nope|nah|ну|nu|wait|hey|oh|ah|ok|okay|please|just|now|sorry|hold on|my god|i said|can you|could you) )*"
)
_TASK = r"(?:(?:the|this|that|your) (?:current )?task|what you ?a?re doing)"
# What the app itself does, so "stop typing" is about the task and "stop recording" is not.
_DOING = r"(?:doing|working|typing|writing|clicking|scrolling|selecting|sending|deleting|moving|opening|searching)"
_IT = r"(?:it|that|this|them|these|those)"
_SOON = r"(?:now|right now|right there|there|here|immediately|at once|already|please|ok|okay|no|yet|again|at all)"
_WORD_OF_STOP = "|".join(re.escape(w) for w in sorted(_STOP_WORDS, key=len, reverse=True))
_STOPS = re.compile(
    rf"{_LEAD}(?:(?:{_WORD_OF_STOP}|wait|no)(?: |$))*(?:{_WORD_OF_STOP})"
    rf"(?: (?:{_DOING}(?: (?:{_IT}|{_TASK}))?|{_TASK}|{_IT}|everything|all|{_SOON}))*"
)
# "Don't worry", "Don't know": about the speaker, not about a step.
_NOT_A_STEP = r"(?!(?:worry|mind|know|think|care|want|need|like|have|understand|see|you|we|they|stop|wait|cancel|pause|disturb)\b)"
_HOLDS = re.compile(
    rf"{_LEAD}(?:"
    r"(?:wait|hold on|hold it)(?: (?:a|one|just a) (?:second|sec|minute|moment|bit))?"
    rf"|(?:dont|do not)(?: {_NOT_A_STEP}\w+(?: (?:{_IT}|anything))?)?"
    rf"|not (?:{_IT}|here|there)(?: ones?)?"
    rf")(?: {_SOON})*"
)
_NO = re.compile(r"(?:(?:oh|ah|ok|okay|hey) )*(?:(?:no|nope|nah|ну)(?: |$))+")

_GAP = r"[\s,.;:!?–—-]+"
_START = rf"^(?:(?:oh|ah|ok|okay|hey|sorry|actually|please|no|nope|nah|wait|hold on|stop){_GAP})*?"
_CORRECTS = re.compile(
    _START + r"(?:"
    # "No, the blue one", "No use Gmail"; not "no problem", "no sound is coming".
    rf"(?:no|nope|nah)(?:[\s]*[,.;:!–—-]{_GAP[:-1]}*|\s+(?!(?:problems?|worries|idea|need|one|doubt|matter|wonder|more|"
    r"longer|way|issues?|sound|audio|results?|such)\b))(?!thank|(?:thats|its) (?:fine|ok|okay|good|right|all)\b)\w"
    # "Wait, use my work email"; not "wait for the page to load".
    rf"|(?:wait|hold on){_GAP}(?!(?:for|until|till|a|an|some|to|and|then|here|there|one|two|three|five|ten|\d+)\b)\w"
    rf"|i meant{_GAP}[“\"]?\w|i mean\s+(?:the|this|that|these|those|my|in|on|from|to|not|a|an)\b"
    # "Not that button, the one below": the second half says which.
    rf"|not\s+(?:{_IT}|the|my|in|on|from|to|here|there)\b.*?(?:[,.;]\s*|\s(?=the\b|this\b|that\b|but\b))\w+\s+\w"
    rf"|(?:dont|do not)\s+{_NOT_A_STEP}\w+\s+\w"
    r"|but\s+(?:not|dont|only|keep|leave|use|skip|without|except)\s+\w|except\s+\w"
    r")"
)
_ADDS = re.compile(r"^and\s+(?!you\b|i\b|so\b|what\b|why\b|how\b)\w+\s+\w")


def _plain(text: str) -> str:
    """The words alone, lower case: "Don't send it." is "dont send it"."""
    return " ".join(_norm(clean_transcript(text)).replace("'", "").replace("-", " ").split())


def _marked(text: str) -> str:
    """The same with its punctuation, which tells "No, more" from "No more"."""
    return " ".join(clean_transcript(text).lower().replace("’", "'").replace("'", "").split())


def stops(text: str) -> bool:
    said = _plain(text)
    return len(said.split()) <= MAX_WORDS and bool(_STOPS.fullmatch(said))


def holds(text: str) -> bool:
    said = _plain(text)
    return len(said.split()) <= MAX_WORDS and bool(_HOLDS.fullmatch(said))


def bare_no(text: str) -> bool:
    """ "No.", "Oh no no": what is wrong, or what to do instead, may follow."""
    return bool(_NO.fullmatch(_plain(text)))


_IDENTIFIER = re.compile(r"[A-Z](?:[-_]?[A-Z0-9]){1,15}|[A-Z](?:,? +[A-Z]){1,7}")
_RESTATED = re.compile(rf"{_START}(?:i mean|i meant|correction){_GAP}", re.I)


def identifier(text: str) -> str | None:
    """Only an entire compact code or separately dictated initials.
    Keep the letters as transcribed. Never guess a similar-sounding code.
    """
    token = text.strip().removesuffix(".")
    if _IDENTIFIER.fullmatch(token):
        return token.replace(",", "").replace(" ", "")
    return None


def corrected_identifier(text: str) -> str | None:
    if prefix := _RESTATED.match(text):
        return identifier(text[prefix.end() :])
    return None


def corrects(text: str) -> bool:
    if stops(text) or holds(text) or bare_no(text):
        return False
    words = [w for w in _plain(text).split() if w != "please"]
    if len(words) > 2 and words[-1] == "instead":  # not "honey instead of sugar"
        return True
    return bool(_CORRECTS.match(_marked(text)) or corrected_identifier(clean_transcript(text)))


def adds(text: str) -> bool:
    return bool(_ADDS.match(_marked(text)))

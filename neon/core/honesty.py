"""Keep Neon honest: a reply may only say that something was done if a skill did it.

Small models sometimes describe an action they cannot perform ("File Explorer
has been opened.") when no skill could do it. :func:`claims_action` spots
replies that claim a finished action on the user's computer, and the agent
replaces such a reply with an honest one when no action skill succeeded in
that turn (see :meth:`neon.core.agent.Agent.chat`).

The patterns are deliberately narrow, so that normal answers ("The Suez Canal
was opened in 1869.", "To open File Explorer, press Windows + E.") are left
alone: they look for Neon itself claiming the action ("I've opened ...",
"Opening Notepad for you now", "I'll remind you at 6pm"), or for a whole
sentence announcing it ("Google Chrome has been opened.", "The volume is now
at 40%.", "Reminder set for 6pm.").

After a web search the second kind is not checked: there a sentence such as
"The new bridge has been opened." is news, not Neon claiming to have done it.
"""

from __future__ import annotations

import re

#: What Neon says instead of a made-up action when no skill that changes things was even tried.
CANT_DO_THAT = "Sorry, I couldn't do that, so nothing was opened or changed."
#: What Neon says instead of a made-up action when a skill was tried and failed.
DIDNT_WORK = "Sorry, that didn't work: {reason}"

# Things done to an app, a window, a setting or the computer, in the past tense.
_DONE = (
    r"(?:opened|re-?opened|launched|closed|quit|killed|terminated|"
    r"turned\s+(?:it\s+|them\s+)?(?:up|down|on|off)|muted|unmuted|locked|unlocked|"
    r"shut\s+(?:it\s+)?down|restarted|rebooted|signed\s+(?:you\s+)?out|logged\s+(?:you\s+)?out|"
    r"paused|resumed|skipped|minimi[sz]ed|maximi[sz]ed|"
    r"(?:increased|decreased|raised|lowered|reduced|set|changed|adjusted)\s+(?:the\s+|your\s+)?"
    r"(?:volume|brightness|sound)|"
    r"(?:took|taken|captured)\s+(?:a\s+|the\s+)?screenshot|"
    r"(?:set|scheduled|created|added|started|cancel(?:l)?ed|deleted|removed|cleared)\s+(?:up\s+)?"
    r"(?:(?:a|an|the|your|that|this|all(?:\s+of)?(?:\s+your|\s+the)?)\s+)?(?:[\w'-]+\s+){0,2}?"
    r"(?:reminders?|timers?|alarms?))"
)
# The same actions, as "<something> has been ___".
_PASSIVE = (
    r"(?:opened|re-?opened|launched|started|closed|quit|killed|terminated|"
    r"turned\s+(?:up|down|on|off)|muted|unmuted|locked|unlocked|shut\s+down|restarted|rebooted|"
    r"paused|resumed|skipped|minimi[sz]ed|maximi[sz]ed|saved|taken|captured|"
    r"(?:increased|decreased|raised|lowered|reduced|set|changed|adjusted)(?:\s+to\s+\d+\s*%?)?)"
)
# Present states that only hold after an action: "Notepad is now open".
_STATE = (
    r"(?:open|opened|closed|running|launched|muted|unmuted|locked|playing|paused|"
    r"(?:set\s+)?(?:at|to)\s+\d+\s*%)"
)
# "Opening Notepad for you now" at the start of a sentence.
_DOING = (
    r"(?:opening|launching|closing|quitting|muting|unmuting|locking|shutting\s+down|"
    r"restarting|rebooting|signing\s+(?:you\s+)?out|pausing|resuming|skipping|"
    r"turning\s+(?:the\s+\w+\s+)?(?:up|down|on|off)|"
    r"(?:increasing|decreasing|raising|lowering|setting|changing)\s+(?:the\s+|your\s+)?(?:volume|brightness)|"
    r"taking\s+(?:a\s+)?screenshot)"
)
# "Let me open Notepad for you."
_DO = (
    r"(?:open|launch|close|quit|mute|unmute|lock|shut\s+down|restart|reboot|sign\s+(?:you\s+)?out|"
    r"pause|resume|play|skip|turn\s+(?:\w+\s+)?(?:up|down|on|off)|"
    r"(?:increase|decrease|raise|lower|set|change)\s+(?:the\s+|your\s+)?(?:volume|brightness)|"
    r"take\s+(?:a\s+)?screenshot)"
)
# First words that make a sentence advice, a condition or a question, not a report:
# "Make sure the file has been closed." "Once Notepad is open, ..."
_NOT_A_REPORT = (
    r"(?:make\s+sure|ensure|check|verify|confirm|if|once|after|when|whenever|until|unless|"
    r"whether|before|note|wait|please|to|how|what|why|where|which|who|can|could|should|would|"
    r"will|do|does|did|is|are|was|were|has|have|had)\b"
)
_START = r"(?:^|(?<=[.!?:;…])\s+|(?<=\n))[ \t]*(?:[-*•]\s+|\d+[.)]\s+)?"
_LEAD = r"(?:(?:ok(?:ay)?|sure|alright|all\s+right|done|great|got\s+it|certainly|of\s+course)[,.!]?\s+)?"
_SUBJECT = r"[\w'&+.()-]+(?:\s+[\w'&+.()-]+){0,6}?"
_EXTRA = r"(?:\s+(?:for\s+you|now|successfully|right\s+away|already|instead|on\s+your\s+(?:computer|pc|laptop|screen)))*"
_SENTENCE_END = r"\s*(?:[.!…]|$)"
_FOR_YOU = r"(?:\s+[^\s.!?…]+){0,6}?(?:\s+(?:for\s+you|now|right\s+away|instead))+\s*(?:[.!…,]|$)"
_FLAGS = re.IGNORECASE | re.MULTILINE
_ITEMS = r"(?:reminders?|timers?|alarms?)"
# "a", "your 5-minute", "all of your" before "reminder", but never "no" or "any": "No reminders are set."
_ITEM_SUBJECT = (
    r"(?:(?:a|an|the|your|my|all(?:\s+of)?(?:\s+your|\s+the)?)\s+)?"
    r"(?:(?!(?:no|not|none|zero|any)\b)[\w'-]+\s+){0,2}?"
)
_ITEM_DONE = r"(?:set|scheduled|created|added|started|cancel(?:l)?ed|deleted|removed|cleared)"

# Third-person announcements ("Notepad has been opened.", "Reminder set for 6pm."). After a web
# search these are left alone, because there they are news about the world.
_ANNOUNCEMENTS = (
    # "File Explorer has been opened." "The volume has been set to 40%." (a whole sentence)
    re.compile(
        _START + _LEAD + rf"(?!{_NOT_A_REPORT}){_SUBJECT}"
        + rf"\s+(?:has|have)\s+(?:now\s+|just\s+)?been\s+(?:successfully\s+)?{_PASSIVE}"
        + _EXTRA + _SENTENCE_END,
        _FLAGS,
    ),
    # "Notepad is now open." "The volume is now at 40%." (a whole sentence)
    re.compile(
        _START + _LEAD + rf"(?!{_NOT_A_REPORT}){_SUBJECT}"
        + rf"(?:\s+is|\s+are|'s|'re)\s+now\s+{_STATE}" + _EXTRA + _SENTENCE_END,
        _FLAGS,
    ),
    # "Reminder set for 6pm." "Your 5-minute timer has been started." "All alarms cancelled."
    re.compile(
        _START + _LEAD + rf"(?!{_NOT_A_REPORT}){_ITEM_SUBJECT}{_ITEMS}"
        + r"(?:\s+(?:for|at|to|about)\b[^.!?\n]{0,40}?)?"
        + r"\s+(?:(?:is|are|has\s+been|have\s+been|was|were)\s+)?(?:now\s+|all\s+|successfully\s+)?"
        + rf"{_ITEM_DONE}\b",
        _FLAGS,
    ),
)

# Neon itself saying it did (or is doing) something: always checked.
_FIRST_PERSON = (
    # "I've opened File Explorer." "I just launched Chrome for you." "I have turned up the volume."
    re.compile(
        _START + _LEAD
        + r"(?:and\s+)?I(?:'ve|\s+have)?"
        + r"(?:\s+(?:just|now|also|successfully|already|gone\s+ahead\s+and|went\s+ahead\s+and))*"
        + rf"\s+{_DONE}\b",
        _FLAGS,
    ),
    # "Opening File Explorer for you now." "Turning the volume up now."
    re.compile(_START + _LEAD + _DOING + _FOR_YOU, _FLAGS),
    # "Launching Notepad..."
    re.compile(_START + _LEAD + _DOING + r"(?:\s+[^\s.!?…]+){1,4}\s*(?:\.\.\.|…)", _FLAGS),
    # "Let me open File Explorer for you." "I'll launch Chrome now."
    re.compile(
        _START + _LEAD
        + r"(?:let\s+me|I'll|I\s+will|I'm\s+going\s+to|I\s+am\s+going\s+to)"
        + r"(?:\s+(?:try\s+to|now|just|go\s+ahead\s+and|quickly))*"
        + rf"\s+{_DO}\b" + _FOR_YOU,
        _FLAGS,
    ),
    # "I'll remind you at 6pm." "I will remind you to drink water."
    re.compile(_START + _LEAD + r"(?:and\s+)?I(?:'ll|\s+will)\s+(?:also\s+|now\s+)?remind\s+you\b", _FLAGS),
    # "Setting a timer for 5 minutes." "Scheduling your reminder."
    re.compile(
        _START + _LEAD + r"(?:setting|starting|scheduling|cancel(?:l)?ing|adding|creating)\s+(?:up\s+)?"
        + rf"{_ITEM_SUBJECT}{_ITEMS}\b",
        _FLAGS,
    ),
    # "Let me set a reminder for 6pm." "I'll start a timer."
    re.compile(
        _START + _LEAD
        + r"(?:let\s+me|I'll|I\s+will|I'm\s+going\s+to|I\s+am\s+going\s+to)"
        + r"(?:\s+(?:now|just|go\s+ahead\s+and|quickly))*"
        + rf"\s+(?:set|start|schedule|cancel|add|create|delete|remove)\s+(?:up\s+)?{_ITEM_SUBJECT}{_ITEMS}\b",
        _FLAGS,
    ),
)


def claims_action(text: str, *, announcements: bool = True) -> bool:
    """True when ``text`` says that Neon did (or is doing) something on the computer.

    With ``announcements=False`` only Neon's own first-person claims count ("I've
    opened ..."), not sentences such as "The bridge has been opened." (used after
    a web search, where those are news).
    """
    if not text:
        return False
    flat = re.sub(r"[ \t]+", " ", text.replace("\u2019", "'"))
    patterns = _FIRST_PERSON + _ANNOUNCEMENTS if announcements else _FIRST_PERSON
    return any(pattern.search(flat) for pattern in patterns)


def honest_reply(failures: list[str]) -> str:
    """The reply that replaces a made-up action: why it failed, or that Neon can't do it."""
    for output in failures:
        reason = output.strip()
        if reason.lower().startswith("error:"):
            reason = reason[len("error:") :].strip()
        if reason:
            return DIDNT_WORK.format(reason=reason)
    return CANT_DO_THAT

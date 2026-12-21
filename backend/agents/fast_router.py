"""Instant commands: handle common requests locally in well under a second, with no AI call.

Anything not matched exactly (or anything multi-step) returns None and goes to the full Manager.
"""
import json
import re
import time
from datetime import datetime
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from backend.core.persona import assistant_name, user_title
from backend.tools import chrome_tabs, media_tools, tab_tools
from backend.tools.productivity_tools import read_clipboard, read_quick_notes, save_quick_note
from backend.tools.system_tools import APPROVED_APPS, get_system_status, open_app, open_url, resolve_closable_app

SITES = {
    "youtube": "https://www.youtube.com", "you tube": "https://www.youtube.com",
    "gmail": "https://mail.google.com", "mail": "https://mail.google.com", "email": "https://mail.google.com",
    "google": "https://www.google.com", "github": "https://github.com", "whatsapp": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com", "twitter": "https://x.com",
    "linkedin": "https://www.linkedin.com", "netflix": "https://www.netflix.com", "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
    "maps": "https://maps.google.com", "google maps": "https://maps.google.com", "drive": "https://drive.google.com",
    "google drive": "https://drive.google.com", "calendar": "https://calendar.google.com",
    "google calendar": "https://calendar.google.com", "hotstar": "https://www.hotstar.com",
    "jiohotstar": "https://www.hotstar.com", "prime video": "https://www.primevideo.com",
    "wikipedia": "https://www.wikipedia.org", "reddit": "https://www.reddit.com",
    "stack overflow": "https://stackoverflow.com", "news": "https://news.google.com", "spotify": "https://open.spotify.com",
    "youtube music": "https://music.youtube.com",
}
SITE_NAMES = {
    "youtube": "YouTube", "you tube": "YouTube", "gmail": "Gmail", "mail": "Gmail", "email": "Gmail",
    "github": "GitHub", "whatsapp": "WhatsApp", "linkedin": "LinkedIn", "chatgpt": "ChatGPT", "claude": "Claude",
    "jiohotstar": "JioHotstar", "hotstar": "Hotstar", "youtube music": "YouTube Music", "news": "Google News",
    "maps": "Google Maps", "drive": "Google Drive", "calendar": "Google Calendar", "twitter": "X",
}
NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "a": 1, "an": 1,
}
FILLER = re.compile(
    r"^(?:(?:hey|hi|appu|ok|okay|so|please|kindly|can you|could you|would you|will you|i want you to|i need you to|"
    r"just|now|quickly|go ahead and)\s+)+|(?:\s+(?:please|for me|now|right now|quickly|thanks|thank you))+$"
)
MULTI_STEP = re.compile(r"\b(and then|then|and also|after that|and save|and tell|and send|and summari[sz]e|and find|and check)\b")
STEP_SPLIT = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|and also|after that|and)\b\s*")
ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
            "last": 9, "1st": 1, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5, "6th": 6, "7th": 7, "8th": 8}
TAB = r"(?:tab|tabs)"
DSA = r"(?:leet ?code|lead code|lit code|dsa|d s a|striver'?s?)"  # "lead code": how speech recognition hears it
UPGRADE_REQUEST = (
    r"(?:upgrade|improve|update|extend) (?:yourself|your ?self|your code|appu)(?: so that| so| to| with| by| and)? (.{6,})|"
    r"(?:add|build|create|make|write|give yourself|give appu) (?:a |an |the )?(?:new )?(?:tool|feature|capability|ability|command|skill to your code|function)s?"
    r"(?: to (?:yourself|appu|your code))?(?: that| which| to| for| so (?:that )?(?:you|it) can)? (.{6,})|"
    r"(?:give yourself|teach yourself|i want you to be able|make yourself able) to (.{6,})"
)


def _num(text: str) -> float | None:
    text = text.strip()
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    return NUMBER_WORDS.get(text)


def youtube_top_result(query: str) -> tuple[str, str] | None:
    """Return (url, title) of YouTube's top video for a query by reading the results page."""
    request = Request(
        f"https://www.youtube.com/results?search_query={quote_plus(query)}",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131 Safari/537.36",
                 "Accept-Language": "en-US,en;q=0.9"},
    )
    with urlopen(request, timeout=8) as response:
        page = response.read(3_000_000).decode("utf-8", errors="replace")
    match = re.search(r'"videoRenderer":\{"videoId":"([\w-]{11})".{0,3000}?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', page)
    if match:
        return f"https://www.youtube.com/watch?v={match.group(1)}", json.loads(f'"{match.group(2)}"')
    plain = re.search(r'"videoId":"([\w-]{11})"', page)
    return (f"https://www.youtube.com/watch?v={plain.group(1)}", query) if plain else None


class FastRouter:
    def __init__(self, reminders=None, show_screen=None, todos=None, upgrader=None, practice=None):
        self.practice = practice  # PracticeSheet: the DSA checklist and LeetCode
        self.reminders = reminders
        self.todos = todos
        self.upgrader = upgrader
        self.show_screen = show_screen
        self.orb_control = None  # Set by the server once the desktop voice/orb is running
        self._raw = ""  # Original text of the current command (before lowercasing)
        self.rules = [
            (r"(?:hi|hello|hey there|good (?:morning|afternoon|evening))", self._info(self._greet)),
            (r"(?:thanks|thank you|thank you so much|cheers)", self._info(lambda m: f"Always a pleasure, {user_title()}.")),
            (r"(?:show|share|mirror|cast|display|open)(?: me)?(?: my| the)?(?: laptop'?s?| computer'?s?| pc'?s?)? screen"
             r"(?: (?:on|to) (?:my |the )?(?:phone|mobile))?|(?:show|let me see) (?:my |the )?(?:laptop|computer|desktop) on (?:my |the )?phone",
             self._share_screen),
            (r"(hide|show|bring back|unhide)(?: the| my)? (?:orb|reactor|arc reactor|bubble|circle|icon)", self._orb),
            (r"(?:what(?:'s| is) the time|what time is it|time|tell me the time|current time)", self._info(self._time)),
            (r"(?:what(?:'s| is) (?:the )?(?:date|day)(?: today)?|today'?s date|what day is (?:it|today))", self._info(self._date)),
            (r"(?:how much battery(?: do i have| is left)?|battery(?: status| level| percentage)?|what'?s my battery(?: level)?)", self._info(self._battery)),
            (r"(?:system status|status report|how'?s my (?:laptop|system|computer)(?: doing)?|system check)", self._info(self._status)),
            (r"(?:take a |grab a )?screenshot|take a screen ?shot|capture (?:the )?screen", self._screenshot),
            (r"(?:mute|mute (?:the )?(?:sound|audio|volume)|unmute|unmute (?:the )?(?:sound|audio|volume))", self._mute),
            (r"(?:set |change )?(?:the )?volume to (\w+)(?: percent| %)?", self._volume_set),
            (r"(?:turn |crank )?(?:the )?volume (up|down)(?: by (\w+)(?: percent| %)?)?|turn (?:it|the volume|the sound) (up|down)|"
             r"(increase|raise|decrease|lower|reduce) (?:the )?volume(?: by (\w+)(?: percent| %)?)?|(louder|quieter|softer)", self._volume),
            (r"(?:set |change )?(?:the )?(?:screen )?brightness to (\w+)(?: percent| %)?", self._brightness_set),
            (r"(?:turn )?(?:the )?(?:screen )?brightness (up|down)|(increase|raise|decrease|lower|reduce|dim) (?:the )?(?:screen )?brightness", self._brightness),
            # ----- self-upgrade (straight to the upgrader, no planning step) -----
            (UPGRADE_REQUEST, self._info(self._start_upgrade)),
            (r"(?:install|apply|use|merge)(?: the| my| your| that)?(?: new)? (?:upgrade|update)s?|install it|apply it",
             self._info(self._apply_upgrade)),
            (r"merge(?: all)?(?: your| the| appu'?s?| pending| leftover| old)* (?:upgrade )?(?:branches|upgrades)", self._info(self._merge_upgrades)),
            (r"(?:discard|cancel|drop|throw away|delete)(?: the| that| my)? (?:upgrade|update)", self._info(self._discard_upgrade)),
            (r"(?:how'?s|how is|what'?s|status of|check)(?: the| my| your)? (?:upgrade|update)(?: going| status| doing)?|upgrade status|is the upgrade (?:ready|done)",
             self._info(self._upgrade_status)),
            # ----- type an address into the user's own browser address bar -----
            (r"(?:type|enter|put|paste|write)(?: in)? (?:the )?(?:address |url |web address |website |link )?(.+?) "
             r"(?:in|into|on) (?:the |my )?(?:chrome |browser )?(?:address|url|search|location|omni) ?(?:bar|box)"
             r"(?: (?:in|of) (?:a )?(new) tab)?", self._address_bar),
            (r"(?:type|enter) (?:the |this )?(?:web )?(?:address|url|link):? (.+)", self._address_bar),
            (r"(?:go to|open|navigate to|load|visit) (.+?) (?:in|on) (?:this|the current|the same|current|same|my current) (?:tab|page)",
             self._address_bar),
            (r"navigate (?:this tab )?to (\S+\.\S+)", self._address_bar),
            # ----- browser tabs (the user's own Chrome/Edge) -----
            (r"(?:open |start |create )?(?:a )?(?:new|blank|empty) tab|open (?:a|another) tab", lambda m: self._browser("new_tab", "New tab open.")),
            (r"close (?:this|the|my|current|the current|that|active|the active) tab|close tab|close it|close this page|close the page",
             lambda m: self._browser("close_tab")),
            (r"close (?:all )?(?:the )?other " + TAB + r"|close all (?:tabs )?(?:except|but) (?:this|the current)(?: one| tab)?",
             lambda m: self._close_others()),
            (r"close (?:the |my |all )?(?:the )?(.+?) " + TAB, self._close_named_tab),
            (r"(?:re-?open|restore|bring back|undo close|undo closing)(?: the)?(?: last| previous)?(?: closed)? tab|"
             r"open (?:the )?(?:last )?closed tab", lambda m: self._browser("reopen_tab")),
            (r"(?:go to |switch to |move to |jump to )?(?:the )?next tab|tab right", lambda m: self._browser("next_tab")),
            (r"(?:go to |switch to |move to |jump to |go back to )?(?:the )?(?:previous|prev|last used) tab|tab left",
             lambda m: self._browser("previous_tab")),
            (r"(?:go to |switch to |move to |jump to |open )?(?:the )?(first|second|third|fourth|fifth|sixth|seventh|eighth|last|"
             r"\d(?:st|nd|rd|th)?) tab|(?:go to |switch to )?tab (?:number )?(\w+)", self._tab_number),
            (r"(?:switch|go|move|jump|change|take me|get me)(?: back)? to (?:the |my )?(.+?) window|"
             r"(?:focus|bring up|bring forward|bring back|show me|show|open|go to|switch to)(?: on)? (?:the |my )?(?:existing|already open|open|opened|running) (.+?)(?: window| app)?|"
             r"(?:focus|bring (?:up|forward)) (?:the |my )?(.+?)(?: window| app)?", self._switch_window),
            (r"(?:switch|go|move|jump|change|take me)(?: back)? to (?:the |my )?(.+?) " + TAB, self._switch_tab),
            (r"(?:switch|change|swap) to (?:the |my )?(.+)", self._switch_or_open),
            (r"(?:what|which) tabs? (?:are|do i have) open|(?:list|show)(?: me)?(?: all| my| the)*(?: open)? tabs|how many tabs(?: are open| do i have)?(?: open)?",
             self._info(lambda m: tab_tools.list_tabs()["message"])),
            (r"(?:what|which) (?:tab|page|site|website) (?:am i on|is this|is open)|what'?s (?:this|the current) (?:tab|page)",
             self._info(lambda m: tab_tools.current_tab()["message"])),
            (r"(?:reload|refresh)(?: the| this)?(?: page| tab| website| site)?", lambda m: self._browser("reload", "Refreshed.")),
            (r"hard (?:reload|refresh)(?: the| this)?(?: page)?", lambda m: self._browser("hard_reload", "Refreshed.")),
            (r"(?:go )?back(?: a| one)? page|go back|previous page|back", lambda m: self._browser("back")),
            (r"(?:go )?forward(?: a| one)? page|go forward|next page|forward", lambda m: self._browser("forward")),
            (r"scroll (down|up)(?: a bit| more| a little| please)?|page (down|up)|(?:keep )?scrolling (down|up)", self._scroll),
            (r"(?:scroll|go|jump|take me) to (?:the )?(top|bottom|end|start)(?: of (?:the |this )?page)?", self._scroll_edge),
            (r"zoom (in|out)|make (?:it|the text|text|the page|this) (bigger|larger|smaller)|(?:reset|normal) zoom|zoom (?:to )?(?:normal|100(?: percent| %)?|reset)",
             self._zoom),
            (r"(?:go |make it |enter |exit |toggle |turn on |turn off )?full ?screen(?: mode)?", lambda m: self._browser("fullscreen", "Done.")),
            (r"(?:open |start )?(?:a )?new (?:browser |chrome )?window", lambda m: self._browser("new_window", "New window open.")),
            (r"(?:open |start |go )?(?:an |a )?(?:incognito|private)(?: window| tab| mode)?", lambda m: self._browser("incognito", "Incognito window open.")),
            (r"(?:open|show)(?: me)?(?: my)?(?: browser| chrome)? history", lambda m: self._browser("history", "Here's your history.")),
            (r"(?:open|show)(?: me)?(?: my)? (?:browser|chrome) downloads", lambda m: self._browser("downloads", "Here are your downloads.")),
            (r"bookmark(?: this)?(?: page| tab| site)?|add (?:this )?(?:page |tab )?to bookmarks", lambda m: self._browser("bookmark", "Bookmark dialog's open.")),
            (r"search youtube for (.+)|youtube search(?: for)? (.+)|search (?:for )?(.+?) on youtube", self._youtube_search),
            # ----- windows, folders, laptop -----
            (r"(?:show|go to)(?: the| my)? desktop|minimi[sz]e (?:all|everything)(?: windows)?|hide (?:all )?(?:the )?windows",
             lambda m: self._window("show_desktop")),
            (r"(?:switch|change)(?: the)? window|alt tab|next window|go to (?:the )?(?:other|previous) window", lambda m: self._window("switch_window")),
            (r"(?:show )?(?:all )?(?:open )?windows|task view", lambda m: self._window("task_view")),
            (r"minimi[sz]e(?: this| the| it)?(?: window| app| browser| chrome)?", lambda m: self._window("minimize")),
            (r"maximi[sz]e(?: this| the| it)?(?: window| app| browser| chrome)?", lambda m: self._window("maximize")),
            (r"snap (?:it |this |the window |window )?(?:to the )?(left|right)", lambda m: self._window(f"snap_{m.group(1)}")),
            (r"(?:open|show|go to)(?: me)?(?: my| the)? (downloads?|documents?|desktop|pictures?|photos|music|videos?)(?: folder)?", self._folder),
            (r"lock(?: my| the)?(?: laptop| computer| pc| screen| system| it)", self._lock),
            (r"(?:cpu|ram|memory|disk|storage) (?:usage|status|level)|how much (?:ram|memory|cpu|storage|disk space)(?: is (?:used|left|free))?", self._info(self._status)),
            # ----- todos, notes, clipboard, reminders -----
            (r"add (.+?) to (?:my |the )?(?:todo|to do|to-do|task)s?(?: list)?|(?:new |add (?:a )?)(?:todo|to do|task):? (.+)", self._add_todo),
            (r"(?:what are|show|list|read)(?: me)? my (?:todos|to dos|to-dos|tasks)|what'?s on my (?:todo|to do|to-do) list|(?:my )?(?:todo|to do) list",
             self._info(self._list_todos)),
            (r"(?:take|make|save|write)(?: a)? note:? (.+)|note (?:down |that )?(.+)", self._note),
            (r"(?:read|show)(?: me)? my (?:quick )?notes|what are my notes", self._info(self._read_notes)),
            (r"what'?s (?:on|in) (?:my |the )?clipboard|read (?:my |the )?clipboard", self._info(self._clipboard)),
            (r"(?:what are|show|list)(?: me)? my reminders|any reminders|do i have any reminders", self._info(self._list_reminders)),
            (r"(pause|resume|stop)(?: the)?(?: music| song| video| playback| media)?|(?:play|continue)(?: the)?(?: music| song| video| media)?",
             self._media_toggle),
            (r"(?:next|skip)(?: the)?(?: song| track| video)?|play (?:the )?next(?: song| track| video)?|skip this(?: song| track| video)?", lambda m: self._media("next")),
            (r"(?:previous|last)(?: song| track| video)|play (?:the )?previous(?: song| track| video)?|go back a (?:song|track)", lambda m: self._media("previous")),
            (r"(?:open youtube and |go to youtube and |on youtube )?play (.+?)(?: on youtube| in youtube| from youtube| on you tube)?", self._play),
            (r"(?:open|go to|show me|bring up)(?: the| my)? ((?:(?! in | on ).)+?) tab", self._open_site_tab),
            (r"(?:open|launch|start|go to|show me|bring up)\s+(.+)", self._open),
            (r"close (?:the |my )?(.+)", self._close_site),
            (r"(?:google|search(?: google)?(?: for)?|look up|search the web for)\s+(.+)", self._search),
            (r"(?:set |start )?(?:a )?timer (?:for )?(\w+(?: \w+)?) (second|minute|hour)s?|(\w+) (second|minute|hour) timer", self._timer),
            (r"remind me in (\w+) (minute|hour)s? to (.+)|remind me to (.+) in (\w+) (minute|hour)s?", self._remind),
        ]

        if practice:
            self.rules[:0] = self._practice_rules()

    def _practice_rules(self) -> list:
        """The DSA checklist. Anything that needs thinking (hints, reviews) goes to the LeetCode agent."""
        item = r"(?:problem|question)"
        this = rf"(?:the |this |today'?s )?(?:{DSA} )?{item}"
        done = r"(?:as )?(?:done|solved|complete|completed)"

        def run(action, numbered=False):
            return self._info(lambda m: self._practice(action, *([int(m.group(1))] if numbered else [])))

        return [
            (rf"(?:open|show|give)(?: me)? (?:the |my |a )?(?:next |today'?s |new )?{DSA} {item}|"
             rf"(?:open|show|give)(?: me)? (?:the )?(?:next|today'?s) {item}", run("open_problem")),
            (rf"(?:open|show|give)(?: me)? (?:the )?(?:{DSA} )?{item} (?:number )?(\d+)", run("open_problem", True)),
            (rf"i(?:'ve| have)? (?:just )?(?:solved it|(?:solved|finished|completed) {this})|"
             rf"(?:check|verify)(?: if| whether)? i(?:'ve| have)? (?:solved it|(?:solved|finished|completed) {this})|"
             rf"(?:check|verify) my {DSA}(?: submissions?| progress| solutions?)?|(?:did i solve|have i solved) (?:it|{this})",
             run("check_solved")),
            (rf"mark (?:the )?(?:{DSA} )?{item} (?:number )?(\d+) {done}", run("mark_done", True)),
            (rf"mark (?:it|{this}) {done}", run("mark_done")),
            (rf"skip {this}", run("skip_problem")),
            (rf"(?:show |what'?s |what is )?(?:me )?(?:my )?{DSA} progress|"
             rf"how many (?:{DSA} )?{item}s (?:have i|did i|i have|i've) (?:solved?|done|finished|completed)|"
             rf"how many {DSA} {item}s are left", run("progress")),
            (rf"(?:open|show)(?: me)? (?:the |my )?{DSA} (?:checklist|check list|sheet|list)",
             lambda m: self._practice("open_checklist")),
        ]

    def _practice(self, action: str, *args) -> str:
        result = getattr(self.practice, action)(*args)
        return result["message"] if result["status"] == "success" else self._issue_reply(result["message"])

    # ------------------------------------------------------------ entry point
    def try_handle(self, text: str) -> str | None:
        """Run an instant command. Afterwards self.last_quiet says whether it was a plain action that worked
        (nothing to say), as opposed to an answer, a question back, or a problem."""
        self.started_claude_code = False  # Set when an instant command hands work to Claude Code (self-upgrade)
        self._answered = self._issue = False
        self.last_quiet = False
        self.handoff = None  # Set when the first steps of a multi-step command ran here and the rest needs the Manager
        reply = self._try_handle(text)
        self.last_quiet = bool(reply) and not self._answered and not self._issue
        return reply

    def _info(self, handler):
        """Wrap handlers whose reply is information the user asked for (time, battery, tab list...)."""
        def answer(m):
            self._answered = True
            return handler(m)
        return answer

    def _issue_reply(self, message: str) -> str:
        """A problem or a question back to the user: always spoken."""
        self._issue = True
        return message

    def _try_handle(self, text: str) -> str | None:
        self._raw = re.sub(r"\s+", " ", text or "")
        cleaned = re.sub(r"[?!,]+|\.(?=\s|$)", " ", (text or "").lower()).strip()  # keep dots inside "github.com"
        cleaned = re.sub(r"\s+", " ", cleaned)
        previous = None
        while previous != cleaned:  # Strip polite filler at both ends, repeatedly
            previous = cleaned
            cleaned = FILLER.sub("", cleaned).strip()
        name = assistant_name().lower()
        if set(cleaned.split()) <= {name, "hey", "hi", "ok", "okay", "yo"} and name in (text or "").lower():  # Just "Hey Appu" / "Appu, Appu": no Claude needed
            self._answered = True
            return f"Yes, {user_title()}?"
        if not cleaned:
            return None
        cleaned = re.sub(r"^(?:opened|opening)\b", "open", cleaned)  # Common speech-to-text slip
        if self.upgrader and re.fullmatch(UPGRADE_REQUEST, cleaned, flags=re.S) and len(cleaned) <= 1500:
            return self._run_one(cleaned)  # Upgrade requests are long sentences; send them straight to the builder
        if len(cleaned) > 160:
            return None
        if not MULTI_STEP.search(cleaned) and len(cleaned) <= 80:
            reply = self._run_one(cleaned)
            if reply:
                return reply
        # "close this tab and open gmail": run locally only if EVERY step is an instant command
        steps = [step for step in STEP_SPLIT.split(cleaned) if step]
        if len(steps) < 2 or not all(self._match(step) for step in steps):
            return None
        replies = []
        for index, step in enumerate(steps):
            reply = self._run_one(step)
            if not reply:  # "open github and open my localagent repo": the rest goes to the Manager
                if not replies:
                    return None
                done = " ".join(replies)
                rest = " and then ".join(steps[index:])
                self.handoff = f"(Already done just now: {done}) Now: {rest}"
                return None
            replies.append(reply)
            time.sleep(0.25)  # Let the browser/window settle before the next shortcut
        return " ".join(replies)

    def _match(self, cleaned: str):
        for pattern, handler in self.rules:
            match = re.fullmatch(pattern, cleaned)
            if match:
                return handler, match, pattern
        return None

    def _run_one(self, cleaned: str) -> str | None:
        found = self._match(cleaned)
        if not found:
            return None
        handler, match, pattern = found
        try:
            reply = handler(match)
        except Exception as error:  # Fall back to the full Manager if a quick action fails
            print(f"[FastRouter] {pattern[:30]}... failed: {error}")
            return None
        if reply:
            print(f"[FastRouter] handled instantly: {cleaned}")
        return reply or None

    # ------------------------------------------------------------ handlers: browser & windows
    def _say(self, result: dict, success: str | None = None) -> str | None:
        """Tool result -> spoken reply. Browser-not-open errors are worth saying; other errors go to the Manager."""
        if result["status"] == "success":
            return success or result["message"]
        if "No Chrome" in result["message"] or "No open tab" in result["message"]:
            return self._issue_reply(result["message"])
        return None

    def _browser(self, action: str, success: str | None = None):
        return self._say(tab_tools.browser_shortcut(action), success)

    def _address_bar(self, m):
        """'type github.com in the address bar' -> type it into the user's own browser and press Enter."""
        target = re.sub(r"^(?:the|my)\s+", "", m.group(1).strip())
        target = re.sub(r"\s+(?:website|site|page)$", "", target).strip()
        new_tab = m.lastindex is not None and m.lastindex >= 2 and bool(m.group(2))
        if target in SITES:
            target = SITES[target]
        else:  # Commands are lowercased and lose '?' etc.; recover the user's original text (URL paths are case-sensitive)
            loose = r"[\s?!,]+".join(re.escape(part) for part in target.split(" "))
            original = re.search(loose, self._raw, re.IGNORECASE)
            if original:
                target = original.group(0)
        result = tab_tools.type_in_address_bar(target, new_tab=new_tab)
        return result["message"] if result["status"] == "success" or "can't be typed" in result["message"] else self._say(result)

    def _close_named_tab(self, m):
        everything = bool(re.match(r"close (?:the |my )?all\b", m.group(0)))
        name = re.sub(r"^(?:the|my|all|all the)\s+", "", m.group(1)).strip()
        if name in {"this", "current", "that", "active", "these"}:
            return None
        if name in {"other", "the other", "all other", "all the other"}:
            return self._close_others()
        return self._close_tab_by_name(SITE_NAMES.get(name, name), everything)

    def _close_tab_by_name(self, name: str, everything: bool = False) -> str | None:
        """Press the tab's own close button (all Chrome windows, no tab flipping); keyboard fallback for Edge etc."""
        names = [n.strip() for n in re.split(r"\s*(?:,|\band\b|&)\s*", name) if n.strip()]
        if len(names) > 1:  # "close the gmail, leetcode and github tabs"
            closed, missing = [], []
            for each in names:
                result = chrome_tabs.close_chrome_tab(SITE_NAMES.get(each, each), close_all_matches=True)
                if result["status"] == "success":
                    closed.append(each)
                    continue
                words = each.split()  # "gmail leetcode" (commas are dropped when speech is cleaned up)
                hits = [w for w in words if len(words) > 1 and chrome_tabs.close_chrome_tab(SITE_NAMES.get(w, w), close_all_matches=True)["status"] == "success"]
                closed.extend(hits)
                missing.extend(w for w in (words if len(words) > 1 else [each]) if w not in hits)
            if missing:
                return self._issue_reply(f"Closed {', '.join(closed) or 'nothing'}; couldn't find {', '.join(missing)}.")
            return f"Closed {', '.join(closed)}."
        result = chrome_tabs.close_chrome_tab(name, close_all_matches=everything)
        if result["status"] == "success":
            return result["message"]
        if result.get("result") == "multiple_matches":
            return self._issue_reply(result["message"])
        if result.get("result") == "no_match":
            return self._issue_reply(f"There's no {name} tab open.")
        return self._say(tab_tools.close_tab_named(name))

    def _close_others(self):
        result = chrome_tabs.close_other_chrome_tabs()
        return result["message"] if result["status"] == "success" else None

    def _switch_tab(self, m):
        name = re.sub(r"^(?:the|my)\s+", "", m.group(1)).strip()
        return self._say(tab_tools.switch_to_tab(SITE_NAMES.get(name, name)))

    def _switch_window(self, m):
        name = next(g for g in m.groups() if g).strip()
        result = tab_tools.switch_to_window(name)
        if result["status"] == "success":
            return result["message"]
        return self._issue_reply(result["message"])

    def _switch_or_open(self, m):
        """'switch to vs code' -> that app's window; 'switch to youtube' -> that tab, or open the site."""
        name = re.sub(r"\s+(?:website|site|tab|page|app|window)$", "", m.group(1).strip())
        if name not in SITES and tab_tools.find_window(name):
            return tab_tools.switch_to_window(name)["message"]
        result = tab_tools.switch_to_tab(SITE_NAMES.get(name, name))
        if result["status"] == "success":
            return result["message"]
        if name in SITES:
            open_url(SITES[name])
            return f"Opening {SITE_NAMES.get(name, name.title())}."
        return None

    def _tab_number(self, m):
        word = m.group(1) or m.group(2)
        number = ORDINALS.get(word) or _num(re.sub(r"(st|nd|rd|th)$", "", word))
        if not number:
            return None
        return self._say(tab_tools.go_to_tab_number(int(number)))

    def _scroll(self, m):
        direction = next(g for g in m.groups() if g)
        return self._browser("scroll_down" if direction == "down" else "scroll_up", "Scrolled.")

    def _scroll_edge(self, m):
        return self._browser("top" if m.group(1) in {"top", "start"} else "bottom", "Done.")

    def _zoom(self, m):
        words = " ".join(g for g in m.groups() if g)
        if words in {"in", "bigger", "larger"}:
            return self._browser("zoom_in", "Zoomed in.")
        if words in {"out", "smaller"}:
            return self._browser("zoom_out", "Zoomed out.")
        return self._browser("zoom_reset", "Zoom reset.")

    def _youtube_search(self, m):
        query = next(g for g in m.groups() if g).strip()
        open_url(f"https://www.youtube.com/results?search_query={quote_plus(query)}")
        return f"Here's YouTube for {query}."

    @staticmethod
    def _window(action: str):
        result = tab_tools.window_action(action)
        return "Done." if result["status"] == "success" else None

    @staticmethod
    def _folder(m):
        result = tab_tools.open_folder(m.group(1))
        return result["message"] if result["status"] == "success" else None

    @staticmethod
    def _lock(_m):
        result = media_tools.lock_screen()
        return "Locking up." if result["status"] == "success" else None

    # ------------------------------------------------------------ handlers: self-upgrade
    def _start_upgrade(self, m):
        if not self.upgrader:
            return None
        result = self.upgrader.start_self_upgrade(m.string)  # Full sentence: the builder needs the context
        self.started_claude_code = result.get("status") == "success"
        return result["message"]

    def _apply_upgrade(self, m):
        if not self.upgrader:
            return None
        has_work = (self.upgrader.job or {}).get("state") == "ready" or self.upgrader.pending_branches()
        if m.group(0) in {"install it", "apply it"} and not has_work:
            return None  # "install it" about something else: let the Manager work it out
        return self.upgrader.apply_upgrade()["message"]

    def _merge_upgrades(self, _m):
        return self.upgrader.merge_pending_upgrades()["message"] if self.upgrader else None

    def _discard_upgrade(self, _m):
        return self.upgrader.discard_upgrade()["message"] if self.upgrader else None

    def _upgrade_status(self, _m):
        return self.upgrader.upgrade_status()["message"] if self.upgrader else None

    # ------------------------------------------------------------ handlers: productivity
    def _add_todo(self, m):
        task = (m.group(1) or m.group(2) or "").strip()
        if not self.todos or not task:
            return None
        result = self.todos.add_todo(task)
        return f"Added to your list: {task}." if result["status"] == "success" else None

    def _list_todos(self, _m):
        if not self.todos:
            return None
        items = self.todos.list_todos()["todos"]
        if not items:
            return "Your todo list is clear."
        names = "; ".join(item["task"] for item in items[:5])
        more = f", plus {len(items) - 5} more" if len(items) > 5 else ""
        return f"You've got {len(items)} on your list: {names}{more}."

    @staticmethod
    def _note(m):
        text = (m.group(1) or m.group(2) or "").strip()
        if len(text) < 3:
            return None
        return "Noted." if save_quick_note(text)["status"] == "success" else None

    @staticmethod
    def _read_notes(_m):
        result = read_quick_notes(5)
        if result["status"] != "success":
            return None
        notes = [re.sub(r"^- \[[^\]]*\]\s*", "", str(n)) for n in result.get("notes", [])]
        return f"Your latest notes: {'; '.join(notes)}." if notes else "You don't have any notes yet."

    @staticmethod
    def _clipboard(_m):
        result = read_clipboard()
        if result["status"] != "success":
            return None
        text = (result.get("text") or "").strip()
        return f"Your clipboard says: {text[:300]}" if text else "Your clipboard is empty."

    def _list_reminders(self, _m):
        if not self.reminders:
            return None
        items = self.reminders.list_reminders().get("reminders", [])
        if not items:
            return "No reminders set."
        names = "; ".join(str(item.get("message", "")) for item in items[:5])
        return f"You have {len(items)} reminder{'s' if len(items) != 1 else ''}: {names}."

    # ------------------------------------------------------------ handlers
    def _share_screen(self, _m):
        if not self.show_screen:
            return None
        self.show_screen()
        return "Your laptop screen is now live on the phone's Screen tab."

    def _orb(self, m):
        if not self.orb_control:
            return None
        show = m.group(1) != "hide"
        if not self.orb_control(show):
            return None
        return "The orb is back." if show else "Orb hidden. Say 'show the orb' to bring it back."

    @staticmethod
    def _greet(_m):
        hour = datetime.now().hour
        part = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"
        return f"Good {part}, {user_title()}. How can I help?"

    @staticmethod
    def _time(_m):
        return f"It's {datetime.now().strftime('%I:%M %p').lstrip('0')}, {user_title()}."

    @staticmethod
    def _date(_m):
        return f"Today is {datetime.now().strftime('%A, %d %B %Y')}."

    @staticmethod
    def _battery(_m):
        battery = get_system_status()["battery"]
        if not isinstance(battery, dict):
            return "This machine doesn't report a battery."
        state = "charging" if battery["plugged_in"] else "on battery"
        return f"Battery is at {battery['percent']} percent, {state}."

    @staticmethod
    def _status(_m):
        s = get_system_status()
        battery = s["battery"]
        power = f"battery {battery['percent']}%" if isinstance(battery, dict) else "on mains power"
        return (f"All systems nominal, {user_title()}. CPU {s['cpu_percent']:.0f}%, memory {s['ram_percent']:.0f}%, "
                f"{s['disk_c_free_gb']:.0f} GB free on C, {power}.")

    @staticmethod
    def _screenshot(_m):
        result = media_tools.take_screenshot()
        return "Screenshot saved to your workspace screenshots folder." if result["status"] == "success" else None

    @staticmethod
    def _mute(m):
        media_tools.toggle_mute()
        return "Muted." if not m.group(0).startswith("un") else "Sound's back on."

    @staticmethod
    def _volume_set(m):
        level = _num(m.group(1))
        if level is None:
            return None
        level = max(0, min(int(level), 100))
        media_tools.adjust_volume("down", 50)
        if level:
            media_tools.adjust_volume("up", round(level / 2))
        return f"Volume set to {level} percent."

    @staticmethod
    def _volume(m):
        groups = [g for g in m.groups() if g]
        words = " ".join(groups)
        up = any(w in words for w in ("up", "increase", "raise", "louder"))
        amount = next((_num(g) for g in groups if _num(g) is not None), None)
        steps = round(amount / 2) if amount else 5
        media_tools.adjust_volume("up" if up else "down", steps)
        return f"Volume {'up' if up else 'down'}."

    @staticmethod
    def _brightness_set(m):
        level = _num(m.group(1))
        if level is None:
            return None
        result = media_tools.set_brightness(int(level))
        return result["message"] if result["status"] == "success" else None

    @staticmethod
    def _brightness(m):
        words = " ".join(g for g in m.groups() if g)
        current = media_tools.get_brightness()
        if current["status"] != "success":
            return None
        delta = 20 if any(w in words for w in ("up", "increase", "raise")) else -20
        result = media_tools.set_brightness(current["brightness"] + delta)
        return result["message"] if result["status"] == "success" else None

    @staticmethod
    def _media(action):
        media_tools.media_control(action)
        return {"next": "Skipping ahead.", "previous": "Going back one.", "play_pause": "Done."}.get(action, "Done.")

    def _media_toggle(self, m):
        media_tools.media_control("play_pause")
        verb = (m.group(1) or "resume").lower()
        return {"pause": "Paused.", "stop": "Paused.", "resume": "Resuming."}.get(verb, "Resuming.")

    @staticmethod
    def _play(m):
        query = m.group(1).strip()
        if query in {"it", "music", "the music", "video", "the video", "something", "a song", "song"}:
            return None  # Too vague to search; let the full Manager decide
        found = youtube_top_result(query)
        if not found:
            return None
        url, title = found
        open_url(url)
        return f"Playing {title} on YouTube."

    def _open_site_tab(self, m):
        """'open youtube tab' -> that tab if it's already open, else open the site; 'open a new youtube tab' -> new."""
        name = m.group(1).strip()
        fresh = re.match(r"(?:a |an )?new (.+)", name)
        name = fresh.group(1) if fresh else name
        if name not in SITES:
            return None
        if not fresh:
            result = tab_tools.switch_to_tab(SITE_NAMES.get(name, name))
            if result["status"] == "success":
                return result["message"]
        open_url(SITES[name])
        return f"Opening {SITE_NAMES.get(name, name.title())}."

    @staticmethod
    def _open(m):
        target = m.group(1).strip()
        target = re.sub(r"^(?:the|my)\s+", "", target)
        target = re.sub(r"\s+(?:in (?:a )?new tab|in another tab)$", "", target)
        target = re.sub(r"\s+(?:website|site|app|application|page|in chrome|on chrome|in the browser)$", "", target).strip()
        if target in SITES:
            open_url(SITES[target])
            return f"Opening {SITE_NAMES.get(target, target.title())}."
        app_key = target.replace(" ", "")
        if app_key in APPROVED_APPS or target in tab_tools.WINDOW_ALIASES:
            if app_key not in {"settings", "calculator", "calc", "camera", "webcam"} and tab_tools.find_window(target):
                return tab_tools.switch_to_window(target)["message"]  # Already open: don't start a second copy
            if app_key not in APPROVED_APPS:
                return None
            result = open_app(app_key)
            return f"Opening {target}." if result["status"] == "success" else None
        if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", target):
            open_url(f"https://{target}")
            return f"Opening {target}."
        return None

    def _close_site(self, m):
        """'close youtube' -> close that tab. Real apps ('close spotify') need confirmation: leave to the Manager."""
        name = re.sub(r"\s+(?:website|site)$", "", m.group(1).strip())
        if resolve_closable_app(name) or name in {"window", "this window", "the window", "browser", "chrome", "edge"}:
            return None
        if name not in SITES and not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", name):
            return None
        return self._close_tab_by_name(SITE_NAMES.get(name, name))

    @staticmethod
    def _search(m):
        query = m.group(1).strip()
        open_url(f"https://www.google.com/search?q={quote_plus(query)}")
        return f"Here are the results for {query}."

    def _timer(self, m):
        if not self.reminders:
            return None
        amount_text, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        amount = _num(amount_text)
        if amount is None:
            return None
        minutes = amount / 60 if unit == "second" else amount * 60 if unit == "hour" else amount
        result = self.reminders.set_timer(minutes, f"{amount:g} {unit} timer")
        if result["status"] != "success":
            return None
        return f"Timer set for {amount:g} {unit}{'s' if amount != 1 else ''}."

    def _remind(self, m):
        if not self.reminders:
            return None
        if m.group(1):
            amount, unit, task = _num(m.group(1)), m.group(2), m.group(3)
        else:
            task, amount, unit = m.group(4), _num(m.group(5)), m.group(6)
        if amount is None:
            return None
        minutes = amount * 60 if unit == "hour" else amount
        result = self.reminders.add_reminder(task, in_minutes=minutes)
        if result["status"] != "success":
            return None
        return f"I'll remind you to {task} in {amount:g} {unit}{'s' if amount != 1 else ''}."

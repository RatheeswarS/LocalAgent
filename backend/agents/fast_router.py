"""Instant commands: handle common requests locally in well under a second, with no AI call.

Anything not matched exactly (or anything multi-step) returns None and goes to the full Manager.
"""
import json
import re
from datetime import datetime
from urllib.parse import quote_plus
from urllib.request import Request, urlopen

from backend.core.persona import user_title
from backend.tools import media_tools
from backend.tools.system_tools import APPROVED_APPS, get_system_status, open_app, open_url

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
    r"^(?:(?:hey|ok|okay|so|please|kindly|can you|could you|would you|will you|i want you to|i need you to|"
    r"just|now|quickly|go ahead and)\s+)+|(?:\s+(?:please|for me|now|right now|quickly|thanks|thank you))+$"
)
MULTI_STEP = re.compile(r"\b(and then|then|and also|after that|and save|and tell|and send|and summari[sz]e|and find|and check)\b")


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
    def __init__(self, reminders=None, show_screen=None):
        self.reminders = reminders
        self.show_screen = show_screen
        self.orb_control = None  # Set by the server once the desktop voice/orb is running
        self.rules = [
            (r"(?:hi|hello|hey there|good (?:morning|afternoon|evening))", self._greet),
            (r"(?:thanks|thank you|thank you so much|cheers)", lambda m: f"Always a pleasure, {user_title()}."),
            (r"(?:show|share|mirror|cast|display|open)(?: me)?(?: my| the)?(?: laptop'?s?| computer'?s?| pc'?s?)? screen"
             r"(?: (?:on|to) (?:my |the )?(?:phone|mobile))?|(?:show|let me see) (?:my |the )?(?:laptop|computer|desktop) on (?:my |the )?phone",
             self._share_screen),
            (r"(hide|show|bring back|unhide)(?: the| my)? (?:orb|reactor|arc reactor|bubble|circle|icon)", self._orb),
            (r"(?:what(?:'s| is) the time|what time is it|time|tell me the time|current time)", self._time),
            (r"(?:what(?:'s| is) (?:the )?(?:date|day)(?: today)?|today'?s date|what day is (?:it|today))", self._date),
            (r"(?:how much battery(?: do i have| is left)?|battery(?: status| level| percentage)?|what'?s my battery(?: level)?)", self._battery),
            (r"(?:system status|status report|how'?s my (?:laptop|system|computer)(?: doing)?|system check)", self._status),
            (r"(?:take a |grab a )?screenshot|take a screen ?shot|capture (?:the )?screen", self._screenshot),
            (r"(?:mute|mute (?:the )?(?:sound|audio|volume)|unmute|unmute (?:the )?(?:sound|audio|volume))", self._mute),
            (r"(?:set |change )?(?:the )?volume to (\w+)(?: percent| %)?", self._volume_set),
            (r"(?:turn |crank )?(?:the )?volume (up|down)(?: by (\w+)(?: percent| %)?)?|turn (?:it|the volume|the sound) (up|down)|"
             r"(increase|raise|decrease|lower|reduce) (?:the )?volume(?: by (\w+)(?: percent| %)?)?|(louder|quieter|softer)", self._volume),
            (r"(?:set |change )?(?:the )?(?:screen )?brightness to (\w+)(?: percent| %)?", self._brightness_set),
            (r"(?:turn )?(?:the )?(?:screen )?brightness (up|down)|(increase|raise|decrease|lower|reduce|dim) (?:the )?(?:screen )?brightness", self._brightness),
            (r"(pause|resume|stop)(?: the)?(?: music| song| video| playback| media)?|(?:play|continue)(?: the)?(?: music| song| video| media)?",
             self._media_toggle),
            (r"(?:next|skip)(?: the)?(?: song| track| video)?|play (?:the )?next(?: song| track| video)?|skip this(?: song| track| video)?", lambda m: self._media("next")),
            (r"(?:previous|last)(?: song| track| video)|play (?:the )?previous(?: song| track| video)?|go back a (?:song|track)", lambda m: self._media("previous")),
            (r"(?:open youtube and |go to youtube and |on youtube )?play (.+?)(?: on youtube| in youtube| from youtube| on you tube)?", self._play),
            (r"(?:open|launch|start|go to|show me|bring up)\s+(.+)", self._open),
            (r"(?:google|search(?: google)?(?: for)?|look up|search the web for)\s+(.+)", self._search),
            (r"(?:set |start )?(?:a )?timer (?:for )?(\w+(?: \w+)?) (second|minute|hour)s?|(\w+) (second|minute|hour) timer", self._timer),
            (r"remind me in (\w+) (minute|hour)s? to (.+)|remind me to (.+) in (\w+) (minute|hour)s?", self._remind),
        ]

    # ------------------------------------------------------------ entry point
    def try_handle(self, text: str) -> str | None:
        cleaned = re.sub(r"[?!,]+|\.(?=\s|$)", " ", (text or "").lower()).strip()  # keep dots inside "github.com"
        cleaned = re.sub(r"\s+", " ", cleaned)
        previous = None
        while previous != cleaned:  # Strip polite filler at both ends, repeatedly
            previous = cleaned
            cleaned = FILLER.sub("", cleaned).strip()
        if not cleaned or len(cleaned) > 80 or MULTI_STEP.search(cleaned):
            return None
        for pattern, handler in self.rules:
            match = re.fullmatch(pattern, cleaned)
            if match:
                try:
                    reply = handler(match)
                except Exception as error:  # Fall back to the full Manager if a quick action fails
                    print(f"[FastRouter] {pattern[:30]}... failed: {error}")
                    return None
                if reply:
                    print(f"[FastRouter] handled instantly: {cleaned}")
                    return reply
                return None
        return None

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

    @staticmethod
    def _open(m):
        target = m.group(1).strip()
        target = re.sub(r"^(?:the|my)\s+", "", target)
        target = re.sub(r"\s+(?:website|site|app|application|page|in chrome|on chrome|in the browser)$", "", target).strip()
        if target in SITES:
            open_url(SITES[target])
            return f"Opening {SITE_NAMES.get(target, target.title())}."
        app_key = target.replace(" ", "")
        if app_key in APPROVED_APPS:
            result = open_app(app_key)
            return f"Opening {target}." if result["status"] == "success" else None
        if re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}", target):
            open_url(f"https://{target}")
            return f"Opening {target}."
        return None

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

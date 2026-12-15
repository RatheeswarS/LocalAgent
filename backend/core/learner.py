"""Appu's local learning: replay what the Claude brain worked out, so the same request never needs Claude again.

How it learns:
- Watching Claude: when a request needed Claude and every step was a plain action that worked (open, switch,
  play, volume...), the exact tool calls are saved as a "recipe" for that sentence. Values that came straight
  from the sentence become slots, so "play believer on youtube" also teaches "play <anything> on youtube".
- Being taught: "when I say good night, do lock the screen and mute" saves a shortcut phrase.
- Being corrected: "forget that" / "that was wrong" drops the last recipe used or learned. A recipe that
  fails twice is dropped automatically. "No, I meant X" right after a reply drops what the misheard sentence
  learned and remembers it as a shortcut for X, then does X.

Replaying a recipe runs the same tools through the same registries (so risky tools still need confirmation:
those are never learned), with no AI call. Saved to database/learned.json.
"""
import difflib
import json
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from backend.core import json_store
from backend.core.persona import user_title
from backend.core.preferences import VOICES, proper_names, shared as shared_preferences

# Tools whose result only informs the next step: skipped when replaying
OBSERVE_TOOLS = {
    "get_active_chrome_tab", "list_chrome_tabs", "youtube_search", "read_page", "youtube_related", "list_approved_apps",
    "get_brightness", "get_system_status", "list_todos", "read_quick_notes", "list_approved_folders", "list_reminders",
}
# Tools that are safe and deterministic to replay from the same sentence
REPLAY_TOOLS = {
    "open_app", "switch_to_window", "open_url", "play_on_youtube",
    "switch_chrome_tab", "close_chrome_tab", "chrome_shortcut", "type_in_address_bar", "browser_open", "youtube_play",
    "video_control", "click_text", "type_text", "go_back",
    "adjust_volume", "toggle_mute", "media_control", "set_brightness", "take_screenshot",
    "add_todo", "save_quick_note",
}
# Requests that depend on what was said or shown before can't be replayed later
CONTEXT_WORDS = {"it", "that", "this", "them", "those", "these", "there", "again", "same", "him", "her", "one", "previous"}
FILLER = re.compile(
    r"^(?:(?:hey|hi|appu|ok|okay|so|please|kindly|can you|could you|would you|will you|i want you to|i need you to|"
    r"just|now|quickly|go ahead and)\s+)+|(?:\s+(?:please|for me|now|right now|quickly|thanks|thank you))+$"
)
VERB_FIXES = {"opened": "open", "opening": "open", "closed": "close", "closing": "close", "switched": "switch",
              "switching": "switch", "played": "play", "playing": "play", "launched": "launch"}
NUMERIC = re.compile(r"^(?:\d+\w*|one|two|three|four|five|six|seven|eight|nine|ten|first|second|third|fourth|fifth|"
                     r"sixth|seventh|eighth|last|next|up|down|left|right|in|out|on|off)$")
TEACH = re.compile(r"(?:when(?:ever)? i say|if i say)\s+['\"]?(.+?)['\"]?,?\s+"
                   r"(?:(?:you should|you can|please|then|do|run|it means|i mean|that means|means|you)\s+)+(.+)")
FORGET = re.compile(r"forget (?:that|it|the last (?:thing|command|one)(?: you learned| you learnt)?)|that was wrong|"
                    r"wrong (?:action|command|thing)|(?:that'?s|that is) not what i (?:wanted|meant|asked)")
FORGET_PHRASE = re.compile(r"forget (?:the (?:shortcut|command|phrase) )?['\"]?(.+?)['\"]?")
CORRECTION = re.compile(r"(?:(?:no|nope|not that|wrong|sorry)\s+)*(?:i (?:meant|said|asked for|wanted)|i mean)\s+(?:to\s+)?(.+)")
ANNOUNCED_REPLAYS = 3  # A new recipe's first replays are confirmed aloud, then it goes quiet
CORRECTION_SECONDS = 90  # "No, I meant ..." only counts as a correction this soon after the misheard request
LIST_LEARNED = re.compile(r"what (?:have you|did you) (?:learned?|learnt)(?: so far)?|(?:show|list) (?:me )?(?:what you(?:'ve)? learned?|"
                          r"your (?:learned|learnt) (?:commands|shortcuts))|how much have you learned")
FASTER = re.compile(r"(?:speak|talk|say it|read)(?: a (?:bit|little))? (faster|quicker|more quickly|slower|more slowly)|"
                    r"(?:speed up|slow down)(?: your (?:voice|speech|talking))?|(?:you(?:'re| are) )?(?:talking|speaking) too (fast|slow)")
NORMAL_SPEED = re.compile(r"(?:speak|talk) (?:at )?(?:normal|regular|usual)(?: speed| pace)?|normal (?:speaking )?speed|reset (?:your )?(?:voice )?speed")
VOICE_CHANGE = re.compile(r"(?:use|switch to|change to|try|give me)(?: an?| the| your)? (.+?) voice|"
                          r"change your voice to (?:an? |the )?(.+?)(?: voice)?|(?:reset|restore)(?: your)? (voice)")
BRIEF = re.compile(r"(?:be (?:more )?(?:brief|concise)|keep (?:it|your (?:answers|replies)) short|shorter (?:answers|replies)|"
                   r"(?:talk|say) less|don'?t talk so much)")
VERBOSE = re.compile(r"(?:you can |feel free to )?(?:give|use) (?:me )?(?:longer|detailed|fuller) (?:answers|replies)|be more detailed|"
                     r"(?:talk|say) more")
LEARN_WORD = re.compile(r"(?:learn|remember|listen for|add)(?: the)? (?:name|word|words|names|channel|person)s? ['\"]?(.+?)['\"]?"
                        r"(?: to your (?:vocabulary|dictionary|words))?")
NOISE_WORDS = {
    "open", "close", "play", "pause", "stop", "start", "launch", "switch", "go", "show", "hide", "search", "find", "google",
    "turn", "set", "make", "take", "tell", "read", "check", "mute", "unmute", "volume", "brightness", "scroll", "zoom",
    "refresh", "reload", "lock", "copy", "paste", "type", "write", "save", "create", "list", "add", "remove", "delete",
    "send", "call", "remind", "skip", "next", "previous", "back", "forward", "resume", "continue", "help", "explain",
    "what", "whats", "what's", "who", "when", "where", "why", "how", "which", "is", "are", "do", "does", "can", "could",
    "would", "will", "yes", "no", "cancel", "confirm", "minimise", "minimize", "maximise", "maximize", "tab", "music",
    "song", "video", "youtube", "chrome", "gmail", "whatsapp", "code", "screen", "weather", "time", "news", "email",
    "mail", "file", "folder", "note", "todo", "timer", "reminder", "upgrade", "update", "install", "fix", "remember",
    "learn", "forget", "speak", "talk", "voice", "louder", "quieter", "hello", "hi", "thanks", "sleep", "wake",
}


def normalize(text: str) -> str:
    """Lowercase, no punctuation or polite filler, common speech-to-text verb slips fixed."""
    cleaned = re.sub(r"[?!,;:\"]+|\.(?=\s|$)", " ", (text or "").lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    previous = None
    while previous != cleaned:
        previous = cleaned
        cleaned = FILLER.sub("", cleaned).strip()
    words = cleaned.split()
    if words and words[0] in VERB_FIXES:
        words[0] = VERB_FIXES[words[0]]
    return " ".join(words)


def is_noise(text: str) -> bool:
    """Short speech-recognition junk ('goes in it', 'yeah right central'): nothing worth a Claude call."""
    words = re.findall(r"[a-z']+", normalize(text))
    if not words or len(words) > 3:
        return False
    return not any(w in NOISE_WORDS or w.rstrip("s") in NOISE_WORDS for w in words)


def _similar_words(a: str, b: str) -> bool:
    if a == b:
        return True
    if NUMERIC.match(a) or NUMERIC.match(b):
        return False  # "tab three" must never replay "tab four"
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


class Learner:
    def __init__(self, path: Path | None = None, preferences=None):
        self.path = Path(path) if path else json_store.DATA_DIR / "learned.json"
        self.preferences = preferences or shared_preferences()
        self._lock = threading.Lock()
        self.last_key: str | None = None  # Recipe most recently used or learned: what "forget that" removes
        self.last_replay_quiet = True  # False for a new recipe's first few replays: say "Done." so mistakes get noticed
        self.last_request: tuple[str, float] | None = None  # (normalized sentence, when): what "no, I meant" corrects
        self.recipes: list[dict] = self._load()

    # ---------------------------------------------------------------- storage
    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return [r for r in data if isinstance(r, dict) and r.get("key")] if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.recipes, indent=1, ensure_ascii=False), encoding="utf-8")
            temp.replace(self.path)
        except OSError:
            pass

    def _put(self, recipe: dict) -> None:
        with self._lock:
            self.recipes = [r for r in self.recipes if r["key"] != recipe["key"]]
            self.recipes.append(recipe)
            self.recipes = self.recipes[-500:]
            self.last_key = recipe["key"]
            self._save()

    def _drop(self, key: str) -> bool:
        with self._lock:
            before = len(self.recipes)
            self.recipes = [r for r in self.recipes if r["key"] != key]
            if len(self.recipes) != before:
                self._save()
                return True
            return False

    # ---------------------------------------------------------------- matching
    def match(self, text: str) -> tuple[dict, list[str]] | None:
        """Exact sentence, then a slotted pattern ('play (.+?) on youtube'), then a near-identical sentence
        (speech-to-text slips like 'opened youtube music')."""
        key = normalize(text)
        if not key:
            return None
        for recipe in reversed(self.recipes):
            if recipe["key"] == key:  # The very sentence it learned from: the original values, original case
                return recipe, list(recipe.get("values", []))
        for recipe in reversed(self.recipes):
            pattern = recipe.get("pattern")
            if pattern:
                found = re.fullmatch(pattern, key)
                if found and all(0 < len(s) <= 60 for s in found.groups()):
                    return recipe, list(found.groups())
        words = key.split()
        best, best_ratio = None, 0.0
        for recipe in self.recipes:
            other = recipe["key"].split()
            if recipe.get("pattern") or len(other) != len(words) or len(key) < 8 or other[0] != words[0]:
                continue
            if not all(_similar_words(a, b) for a, b in zip(words, other)):
                continue
            ratio = difflib.SequenceMatcher(None, key, recipe["key"]).ratio()
            if ratio >= 0.9 and ratio > best_ratio:
                best, best_ratio = recipe, ratio
        return (best, []) if best else None

    # ---------------------------------------------------------------- learning from Claude
    def learn(self, request: str, traces: list[tuple[str, list[dict]]], registries: dict) -> dict | None:
        """traces: [(agent_name, [{"tool", "arguments", "status"}...])] from a request Claude handled where
        every action simply worked. Saves a replayable recipe, or nothing if any step can't be replayed."""
        key = normalize(request)
        words = key.split()
        if len(words) < 2 or len(key) > 120 or CONTEXT_WORDS & set(words) or TEACH.fullmatch(key):
            return None
        steps = []
        for agent, calls in traces:
            for call in calls:
                tool, args = call.get("tool"), call.get("arguments") or {}
                if call.get("status") != "success" or tool in OBSERVE_TOOLS:
                    continue
                registry = registries.get(agent)
                if tool not in REPLAY_TOOLS or registry is None or registry.is_risky(tool, args):
                    return None
                if tool == "close_chrome_tab" and not str(args.get("title_query", "")).strip():
                    return None  # "close the current tab" depends on which tab was active
                steps.append({"agent": agent, "tool": tool, "args": args})
        if not steps:
            return None
        recipe = {"key": key, "steps": steps, "uses": 0, "fails": 0, "source": "claude",
                  "learned": datetime.now().isoformat(timespec="seconds")}
        pattern = self._template(key, steps)
        if pattern:
            recipe["pattern"], recipe["steps"], recipe["values"] = pattern
        self._put(recipe)
        print(f"[Learner] learned: {key!r} -> {', '.join(s['tool'] for s in steps)}")
        return recipe

    @staticmethod
    def _template(key: str, steps: list[dict]) -> tuple[str, list[dict], list[str]] | None:
        """Turn argument values taken word-for-word from the sentence into slots."""
        slots: list[str] = []
        for step in steps:
            for value in step["args"].values():
                text = str(value).strip().lower() if isinstance(value, str) else ""
                if len(text) >= 3 and text != key and re.search(rf"(?<!\w){re.escape(text)}(?!\w)", key) and text not in slots:
                    slots.append(text)
        if not slots:
            return None
        slots.sort(key=len, reverse=True)
        pattern, literal = key, key
        for index, slot in enumerate(slots):
            pattern = re.sub(rf"(?<!\w){re.escape(slot)}(?!\w)", f"\x00{index}\x00", pattern, count=1)
            literal = literal.replace(slot, " ")
        if len(literal.split()) < 2:
            return None  # "open (.+)" alone is far too broad
        parts = re.split(r"\x00(\d+)\x00", pattern)
        regex = "".join(re.escape(part) if i % 2 == 0 else "(.+?)" for i, part in enumerate(parts))
        order = [int(part) for i, part in enumerate(parts) if i % 2 == 1]
        templated, values = [], [""] * len(order)
        for step in steps:
            args = {}
            for name, value in step["args"].items():
                text = str(value).strip().lower() if isinstance(value, str) else None
                if text in slots:
                    group = order.index(slots.index(text))
                    values[group] = values[group] or str(value).strip()
                    args[name] = {"slot": group}
                else:
                    args[name] = value
            templated.append({**step, "args": args})
        return regex, templated, values

    def learn_vocabulary(self, traces: list[tuple[str, list[dict]]]) -> list[str]:
        """Names Claude worked out from a misheard request (e.g. 'Madan Gowri') -> the speech recogniser's word list."""
        names = []
        for _agent, calls in traces:
            for call in calls:
                if call.get("tool") in {"youtube_search", "youtube_play", "play_on_youtube", "switch_chrome_tab",
                                        "switch_to_window", "open_app", "web_search", "news_search", "get_weather"}:
                    for value in (call.get("arguments") or {}).values():
                        if isinstance(value, str) and not value.startswith("http"):
                            names.extend(proper_names(value))
        return self.preferences.add_vocabulary(*names) if names else []

    # ---------------------------------------------------------------- replay
    def replay(self, text: str, registries: dict) -> str | None:
        """Run a learned recipe. Returns 'Done.' when every step worked, else None (the caller asks Claude)."""
        found = self.match(text)
        if not found:
            return None
        recipe, slots = found
        if recipe.get("alias"):
            return None  # Shortcut phrases are rewritten by resolve_alias(), not replayed here
        for step in recipe["steps"]:
            registry = registries.get(step["agent"])
            args = {name: slots[value["slot"]] if isinstance(value, dict) and "slot" in value else value
                    for name, value in step["args"].items()}
            result = registry.execute(step["tool"], args) if registry else {"status": "error"}
            if result.get("status") != "success":
                print(f"[Learner] replay failed at {step['tool']}: {str(result.get('message'))[:120]}")
                self._failed(recipe)
                return None
        with self._lock:
            recipe["uses"] = recipe.get("uses", 0) + 1
            recipe["last_used"] = datetime.now().isoformat(timespec="seconds")
            recipe["used_on"] = (recipe.get("used_on") or [])[-59:] + [date.today().isoformat()]  # For "top this week"
            # Learned recipes run unattended: speak "Done." for the first few, so a wrong one doesn't repeat silently
            self.last_replay_quiet = recipe["uses"] > ANNOUNCED_REPLAYS
            self.last_key = recipe["key"]
            self._save()
        print(f"[Learner] replayed instantly: {recipe['key']!r}")
        return "Done."

    def _failed(self, recipe: dict) -> None:
        recipe["fails"] = recipe.get("fails", 0) + 1
        if recipe["fails"] >= 2 and recipe["fails"] > recipe.get("uses", 0):
            self._drop(recipe["key"])
        else:
            with self._lock:
                self._save()

    def note_request(self, text: str) -> None:
        """Remember the latest request, so "no, I meant X" right after it can correct it."""
        key = normalize(text)
        if key:
            self.last_request = (key, time.time())

    def correction(self, text: str) -> str | None:
        """"No, I meant open OneNote" just after "open one note": forget what the misheard sentence learned,
        save it as a shortcut for what was meant, and return the meant request to run now. Else None."""
        found = CORRECTION.fullmatch(normalize(text))
        if not found or not self.last_request:
            return None
        previous, when = self.last_request
        meant = found.group(1).strip()
        original = re.search(re.escape(meant), text or "", re.IGNORECASE)  # Keep the user's casing ("OneNote")
        meant = original.group(0) if original else meant
        if time.time() - when > CORRECTION_SECONDS or len(meant) < 3:
            return None
        meant_key = normalize(meant)
        words = previous.split()
        # Only a sentence that can stand on its own becomes a shortcut ("play it" depends on what "it" was)
        if (meant_key and meant_key != previous and len(previous) <= 120 and not CONTEXT_WORDS & set(words)
                and not CORRECTION.fullmatch(previous) and not TEACH.fullmatch(previous)):
            self._drop(previous)  # Whatever the misheard sentence did or learned was wrong
            self._put({"key": previous, "alias": meant, "steps": [], "source": "corrected",
                       "learned": datetime.now().isoformat(timespec="seconds")})
            print(f"[Learner] correction: {previous!r} now means {meant!r}")
        return meant

    def resolve_alias(self, text: str) -> str | None:
        """'good night' -> the command the user taught for it."""
        key = normalize(text)
        for recipe in reversed(self.recipes):
            if recipe.get("alias") and recipe["key"] == key:
                self.last_key = key
                return recipe["alias"]
        return None

    # ---------------------------------------------------------------- talking about learning & preferences
    def handle_meta(self, text: str) -> tuple[str, bool] | None:
        """Local commands about learning and preferences. Returns (reply, quiet) or None."""
        key = normalize(text)
        if not key:
            return None
        title = user_title()
        if taught := TEACH.fullmatch(key):
            phrase, command = normalize(taught.group(1)), taught.group(2).strip()
            if len(phrase) < 2 or normalize(command) == phrase:
                return None
            self._put({"key": phrase, "alias": command, "steps": [], "source": "taught",
                       "learned": datetime.now().isoformat(timespec="seconds")})
            return f"Got it. When you say \"{phrase}\", I'll {command}.", False
        if FORGET.fullmatch(key):
            if self.last_key and self._drop(self.last_key):
                forgotten, self.last_key = self.last_key, None
                return f"Forgotten. Next time you say \"{forgotten}\" I'll work it out afresh.", False
            return "There's nothing recent for me to forget.", False
        if (named := FORGET_PHRASE.fullmatch(key)) and any(r["key"] == normalize(named.group(1)) for r in self.recipes):
            self._drop(normalize(named.group(1)))
            return f"Forgotten \"{normalize(named.group(1))}\".", False
        if LIST_LEARNED.fullmatch(key):
            learned = [r for r in self.recipes if not r.get("alias")]
            taught = [r for r in self.recipes if r.get("alias")]
            if not self.recipes:
                return "Nothing yet. Every time Claude handles an action for you, I remember how, so it's instant next time.", False
            examples = ", ".join(f"\"{r['key']}\"" for r in sorted(learned, key=lambda r: -r.get("uses", 0))[:4])
            reply = f"I've learned {len(learned)} command{'s' if len(learned) != 1 else ''}"
            reply += f" and {len(taught)} shortcut{'s' if len(taught) != 1 else ''}" if taught else ""
            return reply + (f", for example {examples}." if examples else "."), False
        prefs = self.preferences
        if speed := FASTER.fullmatch(key):
            words = " ".join(g for g in speed.groups() if g) or key
            faster = any(w in words for w in ("faster", "quicker", "quickly", "speed up", "slow")) and not any(
                w in words for w in ("slower", "slowly", "slow down", "too fast"))
            if "too slow" in key:
                faster = True
            rate = prefs.change_rate(10 if faster else -10)
            return f"{'Faster' if faster else 'Slower'} it is, {title}. Speech rate is now {rate:+d} percent.", False
        if NORMAL_SPEED.fullmatch(key):
            prefs.change_rate(None)
            return "Back to my usual pace.", False
        if voice := VOICE_CHANGE.fullmatch(key):
            wanted = next(g for g in voice.groups() if g).strip()
            wanted = "default" if wanted == "voice" else wanted
            if wanted not in VOICES:
                return f"I know these voices: {', '.join(sorted({k for k in VOICES if k not in {'usual', 'old', 'original', 'woman', 'girl', 'lady', 'man', 'boy'}}))}.", False
            prefs.update(tts_voice=VOICES[wanted])
            return f"How's this, {title}? This is my new voice." if VOICES[wanted] else "Back to my usual voice.", False
        if BRIEF.fullmatch(key):
            prefs.update(brief=True)
            return "Understood. Short and sweet.", False
        if VERBOSE.fullmatch(key):
            prefs.update(brief=False)
            return f"Very well, {title}, I'll give you the fuller picture.", False
        if (word := LEARN_WORD.fullmatch(key)) and len(word.group(1).split()) <= 6 and not re.search(r"\b(?:is|was|of|my)\b", word.group(1)):
            original = re.search(re.escape(word.group(1)), text or "", re.IGNORECASE)
            names = [n.strip() for n in re.split(r",|\band\b", original.group(0) if original else word.group(1)) if n.strip()]
            added = prefs.add_vocabulary(*(n if any(c.isupper() for c in n) else n.title() for n in names))
            if added:
                return f"I'll listen out for {', '.join(added)}.", False
            return None
        return None

    # ---------------------------------------------------------------- the web UI's Learned tab
    @staticmethod
    def _describe_steps(recipe: dict) -> str:
        if recipe.get("alias"):
            return f"→ {recipe['alias']}"
        values = recipe.get("values") or []
        parts = []
        for step in recipe.get("steps", []):
            args = ", ".join(
                f"{name}=<{values[v['slot']] if v['slot'] < len(values) else 'slot'}>" if isinstance(v, dict) and "slot" in v
                else f"{name}={v!r}" for name, v in step.get("args", {}).items())
            parts.append(f"{step['tool']}({args})")
        return "; ".join(parts)

    def list_recipes(self) -> list[dict]:
        """Every recipe and shortcut, most used first."""
        week_ago = (date.today() - timedelta(days=7)).isoformat()
        with self._lock:
            recipes = list(self.recipes)
        items = [{
            "key": r["key"],
            "kind": "shortcut" if r.get("source") == "taught" else "correction" if r.get("source") == "corrected"
                    else "pattern" if r.get("pattern") else "recipe",
            "does": self._describe_steps(r),
            "uses": r.get("uses", 0),
            "uses_week": sum(1 for d in r.get("used_on") or [] if d >= week_ago),
            "fails": r.get("fails", 0),
            "learned": r.get("learned"),
            "last_used": r.get("last_used"),
        } for r in recipes]
        return sorted(items, key=lambda i: (-i["uses"], i["key"]))

    def top_this_week(self, limit: int = 5, min_uses: int = 3) -> list[dict]:
        """Recipes used most in the last 7 days: candidates for a hand-written instant rule in the fast router."""
        week = [i for i in self.list_recipes() if i["kind"] in {"recipe", "pattern"} and i["uses_week"] >= min_uses]
        return sorted(week, key=lambda i: -i["uses_week"])[:limit]

    def delete(self, key: str) -> bool:
        return self._drop(key)

    def rename(self, key: str, new_phrase: str) -> dict:
        """Change the sentence that triggers a recipe or shortcut. Returns {"status", "message"}."""
        new_key = normalize(new_phrase)
        if len(new_key) < 2:
            return {"status": "error", "message": "The new phrase is too short."}
        with self._lock:
            recipe = next((r for r in self.recipes if r["key"] == key), None)
            clash = any(r["key"] == new_key for r in self.recipes) and new_key != key
        if recipe is None:
            return {"status": "error", "message": f"Nothing learned for \"{key}\"."}
        if clash:
            return {"status": "error", "message": f"\"{new_key}\" is already learned. Delete that one first."}
        renamed = {k: v for k, v in recipe.items() if k not in {"pattern", "values"}}
        renamed["key"] = new_key
        if recipe.get("pattern"):  # Put the remembered values back, then re-make slots from the new sentence
            values = recipe.get("values") or []
            renamed["steps"] = [{**step, "args": {
                name: (values[v["slot"]] if isinstance(v, dict) and "slot" in v and v["slot"] < len(values) else v)
                for name, v in step["args"].items()}} for step in recipe["steps"]]
            pattern = self._template(new_key, renamed["steps"])
            if pattern:
                renamed["pattern"], renamed["steps"], renamed["values"] = pattern
        self._drop(key)
        self._put(renamed)
        return {"status": "success", "message": f"Renamed to \"{new_key}\"."}

    def summary(self) -> dict:
        return {"learned": sum(1 for r in self.recipes if not r.get("alias")),
                "shortcuts": sum(1 for r in self.recipes if r.get("alias")),
                "replays": sum(r.get("uses", 0) for r in self.recipes)}

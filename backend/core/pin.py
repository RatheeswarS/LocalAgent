"""Spoken/typed PIN checks for protected actions, and keeping the PIN out of logs and memory."""
import os
import re
import secrets

WORD_DIGITS = {
    "zero": "0", "oh": "0", "o": "0", "nil": "0", "one": "1", "won": "1", "two": "2", "to": "2", "too": "2",
    "three": "3", "tree": "3", "four": "4", "for": "4", "fore": "4", "five": "5", "six": "6", "seven": "7",
    "eight": "8", "ate": "8", "nine": "9", "niner": "9",
}
TEENS_TENS = {
    "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13", "fourteen": "14", "fifteen": "15",
    "sixteen": "16", "seventeen": "17", "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
    "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80", "ninety": "90",
}


def configured_pin() -> str:
    return os.getenv("APPU_PIN", "").strip()


def spoken_digits(text: str) -> str:
    """'confirm one two three four' / '12 34' / 'my pin is 1-2-3-4' -> '1234'."""
    digits = []
    for word in re.findall(r"[a-z]+|\d+", (text or "").lower()):
        if word.isdigit():
            digits.append(word)
        elif word in WORD_DIGITS:
            digits.append(WORD_DIGITS[word])
        elif word in TEENS_TENS:
            digits.append(TEENS_TENS[word])
        elif word in {"double", "triple"}:
            digits.append(word)
    out, repeat = [], 1
    for item in digits:  # "double five" -> 55
        if item == "double":
            repeat = 2
        elif item == "triple":
            repeat = 3
        else:
            out.append(item[0] * repeat + item[1:] if repeat > 1 else item)
            repeat = 1
    return "".join(out)


def pin_matches(text: str, pin: str | None = None) -> bool:
    """True when the PIN appears in what the user said or typed."""
    pin = configured_pin() if pin is None else pin
    if not pin:
        return False
    if pin.isdigit():
        heard = spoken_digits(text)
        # Filler words like "to"/"for" can add digits: accept the PIN as a contiguous run
        return any(secrets.compare_digest(heard[i:i + len(pin)], pin) for i in range(max(1, len(heard) - len(pin) + 1)))
    return pin.lower() in (text or "").lower()


def redact_pin(text: str, pin: str | None = None) -> str:
    """Hide the PIN (as typed digits) in text that will be logged or remembered."""
    pin = configured_pin() if pin is None else pin
    if not pin or not text:
        return text
    if pin.isdigit():
        spaced = r"[\s,.-]*".join(re.escape(d) for d in pin)
        text = re.sub(spaced, "[PIN]", text)
        if pin_matches(text, pin):  # Spoken as words
            return "[message containing the PIN]"
        return text
    return re.sub(re.escape(pin), "[PIN]", text, flags=re.I)

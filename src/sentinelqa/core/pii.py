"""Find and replace personal data by pattern: email, card, IPv4 address and phone number.

Names, postal addresses and other free text are not recognised. When unsure it replaces too much
rather than too little: any separate 10-digit number is treated as a phone number.
"""

import re
from collections import Counter
from collections.abc import Callable, Iterable

_EMAIL = re.compile(r"[\w.%+'-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}")
_NUMBER_GROUPS = re.compile(r"(?<![\w.])\d{3,}(?:[ -]\d{3,})*(?!\w)")
_OCTET = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
_IP = re.compile(rf"(?<![\w.]){_OCTET}(?:\.{_OCTET}){{3}}(?!\w|\.\d)")
_PHONE = re.compile(
    r"(?<![\w+])\+\d(?:[ .()-]{0,2}\d){7,14}(?!\d)"  # international
    r"|(?<![\w.-])(?:\(\d{3}\) ?|\d{3}[ .-])\d{3}[ .-]\d{4}(?![\w-])"
    r"|(?<![\w.-])\d{5}[ -]?\d{5}(?![\w-])"
)


def redact_text(text: str) -> str:
    return _redact(text, Counter())


def redact_value(value: object) -> object:
    """Redact every string and whole number inside a JSON value. Object keys are left alone."""
    return _walk(value, Counter())


def count_pii(values: Iterable[object]) -> Counter[str]:
    """How many items of each kind there are, without returning any of them."""
    found: Counter[str] = Counter()
    for value in values:
        _walk(value, found)
    return found


def _walk(value: object, found: Counter[str]) -> object:
    if isinstance(value, str):
        return _redact(value, found)
    if isinstance(value, int) and not isinstance(value, bool):
        text = _redact(str(value), found)
        return value if text == str(value) else text
    if isinstance(value, dict):
        return {key: _walk(item, found) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_walk(item, found) for item in value]
    return value


def _redact(text: str, found: Counter[str]) -> str:
    def label(kind: str) -> str:
        found[kind] += 1
        return f"[{kind.upper()}]"

    def cards(match: re.Match[str]) -> str:
        return _replace_cards(match.group(), lambda: label("card"))

    text = _EMAIL.sub(lambda _: label("email"), text)
    text = _NUMBER_GROUPS.sub(cards, text)
    text = _IP.sub(lambda _: label("ip"), text)
    return _PHONE.sub(lambda _: label("phone"), text)


def _replace_cards(text: str, label: Callable[[], str]) -> str:
    """Replace runs of digit groups that have a card's length and a valid check digit."""
    groups = list(re.finditer(r"\d+", text))
    output, position, first = "", 0, 0
    while first < len(groups):
        digits, end = "", None
        for last in range(first, len(groups)):
            digits += groups[last].group()
            if len(digits) > 19:
                break
            if len(digits) >= 13 and _passes_luhn(digits):
                end = last
        if end is None:
            first += 1
            continue
        output += text[position : groups[first].start()] + label()
        position, first = groups[end].end(), end + 1
    return output + text[position:]


def _passes_luhn(digits: str) -> bool:
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0 and any(digit != "0" for digit in digits)

"""Detection is by pattern. Every value here is invented or reserved for documentation."""

import time

import pytest

from sentinelqa.core.pii import count_pii, redact_text, redact_value


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Write to jo.o'neil+x@mail.example.com today", "Write to [EMAIL] today"),
        ("Call +44 20 7946 0958 now", "Call [PHONE] now"),
        ("Call (555) 010-0199 or 555-010-0199.", "Call [PHONE] or [PHONE]."),
        ("My number is 9876543210", "My number is [PHONE]"),
        ("Card 4111 1111 1111 1111 was charged", "Card [CARD] was charged"),
        ("Card 4111111111111111", "Card [CARD]"),
        ("Card 4111111111111111 12345", "Card [CARD] 12345"),
        ("Order 1234 4111-1111-1111-1111", "Order 1234 [CARD]"),
        ("Login from 203.0.113.7 failed", "Login from [IP] failed"),
    ],
)
def test_personal_data_is_replaced(text: str, expected: str) -> None:
    assert redact_text(text) == expected
    assert sum(count_pii([text]).values()) == expected.count("[")


@pytest.mark.parametrize(
    "text",
    [
        "Order 12345678 of 24 December 2026",
        "Meet on 2026-12-24 at 10:30",
        "Reference 4111 1111 1111 1112",  # card length, wrong check digit
        "Version 1.2.3 and 999.1.1.1",
        "Follow @someone, costs $1,234,567.89",
        "{{email}} and [EMAIL]",
    ],
)
def test_ordinary_text_is_unchanged(text: str) -> None:
    assert redact_text(text) == text
    assert not count_pii([text])


def test_values_inside_json_are_replaced_and_keys_are_kept() -> None:
    value = {"a@example.com": [9876543210, True, None, 1.5, {"x": "a@example.com"}]}
    assert redact_value(value) == {"a@example.com": ["[PHONE]", True, None, 1.5, {"x": "[EMAIL]"}]}


def test_redacting_twice_changes_nothing_more() -> None:
    once = redact_text("a@example.com 9876543210 203.0.113.7")
    assert redact_text(once) == once


@pytest.mark.parametrize(
    "text",
    ["a" * 100_000, "1 " * 50_000, "a." * 50_000 + "@", "+1-" * 30_000, "123 " * 25_000],
    ids=["letters", "digits", "dots", "phone", "groups"],
)
def test_hostile_text_does_not_stall_it(text: str) -> None:
    started = time.perf_counter()
    redact_text(text)
    assert time.perf_counter() - started < 2

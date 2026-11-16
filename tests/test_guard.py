"""Critical-token guard: must reject near-identical queries with different answers."""
import pytest

from app.cache import guard
from app.cache.manager import parse_verdict


@pytest.mark.parametrize(
    "a,b,reason",
    [
        ("What is 2+2?", "What is 2+3?", "numbers"),
        ("What is new in Python 3.11?", "What is new in Python 3.12?", "numbers"),
        ("Give me two examples", "Give me three examples", "numbers"),
        ("Translate \"good morning\" into Spanish", "Translate \"good night\" into Spanish", "quoted"),
        ("Is it safe to eat raw eggs?", "Is it not safe to eat raw eggs?", "negation"),
        ("What can dogs eat?", "What can't dogs eat?", "negation"),
        ("What is the largest planet?", "What is the smallest planet?", "polarity"),
        ("How do I enable dark mode?", "How do I disable dark mode?", "polarity"),
        ("When was Lincoln born?", "Where was Lincoln born?", "interrogative"),
        ("What is the capital of France?", "What is the capital of Germany?", "entities"),
        ("How do I deploy to AWS?", "How do I deploy to Azure?", "entities"),
        ("How do I use run_async in my_lib?", "How do I use run_sync in my_lib?", "entities"),
    ],
)
def test_rejects_critical_differences(a, b, reason):
    assert guard.check(a, b) == (False, reason)
    assert guard.check(b, a)[0] is False            # symmetric


@pytest.mark.parametrize(
    "a,b",
    [
        ("What is the capital of France?", "Tell me the capital of France"),
        ("What is the capital of France?", "what's the capital of france"),       # case-insensitive entities
        ("How do I reverse a list in Python?", "Python: how can I reverse a list?"),  # sentence-initial entity
        ("What does HTTP status 404 mean?", "What is the meaning of HTTP status 404?"),
        ("Explain how circuit breakers work", "Can you explain how a circuit breaker works?"),
    ],
)
def test_accepts_true_paraphrases(a, b):
    assert guard.check(a, b) == (True, "ok")


def test_guard_cannot_see_meaning_without_critical_tokens():
    """Documented limit: this class of near-miss is the LLM judge's job."""
    assert guard.check("How do I boil an egg?", "How do I fry an egg?")[0] is True


@pytest.mark.parametrize(
    "text,expected",
    [
        ("SAME", True), ("same", True), ("SAME.", True), (" Same\n", True),
        ("DIFFERENT", False), ("", False), ("Yes", False), ("I think they are the same", False),
        ("SAME or DIFFERENT", False), ("DIFFERENT, not SAME", False),
    ],
)
def test_judge_verdict_parsing_fails_closed(text, expected):
    assert parse_verdict(text) is expected

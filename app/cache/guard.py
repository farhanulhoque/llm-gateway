"""Critical-token guard: deterministic verification stage of the semantic cache.

Embedding similarity answers "are these two texts about the same thing?", not
"do they have the same correct answer?". The classic failures are pairs that
differ in exactly one small, meaning-carrying token:

    "What is 2+2?"                    vs  "What is 2+3?"
    "capital of France"               vs  "capital of Germany"
    "Is it safe to ...?"              vs  "Is it not safe to ...?"
    "largest planet"                  vs  "smallest planet"
    "When was Lincoln born?"          vs  "Where was Lincoln born?"

Such pairs are nearly identical as strings and as embeddings, so no similarity
threshold separates them reliably. This guard extracts those tokens from both
queries and refuses the cached answer unless they agree.

Design rule: the guard may only err toward *not serving*. Any asymmetry is
treated as a mismatch. It costs recall (some true paraphrases are rejected and
simply go to the model) but never causes a wrong answer by itself.

It is not sufficient alone - "How do I boil an egg?" vs "How do I fry an egg?"
has no critical token. That class is what the optional LLM judge is for.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_NUMBER = re.compile(r"\d+(?:[.,:/\-]\d+)*")
_QUOTED = re.compile(r"\"([^\"]+)\"|“([^”]+)”|`([^`]+)`")
_WORD = re.compile(r"[a-z0-9_]+(?:'[a-z]+)?")

_NEGATIONS = frozenset(
    "not no never none without neither nor cannot except excluding unless non "
    "can't won't don't doesn't isn't aren't didn't shouldn't wouldn't couldn't wasn't "
    "weren't hasn't haven't hadn't mustn't".split()
)

# Words with an opposite that flips the answer. Only fairly unambiguous ones:
# every entry also costs recall when a paraphrase happens to add or drop it.
_POLAR = frozenset(
    "increase increases increased increasing decrease decreases decreased decreasing "
    "maximum max maximize minimum min minimize largest biggest smallest highest lowest "
    "longest shortest oldest newest youngest earliest latest fastest slowest "
    "cheapest best worst most least first last before after start stop begin end "
    "enable disable enabled disabled add remove install uninstall encode decode "
    "encrypt decrypt compress decompress serialize deserialize upload download "
    "import export ascending descending advantages disadvantages pros cons "
    "true false above below buy sell win lose open close allow deny accept reject "
    "push pull read write input output inbound outbound synchronous asynchronous "
    "sync async internal external public private upper lower uppercase lowercase "
    "left right inner outer positive negative even odd male female".split()
)

# Spelled-out numbers. Ambiguous ones ("one", "second") are included anyway:
# the worst case is an unnecessary miss.
_NUMBER_WORDS = frozenset(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen "
    "fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty "
    "sixty seventy eighty ninety hundred thousand million billion trillion "
    "second third fourth fifth sixth seventh eighth ninth tenth half double triple "
    "twice thrice once single dozen".split()
)

# Question words that change what is being asked for. what/how/which are left
# out on purpose: they are interchangeable in paraphrases too often.
_INTERROGATIVES = frozenset({"who", "when", "where", "why"})


@dataclass(frozen=True)
class GuardFeatures:
    words: frozenset[str]
    numbers: tuple[str, ...]
    number_words: tuple[str, ...]
    quoted: frozenset[str]
    identifiers: frozenset[str]
    negated: bool
    polar: frozenset[str]
    interrogatives: frozenset[str]


def _is_identifier(token: str, sentence_initial: bool) -> bool:
    """Names, acronyms and code-ish tokens: things a paraphrase must preserve."""
    core = token.strip(".-+#")
    if len(core) < 2:
        return False
    if any(c.isdigit() for c in core) and any(c.isalpha() for c in core):
        return True                          # gpt-4o, python3, ipv6
    if "_" in core or ("." in core and not core.endswith(".")):
        return True                          # snake_case, file.ext, a.b.c
    if any(c.isupper() for c in core[1:]):
        return True                          # FastAPI, HTTP, iPhone
    # Capitalised word: a proper noun unless it merely starts the sentence.
    return core[0].isupper() and not sentence_initial


def extract(text: str) -> GuardFeatures:
    lowered = text.lower().replace("’", "'")
    words = _WORD.findall(lowered)
    word_set = frozenset(words) | frozenset(w.split("'")[0] for w in words)

    numbers = tuple(sorted(n.replace(",", "") for n in _NUMBER.findall(text)))
    quoted = frozenset(
        next(g for g in m.groups() if g).strip().lower() for m in _QUOTED.finditer(text)
    )

    identifiers: set[str] = set()
    sentence_initial = True
    for match in re.finditer(r"[A-Za-z0-9_][A-Za-z0-9_.+#\-']*|[!?\n]", text):
        token = match.group(0)
        if token in "!?\n":
            sentence_initial = True
            continue
        ends_sentence = token[-1] in ".:"       # "France." closes the sentence
        if token.lower().endswith("'s"):
            token = token[:-2]                  # France's -> France
        token = token.rstrip(".:'")
        if token and _is_identifier(token, sentence_initial):
            identifiers.add(token.lower())
        sentence_initial = ends_sentence

    return GuardFeatures(
        words=word_set,
        numbers=numbers,
        number_words=tuple(sorted(w for w in words if w in _NUMBER_WORDS)),
        quoted=quoted,
        identifiers=frozenset(identifiers),
        negated=any(w in _NEGATIONS or w.endswith("n't") for w in words),
        polar=frozenset(w for w in words if w in _POLAR),
        interrogatives=frozenset(w for w in words if w in _INTERROGATIVES),
    )


def _contains(features: GuardFeatures, identifier: str) -> bool:
    if identifier in features.identifiers or identifier in features.words:
        return True
    # identifiers such as "gpt-4o" are not single words: compare their pieces
    pieces = [p for p in re.split(r"[^a-z0-9_]+", identifier) if p]
    return bool(pieces) and all(p in features.words for p in pieces)


def check(query: str, cached_query: str) -> tuple[bool, str]:
    """Return (ok, reason). ok=False means: do not serve the cached answer."""
    a, b = extract(query), extract(cached_query)
    if a.numbers != b.numbers or a.number_words != b.number_words:
        return False, "numbers"
    if a.quoted != b.quoted:
        return False, "quoted"
    if a.negated != b.negated:
        return False, "negation"
    if a.polar != b.polar:
        return False, "polarity"
    if a.interrogatives != b.interrogatives:
        return False, "interrogative"
    # Identifiers are matched case-insensitively against the other side's words,
    # so "France" vs "france" or a sentence-initial "Python" still agree.
    if any(not _contains(b, ident) for ident in a.identifiers) or any(
        not _contains(a, ident) for ident in b.identifiers
    ):
        return False, "entities"
    return True, "ok"

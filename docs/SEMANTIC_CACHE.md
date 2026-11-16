# The verified semantic cache

## The problem

An exact-match cache only helps when a request is repeated byte for byte.
People rarely do that. They ask "What is the capital of France?" and then
"Tell me the capital of France". A semantic cache embeds the question, looks
for cached questions with a nearby vector, and reuses the answer.

The standard implementation is a similarity threshold: serve if cosine
similarity ≥ 0.9, say. That fails in a specific, predictable way. Embeddings
measure whether two texts are about the same thing. A cache needs to know
whether they have the same *correct answer*. The pairs that break it differ in
one small token that carries all the meaning:

| Cached question | New question | Same answer? |
|---|---|---|
| What is 2+2? | What is 2+3? | no |
| What is new in Python 3.11? | What is new in Python 3.12? | no |
| What is the capital of France? | What is the capital of Germany? | no |
| Is it safe to eat raw eggs? | Is it **not** safe to eat raw eggs? | no |
| How do I enable dark mode? | How do I **disable** dark mode? | no |
| When was Lincoln born? | **Where** was Lincoln born? | no |

A wrong answer served confidently from cache is worse than no cache: the user
cannot tell, and the error is repeated for everyone who asks something
similar. Raising the threshold until these pairs separate also removes most
true paraphrases, as the measurements below show.

## The design

Similarity is demoted from decision to nomination. A candidate is served only
after passing every stage, and any failure, error or doubt is a miss.

```
request
  │
  ▼
[0] cacheable?                 not for tool calls, non-text content, very long prompts,
  │                            client bypass, or temperature above the configured cap
  ▼
[1] exact match                hash of the full request ───────────────────────▶ serve
  │ miss
  ▼
[2] namespace                  hash of everything except the last user message:
  │                            tenant, model, parameters, system prompt, prior turns
  ▼
[3] similarity ≥ threshold     top-k nearest entries within the namespace
  │ candidates
  ▼
[4] critical-token guard       numbers, quoted strings, negation, polar words,
  │                            who/when/where/why, named entities and identifiers
  ▼
[5] LLM judge (optional)       "would a correct answer to A also be a correct answer to B?"
  │ SAME
  ▼
serve, and store under the new request's exact key
```

### Stage 2: namespaces remove whole classes of error

Only the wording of the final user message is compared by similarity.
Everything else must be identical: tenant, route, temperature, max tokens,
response format, system prompt and the entire preceding conversation. They are
hashed into a namespace key, and each namespace has its own vector index.

"Tell me the capital of France" under the system prompt "Answer in German" is
therefore never matched against the same question under "Answer in French".
Neither is turn five of one conversation matched against turn five of another.
This is exact matching on context, with a single degree of freedom left for
the fuzzy part.

Tenant is part of the namespace by default (`GATEWAY_CACHE_SCOPE=team`), so one
team is never served another team's answers.

### Stage 4: the critical-token guard

A deterministic check, costing about 50 microseconds, that extracts the tokens
most likely to change the answer and requires them to agree:

| Feature | Rule | Catches |
|---|---|---|
| Numbers | same multiset of numeric tokens and of number words | `2+2` vs `2+3`, `3.11` vs `3.12`, `two` vs `three` |
| Quoted strings | same set of quoted or back-ticked spans | translate "good morning" vs "good night" |
| Negation | both negated or neither | `safe` vs `not safe`, `can` vs `can't` |
| Polar words | same set, from a list of words with answer-flipping opposites | largest/smallest, enable/disable, before/after |
| Interrogatives | same set among who / when / where / why | `When was…` vs `Where was…` |
| Entities and identifiers | every capitalised name, acronym, `snake_case`, `file.ext` or alphanumeric id on one side must appear on the other | France vs Germany, AWS vs Azure, `run_async` vs `run_sync` |

One principle governs every rule: **the guard may only err toward not
serving.** Any asymmetry between the two questions is a rejection. A true
paraphrase that happens to add or drop a listed word is rejected too, which
costs a cache hit and nothing else: the request goes to the model as if the
cache did not exist. The guard never turns a miss into a hit.

It cannot see meaning. "How do I boil an egg?" and "How do I fry an egg?"
share every critical token. That is the judge's job.

Code: `app/cache/guard.py`. Tests: `tests/test_guard.py`.

### Stage 5: the LLM judge

A small, cheap model is asked one question about the two user messages and
must reply `SAME` or `DIFFERENT`. Design points:

- **Fails closed.** Only an unambiguous `SAME` counts. `DIFFERENT`, anything
  unparseable, a timeout or an error are all a miss. `parse_verdict` is tested
  against inputs like "I think they are the same".
- **Bounded cost.** At most one judge call per lookup, on the best candidate
  that passed the guard. The guard runs first, so obvious near-misses never
  cost a model call.
- **Paid once.** A verified hit is written back under the new request's exact
  key. The next identical request is an exact hit with no judge call.
- **Accounted for.** The judge's token cost is added to the request's recorded
  cost and to the team's spend.
- **Cheap by construction.** It reads two short questions and writes one word,
  so it costs a small fraction of the generation it replaces. That holds when
  the judge is a smaller model than the one being cached, or when answers are
  long.

Prompt injection: the two questions are user-controlled text inside the
judge's prompt. Someone can write a question that persuades the judge to say
`SAME`. What they gain is another cached answer *from their own tenant's
cache*, because of the namespace scope. With `GATEWAY_CACHE_SCOPE=global` the
same trick could leak another tenant's cached answer, which is why `team` is
the default and `global` should only be used for non-sensitive, shared
workloads.

Code: `CacheManager._judge` in `app/cache/manager.py`.

### What gets stored

Only responses that finished normally (`finish_reason == "stop"`), are plain
text, and are non-empty enter the semantic index. Truncated answers, tool
calls, errors and interrupted streams do not.

## Measured results

`scripts/eval_semantic_cache.py` replays 117 labelled pairs
(`eval/semantic_pairs.jsonl`): 40 true paraphrases and 77 pairs with different
answers, across nine categories (number, entity, negation, polarity,
interrogative, action, subject, format, unrelated). For each pair it asks
whether the cache would serve A's answer for B.

- **False serve rate**: share of DIFFERENT pairs that would be served. This is
  the wrong-answer rate, and the number that has to be near zero.
- **Recall**: share of SAME pairs that would be served. This is the benefit.

Built-in lexical embedder, no judge (the `.env.example` configuration):

| Threshold | Stage | Recall | False serves | What leaked |
|---|---|---|---|---|
| 0.60 | threshold only | 85.0% (34/40) | **61.0%** (47/77) | every category |
| 0.60 | + guard | 80.0% (32/40) | 15.6% (12/77) | action 5, subject 5, format 2 |
| 0.70 | threshold only | 67.5% (27/40) | **31.2%** (24/77) | number 6, entity 3, negation 8, polarity 2, interrogative 4, subject 1 |
| 0.70 | + guard | 67.5% (27/40) | 1.3% (1/77) | subject 1 |
| 0.80 | threshold only | 52.5% (21/40) | **10.4%** (8/77) | number 1, negation 7 |
| 0.80 | + guard | 52.5% (21/40) | **0.0%** (0/77) | nothing |
| 0.90 | threshold only | 40.0% (16/40) | 1.3% (1/77) | negation 1 |
| 0.90 | + guard | 40.0% (16/40) | 0.0% (0/77) | nothing |

Across all 40 SAME pairs, the guard rejected 2 that it should have accepted
(one for an interrogative mismatch, "Why is the sky blue?" vs "What makes the
sky blue?", and one for a polar-word mismatch).

Reading the table:

1. **Threshold alone has no safe setting.** At 0.80 one in ten different
   questions is served a wrong answer. At 0.90 a negation still slips through,
   and recall has already fallen to 40%.
2. **The guard removes the single-token failures at every threshold.** At 0.80
   it takes false serves from 10.4% to 0 with no loss of recall.
3. **The guard lets you run a lower threshold.** 0.70 with the guard gives
   better recall and fewer wrong answers than 0.80 without it.
4. **What remains at low thresholds is exactly the class with no critical
   token** (action, subject, format). That is the judge's territory.

### What these numbers do and do not show

Treat them as an illustration of the mechanism, not as a guarantee.

- **The data set is small and was written by the same author as the guard.**
  The categories in the data mirror the rules in the guard. A set written
  independently would find gaps. 0 of 77 does not mean the false serve rate is
  zero; with 77 samples it means "probably below a few percent on questions
  like these".
- **The embedder in this table is lexical.** It matches shared words, not
  meaning, which is why recall is modest. A neural embedder will have higher
  recall and a different threshold scale, and will rank near-misses
  differently.
- **The judge was not measured here.** No language model was available where
  this was built. The judge's logic is tested with scripted verdicts, but its
  real accuracy is unknown until you run it.

Getting real numbers on your machine, with a real embedder and judge:

```bash
python scripts/eval_semantic_cache.py --gateway http://localhost:8000 \
    --embed-model embed --judge-model judge --thresholds 0.80,0.85,0.88,0.92 --json results.json
```

Then extend `eval/semantic_pairs.jsonl` with pairs you did not design the
guard around. The most valuable additions are real questions from the
application that will use the cache.

## In production: watching it

| Metric | Meaning |
|---|---|
| `gateway_cache_lookups_total{layer,result}` | hit and miss counts for each layer |
| `gateway_semantic_rejections_total{stage}` | candidates above the threshold that verification refused, by stage (`guard_numbers`, `guard_entities`, `guard_negation`, `guard_polarity`, `guard_interrogative`, `guard_quoted`, `judge`, `judge_error`) |
| `gateway_semantic_similarity` | histogram of the best candidate's similarity, for choosing a threshold |
| `gateway_semantic_judge_calls_total{verdict}` | judge workload and verdict mix |

Every count in `gateway_semantic_rejections_total` is a request that a
threshold-only cache would have answered from cache.

Each hit is visible to the client: `x-gateway-cache: semantic` and
`x-gateway-similarity`. A client can opt out per request with
`x-gateway-cache: bypass`.

## Limits and what to build next

- **Not a proof.** Verification reduces wrong serves; it cannot eliminate
  them. Do not put the semantic layer in front of workloads where a wrong
  answer is unacceptable. The exact layer is always safe.
- **Time-sensitive questions.** "What is the weather today?" is the same
  question tomorrow with a different answer. TTL is the only protection.
  Use a short TTL or bypass the cache for such routes.
- **Only the last user message is fuzzy.** Paraphrased system prompts or
  earlier turns are a different namespace and miss. That is deliberate.
- **The index is in process memory.** It is lost on restart and not shared
  between instances; each instance warms its own. The exact layer in Redis is
  shared. Upgrade path: store vectors in Redis with its vector search, or in
  pgvector, keyed by namespace, behind the same `SemanticIndex` interface.
- **Brute-force search.** One matrix product per lookup, about 0.25 ms for
  2,000 × 512 on the test machine, with each namespace capped at
  `GATEWAY_SEMANTIC_MAX_ENTRIES_PER_NAMESPACE`. Move to HNSW when a namespace
  needs hundreds of thousands of entries.
- **English-centric guard.** The word lists and capitalisation rules assume
  English. Other languages fall back to numbers, quotes and identifiers, plus
  the judge.
- **Online auditing.** The strongest evidence would come from production:
  for a small sample of semantic hits, also call the model in the background
  and have a judge compare the two answers, producing a live false-serve
  estimate. Not built.

## How existing tools compare

LiteLLM, Portkey and GPTCache-style libraries offer semantic caching as
embedding similarity with a configurable threshold. As far as their public
documentation describes, the serve decision is the threshold. What this
project adds is the namespace partition on full context, a deterministic
guard, an optional fail-closed judge with bounded cost, promotion of verified
hits to exact entries, and an evaluation harness that reports a false serve
rate per stage. Check the current documentation of those tools before
repeating this comparison in an interview; they change quickly.

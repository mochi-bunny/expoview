# Prompt caching for agent prefixes

How to give every spawned agent the shared project context (design doc, policy, structure map, utility index, role memory) without paying full price each time. Summarised from a research review of Anthropic and OpenAI documentation in December 2026. **Re-check prices, minimums and TTLs against the current provider docs before relying on numbers.**

## How it works

- A cache hit requires the request to start with a **byte-identical prefix** of an earlier request: same model, same tools, same system and leading messages, up to the cache breakpoint.
- Caches are scoped to the organisation (and workspace on Anthropic), not to a conversation. A newly spawned agent with an identical prefix **does** hit the cache.
- Caches are **per model**. Pin one model per role.
- Writing to the cache costs slightly more than normal input; reading from it costs a small fraction. With a typical 1.25× write, caching pays for itself from the second request within the TTL.
- Anthropic: up to 4 breakpoints per request; 5-minute TTL by default (refreshed on each hit) or 1-hour TTL at a higher write price. Cache reads do not count against rate limits.

## Prefix layout per role

Order blocks from most to least stable. Anything that changes per task goes last, after the final breakpoint.

| Block (in order) | Manager | QA | Blind summary | Developer |
|---|---|---|---|---|
| Tools (sorted, fixed per role) | manager tools | none | none | edit + test tools |
| Role prompt + policy | BP1, 1h | BP1, 1h | BP1, 1h | BP1, 1h |
| Ratified design doc vN | BP2, 1h | BP2, 1h | **never** | slice only |
| Role memory file | own | own | `style.md` only | own |
| Structure map + utility index | BP3, 5m | — | — | BP3, 5m |
| Task focus block (uncached, last) | yes | yes | node source text only | yes |

Roles do not share cached prefixes. That costs one extra cache write per role per TTL window, which is negligible, and it keeps blinding intact.

## Rules for the implementation

1. **Freeze the bytes.** Deterministic serialisation, sorted tools and JSON keys, no timestamps, run ids or absolute paths in cached blocks.
2. **Version the design doc.** Each ratified version is immutable and carries its version and hash at the top of its block. A new version costs one cache write per role.
3. **Put interim changes after the breakpoint.** Clarifications and role-memory updates apply at run boundaries, never mid-run.
4. **Warm, then fan out.** Before spawning several agents in parallel, send one warming request (Anthropic: `max_tokens: 0`) or wait until the first response begins. Parallel requests sent before the cache exists all pay the write price.
5. **Choose the TTL from spawn spacing.** If spawns of the same role are more than five minutes apart, use the 1-hour TTL on the policy and design-doc breakpoints. Otherwise a 5-minute cache can expire between every spawn and cost more than not caching.
6. **Keep the task focus block.** Caching makes the full design doc cheap, not focused. Every task ends with an uncached block naming the objective, the authoritative design sections, what other agents own, the output format and the boundaries. Put the task query last.
7. **Instrument from day one.** Log `cache_creation_input_tokens` and `cache_read_input_tokens` per role and design version into `agent_runs`. Alert when the second and later spawns of a role read nothing from cache.

## Framework notes

- **LangGraph** does not build prompts in this design; role functions call the Anthropic SDK directly, so the prompt builder controls every byte.
- **Claude Agent SDK** (developer agent): pass a custom string system prompt so it is sent exactly as given; check the SDK’s cache-TTL settings for subagents; verify hits from the usage fields rather than assuming.
- Avoid wrappers that reorder messages, inject timestamps or move instructions into a non-cacheable field.

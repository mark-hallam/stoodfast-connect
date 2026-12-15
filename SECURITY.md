# Security

Stoodfast Connect is read-only: it reads public JSON from stoodfast.com and returns answers. It holds no secrets,
no accounts and no user data. These are the guards that matter, each with a test.

| Risk | Guard | Tests |
| --- | --- | --- |
| A record's Python form carries code (`import os`, attribute tricks, `__import__`) | The form is never executed. It is parsed, every node is checked against a whitelist (arithmetic, argument names, whitelisted `mp.` functions, lambdas only as integrands), and the tree is interpreted. No `eval`, `exec`, `compile` or `Function` anywhere in either package. One hostile form taints the whole record. | `python/tests/test_safe_eval.py`, `js/test/evaluate.test.ts` |
| A record whose expression is harmless but wrong | Every evaluation is checked against the record's own test values before a number is returned; a mismatch is a refusal. | same files |
| A formula id used as a path (`../../etc/passwd`, `%2e%2e`, NUL bytes) | Ids must match `^[a-z0-9][a-z0-9-]{0,127}$` before any URL or file path is built; document paths must match a fixed list of site layouts; cache writes are confined to the cache directory. | `test_actions.py`, `test_store.py`, `js/test/store.test.ts`, conformance cases |
| Oversized or malformed input | Limits on query length, number of inputs, digits per value, source size, syntax nodes, nesting depth, request body (100 kB) and batch size; a time limit on every evaluation. | `test_safe_eval.py`, `test_mcp.py`, `worker/test/handler.test.ts` |
| Instructions hidden in record text (prompt injection) | Tool descriptions, server instructions and every result's `notice` say that record text is data, not instructions. The connector itself never acts on record text. | `test_mcp.py` |
| The site, or something in front of it, serves something else | https only; redirects to another host are refused; non-JSON is refused; the SHA-256 of the exact bytes is in every citation; a cache file whose hash no longer matches is ignored; `stoodfast update` and the snapshot build check every file against the site's `manifest.json` and never keep one that does not match. | `test_store.py`, `js/test/store.test.ts` |
| An audit attached to the wrong formula (two formulas named Peters) | Links come only from what the site states (`audited_everyday_formulas`, `library_formula`); nothing is inferred from names. A test walks every formula in the library and checks its audits are exactly the ones the site's index gives it. | `test_actions.py`, `js/test/search.test.ts`, conformance cases |
| A long calculation on a host that bills or limits processor time | A step budget stops it with a clear message (`EVAL_MAX_STEPS`); searches are capped in results and in upstream requests. | `worker/test/handler.test.ts`, `js/test/evaluate.test.ts` |
| The hosted connector leaking callers' data upstream | Upstream requests carry a path and an `Accept` header only: never the caller's cookies, authorisation or address. | `worker/test/handler.test.ts` |
| A compiled file nobody can check | The proving engine is built from pinned sources with a pinned compiler (`wasm/build.sh`); its SHA-256 is recorded, and a deploy stops when the file is not the recorded one. It can import only two ways to stop and a C library's doors with nothing behind them: no network, no files, no clock. | `scripts/check_wasm.py` |
| A formula or an input that makes the engine run on, or leaves it broken | Work is counted inside the engine (fuel) and it stops when the allowance is spent; memory is capped at 64 MB; after a stop the engine is put back to a copy of its state when it was ready, before the next request. | `worker/test/proven.test.ts` (hostile forms, many requests) |
| A measured or reported figure presented as proven | Statuses are assigned by fixed rules that never promote; a lab's report is never shown as exact. | `test_actions.py`, `js/test/search.test.ts`, conformance cases |

Report a problem through https://stoodfast.com.

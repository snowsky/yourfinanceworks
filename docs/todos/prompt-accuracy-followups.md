# Prompt accuracy: follow-ups

Source: [2026-12-10 prompt accuracy review](../reviews/2026-12-10-prompt-accuracy-review.md).
PR #507 is merged. The rest is a stack; merge in order: **#508 → #509 → #510 → #511 → #512**.

| PR | What |
|---|---|
| #508 | Shared `llm_structured` helper, Ollama `num_ctx` (16384, `OLLAMA_NUM_CTX`), `drop_params` |
| #509 | AI assistant grounding and deterministic intent routing |
| #510 | Prompt rollout safety: sync keeps customised prompts, "Update available" badge, AI-improved prompts saved as drafts, sandboxed rendering, new column `prompt_templates.based_on_default_sha` |
| #511 | Rewritten managed prompts, US/Canada golden eval set, fix for current Claude models rejecting `temperature` |
| #512 | Current default models (Haiku 5.5, gpt-5.4-mini; Ollama stays `gemma4`), Google hidden from new configs |

## Before merging the stack

- [ ] Full backend suite in Docker: `docker compose exec api python -m pytest -v` (only `--noconftest` unit tests have run so far, 343 passed)
- [ ] Postgres: the `based_on_default_sha` column is added to an existing tenant database at startup (`db_init`), and alembic `032` runs cleanly
- [ ] Ollama with the 16k context: one batch upload with mixed documents and one long bank statement; watch GPU memory (set `OLLAMA_NUM_CTX=8192` on a small GPU)
- [ ] Prompt Management: the "Update available" badge shows on a customised prompt after a new default ships; Reset to default clears it
- [ ] AI-improve job: the result is saved as an inactive draft and activates through Restore in version history
- [ ] AI assistant: "what was my revenue this month?" without data access gives no figures; "show my overdue invoices" goes to the overdue tool
- [ ] AI settings: create a config for each provider and check the default model and hint text; edit an existing Google config and save it
- [ ] OCR a receipt with Ollama `gemma4`

## Real-document checks

- [x] Bank statement with `claude-haiku-5-5` imports (2026-12-10)
- [ ] On that statement: transaction count matches the PDF; credit-card purchases positive and payments negative; a Dec→Jan period puts December rows in the earlier year
- [ ] Canadian receipt (HST or GST+PST): currency CAD, tax and tip in `total_amount`, category from the UI list
- [ ] Batch PDF invoice: invoice number, due date and currency filled in
- [ ] Add 10–15 redacted real documents with expected values to `api/tests/prompt_eval/cases/`. The synthetic set is saturated (all three tested models score 214/214), so it no longer tells models or prompt changes apart

## Remaining review items

- [ ] **PR F: assistant tool-output fidelity**
  - [ ] 2.6 Invoice tool reports its page limit as "Total Invoices"; amounts in different currencies are summed under "$" (`intents/invoices.py`, `intents/expenses.py`)
  - [ ] 2.7 Payments tool filters by substring: "check my payments" returns only cheque payments, "cash" matches "cashflow" (`MCP/tools/payments.py`)
  - [ ] 2.8 Client-notes summary calls `api.openai.com` directly instead of LiteLLM, has no delimiters around notes and `language`, and logs note text at INFO (`client_notes.py`)
- [ ] 2.3 Proposed assistant actions aren't validated before Confirm: `create_invoice` gets a client name where it needs `client_id`, currency is hardcoded to USD, the extractor ignores `mode` and gets no history (`action_handlers.py`)
- [ ] 3.10 Time-tracking CSV mapping: `1:30` vs `1.5` hours and ambiguous date formats (`plugins/time_tracking/router.py`). The `temperature` part is fixed in #511
- [ ] 4.3 The prompt-improvement test step doesn't run each prompt's real pipeline (bank-statement and email prompts are tested through expense vision OCR)

## Small cleanups

- [ ] Move `claude_rejects_sampling` into #508's history if the stack is ever rebased (it landed in #511 to avoid restacking)
- [ ] `AIConfigService.get_model_parameters` has no production callers since #508; remove it
- [ ] Decide whether to re-add Google with a tested current Gemini model
- [ ] Move the old-vs-new comparison into `scripts/run_prompt_eval.py` (e.g. `--compare-ref main`); today it was a one-off script

# LLM Prompt Accuracy Review — 2026-12-10

Scope: every LLM prompt in `api/`. That is the 19 managed templates in `core/constants/default_prompts.py`, the AI assistant (`commercial/ai/routers/`), and about 15 prompts written directly in the code.
Target providers: Ollama (small local and vision models), Anthropic Claude, and OpenAI (including the gpt-5 and o-series reasoning models).

**Verification legend:** ✅ I checked it against the code myself · 🔎 a subagent reported it with file:line references and I haven't rechecked it · ⚠️ it depends on how a library or provider behaves at runtime, and no one has tested it.

## Key takeaway

The biggest accuracy losses come from the code around the prompts, not from how they are worded. Prompts get sent to the wrong path, their output is parsed with brittle code, values are compared under keys the output doesn't have, and input text is damaged before the model sees it. Fix that wiring first (Batch 1). Rewording prompts before then can't be measured, because the review feature currently reports false differences on almost every document.

---

## Batch 1: Wiring bugs that make the review feature report false differences (fix first)

| # | Finding | Location | Status |
|---|---|---|---|
| 1.1 | Invoice **and** expense review both call `_convert_raw_ocr_to_json`, which uses the expense-shaped `ocr_data_conversion` template. `invoice_review_extraction` and `expense_review_extraction` are never used at runtime; only the prompt improver references them. On invoices, the comparison reads `invoice_number`, `due_date` and `client_name`, which always come back `None`, so every invoice is flagged. | `workers/review_processor.py:747,900` | ✅ |
| 1.2 | Expense comparison also checks the alias keys `vendor_name` and `date`, which the review output never contains. Whenever the original has a vendor or date, a difference is reported. Date normalization is a bare `pass`, so a timezone-aware datetime is compared with `"YYYY-MM-DD"` as strings and always differs. | `core/services/review_service.py:63-104` | ✅ |
| 1.3 | Bank-statement review builds `StatementService` without passing `card_type`, so it defaults to `"debit"`. On credit-card statements every sign is inverted, and `accept_review` writes the inverted signs back. | `workers/review_processor.py:47` and `extraction.py:62` | ✅ |
| 1.4 | When the OCR second pass falls back to non-JSON handling, it drops the caller's `custom_prompt`. Invoice extraction, invoice classification and the unified scan get converted into the **expense** schema, which loses the invoice number, line items and client. | `commercial/ai/services/ocr_service/image_processing.py:503` | ✅ |
| 1.5 | Ollama JSON mode is turned off whenever a custom prompt is passed (`format="json" if custom_prompt is None`). Nearly every vision caller passes one. | `image_processing.py:311` | ✅ |
| 1.6 | Batch classifier sends the bare Ollama model name, without the `ollama/` prefix, to LiteLLM. Routing likely fails, so every ambiguous file silently becomes `expense`. `max_tokens=10` returns nothing from reasoning models. | `commercial/batch_processing/services/classification.py:155,168` | ✅ code / ⚠️ LiteLLM routing |
| 1.7 | Bank PDF text goes through `re.sub(r'\s+', ' ', …)` per page, which collapses every newline. Table rows run together, so amounts attach to the wrong description and debit and credit columns can't be told apart. | `core/services/statement_service/extraction.py:~631` | ✅ |
| 1.8 | The `card_type` returned by the metadata LLM isn't normalized, and the comparison `== 'credit'` is case-sensitive, so `"Credit"` flips every sign. The keyword fallback reads "not a credit card" as credit. | `extraction.py:306-312,424`, `_shared.py:124` | 🔎 |

## Batch 2: AI assistant reliability (hallucination and false "done" replies)

| # | Finding | Location | Status |
|---|---|---|---|
| 2.1 | **The general fallback has no system prompt.** It gets no role, no date or currency, and no grounding rule. Every upstream failure ends up here, and so do all "create X" requests. The model then makes up figures or says "Done, client created" when nothing was saved. | `commercial/ai/routers/chat.py:297-302` | ✅ |
| 2.2 | The write-action extractor parses with a strict `json.loads` on the raw reply, so a ```json fence or a sentence of explanation makes it silently return `None`, which falls through to 2.1. It passes `temperature=0` directly, `drop_params` is not set anywhere, and there's no `max_tokens`. | `action_handlers.py:168-177` | ✅ code / ⚠️ gpt-5 temperature rejection |
| 2.3 | Proposed actions aren't validated before the user confirms. `create_invoice` needs a `client_id`, but the user gives a name, so after Confirm the `int()` fails or the wrong client is invoiced. Currency is hardcoded to USD. The extractor runs on every message, ignoring `mode`, and gets no history. | `action_handlers.py:44-55,148-165,245-252` | 🔎 |
| 2.4 | Up to 12k characters of history plus page context are prepended to the planner and classifier prompts. With Ollama's small default context, the instructions get truncated. The planner then falls back to substring matching over a `set`, so the chosen intent can vary between workers. | `chat.py:161-165`, `conversation_context.py:21-27`, `intent_routing.py:54-91` | 🔎 |
| 2.5 | In the classifier prompt, history is appended *after* the final `Category:` cue, and the reply is matched exactly, so `"Invoices."` becomes `general`. | `chat.py:120-141,165,197` | 🔎 |
| 2.6 | Tool output fed to the synthesizer is misleading. "Total Invoices: 20" is really the page limit, and amounts in different currencies are summed under "$". | `intents/invoices.py:74-97`, `expenses.py:61-85` | 🔎 |
| 2.7 | The payments tool picks a filter by substring-matching the raw message: "**check** my payments" returns only cheque payments, and "cash" matches "cashflow". | `MCP/tools/payments.py:75-90` | 🔎 |
| 2.8 | Client-notes summary bypasses LiteLLM (hardcoded `api.openai.com`), interpolates notes and the `language` parameter without delimiters, and logs note text at INFO level. | `client_notes.py:51,93-163` | 🔎 |

## Batch 3: Wording and schema fixes in the managed templates

| # | Finding | Template / location | Status |
|---|---|---|---|
| 3.1 | "Use this year for ALL transactions" breaks Dec→Jan statements. When metadata extraction fails, the literal example "2025" leaks into output. **Fix:** have metadata return `period_start` and `period_end`, then tell the model to assign each MM-DD the year that falls inside the period. Remove the literal years. Also remove the inline `BankTransactionExtractor` copy with its 2024 example. | `bank_transaction_extraction` `default_prompts.py:16-38`; `extraction.py:1320` | 🔎 |
| 3.2 | Portfolio enum values don't match the code. The prompt allows `option`, `crypto`, `other` and `alternatives`, which the `SecurityType` and `AssetClass` enums reject (the holding is dropped), and it never offers `cash`. The inline fallback uses uppercase values and lists `asset_class` twice. No chunking within 4000 tokens means about 80 or more transactions truncate the JSON. The cost-basis example is unrealistic. | `portfolio_data_extraction` `:571-573`; `plugins/investments/models.py:36-60`; `llm_extraction_service.py:378,430+` | 🔎 |
| 3.3 | `pdf_invoice_extraction` never asks for `invoice_number`, `due_date`, `currency`, `subtotal`, `tax_amount` or a separate client name and email, so batch invoices become `BATCH-n`, USD, with due date equal to invoice date. Input is cut to the first 8000 characters, which drops the totals. `max_tokens=1500` truncates long line-item lists. The parser only strips a leading ```json. **Fix:** use the `invoice_review_extraction` schema, keep the head and tail of the text, and parse with `core/utils/json_extract.extract_json_payload`. | `default_prompts.py:108-129`; `pdf_processor.py:136-140,207,320-329`; `workers/ocr/invoice_handler.py:101-125` | 🔎 |
| 3.4 | Expense category is free text in every prompt (managed templates, voice, email), but the UI list is fixed: General, Travel, Meals, Transportation, Software, Supplies. **Fix:** add a server-side constant, list it in each prompt, and map anything else to General. | `ocr_data_conversion`, `expense_receipt_vision_extraction`, `voice.py:189`, `email/service.py:504` | 🔎 |
| 3.5 | `amount`, `total_amount`, `tax_amount` and `tax_rate` are never defined. The model mixes up subtotal and total, and returns `tax_rate` as 0.13 or 13 inconsistently. | expense templates | 🔎 |
| 3.6 | Ambiguous dates (03/04) and currency ("$" defaults to USD) get no guidance. The voice prompt gives the date but not the weekday. Email extraction gets no reference date. | multiple | 🔎 |
| 3.7 | The bank prompts push models to name a bank: "DO NOT return Unknown", a hardcoded bank list, and `bank_name` required on **every row**. **Fix:** move `bank_name` to the metadata call only, and return null if it isn't printed. | `default_prompts.py:9-11,56,81-87` | 🔎 |
| 3.8 | `Document path: {{file_path}}` leaks a server path to third-party providers. The classification prompt says "invoice" but is used to detect bank statements. | `invoice_data_extraction`, `invoice_classification` `:218,242` | 🔎 |
| 3.9 | The forensic auditors lean toward false positives: the example "Consulting Services LLC" makes generic names look suspicious. They set no temperature. `is_phantom`/`is_tampered` are truthiness checks, so the string `"false"` triggers an alert. `risk_level` isn't validated. PDFs are sent as `image/jpeg`. A whole bank statement is re-sent for each transaction. | `forensic_auditor_*`; `anomaly_detection/base.py:105`, `service.py:152-185` | ✅ mime / 🔎 rest |
| 3.10 | Time-tracking CSV mapping: duration units are ambiguous (`1:30` vs `1.5`), date format is ambiguous, and it uses `temperature=0.0`, which reasoning models reject. | `plugins/time_tracking/router.py:346-365` | 🔎 |

## Batch 4: Prompt-improvement loop (can save a broken prompt to production)

| # | Finding | Status |
|---|---|---|
| 4.1 | The meta-prompt never says to keep `{{placeholders}}`, JSON keys or enum values. A rewrite that drops `{{text}}` gets saved, and from then on extraction receives no document. | ✅ (no preserve instruction in the file) |
| 4.2 | `max_tokens=2000` can cut off a rewrite of a long template partway through, and the cut-off version gets saved. Nothing strips a leading "Here is the improved prompt:". | 🔎 |
| 4.3 | The test step doesn't run each prompt's real pipeline: bank-statement and email prompts are tested through expense vision OCR. Investments only substitutes `{{ document_content }}` with spaces. | 🔎 |
| 4.4 | The judge has no reference answer, sees 1500 characters and checks no schema. `passed` is read for truthiness, so `"false"` passes. A pass is activated immediately, with no human approval. | 🔎 |

**Fix:** add a preserve-placeholders/keys/enums instruction, validate in code that the set of placeholders is unchanged and the template still renders, coerce `passed` strictly, and save as a draft that a person approves.

## Batch 5: Cross-cutting infrastructure

| # | Finding | Status |
|---|---|---|
| 5.1 | **`num_ctx` is never set for Ollama.** A 6000-character chunk, plus a template of about 1.1k tokens, plus a large output budget is more than Ollama's default context, and Ollama silently cuts from the front, which removes the instructions. | ✅ (grep: no hits) / ⚠️ default depends on server version |
| 5.2 | Every service builds its own LiteLLM kwargs and JSON parser. The `ollama/` prefix, temperature, JSON mode, `drop_params`, boolean coercion and fence stripping are each handled inconsistently. **Fix:** one shared `structured_completion(prompt, schema, enums)` helper built on `extract_json_payload`, with temperature 0 and JSON mode for each provider, plus a reasoning-model budget. This fixes 1.5, 1.6, 2.2, 3.9 and the voice/email parsing together. | 🔎 |
| 5.3 | Reasoning-model budgets are too small. Limits of 50, 120, 256 and 10 tokens become `max_completion_tokens`, the reasoning tokens use them up, and the content comes back empty. | 🔎 / ⚠️ |
| 5.4 | **Prompt injection:** untrusted document, email and notes text is inserted with no delimiters. The email path is the riskiest: the sender is external, and `is_expense` is the only gate for automatic import. HTML-only emails reach the classifier as raw CSS or as an empty body. **Fix:** wrap untrusted text in `<document>…</document>` (or email-specific tags), add "data, not instructions", and convert HTML bodies to text. | 🔎 |
| 5.5 | Tenant prompt rollout: rows are seeded per tenant and read from the database first. `scripts/update_prompts.py` overwrites any row whose content differs, which **clobbers tenant customizations**, and it doesn't copy `default_values`. Prompt fixes need an `is_customized`/`source_version` guard before they ship. | 🔎 |
| 5.6 | **Security (outside accuracy scope):** tenant-editable templates are rendered with a non-sandboxed `jinja2.Template`, which allows server-side template injection. Switch to `SandboxedEnvironment`. | 🔎 |
| 5.7 | Inline fallback copies of managed templates (`pdf_processor`, `email_classification_service`, `image_processing`, `unified_ocr_service.py:271-305`, `invoice_ai_service.py:88-95`, `csv_processing.py:13`) have drifted from the managed versions. All `provider_overrides` are commented out. | 🔎 |

---

## Suggested PR order

1. **PR A: review-pipeline wiring** (1.1–1.4, 1.7, 1.8). Mostly code, with unit tests on `_compare_results` and on statement preprocessing. This is the largest accuracy gain and doesn't depend on tenant prompt rollout.
2. **PR B: shared `structured_completion` helper + `num_ctx`** (5.1–5.3, 1.5, 1.6, 2.2). Migrate the call sites one by one.
3. **PR C: AI assistant grounding** (2.1–2.5).
4. **PR D: rollout safety** (5.5, 4.1–4.4, 5.6). Needed **before** any template text change can reach existing tenants safely.
5. **PR E: template rewrites** (3.1–3.10, 5.4 delimiters, 5.7 de-duplication), with version bumps.
6. **PR F: assistant tool-output fidelity** (2.6–2.8).

There are no known regression fixtures. Before PR E, assemble a small golden set (about 5 receipts, 5 invoices, 3 bank statements including one credit card and one crossing Dec→Jan, and 1 portfolio) and run it against one Ollama model and one hosted model, so rewrites can be measured rather than guessed.

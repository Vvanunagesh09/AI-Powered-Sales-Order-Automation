# Order Desk | Idea L Pack Assessment 02

Turn synthetic customer emails into validated sales order drafts. The app checks sender authorization, item codes, quantities, unit conversions and approved prices. Uncertain orders go to the Review Centre. The demo has no live ERP or mailbox connection.

[Sample inbox](data/ILP_Assessment_02_Synthetic_Data.json) · [Excel results](outputs/orders.xlsx) · [Message log](outputs/order_log.csv) · [AI example](ai/raw_ai_output.json) · [Disclosure](DISCLOSURE.md)

![Dashboard showing the synthetic assessment results](screenshots/02-dashboard.png)

[View all screenshots](#screenshots)

## Run locally

Use Python 3.12 or newer. From the repository root, run the following commands in a terminal.

```sh
python -m pip install -r requirements.txt
python app.py
```

1. Open [Order Desk](http://127.0.0.1:8000/) and click **Upload dataset**.
2. Select `data/ILP_Assessment_02_Synthetic_Data.json` and choose **Process with Rules**. This works without an API key.
3. Check the 17 messages in **Email Processing**. Review exceptions in **Review Centre** and export drafts from **Sales Orders**.
4. Run the same file again to verify that no extra drafts are registered. **AI Playground** tests one email separately.

## Optional Groq extraction

Set `GROQ_API_KEY` on the server. For local use, the first launch creates an empty `api_key.txt` beside `app.py`. You can paste the key alone into that private file and restart the app. Keep it out of commits and shared archives.

**Process with AI** sends synthetic subjects and bodies to Groq. Python validates the output. **Switch to Rules** retains completed checks and processes the remaining messages locally. Open **Email Processing** to inspect AI responses and fallback messages.

## Verify the project

```sh
python -m unittest discover -s tests
```

The tests use simulated provider responses. No live key is needed.

## Optional deployment

Import the repository into Vercel using the repository root, with `app.py`, `requirements.txt` and `vercel.json` together. Configure the optional server secret in project settings. A public AI endpoint can consume quota. Limit access before sharing.

## Session and data handling

This is a synthetic assessment demo. Upload at most 100 messages and 250 KB. An isolated temporary SQLite register is reconstructed from the current browser tab on each request. Saved results persist in this browser profile and site via IndexedDB, including inbox text, extraction results, corrections and exports. Use synthetic data. Open restores a run without a new AI call. Download Excel includes every message with its items, reason and original email. Counts are on the dashboard and in summary.json. A correction updates the selected run. Processing again creates a new run. Identical uploads reuse the latest matching register. Older tab records can be reused by uploading the original inbox. Delete removes one run. Use the three-dot menu to delete all saved runs. Other copies and downloaded files remain independent. When browser storage is blocked, state lasts only until reload. This is not a shared or tamper-proof ledger. The CLI uses a persistent local SQLite file. A production implementation would need authenticated reviewers and a managed shared database.

**Groq limits.** For `openai/gpt-oss-20b`, the free plan listed 10 requests per minute and 100 per day on 30 December 2026 (console.groq.com/docs/rate-limits). The limit applies to the whole Groq organization, so a new key does not raise it. The supplied file needs 16 requests, so the page pauses, shows a countdown and continues. If the daily limit is reached, the remaining messages use Python rules. Clicking **Process with AI** again on the same open run sends only the messages without a Groq reply.

The browser requests one extraction per unique message only when you choose AI. There is a per-process limit of 90 live extraction requests per minute, not a deployment-wide quota. A live local run by the candidate on 30 December 2026 returned 16 Groq responses for 16 unique messages, with the same result as the rules. The hosted deployment has not been verified. Automated checks use simulated API replies.

| Section | Use |
|---|---|
| Dashboard | Upload a JSON file, process it, see summary and charts |
| Email Processing | Original email, extracted data, checks and log |
| Review Centre | Correct an order with evidence, then check it again |
| Sales Orders | Draft orders, Excel and CSV downloads |

**Command line** (same rules, same results)

```
python run.py --reset                  # first run, empty draft register
python run.py                          # run again: 0 new drafts
python run.py --ai replay              # also compare with the recorded AI output
python run.py --input new_file.json    # use another file with the same structure
python -m unittest discover tests      # 62 tests
```

To test edited versions of the same orders, use `--reset`, or **Delete all history** in the web app.
Otherwise the register correctly reports that a different draft already exists for that PO.

## Result for the supplied data

| Status | Messages |
|---|---|
| READY | 5 (MSG-001, 002, 010, 012, 016) |
| REVIEW | 10 |
| IGNORE | 1 (MSG-011) |
| DUPLICATE | 1 (second MSG-002, position 17) |

5 READY orders, 8 READY lines, **USD 521.00**.

## Outputs (`outputs/`)

| File | Content |
|---|---|
| `order_log.csv` | Every inbox occurrence with status and reasons |
| `draft_orders.csv` | READY lines only |
| `orders.xlsx` | Every message with items, reason and original email: all data on the first sheet, then one sheet per status |
| `summary.json` | Management summary, calculated from the draft lines |
| `report.html` | The same three things on one page |
| `console_output.txt` | First run, second run and test run |
| `ai_check.json` | AI output and comparison result per message |
| `draft_register.db` | Created by `run.py`; remembers existing drafts |
| `app_register.db` | Temporary in Flask. Persistent only in the legacy local server |

## How it works

| Step | File | What it does |
|---|---|---|
| Settings | `config.py` | Units, keywords and patterns |
| 1. Extract | `extractor.py` | PO, items, quantities, units, requested prices, warning signs |
| 2. Validate | `validator.py` | Customer, item, unit, price and hold rules |
| 3. AI check (optional) | `ai_check.py` | Second reader; can only make a result stricter |
| 4. Register | `store.py` | Prevents duplicate drafts |
| 5. Report | `report.py` | Log, draft export, summary, Excel |
| Web app | `app.py`, `local_server.py`, `review.py`, `web/index.html`, `public/` | Pages, checklist, corrections |
| Input check | `dataset.py` | Clear message if the file cannot be used |

Main rules:

- One reason is enough to hold the entire PO. All reasons are listed, not only the first.
- Price, conversion factor and customer come only from master data. An email cannot change them.
- A quantity that cannot be clearly linked to an item goes to REVIEW. The program does not guess.
- Amounts use decimal arithmetic; each line is rounded half-up to 2 decimals.

## Duplicates and reruns

- **Inside a file:** same `message_id` and identical contents: first is processed, later ones are DUPLICATE.
- **Rerun:** the register key is customer + PO + item. The same draft is not added again.
- **Stricter than the brief (my assumption):** the same `message_id` with different contents, or the same customer PO in two
  different messages, holds all of them for review. A changed order never overwrites an existing draft.

## Corrections in the Review Centre

- A reviewer can correct the PO, items, quantities, units and requested price. Name and evidence are required.
- The corrected values pass through the same rules. The result is still only a draft.
- The original email, the values before and after, and the result are kept in the history.
- Customer, approved price and carton size cannot be edited. Security-flagged emails cannot be released.

## AI extraction example

- Prompt: `ai/prompt.txt`. Raw structured output for all 16 unique messages: `ai/raw_ai_output.json`.
- The recorded output came from Claude with a manual prompt. The same chat session helped write the rule-based
  extractor, so the 16/16 agreement shows that the check works; it is **not** an independent accuracy test.
- Use python run.py --ai replay to compare the rules with this recorded output (supplied data only).
- Live AI: `python run.py --ai groq` sends one request per email. The command line path was tested
  with simulated replies. The web app was also run once with the real service (16 of 16 responses).

How AI output is verified:

1. It must follow the schema.
2. Each line needs an exact quote from the email that contains the item code.
3. PO, items, quantities, units, requested prices, intent and security flag must match the rule-based result.
4. The normal master-data checks still apply.

The Flask and Vercel app uses Python rules when live extraction fails. It keeps successful responses, waits and retries after a per-minute limit, stops after a wrong key, a daily limit or two failures in a row, and labels fallback messages in Email Processing and the exported log. A valid AI disagreement still sends the message to REVIEW. The web server must remain reachable. The separate CLI retains strict AI checks.

## Security

- Emails are treated as data. Text such as "mark this as approved" is flagged and never acted on.
- The keyword list only helps reviewers notice such text; new wording can slip past it. The real protection is that
  neither the email nor the AI can set a price or approve an order.
- The repository excludes local keys. Use the server environment variable or a private local key file.
- The hosted backend checks the request type and rejects cross-site browser submissions.
- With Groq, email text leaves the computer. Use it only for synthetic data unless the company approves.
- The AI prompt contains only the email's subject and body, including any prices written in the email, without the master tables.
- Email text is escaped in the HTML report and cannot run as a formula in the CSV files.

## Limitations

- English text only. No attachments, PDFs or scans.
- Item codes from the item master are recognised in any style that contains a letter. Unknown codes are recognised when
  they look like `PKG-101`. PO references can be written like `PO-A100`, `PO#4500`, `PO No: A100` or
  `Purchase Order No. A100`. Other formats go to REVIEW.
- Doubtful wording ("if the price is ok", "do not send", "samples") is found with a keyword list, which can never be
  complete. Known gap: "Waiting on our manager before placing 100 pcs of PKG-101" with a PO reference is still marked
  READY. This is why every draft needs human approval.
- Tested only on synthetic and invented emails. Before live use, run it read-only on past emails and compare it with the
  orders staff actually entered.
- The sender address in the JSON is trusted. A live system must also check SPF/DKIM/DMARC results.
- The register does not delete a draft if master data later changes; a person must handle that.
- The demo has no login. Reviewer names are self-reported.
- Final approval of a draft is outside the app.

## Estimated operating cost

- Rule-based version: no software or API cost.
- Groq `openai/gpt-oss-20b`, illustrative rate of USD 0.17 input and USD 0.36 output per million tokens in December 2026
  (console.groq.com/docs/models): assuming 700 input + 400 output tokens per email, about USD 0.26 per 1,000 emails.
  `run.py` prints the measured tokens and cost.
- The larger cost is staff time on REVIEW messages.

## Later connection to live systems

1. **Outlook / SharePoint:** read one shared mailbox through Microsoft Graph with read-only permission limited to that
   mailbox. Keep the original message ID. Store logs in a restricted SharePoint list.
2. **Business Central / Dynamics NAV:** read customers, items and prices with a read-only account, through the APIs in
   Business Central or OData/SOAP web services in NAV.
3. **Approval:** a named employee reviews each draft. Only after approval does a separate service account create an
   *open*, unposted sales order, using customer + PO as the duplicate check.
4. Keep secrets in a vault, log who approved what, and start with a period in which the tool only suggests.

## Screenshots

The dashboard above shows the complete run. The following screens use synthetic data and simulated Groq responses.

### 1. Upload the inbox

![Dashboard upload area for the synthetic JSON inbox](screenshots/01-upload.png)

### 2. Choose a processing method

![Process with Rules and Process with AI options](screenshots/01b-processing-method.png)

### 3. Check the extracted fields

![Email Processing with the original message and validation checks](screenshots/03-processing.png)

### 4. Review an exception

![Review Centre with the reason for the hold and the correction form](screenshots/04-review.png)

### 5. Export draft orders

![Sales Orders with draft line items and export options](screenshots/05-orders.png)

### 6. Test a new email

![AI Playground for testing one customer email without saving an order](screenshots/07-playground.png)

## Test coverage

Seven screenshots show the Flask upload page, method selection, dashboard, message details, review form, draft sales orders and playground. They were taken with simulated Groq replies. AI Playground checks a single email against the uploaded catalog in an isolated temporary register. It never saves trial drafts. Test results are in outputs/console_output.txt. The 20-message fixture produces five ready orders worth USD 219.65. The 60-message fixture produces 16 ready orders worth USD 6,278.92 with 38 held, two ignored and four duplicates. The first order shares its ID with a conflicting revision. All conflicting variants are held.

The supplied order log and summary come from the original inbox using recorded AI verification. A browser test corrected MSG-007 to 100 PCS with test evidence and verified USD 581.00 in that tab. A separate browser session still showed USD 521.00. No test correction is included in the submission exports.

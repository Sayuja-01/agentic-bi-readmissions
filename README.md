# Readmission Exposure Analyst — Agentic BI

An AI agent that investigates CMS Hospital Readmissions Reduction Program (HRRP)
data like a healthcare strategy analyst: it plans its own sub-questions, writes
and runs its own SQL against a real database, self-corrects on errors,
synthesizes material findings, and drafts an executive memo — with every
reasoning step logged for inspection.

## Stack

Python · LangGraph · Claude API (Anthropic, `claude-sonnet-5`) · Amazon Athena · Amazon S3 · boto3

## Architecture

The agent is a five-stage LangGraph pipeline:

1. **Planner** — breaks the question into 4–6 sub-questions covering scope,
   ranking, structural correlates and contrast. It sees the database schema, so
   it only asks questions the data can answer.
2. **SQL generator** — writes one Athena (Trino SQL) query per sub-question.
3. **Executor** — runs each query on **Amazon Athena, which queries CSV files
   stored in S3**. There is no local database in the query path. If a query
   fails, the error goes back to the generator, which corrects it (up to 2 retries).
4. **Synthesizer** — reviews all results and keeps only business-material findings.
5. **Strategist** — drafts a short executive memo: situation, key findings,
   recommendation.

If any stage fails outright (for example an API failure), the graph stops and
reports where, rather than pushing broken data forward.

SQL and JSON self-correction happens as an inner retry loop inside the SQL and
JSON-producing nodes, not as separate LangGraph edges. The graph's edges model
node-to-node routing (including a fail-fast path to `END`); retrying a sub-step
inside one node is ordinary control flow.

Note: `src/main.py` still opens the legacy SQLite file `db/hospital_readmissions.db`
for backward compatibility of function signatures, but no query runs against it.

## Data setup

The data lives in one S3 bucket, with one folder per Athena table:

| S3 folder | Athena table | Contents |
|---|---|---|
| `hospitals/` | `hospitals` | CMS Hospital General Information (5,432 hospitals) |
| `readmissions/` | `readmission_measures` | CMS HRRP data, one row per hospital per condition |

Both tables are in one Athena database and join on `facility_id`. Athena
stores every column as text, so numeric columns are converted with
`TRY_CAST(... AS DOUBLE)` in every query; blank values become NULL instead of
failing. Athena writes query results to a separate results location in the
same bucket (`athena-results/`).

The two source CMS files originally stored `facility_id` differently
(zero-padded text vs. plain number); this was found and fixed during cleaning.

## Setup

1. Create a virtual environment and install dependencies:
   ```
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and fill in every value. `.env.example` shows
   the expected format.
   ```
   cp .env.example .env
   ```
   | Variable | Purpose |
   |---|---|
   | `ANTHROPIC_API_KEY` | Claude API key |
   | `AWS_ACCESS_KEY_ID` | AWS credentials for Athena and S3 |
   | `AWS_SECRET_ACCESS_KEY` | AWS credentials for Athena and S3 |
   | `ATHENA_DATABASE` | Athena database holding the two tables |
   | `ATHENA_OUTPUT_LOCATION` | S3 path where Athena writes query results |
   | `ATHENA_REGION` | AWS region of the Athena database |

   The AWS user needs permission to run Athena queries and to read the data
   and write query results in the S3 bucket. `.env` is gitignored; never commit it.

## How to run it

```
python -m src.main "Which hospitals are most exposed to readmission penalties, and what's driving it?"
```
With no argument, it uses a default seed question.

Each run writes:
- `logs/run_<timestamp>.json` — the full reasoning trace: every prompt sent,
  every response, every retry, every SQL query and its result.
- `outputs/memo_<timestamp>.md` — the final strategist memo.

## Engineering log

Real bugs found and fixed during development, in the order they were found:

1. **Star-rating row limit.** The star-rating correlation query sorted by the
   metric and applied a small `LIMIT`, so the truncated result hid the real
   pattern; fixed with category-based row limits (complete results for scope and
   correlates questions). A later bug meant the category was never passed to the
   SQL generator, so the rule had no effect until that was fixed too.
2. **Athena permissions.** The first Athena runs failed with `AccessDeniedException`
   on `athena:StartQueryExecution`, then with S3 access errors writing query
   results; fixed by granting the IAM user Athena query permissions and S3
   read/write access to the bucket.
3. **Text-typed columns.** Athena stores every column as text, producing errors
   like `Cannot apply operator: varchar < double` and `Cannot cast '' to DOUBLE`;
   fixed by requiring `TRY_CAST(... AS DOUBLE)`, which turns blank values into NULL.
4. **Thinking-token truncation.** Claude's thinking used the entire 900-token
   budget on a hard sub-question, so an empty SQL string was sent to Athena;
   fixed by raising the limit to 16,000 tokens and raising an error naming the
   stop reason whenever a response has no text.
5. **Hospitals vs. measures.** Counts of hospital-condition measures (one row per
   hospital per condition) were reported as counts of hospitals ("11,720
   hospitals" when there are 5,432); fixed with column-naming rules for SQL
   and unit-preserving rules for the synthesizer and strategist.
6. **Mixed-denominator percentage.** A `UNION ALL` put a hospital count under a
   measure-level column, producing "2,358 of 11,720 (about 20%)" — hospitals
   divided by measures; fixed with a rule never to divide counts of different
   units and to keep hospital- and measure-level counts as separate numbers.

## Known limitations

Memo wording is not yet fully polished. Two imprecisions still appear in some outputs:

- Hospital-level averages are sometimes described as individual hospital-condition
  results (for example, a range of hospital averages from 0.552 to 1.31, while
  the lowest individual measure is 0.47).
- Summary counts are occasionally imprecise (for example, "8 of the 10 highest
  ratios are HIP-KNEE" when all 10 are).

The underlying query results are correct in both cases; the imprecision is in
how the memo describes them. Because the model's output varies between runs,
memos should still be spot-checked against the trace in `logs/`.

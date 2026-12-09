# SFWC Instagram Metrics (local)

A small local app for collecting Instagram post and account metrics for Sustainable Fashion
Week Canada impact reporting. You import screenshots or CSV exports, or type values in.
You review every value against its source, then export typed spreadsheets for Google Sheets.

**Confidentiality.** Everything runs on this computer. Screenshots, the database and exports
stay in the `data\` folder. OCR uses a locally installed Tesseract; nothing is uploaded.
Streamlit usage statistics are switched off (`.streamlit\config.toml`), and the server listens
only on `127.0.0.1`. The only network access is the one-time `pip install` of packages.

## Setup (Windows PowerShell)

1. Install **Python 3.10 or newer** from python.org. During install, tick "Add python.exe to PATH".
2. Put this folder at a **short path**, for example `C:\SFWC\instagram-metrics`. Very long paths
   (over 260 characters) stop Pillow from loading on Windows.
3. Open PowerShell in the folder and run:

```bash
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

4. Start the app. It opens http://localhost:8501 in your browser:

```bash
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

Stop it with `Ctrl+C` in the PowerShell window.

### Installing Tesseract on Windows (optional, for OCR)

Without Tesseract you can still import screenshots, view them beside the form, type values,
and import CSVs. OCR only pre-fills suggestions.

- Install the Windows build maintained by UB Mannheim:
  https://github.com/UB-Mannheim/tesseract/wiki (default folder `C:\Program Files\Tesseract-OCR`).
  Or, if you use winget, run:

```bash
winget install --id UB-Mannheim.TesseractOCR
```

- The app looks for Tesseract on `PATH` and in the default install folders. If you installed it
  somewhere else, set `TESSERACT_CMD` to the full path of `tesseract.exe` before running `run.ps1`.
- The sidebar shows whether OCR is available. Restart the app after installing.

## Workflow

1. **Sidebar:** add the account (handle or a local ID) and create a **snapshot**. A snapshot is
   one round of collection. Give it a capture date/time only if you know it.
2. **Import**
   - *Screenshots:* choose "Post insights" or "Account snapshot". Choose whether the files are all
     the same post (for example several scrolls of one insights screen) or one post each. Originals
     are stored byte-for-byte under `data\sources\<sha256>.png`. Importing the same file again gives
     a warning and is skipped.
   - *CSV export:* Meta Business Suite content exports, this app's own CSVs, or any sheet with
     recognisable headers. Check the column mapping before importing. Rows become records marked
     **unreviewed**. Rows that already exist for the same account + post + snapshot are skipped and listed.
     Day/month order is taken from unambiguous dates in the same file (such as `10/30/2026`).
     Rows posted from other accounts (collaboration posts) are listed and can be skipped.
   - *Manual entry:* opens a blank review form.
3. **Review:** the screenshot is on the left; the editable form, with OCR suggestions and the raw OCR
   line each one came from, is on the right. Type values as Instagram shows them:

   | You type | Stored as |
   |---|---|
   | `5,029` | 5029 |
   | `1.6K` | 1600, marked **rounded**; `1.6K` is kept |
   | `1.2%` | 1.2 percent (shown as 1.2%) |
   | `0` | a real zero |
   | `--` | **unavailable** (null) |
   | `?` | **unreadable**: null, flagged for review |
   | (blank) | **not captured** (null), never 0 |

   Live checks show discrepancies. You must tick "I have compared every value…" before saving.

   **Filling gaps in a CSV record.** If the post already has a record in the same snapshot (for
   example from a Business Suite export), the form says so as soon as you enter the post URL. The
   app matches the URL shortcode against Meta's numeric Post ID, so the same post is never saved
   twice. Insights screenshots don't show the post's URL, so instead you can pick the post from
   **"Post already in snapshot"**, which lists each post's publication date, caption and views.
   Saving then **adds to that record** instead of creating a new one:
   - Blank metrics (for example Viewers, Interactions, view sources, follower %) are filled, and
     each value links to its screenshot.
   - Values already stored are **never overwritten**. A different screenshot value is flagged for
     review on that metric, and a matching one is noted as confirmed.
   - A table shows what will be filled, matched or flagged before you save. The checks use the
     combined values. Every addition is logged in the record's History.
   - The record stays "unreviewed" until you mark its CSV values as reviewed in Records.
   - Take the screenshots on the same day as the export. Lifetime figures grow, and the app warns
     when the capture dates differ.
4. **Records:** filter, open a record, and see every value with its source file and raw text. You can
   compare snapshots of the same post, make corrections (the original value is kept and each change
   is logged in History), and mark CSV imports as reviewed.
5. **Summary:** counts, review status, open issues, and totals across posts.
6. **Export:** an `.xlsx` workbook, a zip of CSVs, or single CSVs. You can also fill a copy of an
   existing tracker workbook.

## What the calculations do

- **Likes + comments + saves + shares** is calculated only when all four are recorded. It is compared
  with the reported **Interactions**, and any difference is shown. Example: the test fixture reports
  112, the items add to 108, so a difference of +4 is flagged. Instagram's total can include actions
  that are not itemized, such as reposts.
- **Home + Profile + Other** views are compared with **Views** when all three are recorded.
- Profile activity components and the follower/non-follower percentages (which should total 100%)
  are checked the same way.
- **Snapshot changes** are shown only when both snapshots are *lifetime*, or both cover the same
  *selected period*. Unknown or mismatched bases are reported as not comparable.
- Checks never change the stored values.
- The **Summary** totals use only the latest snapshot of each post with a lifetime basis, so repeated
  snapshots are never double-counted. Posts missing a value are excluded and counted in the notes.
  **Viewers and reach are never summed**: one person can see several posts.

## Exports

The workbook has these sheets:

- **Summary**
- **Content log**: one row per post, latest snapshot.
- **Post details**: one row per post per snapshot.
- **Account snapshots**
- **Metric values**: one row per value, with the displayed text, parsed value, rounded flag, status,
  source file, raw OCR/CSV text and original value.
- **Sources**: file name, SHA-256 and raw OCR text.
- **Edit history**
- **Legend**

In the workbook:

- Dates and date-times are real Excel dates. Counts are numbers. Percentages are real percentages
  (0.012 formatted as 1.2%).
- Rounded values are highlighted yellow, with the displayed value in a cell note. Unavailable cells are
  grey and unreadable cells are orange.
- Missing values are **blank cells**. The quality columns ("Not captured", "Unavailable (--)",
  "Rounded values", "Unreadable") say why each one is blank.

In CSVs, percentages are written as `1.2%`, which Google Sheets reads as a percentage. Blank still means
not recorded.

To use in Google Sheets: **File > Import > Upload** the `.xlsx`.

**Your tracker (`SFWC_Instagram_Metrics_Tracker.xlsx`).** I couldn't find this file on this computer,
so the export was not tailored to it. Instead, *Export > Fill an existing tracker* reads each sheet's
header row and matches headers to exported columns by name and common aliases (for example
"Date posted", "Reach", "Follower views"). It appends rows to a **copy** and reports which columns
were and weren't filled. Your original file is never changed. If you share the tracker, the aliases
can be tuned to its exact headers.

## Data rules (built in)

- Missing or unavailable values are stored as NULL, never 0. Genuine zeros are kept.
- The displayed value is stored beside the parsed number.
- `5.029` in a count is flagged as ambiguous rather than guessed.
- OCR never fills post title, URL, publication date or reporting period. Publication dates are never
  taken from artwork text. The import date is stored separately and is never used as the capture
  time or the reporting window.
- One record per account + post + snapshot. A later snapshot creates a new historical record.
- Platform names are kept distinct: "Viewers" and "Accounts reached" are separate metrics, and the
  CSV import maps Meta's "Reach" column to "Accounts reached".

## Limitations

- OCR accuracy depends on screenshot quality. Instagram's layout changes over time, and icons-only
  rows (heart/comment icons without labels) are not read. Every OCR value must be reviewed. Values
  with low OCR confidence, fuzzy label matches, or conflicts between screenshots are flagged.
- OCR is tuned for English labels. Other UI languages need the labels in `sfwc_metrics/metrics.py`
  extended.
- Instagram's "Top sources of views" can list sources other than Home, Profile and Other (for example
  Explore or Reels tab). Those aren't stored as separate fields, so the views-sources check may show
  a difference. The raw OCR text keeps them.
- Day/month order in CSV dates is never guessed: it comes from unambiguous dates in the same file,
  or from your choice. Pick the date format if the app reports an
  ambiguous date.
- The app is for one user on one computer. Back up the `data\` folder (it holds the database and
  the original screenshots) somewhere confidential.
- Official API collection is **not implemented**. See [docs/API_ASSESSMENT.md](docs/API_ASSESSMENT.md)
  for what the API offers and the setup it needs. Notably, it has no "Viewers" metric and no
  Home/Profile/Other view sources.

## Tests

```bash
.\.venv\Scripts\python.exe -m pytest -q
```

The tests cover:

- missing vs zero
- rounded values
- percentages
- duplicate records and repeat file imports
- multiple snapshots and when they are comparable
- the example-fixture discrepancy (108 vs 112, +4) and the view-sources total (5,029)
- OCR label extraction
- CSV import, including date-order detection and collaboration posts
- adding screenshot values to a CSV record without overwriting it
- typed XLSX/CSV export
- summary totals that avoid double counting
- corrections that keep the original value
- tracker filling

The "Consumed by Aja Barber book spotlight" record exists only as a clearly labelled test fixture in
`tests/conftest.py`. It is never written to the real database.

## Project layout

```
app.py                  Streamlit UI (Import, Review, Records, Summary, Export)
sfwc_metrics/metrics.py metric registry (platform names, OCR labels, CSV headers)
sfwc_metrics/parsing.py displayed value -> number/status/rounded
sfwc_metrics/db.py      SQLite schema, records, sources, edit history
sfwc_metrics/ocr.py     local Tesseract OCR + label extraction
sfwc_metrics/calc.py    discrepancy checks, snapshot comparisons
sfwc_metrics/csv_import.py  CSV mapping/import
sfwc_metrics/reports.py tables, XLSX/CSV export, tracker filling
data/                   (created at runtime; confidential; git-ignored)
```

Set `SFWC_DATA_DIR` to keep data somewhere other than `.\data`.

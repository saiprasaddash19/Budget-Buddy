# Budget Buddy

Snap or upload a receipt or bill, and the AI (Google Gemini) reads the date, vendor, total, tax, category and payment method. Everything lands in one sheet you can review, summarise by month, budget against, and export to CSV.

## Features

- **Buddy, the chatbot:** on every page. Give it photos or PDFs and it reads and saves them; ask about your money, budgeting or how the site works, or have it make changes. It asks before deleting anything
- **Home page for the month:** income, spending, bills still to pay, money left per day, and a forecast for the end of the month
- **Suggested budgets** worked out from your past spending
- **Repeating payments** are spotted and can be added as monthly bills
- Details that were hard to read are highlighted when you check a receipt
- Accounts, receipts, photos and budgets stored in MySQL
- Scan with the camera, upload photos or PDF bills, drag and drop, or add manually
- Notes and tags on receipts, and the single items on each bill
- Several currencies, added up with exchange rates you set
- Savings goals, with how much to put aside each month
- Shared household: family members see and add to the same receipts and bills
- Email reminders for monthly bills, and password reset by email
- "Needs review" flag for uncertain reads, "Possible duplicate" flag for repeats
- Review sheet with the receipt image beside editable fields
- Monthly bills (rent, electricity, subscriptions) with due dates, overdue warnings and one-step "Record payment"
- Search, filter and sort receipts
- Monthly summary by category, payment method and vendor, compared with the month before
- Monthly budgets per payment method and per category, with 80% / 100% alerts and reminders
- Trash with Undo: deleted receipts can be restored for 30 days
- Select several receipts to set their category or payment method, add a tag, or delete them
- Import receipts from a CSV file, with a preview and duplicates skipped
- Suggests shops you have used before and fills in their category and payment method
- Printable monthly report (print it or save it as PDF)
- Export to CSV, either everything or just the filtered receipts
- Light and dark mode
- Can be installed as an app on a phone or computer
- Change your name or password, or delete your account
- Batch script: turn a folder of receipt photos into a CSV

## Project layout

```
bill-to-receipt-organizer/
├── backend/              Python FastAPI server
│   ├── app/
│   │   ├── main.py       App setup, /api/extract, serves the frontend
│   │   ├── db.py         Database tables and connection
│   │   ├── auth.py       Accounts, sign-in limits and password reset
│   │   ├── account.py    Account settings and shared households
│   │   ├── mail.py       Sends email over SMTP
│   │   ├── reminders.py  Emails about monthly bills
│   │   ├── receipts.py   Receipts and budgets API
│   │   ├── bills.py      Monthly bills API
│   │   ├── goals.py      Savings goals API
│   │   ├── month.py      Income, forecast and budget suggestions
│   │   ├── money.py      Totals in several currencies
│   │   ├── gemini.py     Calls to Google Gemini
│   │   ├── assistant.py  Buddy, the chatbot
│   │   ├── tools.py      What Buddy can do with your data
│   │   ├── mcp_server.py Optional connection for other AI apps
│   │   └── extract.py    Reading a bill: prompt and output validation
│   ├── scripts/
│   │   ├── setup_db.py         Creates the MySQL database and app user
│   │   ├── seed.py             Loads the sample receipts into a demo account
│   │   ├── make_samples.py     Redraws the sample receipts with current dates
│   │   └── extract_folder.py   Folder of images -> CSV (version 1 mode)
│   ├── samples/          17 fictional receipts + samples.json
│   ├── tests/
│   ├── requirements.txt
│   └── .env.example
├── frontend/             Static site, no build step
│   ├── index.html
│   ├── css/styles.css
│   ├── js/app.js
│   ├── js/chat.js        Buddy, the chatbot
│   ├── sw.js             Lets the site be installed
│   ├── manifest.webmanifest
│   └── icons/
├── .mcp.json             Starts mcp_server.py for an AI app
└── README.md
```

## Setup (Windows, PowerShell)

You need Python 3.10 or newer, a running MySQL 8 or newer server, and a free Google Gemini key from https://aistudio.google.com/apikey (only for reading photos and for Buddy; everything else works without it).

```powershell
cd backend
python -m venv .venv
Set-ExecutionPolicy -Scope Process Bypass    # this window only; Windows blocks the next line by default
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m scripts.setup_db    # asks for your MySQL root password, creates the database and .env
python -m scripts.seed        # optional: sample receipts in a demo account
notepad .env                  # paste your GEMINI_API_KEY
```

On macOS / Linux use `source .venv/bin/activate`.

`setup_db` uses the root password once and does not save it. It creates the database `receipt_desk` and a MySQL user `receipt_app` that can only reach that database, and writes the connection to `.env` as `DATABASE_URL`. The app creates its tables on first start.

## Sample data

`python -m scripts.seed` creates the account `demo@example.com` with password `demo1234`, holding 20 receipts over four months, a monthly income, five monthly bills, two savings goals and some budgets. The receipts include a duplicate, a blurry photo and a cropped bill, so every status shows up. Running it again resets that account only. Don't load it on a public server, because the password is known.

The images in `backend/samples/` can also be uploaded in the app to try the photo reading. To move their dates up to the current month:

```powershell
pip install -r requirements-dev.txt
python -m scripts.make_samples
python -m scripts.seed
```

## Buddy, the chatbot

Click "Ask Buddy" at the bottom right. Add photos or PDFs (up to 10 at a time, 5 MB each) or type a question. It needs a Google Gemini key in `backend/.env`:

```
GEMINI_API_KEY=your-key-here
```

A first key needs no restart. After replacing one, restart the server.

Google limits how much a free key can do per minute and per day, and everyone on the site shares that limit. Free models are sometimes too busy; the app then tries the next one in `GEMINI_MODEL`, so an answer can take up to a minute. Each person can send 40 messages in 15 minutes, set by `MESSAGE_LIMIT` in `assistant.py`. Buddy only sees what the signed-in person can see, and the app asks before it deletes something or changes more than 5 receipts at once.

## Other AI apps (optional)

AI apps on your computer that support MCP can also work with your receipts through `.mcp.json`.

**From a project folder.** No API key is needed, because the AI reads the photos itself. Set the account to use in `backend/.env`:

```
MCP_USER=you@example.com
```

Then open the project folder in the AI app, approve the `budget-buddy` server when asked, and say for example "Scan every bill in C:\Users\me\Pictures\bills into Budget Buddy". MySQL has to be running; the website does not. On macOS or Linux, change the command in `.mcp.json` to `backend/.venv/bin/python`.

**From a desktop app.** Add this to its MCP settings, with your own path, and restart it:

```json
{
  "mcpServers": {
    "budget-buddy": {
      "command": "C:\\path\\to\\bill-to-receipt-organizer\\backend\\.venv\\Scripts\\python.exe",
      "args": ["-m", "app.mcp_server"],
      "env": { "PYTHONPATH": "C:\\path\\to\\bill-to-receipt-organizer\\backend" }
    }
  }
}
```

There, describe the bill or attach its photo. The photo itself is only stored with the receipt when you give the AI the file's path.

Anyone who can use your computer account can reach the data this way without the website's password.

## Several currencies

Totals, budgets, bills and goals are in your own currency, set on the account page. Give a rate there for every other currency on your receipts. Receipts without a rate are left out of the totals, and the page says how much was left out. Rates are not looked up online.

## Install it as an app

Open the account page and choose Install, or use the browser's own menu. Browsers only offer this on `localhost` or over HTTPS, so a phone needs an HTTPS address. It opens without a connection but shows no receipts then, because they are never stored on the device.

## Importing a CSV file

The first row must hold column headings. Amount (or Total) is required, plus Date or Vendor. Also recognised: Tax/GST, Currency, Category, Payment/Paid by, Tags and Note. Files exported from the app can be imported as they are. Dates such as 05/04/2026 are read as day first, unless another row in the file can only be month first.

## Email (optional)

Password reset and bill reminders need a mail account. In `backend/.env`, fill in the `SMTP_` settings shown in `.env.example`. With Gmail, turn on 2-Step Verification and create an app password at https://myaccount.google.com/apppasswords; your normal password will not work. Then restart the server and test:

```powershell
.venv\Scripts\python -m app.mail you@example.com
```

Until then no email is sent. Password reset links are printed in the server window instead, which is fine on your own computer. Reminders are sent from 8 in the morning while the server is running, to people who turned them on in their account page (the button with their name).

## Before putting it online

- Remove the demo account and set up email, so reset links are not written to the log.
- Serve it over HTTPS, set `PUBLIC_URL`, and run without `--reload`.
- Behind a proxy or tunnel, start uvicorn with `--proxy-headers`, or every visitor shares one sign-in limit.

## Run the web app

From the `backend` folder (this works without activating the virtual environment):

```powershell
.venv\Scripts\python -m uvicorn app.main:app --reload
```

The site is only available while this command is running, so keep the window open.

Open http://localhost:8000. The camera works on `localhost`; to use it from your phone you need HTTPS (for example a tunnel such as ngrok or Cloudflare Tunnel).

## Run the folder script

```powershell
python -m scripts.extract_folder C:\path\to\receipt-photos receipts.csv
```

## Run the tests

```powershell
pip install -r requirements-dev.txt
python -m pytest
```

Tests use a temporary SQLite file. Set `TEST_DATABASE_URL` to run them against a MySQL test database.

## Privacy

Accounts, receipts and photos are stored in your own MySQL database. Passwords are saved only as argon2 hashes. A photo being read is also sent, through your backend, to Google Gemini, and so are your messages to Buddy with the receipts, income, bills, budgets and goals it looks up to answer. With a free key, Google may use what it is sent to improve its products; with a paid key it doesn't (see https://ai.google.dev/gemini-api/terms). The chat and its files stay in your database until you start a new chat. Back up the `receipt_desk` database regularly (for example with `mysqldump`).

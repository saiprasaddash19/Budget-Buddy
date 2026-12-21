# Budget Buddy

Snap or upload a receipt or bill, and the AI (Google Gemini) reads the date, vendor, total, tax, category and payment method. Everything lands in one sheet you can review, summarise by month, budget against, and export to CSV.

## Features

- **Buddy, the chatbot:** on every page. Give it photos or PDFs and it reads and saves them; ask about your money, budgeting or how the site works, or have it make changes. It asks before deleting anything
- **Home page for the month:** income, spending, bills still to pay, money left per day, and a forecast for the end of the month
- **Suggested budgets** worked out from your past spending
- **Repeating payments** are spotted and can be added as monthly bills
- Details that were hard to read are highlighted when you check a receipt
- Accounts, receipts, photos and budgets stored in Supabase (Postgres)
- Scan with the camera, upload photos or PDF bills, drag and drop, or add manually
- Notes and tags on receipts, and the single items on each bill
- Several currencies, added up with exchange rates you set
- **Year plan:** a short quiz after signing in learns how you handle money and when you go on vacation, then sets a budget for each of 12 months, bigger for vacations and smaller for the rest. Buddy adapts to your answers too
- **A quiz that adapts to you:** a small machine learning model picks each question from your earlier answers, can ask about your own shops, goals and income, and works out what kind of spender you are. It also looks at your real spending, and learns from everyone’s answers together
- **Made for your life:** students are asked about pocket money and semester breaks, retired people about their pension, and so on, with ideas to save for and questions for Buddy that fit
- **Can I buy it?** Fill in your salary and the price of a car or anything else, and see what to save each month, whether that is realistic and how long it takes
- **Goals and dreams** of every kind: something for the home like a recliner sofa, travel, money set aside, a business of your own, learning, family events or health. Ideas to start from fit your kind of life, the sort of goal is guessed as you type, and "Plan with Buddy" asks the chatbot how to get there
- Shared household: family members see and add to the same receipts and bills
- Email reminders for monthly bills, and password reset by email
- "Needs review" flag for uncertain reads, "Possible duplicate" flag for repeats
- Review sheet with the receipt image beside editable fields
- Monthly bills (rent, electricity, subscriptions) with due dates, overdue warnings and one-step "Record payment"
- Search, filter and sort receipts
- Monthly summary by category, payment method and vendor, compared with the month before, with a calendar of what you spent each day
- **Split a bill** with others: only your own share counts in your budgets, and the home page shows who still owes you
- **Warranty and return dates** on receipts, with a reminder on the home page 30 days before they end
- **What stands out:** price rises, unusually large purchases and spending that differs from earlier months
- **Download everything** as one ZIP file: a spreadsheet, all photos, and your budgets, bills, goals and income
- First steps on the home page for new accounts
- Monthly budgets per payment method and per category, with 80% / 100% alerts and reminders. Going over takes the difference off the next month (at most 30% of the limit), in the year plan too; a switch on the Budgets page turns this off
- Trash with Undo: deleted receipts can be restored for 30 days
- Select several receipts to set their category or payment method, add a tag, or delete them
- Import receipts from a CSV file, with a preview and duplicates skipped
- Suggests shops you have used before and fills in their category and payment method
- Printable monthly report (print it or save it as PDF)
- Export to CSV, either everything or just the filtered receipts
- Light and dark mode for the whole site, background included, with a switch on every page
- A moving background of coins and receipts that leans towards the pointer, and stands still when the device asks for less motion
- A landing page around the sign-in form that explains every feature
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
│   │   ├── hosting.py    What is different on Vercel
│   │   ├── auth.py       Accounts, sign-in limits and password reset
│   │   ├── account.py    Account settings and shared households
│   │   ├── mail.py       Sends email over SMTP
│   │   ├── reminders.py  Emails about monthly bills
│   │   ├── receipts.py   Receipts and budgets API
│   │   ├── bills.py      Monthly bills API
│   │   ├── goals.py      Goals API, and the sort of goal a name suggests
│   │   ├── month.py      Income, forecast, budget suggestions and what stands out
│   │   ├── year.py       Quiz, year plan and "Can I buy it?"
│   │   ├── persona.py    Machine learning model behind the quiz
│   │   ├── backup.py     Everything as one ZIP file
│   │   ├── money.py      Totals in several currencies
│   │   ├── gemini.py     Calls to Google Gemini
│   │   ├── assistant.py  Buddy, the chatbot
│   │   ├── tools.py      What Buddy can do with your data
│   │   ├── mcp_server.py Optional connection for other AI apps
│   │   └── extract.py    Reading a bill: prompt and output validation
│   ├── scripts/
│   │   ├── setup_db.py         Connects the app to your Supabase database
│   │   ├── setup_mail.py       Lets the site send email from a Gmail address
│   │   ├── seed.py             Loads the sample receipts into a demo account
│   │   ├── make_samples.py     Redraws the sample receipts with current dates
│   │   ├── train_persona.py    Tests the quiz model and teaches it from the answers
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
│   ├── js/year.js        Quiz and year plan
│   ├── js/goals.js       Goals and dreams
│   ├── sw.js             Lets the site be installed
│   ├── manifest.webmanifest
│   └── icons/
├── .mcp.json             Starts mcp_server.py for AI apps
├── vercel.json           Settings for Vercel, with pyproject.toml
├── pyproject.toml
└── README.md
```

## Setup (Windows, PowerShell)

You need Python 3.10 or newer, a free [Supabase](https://supabase.com) project for the database, and a free Google Gemini key from https://aistudio.google.com/apikey (only for reading photos and for Buddy; everything else works without it).

```powershell
cd backend
python -m venv .venv
Set-ExecutionPolicy -Scope Process Bypass    # this window only; Windows blocks the next line by default
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m scripts.setup_db    # asks for your Supabase connection string and writes .env
python -m scripts.seed        # optional: sample receipts in a demo account
notepad .env                  # paste your GEMINI_API_KEY
```

On macOS / Linux use `source .venv/bin/activate`.

In Supabase, create a project (the Mumbai region is nearest to India) and keep its database password. Then click **Connect** and copy the **Transaction pooler** string; that is what `setup_db` asks for. The tables are created for you and closed to Supabase's own public API.

If you used an older version with MySQL, `setup_db` also copies your accounts and receipts to Supabase. It needs `pip install pymysql cryptography` for that, leaves MySQL as it is, and skips the demo account.

## Sample data

`python -m scripts.seed` creates the account `demo@example.com` with password `demo1234`, holding 20 receipts over four months, a monthly income, five monthly bills, two savings goals, a year plan and some budgets. The receipts include a duplicate, a blurry photo and a cropped bill, so every status shows up. Running it again resets that account only. Don't load it on a public server, because the password is known.

The images in `backend/samples/` can also be uploaded in the app to try the photo reading. To move their dates up to the current month:

```powershell
pip install -r requirements-dev.txt
python -m scripts.make_samples
python -m scripts.seed
```

## Buddy, the chatbot

Click "Ask Buddy" at the bottom right. Add photos or PDFs (up to 10 at a time, 3 MB each) or type a question. It needs a Google Gemini key in `backend/.env`:

```
GEMINI_API_KEY=your-key-here
```

A first key needs no restart. After replacing one, restart the server.

Google limits how much a free key can do per minute and per day, and everyone on the site shares that limit. Free models are sometimes too busy; the app then tries the next one in `GEMINI_MODEL`, so an answer can take up to a minute. Each person can send 40 messages in 15 minutes, set by `MESSAGE_LIMIT` in `assistant.py`. Buddy only sees what the signed-in person can see, and the app asks before it deletes something or changes more than 5 receipts at once.

## The model behind the quiz

`backend/app/persona.py` sees everyone as a mix of three kinds of spender. Each answer, and what the receipts show, changes the percentages with Bayes' rule. The next question is the one expected to tell the most, and the quiz asks 3 to 6 of them, stopping once the model is 85% sure.

It starts from estimates written by hand, not from research data. Once 20 people have taken the quiz, it learns better ones from all answers together, at most once a day, and stores only the totals. To test it on made-up people and teach it right away, run this in `backend/`:

```powershell
.venv\Scripts\python -m scripts.train_persona
```

## Other AI apps (optional)

AI apps on your computer that support MCP can also work with your receipts. No Gemini key is needed for that, because the app reads the photos itself. Set the account to use in `backend/.env`:

```
MCP_USER=you@example.com
```

Apps that read `.mcp.json` from a project folder find the `budget-buddy` server there. On macOS or Linux, change its command to `backend/.venv/bin/python`. For other apps, add this to their MCP settings, with your own path:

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

Then say for example "Scan every bill in C:\Users\me\Pictures\bills into Budget Buddy". The website does not have to be running. A photo is only stored with its receipt when you give the app the file's path.

Anyone who can use your computer account can reach the data this way without the website's password.

## Several currencies

Totals, budgets, bills and goals are in your own currency, set on the account page. Give a rate there for every other currency on your receipts. Receipts without a rate are left out of the totals, and the page says how much was left out. Rates are not looked up online.

## Install it as an app

Open the account page and choose Install, or use the browser's own menu. Browsers only offer this on `localhost` or over HTTPS, so a phone needs an HTTPS address. It opens without a connection but shows no receipts then, because they are never stored on the device.

## Importing a CSV file

The first row must hold column headings. Amount (or Total) is required, plus Date or Vendor. Also recognised: Tax/GST, Currency, Category, Payment/Paid by, Tags and Note. Files exported from the app can be imported as they are. Dates such as 05/04/2026 are read as day first, unless another row in the file can only be month first.

## Email (optional)

Password reset and bill reminders need a mail account to send from. With Gmail, turn on 2-Step Verification, create an app password at https://myaccount.google.com/apppasswords, and run this in `backend/`:

```powershell
.venv\Scripts\python -m scripts.setup_mail
```

It sends a test email and saves `SMTP_USER` and `SMTP_PASSWORD` in `backend/.env`. Then restart the server. People who get these emails see the address they come from, so you may want a separate Gmail account for the site. For another provider, fill in the `SMTP_` settings in `.env` yourself.

Until then no email is sent. Password reset links are printed in the server window instead, which is fine on your own computer. Reminders are sent from 8 in the morning while the server is running, to people who turned them on in their account page (the button with their name).

## Put it online with Vercel

You need three free accounts: GitHub (with this repository), [Supabase](https://supabase.com) for the database, and [Vercel](https://vercel.com) for the website.

1. **Database.** Set up Supabase as described under Setup. `DATABASE_URL` in `backend/.env` is then the address you need below.
2. **Website.** At https://vercel.com/new, sign in with GitHub and import this repository. Leave the root directory and all build settings as they are.
3. Open **Environment Variables** and add these before you deploy:

   | Name | Value |
   | --- | --- |
   | `DATABASE_URL` | the same value as in `backend/.env` |
   | `GEMINI_API_KEY` | your Gemini key |
   | `CRON_SECRET` | any long random text; only needed for reminder emails |

4. Press **Deploy**. The tables are created when the site is first used. After that, every push to GitHub updates the site.

If the site says that the database is not available, check `DATABASE_URL` and redeploy; the reason is in the project's logs on Vercel.

Good to know:

- The site on your own computer and the one online use the same database, so they show the same accounts and receipts.
- Supabase's free plan holds 500 MB, which is mostly photos, and pauses a project that is hardly used for a week. It emails you first, and you can wake it up in its dashboard.
- Don't load the sample data, because everyone can read the demo password.
- Passwords can only be reset once email is set up: add `SMTP_USER` and `SMTP_PASSWORD` from `backend/.env` as environment variables too, and redeploy. Until then the reset link only appears in the logs on Vercel.
- Bill reminders go out once a day, at about 8:30 in the morning in India. Days and months follow Indian time; set `TIME_ZONE` to change that, for example `UTC0`.
- If you close the page while Buddy is working, the rest of that answer may be lost.
- Everyone shares your Gemini key and its free limit. A bill or message counts towards it no matter who sends it.
- Vercel's free plan is for personal, non-commercial sites.
- If your database is not in Mumbai, change `regions` in `vercel.json` to the nearest one.

## Before putting it online elsewhere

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

Tests use a temporary SQLite file. Set `TEST_DATABASE_URL` to run them against a Postgres test database.

## Privacy

Accounts, receipts and photos are stored in your Supabase database. Passwords are saved only as argon2 hashes. A photo being read is also sent, through your backend, to Google Gemini, and so are your messages to Buddy with the receipts, income, bills, budgets and goals it looks up to answer. With a free key, Google may use what it is sent to improve its products; with a paid key it doesn't (see https://ai.google.dev/gemini-api/terms). The chat and its files stay in your database until you start a new chat. Download a backup from the account page now and then.

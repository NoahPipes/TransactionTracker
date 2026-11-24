# TransactionTracker (Reimburse Bot)

> **Quick checklist:** see [SETUP.md](SETUP.md).

Watches your credit cards through Plaid. When a purchase **posts**, it sends you a Telegram message with buttons:

```
💳 $42.18 at Shell
Nov 18 · Discover it ••1234
Looks like: ⛽ Gas

Ask Mom & Dad to reimburse?
[ ⛽ Gas ] [ 🍔 Food ] [ 📦 Other ]
[ ❌ Not reimbursable ]
```

Tapping Gas, Food or Other adds a row (Date | Description | Category | Amount | Card) to your Excel file on OneDrive.
Use **Other** for anything else your parents agree to cover; the merchant name goes in the Description column.

Tapping ❌ keeps it off the reimbursement sheet and gives you a "↩️ Change" button in case you mis-tapped.
After 15 minutes the purchase is saved to a **Not Reimbursed** log (see below), and the button goes away.

The bot skips refunds, card payments and transfers on its own. It also waits until a charge has
**posted**, not while it's pending, because restaurant tips and gas-pump holds change the amount.
That means a message usually arrives 1–3 days after the purchase.

Telegram commands: `/total` (this month's total), `/pending` (re-send unanswered purchases), `/sync` (check now), `/sheet` (send you the file).

---

## Setup (about 30 minutes)

### 1. Put it on the Pi
```bash
git clone https://github.com/NoahPipes/TransactionTracker.git ~/TransactionTracker
cd ~/TransactionTracker
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && chmod 600 .env
nano .env        # you'll fill this in over the next steps
```

### 2. Telegram bot
1. In Telegram, message **@BotFather**, send `/newbot`, and pick a name. Copy the token into `TELEGRAM_BOT_TOKEN`.
2. Open your new bot and tap **Start**.
3. Run `python get_chat_id.py` and paste the number it prints into `TELEGRAM_CHAT_ID`.
   The bot only answers this chat, so nobody else can use it.

### 3. Plaid
1. Sign up at **dashboard.plaid.com**. New US accounts get the free **Trial plan**, which covers real bank data for up to 10 banks.
2. Go to **Developers → Keys** and copy the client ID and the **Sandbox** secret into `.env`. Leave `PLAID_ENV=sandbox` for now.
3. In **Link → Customization**, pick a use case. Plaid requires one before Link works with real banks; "personal finance management" fits.

### 4. Link a test card (sandbox)
On the Pi, run `python link.py`. On your laptop, run:
```bash
ssh -L 8080:localhost:8080 noahpipes@<pi-address>
```
Then open **http://localhost:8080**, click **Link a credit card**, pick any bank, and log in with `user_good` / `pass_good`.
(The SSH tunnel keeps the page private, and banks' login pop-ups need `localhost`.)

### 5. Microsoft / OneDrive
1. Go to **portal.azure.com**, then **App registrations → New registration**.
   - Supported account types: **Accounts in any organizational directory and personal Microsoft accounts**
   - Redirect URI: platform **Public client/native (mobile & desktop)**, URI `https://login.microsoftonline.com/common/oauth2/nativeclient`
2. In the app, open **Authentication** and turn on **Allow public client flows**.
3. Open **API permissions → Add → Microsoft Graph → Delegated** and add `Files.ReadWrite`.
4. Copy the **Application (client) ID** into `MS_CLIENT_ID`. Set `ONEDRIVE_PATH` to where your sheet lives, for example `Documents/Parents Reimbursement.xlsx`.
5. Run `python onedrive_login.py`. It shows a code; enter it at microsoft.com/devicelogin on your phone.

> **If Azure won't let you register an app:** this can happen with personal Outlook accounts, and Mizzou may block apps on school accounts. Set `EXCEL_MODE=local` instead.
> The sheet then lives on the Pi, and `/sheet` in Telegram sends it to you so you can forward it to your parents.

### 6. Match your sheet's columns
`EXCEL_COLUMNS` says what goes in columns A, B, C, and so on. Available keys are `date, merchant, category, amount, card, note`; use `-` to leave a column blank.
Example: if your sheet is `Date | Where | Amount | Type`, use `date,merchant,amount,category`.
New rows go below the last filled row and copy that row's formatting. If your data is an Excel Table, the table grows to include them.

### 7. Test it, then run it for real
```bash
python run.py          # sandbox: you should get a few test purchases in Telegram
```
After that works, switch to your real cards:
1. In `.env`, set `PLAID_ENV=production` and paste the **Production** secret from the Plaid dashboard.
2. Run `rm data.sqlite3` to forget the sandbox test bank.
3. Run `python link.py` again and link both real cards.
4. Install it as a service so it starts on boot:
```bash
sudo cp reimburse.service /etc/systemd/system/
sudo systemctl enable --now reimburse
journalctl -u reimburse -f     # watch the logs
```
On its first real sync, it only asks about the last 7 days (`INITIAL_LOOKBACK_DAYS`).

---

## Good to know
- **Keep the sheet simple.** The bot rewrites the .xlsx file, so formulas, formatting and tables survive, but charts, images and pivot tables may be dropped.
  Keep totals **above** the list or in a side column, not in a "Total" row at the bottom, because new rows are added after the last filled row.
- **If the file is open somewhere:** the bot doesn't save over changes it hasn't seen. It waits and retries every 5 minutes, and tells you once in Telegram.
- **Bank login expired:** the bot messages you. Run `link.py` and click **Re-connect** next to that bank.
- Secrets live in `.env`, `data.sqlite3` (Plaid tokens) and `ms_token_cache.json` on the Pi. Don't commit them anywhere.
- To ask only about likely gas and food purchases instead of everything, set `ASK_MODE=likely`.
  Keep `ASK_MODE=all` if you want to use **Other**, since purchases that don't look like gas or food are otherwise never asked about.

## The Not Reimbursed log
Purchases you tap ❌ on are saved for your own records, with Date | Description | Amount | Card (`NO_COLUMNS` changes that).
**By default this is a second sheet (tab) called "Not Reimbursed" inside the same Excel file, so your parents will see it if you send them the whole file.**
To keep it private, put it in its own file instead by setting `NO_LOG_PATH` in `.env`, for example `NO_LOG_PATH=Documents/My Not Reimbursed.xlsx`
(a path in your OneDrive, or a path on the Pi if `EXCEL_MODE=local`). The file is created the first time it's needed.
Set `LOG_NOT_REIMBURSED=no` to turn the log off. Purchases you rejected before this feature existed aren't added to it.

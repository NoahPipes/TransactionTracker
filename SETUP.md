# Raspberry Pi setup checklist

Short version of the steps. The README has the details for each one.

## 0. Before you start
- [ ] Pi is on Wi-Fi and you can SSH into it
- [ ] Tailscale is installed on the Pi **and** on your laptop/phone, all signed into the same account
  - Pi: `curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up && sudo systemctl enable tailscaled`
  - Windows: install from tailscale.com/download and log in from the tray icon
  - Check: `tailscale status` lists the Pi, then `ssh noahpipes@<pi-tailscale-ip>`

## 1. Get the code onto the Pi
```bash
git clone https://github.com/NoahPipes/TransactionTracker.git ~/TransactionTracker
cd ~/TransactionTracker
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env && chmod 600 .env
```

## 2. Telegram
- [ ] Message @BotFather, send `/newbot`, and paste the token into `TELEGRAM_BOT_TOKEN`
- [ ] Open your bot and tap **Start**
- [ ] Run `python get_chat_id.py` and paste the result into `TELEGRAM_CHAT_ID`

## 3. Plaid (sandbox first)
- [ ] Sign up at dashboard.plaid.com (free Trial plan)
- [ ] Paste the client ID and **Sandbox** secret into `.env`, and keep `PLAID_ENV=sandbox`
- [ ] Dashboard: **Link → Customization**, pick a use case
- [ ] On the Pi, run `python link.py`. On your laptop, run `ssh -L 8080:localhost:8080 noahpipes@<pi-tailscale-ip>`
- [ ] Open http://localhost:8080, link a test bank, and log in with `user_good` / `pass_good`

## 4. OneDrive spreadsheet
- [ ] At portal.azure.com, go to **App registrations → New**, choose "any org directory + personal Microsoft accounts", and add the public-client redirect URI
- [ ] Authentication: turn on **Allow public client flows**
- [ ] API permissions: add Microsoft Graph → Delegated → `Files.ReadWrite`
- [ ] Paste the client ID into `MS_CLIENT_ID`, and set `ONEDRIVE_PATH` and `EXCEL_COLUMNS` to match your sheet
- [ ] Run `python onedrive_login.py` and enter the code at microsoft.com/devicelogin
- [ ] *If Azure won't let you register an app:* set `EXCEL_MODE=local` and use `/sheet` in Telegram to get the file

## 5. Test
- [ ] Run `python run.py`. Test purchases should arrive in Telegram; tap Gas or Food and check that a row appears in the sheet

## 6. Go live
- [ ] In `.env`, set `PLAID_ENV=production` and paste the **Production** secret
- [ ] Run `rm data.sqlite3` (this forgets the sandbox bank)
- [ ] Run `python link.py` again and link **both real cards**

## 7. Run it forever
```bash
# (reimburse.service assumes user noahpipes and ~/TransactionTracker — edit it if yours differ)
sudo cp reimburse.service /etc/systemd/system/
sudo systemctl enable --now reimburse
journalctl -u reimburse -f
```

## 8. Back up
- [ ] Copy `.env`, `data.sqlite3` and `ms_token_cache.json` somewhere safe (not GitHub). An SD card can die after a power cut.

## Day-to-day
- Telegram: `/total`, `/pending`, `/sync`, `/sheet`
- Bank asks you to log in again: run `python link.py` and click **Re-connect**
- Update the code on the Pi:
  ```bash
  cd ~/TransactionTracker
  git pull
  sudo systemctl restart reimburse
  journalctl -u reimburse -n 20      # should end with the bot running, no errors
  ```
  Your `.env`, database and logins aren't touched by this, and an older `data.sqlite3` upgrades itself.
- Tapped ❌ by mistake? Press **↩️ Change** within 15 minutes. After that it's in the Not Reimbursed log, so edit it there.
- Want the Not Reimbursed log kept out of the file your parents get? Set `NO_LOG_PATH` in `.env` (see README), then restart.

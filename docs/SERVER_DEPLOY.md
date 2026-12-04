# TaiBot server deploy: venv + systemd

Commands for Ubuntu/Debian server. Project directory used below: `/opt/taibot`.

## 1. Install system packages

```bash
sudo apt update
sudo apt install -y git python3 python3-venv python3-pip openssh-client
```

## 2. Add SSH key for private GitHub repository

Create key on the server:

```bash
ssh-keygen -t ed25519 -C "taibot-server" -f ~/.ssh/taibot_github
```

Print public key:

```bash
cat ~/.ssh/taibot_github.pub
```

Add this public key in GitHub:

```text
Repository -> Settings -> Deploy keys -> Add deploy key
```

For read-only deploy do not enable `Allow write access`.

Create SSH config:

```bash
cat > ~/.ssh/config <<'EOF'
Host github-taibot
    HostName github.com
    User git
    IdentityFile ~/.ssh/taibot_github
    IdentitiesOnly yes
EOF

chmod 600 ~/.ssh/config
```

Test GitHub SSH auth:

```bash
ssh -T github-taibot
```

It is OK if GitHub says that shell access is not provided. The important part is successful authentication.

## 3. Clone project

```bash
sudo mkdir -p /opt/taibot
sudo chown -R $USER:$USER /opt/taibot

git clone git@github-taibot:stryyxTG/taibot.git /opt/taibot
cd /opt/taibot
```

If the project is already cloned:

```bash
cd /opt/taibot
git pull --ff-only
```

## 4. Create Python virtual environment

```bash
cd /opt/taibot
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 5. Create config.local.json

`config.local.json` is not stored in GitHub. Create it manually on the server:

```bash
nano /opt/taibot/config.local.json
```

Minimal example:

```json
{
  "BOT_TOKEN": "PASTE_BOT_TOKEN_HERE",
  "ADMIN_IDS": [123456789],
  "API_ID": 123456,
  "API_HASH": "PASTE_API_HASH_HERE",
  "CRYPTOPAY_TOKEN": "",
  "XROCKET_TOKEN": "",
  "XROCKET_ASSET": "USDT",
  "XROCKET_API_BASE": "https://pay.api.xrocket.exchange",
  "XROCKET_LEGACY_TOKEN": "",
  "LOG_CHANNEL_ID": 0,
  "RESELL_UPLOAD_NOTIFY_CHAT_ID": 0,
  "WITHDRAW_NOTIFY_CHAT_ID": 0,
  "RESELL_2FA_PASSWORD": "-",
  "RESELL_REAUTH_METHOD": "code"
}
```

Set strict permissions:

```bash
chmod 600 /opt/taibot/config.local.json
```

## 6. Test manual launch

```bash
cd /opt/taibot
. .venv/bin/activate
python bot.py
```

If bot starts correctly, stop it with `Ctrl+C` and continue with systemd.

## 7. Create systemd service

```bash
sudo tee /etc/systemd/system/taibot.service > /dev/null <<'EOF'
[Unit]
Description=TaiBot Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/taibot
ExecStart=/opt/taibot/.venv/bin/python /opt/taibot/bot.py
Restart=always
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
EOF
```

Enable and start service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable taibot
sudo systemctl start taibot
```

## 8. Service control commands

Status:

```bash
sudo systemctl status taibot
```

Start:

```bash
sudo systemctl start taibot
```

Stop:

```bash
sudo systemctl stop taibot
```

Restart:

```bash
sudo systemctl restart taibot
```

Live systemd logs:

```bash
sudo journalctl -u taibot -f
```

Last 200 systemd log lines:

```bash
sudo journalctl -u taibot -n 200 --no-pager
```

Project log files:

```bash
ls -lah /opt/taibot/logs
```

## 9. Deploy updates

```bash
cd /opt/taibot
sudo systemctl stop taibot

git pull --ff-only
. .venv/bin/activate
pip install -r requirements.txt
python -m py_compile bot.py shopbot/app.py shopbot/config.py shopbot/db.py
python tools/check_question_mojibake.py

sudo systemctl start taibot
sudo systemctl status taibot
```

Quick restart without code update:

```bash
sudo systemctl restart taibot
```

## 10. If GitHub pull fails

Test SSH key:

```bash
ssh -T github-taibot
```

Check remote:

```bash
cd /opt/taibot
git remote -v
```

Remote should be:

```bash
git@github-taibot:stryyxTG/taibot.git
```

Fix remote if needed:

```bash
cd /opt/taibot
git remote set-url origin git@github-taibot:stryyxTG/taibot.git
```

## 11. If service does not start

Check service logs:

```bash
sudo journalctl -u taibot -n 200 --no-pager
```

Check config without printing tokens:

```bash
cd /opt/taibot
. .venv/bin/activate
python - <<'PY'
from shopbot.config import load_settings
s = load_settings()
print('admins:', len(s.admin_ids))
print('bot token:', bool(s.bot_token))
print('api:', bool(s.api_id), bool(s.api_hash))
print('cryptopay:', bool(s.cryptopay_token))
print('xrocket:', bool(s.xrocket_token), s.xrocket_api_base)
PY
```

Check Python syntax:

```bash
cd /opt/taibot
. .venv/bin/activate
python -m py_compile bot.py shopbot/app.py shopbot/config.py shopbot/db.py
```

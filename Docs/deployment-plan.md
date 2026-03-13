# Deployment Plan — AI Trade Beta
### Cloud launch on DigitalOcean

---

## Before you start — what you need

Go through this checklist before touching anything else.

### API Keys (have all of these ready before starting)
| Key | Where to get it | Cost |
|-----|----------------|------|
| Alpaca API Key + Secret | alpaca.markets → Paper Trading | ✅ Free |
| Anthropic API Key | console.anthropic.com | 💳 Pay-as-you-go |
| NewsAPI Key | newsapi.org | ✅ Free (100 req/day) |
| Telegram Bot Token | @BotFather on Telegram | ✅ Free |
| Telegram Chat ID | Message your bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in your browser — your chat ID is in the JSON response | ✅ Free |

### Accounts to create
- **DigitalOcean** — digitalocean.com (credit card required, ~$12/month)
- **GitHub** — github.com (free) — you'll push your code here so the server can pull it

### On your local machine
- Git installed and your project committed + pushed to a GitHub repo
- An SSH key — if you don't have one, run `ssh-keygen -t ed25519` in your terminal. Your public key is at `~/.ssh/id_ed25519.pub` — you'll paste this into DigitalOcean.

### One config change to make first (30 seconds)
In `config/config.yaml`, change:
```yaml
model: "claude-opus-4-6"
```
to:
```yaml
model: "claude-haiku-4-5-20251001"
```
Haiku is ~25x cheaper and produces the same quality trade decisions. On Opus running 24/7 your bill could hit $50-100/month — on Haiku it's a few dollars. Commit this change before pushing.

---

## Phase 1 — Create the server on DigitalOcean

1. Log in → **Create → Droplet**
2. Settings:
   - **Image:** Ubuntu 22.04 LTS
   - **Size:** Basic → Regular → **$12/month** (2 GB RAM, 1 vCPU)
   - **Datacenter:** New York 1 or New York 3 (closest to Alpaca's servers)
   - **Authentication:** SSH Key → paste the contents of `~/.ssh/id_ed25519.pub`
   - **Hostname:** ai-trade-beta
3. Click **Create Droplet** — copy the public IP address shown

---

## Phase 2 — Server setup

SSH into your new server: `ssh root@YOUR_SERVER_IP`

```bash
# Update system packages
apt update && apt upgrade -y

# Install Python 3.11, git, nginx, and the tool for setting dashboard passwords
apt install -y python3.11 python3.11-venv python3-pip git nginx apache2-utils

# Create a dedicated user for the bot (better security than running as root)
useradd -m -s /bin/bash aitrade

# Switch to that user
su - aitrade

# Clone your repo from GitHub
git clone https://github.com/YOUR_USERNAME/YOUR_REPO_NAME.git
cd YOUR_REPO_NAME

# Create Python virtual environment and install all dependencies
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

---

## Phase 3 — Add your API keys

Still as the `aitrade` user, inside your repo folder:

```bash
# Create the .env file
nano .env
```

Paste the following, filling in your real keys:

```env
# Alpaca
ALPACA_API_KEY=your_key_here
ALPACA_SECRET_KEY=your_secret_here
ALPACA_BASE_URL=https://paper-api.alpaca.markets

# Anthropic
ANTHROPIC_API_KEY=your_key_here

# News
NEWS_API_KEY=your_key_here

# Telegram
TELEGRAM_BOT_TOKEN=your_token_here
TELEGRAM_CHAT_ID=your_chat_id_here

# Dashboard
DASH_REFRESH_SECONDS=30
```

Save with `Ctrl+X → Y → Enter`.

**Test that everything works before going further:**
```bash
python main.py
```
You should see the startup log with all four scheduler jobs listed. If there are no errors after 30 seconds, press `Ctrl+C` — the bot is working.

---

## Phase 4 — Expose the dashboard

Go back to the root user (`exit` from the aitrade user), then:

```bash
# Create the nginx config
cat > /etc/nginx/sites-available/aitrade << 'EOF'
server {
    listen 80;
    server_name _;

    auth_basic "AI Trade Dashboard";
    auth_basic_user_file /etc/nginx/.htpasswd;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
EOF

# Enable the config
ln -s /etc/nginx/sites-available/aitrade /etc/nginx/sites-enabled/
rm -f /etc/nginx/sites-enabled/default

# Set a password for the dashboard (replace 'arman' with your name)
htpasswd -c /etc/nginx/.htpasswd arman
# You'll be prompted to type a password — use something strong

# Test and reload nginx
nginx -t
systemctl reload nginx

# Open the firewall
ufw allow 22
ufw allow 80
ufw allow 443
ufw --force enable
```

Your dashboard is now accessible at `http://YOUR_SERVER_IP` — it will ask for the username and password you just set.

**Optional — add a free domain + HTTPS:**

If you bought a domain name, point it to your server IP (an `A` record in your DNS settings), then:
```bash
apt install -y certbot python3-certbot-nginx
certbot --nginx -d yourdomain.com
```
Follow the prompts. Certbot auto-renews the certificate — you never have to touch it again. Your dashboard will be at `https://yourdomain.com`.

---

## Phase 5 — Make the bot run permanently

```bash
# Create the systemd service file
cat > /etc/systemd/system/aitrade.service << 'EOF'
[Unit]
Description=AI Trade Beta Bot
After=network.target

[Service]
Type=simple
User=aitrade
WorkingDirectory=/home/aitrade/YOUR_REPO_NAME
ExecStart=/home/aitrade/YOUR_REPO_NAME/venv/bin/python main.py
Restart=always
RestartSec=10
EnvironmentFile=/home/aitrade/YOUR_REPO_NAME/.env
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

# Replace YOUR_REPO_NAME in the file with your actual repo folder name
# Then enable and start:
systemctl daemon-reload
systemctl enable aitrade    # Auto-start on every server reboot
systemctl start aitrade     # Start right now

# Verify it's running
systemctl status aitrade

# Watch live logs
journalctl -u aitrade -f
```

The bot now runs continuously. If it crashes for any reason, systemd restarts it within 10 seconds. If the server itself reboots, the bot starts automatically.

---

## Phase 6 — Ongoing maintenance

**Check if the bot is running:**
```bash
systemctl status aitrade
```

**Read the logs:**
```bash
journalctl -u aitrade -f                          # live tail
journalctl -u aitrade --since "2 hours ago"       # last 2 hours
```

**Update the bot after a code change:**
```bash
su - aitrade
cd YOUR_REPO_NAME
git pull
exit
systemctl restart aitrade
journalctl -u aitrade -f
```

**Restart the bot manually:**
```bash
systemctl restart aitrade
```

---

## Cost summary

| Item | Cost |
|------|------|
| DigitalOcean Droplet (2 GB) | ~$12/month |
| Domain name (optional) | ~$12/year |
| Anthropic API (Haiku, ~4 assets, trading hours) | ~$2-5/month |
| NewsAPI free tier | $0 |
| Alpaca paper trading | $0 |
| **Total** | **~$14-17/month** |

---

## Steps in order

1. ✅ Collect all API keys
2. ✅ Switch model to `claude-haiku-4-5-20251001` in config.yaml, commit and push to GitHub
3. ✅ Create DigitalOcean Droplet (Phase 1)
4. ✅ SSH in and run server setup commands (Phase 2)
5. ✅ Create `.env` with your real keys and test run (Phase 3)
6. ✅ Set up Nginx + dashboard password (Phase 4)
7. ✅ Optional: add domain + HTTPS with Certbot
8. ✅ Enable systemd service (Phase 5)
9. ✅ Open dashboard in your browser — you're live

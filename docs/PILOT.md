# Pilot in production: the departments, on the company network

The app runs alone (no link with the hub yet) on one machine of the company network:
first Radouane's laptop, later the Ubuntu desktop. For the pilot it runs on **plain http**:
people open **http://10.10.10.9** (or **http://tickets.tradifoot.local** once IT adds the name)
from their own computer, with nothing to install. Passwords are not encrypted on the network:
switch to HTTPS (end of this guide) before stores join.

The commands are the same on both machines. On the laptop, run them in **WSL (Ubuntu)**,
in the project folder:

```bash
cd /mnt/d/Tradifoot/Projects/tradifoot-tickets
```

The `docker compose ...` commands also work from PowerShell in `D:\Tradifoot\Projects\tradifoot-tickets`;
the `bash ...` scripts need WSL (from PowerShell: `wsl bash deploy/make-env.sh`).

## 1. Once: install

1. Install **Docker Desktop** for Windows. In *Settings → Resources → WSL integration*, turn
   integration on for your Ubuntu. Check from WSL: `docker version`.
2. Create the secret settings file (`.env`, never shared or committed):
   ```bash
   bash deploy/make-env.sh
   ```
3. Build and start (database, app, hourly job, HTTPS). The first build downloads Python,
   PostgreSQL, Redis and Caddy, so it takes a few minutes:
   ```bash
   docker compose up -d --build
   docker compose run --rm web python manage.py migrate
   docker compose run --rm web python manage.py createsuperuser
   ```
4. Load the real organisation. The `import` folder is shared with the container just for
   these commands:
   ```bash
   IMPORT="-v $PWD/import:/app/import"
   docker compose run --rm $IMPORT web python manage.py import_stores import/stores.csv --temporary-codes --new-passwords import/passwords-stores.csv
   docker compose run --rm $IMPORT web python manage.py import_staff import/personnel_comptes.csv --new-passwords import/passwords-staff.csv
   ```
   Hand out the temporary passwords from the two `passwords-*.csv` files, then delete them.
   Everyone chooses their own password at the first sign-in. Department managers then create
   their processes in Gestion → Démarches (a new database has none).
5. Check on the laptop: `curl.exe http://localhost/healthz` (PowerShell) answers `{"status": "ok"}`.

## 2. Once: make it reachable from the other computers

1. **A fixed address for the laptop.** Ask IT for a DHCP reservation (the laptop always
   gets the same IP), e.g. `192.168.1.50`. On the laptop: `ipconfig` shows its current address.
2. **Open the Windows firewall** for ports 80 and 443 (PowerShell *as administrator*):
   ```powershell
   New-NetFirewallRule -DisplayName "Tradifoot Tickets" -Direction Inbound -Protocol TCP -LocalPort 80,443 -Action Allow -Profile Domain,Private
   ```
3. **The address people type.** `http://10.10.10.9` works at once. For the nicer
   `http://tickets.tradifoot.local`, IT adds that name to the company DNS, pointing to 10.10.10.9.
   Both must be listed in `.env`:
   ```
   DJANGO_HTTPS=0
   DJANGO_ALLOWED_HOSTS=tickets.tradifoot.local,10.10.10.9,localhost
   DJANGO_CSRF_TRUSTED_ORIGINS=http://tickets.tradifoot.local,http://10.10.10.9
   ```
   After changing `.env`: `docker compose up -d`.
4. **Nothing to install on the other computers.** Test from another PC: `Test-NetConnection 10.10.10.9 -Port 80`
   must say `TcpTestSucceeded : True`, then open `http://10.10.10.9`.
5. **Keep the laptop awake** when plugged in (Windows *Power* settings: never sleep), and let
   Docker Desktop start at sign-in. The containers restart by themselves.

## 3. Every day

- **Backup** (database + ticket files into `backups/`, 14 days kept):
  ```bash
  bash deploy/backup.sh
  ```
  Then copy `backups/` to the second disk.
- **See what happens:** `docker compose logs -f web`
- **The hourly job** (closes confirmed-late tickets, deletes tickets closed over a year ago)
  runs by itself in the `scheduler` container.

## 4. Installing a new version

```bash
bash deploy/backup.sh
# copy the new code into the folder (git pull later), then:
docker compose up -d --build
docker compose run --rm web python manage.py migrate
```

## 5. Moving to the Ubuntu desktop

1. Install Ubuntu Server, then Docker: `curl -fsSL https://get.docker.com | sh`.
2. Copy the project folder to `/opt/tradifoot-tickets`, **including `.env`** and the latest
   `backups/`.
3. Start the database and restore:
   ```bash
   docker compose up -d db
   gunzip -c backups/db-<day>.sql.gz | docker compose exec -T db psql -U tickets tickets
   docker compose up -d --build
   docker compose exec -T web tar xzf - -C /app < backups/media-<day>.tar.gz
   ```
4. Point `tickets.tradifoot.local` to the desktop's IP (DNS or hosts files).
5. With HTTPS: the new machine makes a new certificate authority, so install its root
   certificate on the computers again, or copy the `caddy_data` volume from the laptop first.
6. Daily backup with cron: `30 2 * * * cd /opt/tradifoot-tickets && bash deploy/backup.sh`

Then the GitHub automation (docs/DEPLOY.md) can take over.

## HTTPS (before stores join)

1. In `deploy/Caddyfile`, replace the `:80` block with the commented HTTPS block.
2. In `.env`: `DJANGO_HTTPS=1` and `DJANGO_CSRF_TRUSTED_ORIGINS=https://tickets.tradifoot.local`.
3. `docker compose up -d && docker compose restart caddy web`
4. Make the computers trust Caddy's certificate. Export it once:
   ```bash
   docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./tradifoot-tickets-ca.crt
   ```
   Best: IT pushes it to all company PCs with a group policy, or IT issues a certificate from the
   company's own certificate authority and Caddy uses it. By hand: double-click the file →
   *Install certificate* → *Local machine* → **Trusted Root Certification Authorities**.

## Later: stores only from the cash-desk computer

A web server cannot see a computer's MAC address once traffic crosses a router or a VPN, so
it is not a reliable lock. Planned instead, before stores join: **registered computers**.
IT opens a one-time "register this computer" link on the cash-desk PC; it keeps a signed
mark in that browser, and a store account signs in only from a registered computer
(optionally also only from the store's network address). IT can revoke a computer at any time.

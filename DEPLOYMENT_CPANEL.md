# Deploying Kaksha on cPanel

How to run Kaksha on a cPanel host. The API is a Python (Passenger) app; the web app is static files served by Apache. Read the "What was tested" section before you start.

```
https://kaksha.curiositydesk.com        web app (static files, Apache)
https://api.kaksha.curiositydesk.com    API (Python app, Passenger)
https://<school>.kaksha.curiositydesk.com   optional, one per school (same files as the web app)
```

## What was tested, and what was not

| Tested here | Not testable without your server |
|---|---|
| `deploy/post_deploy.sh` and `.cpanel.yml`, run end to end against a simulated server home: dependencies, backup, checks, migrations, static files, restart marker | cPanel's Git Version Control screen, Setup Python App, AutoSSL, Passenger itself |
| The deployed app answering requests with production settings (branding 200, static files 200, protected data 401, docs not public, unknown host 400) | The `.htaccess` rules behind a live Apache (syntax and build inclusion only) |
| A second deploy keeping the database, uploads, `.env` and cPanel's `.htaccess`, taking a backup, removing stale files | Your host's Python versions and SSH availability |
| `scripts/deploy-web.sh` against a local folder | Real DNS, certificates and email |
| The GitHub-to-cPanel scripts: `trigger_cpanel_deploy.sh` against a fake `curl` (16 tests: success, cPanel refusing, site never updating, non-JSON answers, slow rollout, token never printed), the `cpanel-dist` branch builder against a local git remote, the generated web `.cpanel.yml` against a simulated web root, and the `/health/` commit marker end to end | **The cPanel API calls themselves.** They follow cPanel's documented `VersionControl::update` and `VersionControlDeployment::create`, written without access to the docs page, so the first real run is the real test. The workflows never report success unless your live site shows the new commit |

If something fails on the server, the troubleshooting section at the end covers the likely causes.

## 0. What you need

- cPanel with **Setup Python App** (under Software) and **Git Version Control**. SSH or the cPanel **Terminal** is very helpful.
- A Python version in Setup Python App. Pick the newest of 3.13, 3.12 or 3.11. Django 6 needs 3.12 or newer; on 3.11 pip installs Django 5.2 automatically, which also works.
- Your cPanel username (used below as `YOURUSER`).

## 1. Domains

1. In cPanel **Domains** (or Subdomains) create `api.kaksha.curiositydesk.com`. Note its document root.
2. Make sure `kaksha.curiositydesk.com` exists as a domain or subdomain. Note its document root as `WEB_DOCROOT`.
3. **HTTPS:** open **SSL/TLS Status** and run AutoSSL so both hostnames have a certificate. Do this before going further.

**School subdomains are optional.** Without them, everyone signs in at `https://kaksha.curiositydesk.com`, and the API puts each user in their own school automatically. To give a school its own address, add `<slug>.kaksha.curiositydesk.com` as another subdomain with the **same document root as the web app**, then run AutoSSL again. A wildcard (`*.kaksha...`) needs a wildcard certificate, which AutoSSL usually cannot issue and Cloudflare's free plan does not cover for two-level names, so adding schools one by one is simpler.

## 2. Create the API app (once)

**Setup Python App → Create Application**

| Field | Value |
|---|---|
| Python version | newest available (see above) |
| Application root | `kaksha-api` |
| Application URL | `api.kaksha.curiositydesk.com` |
| Application startup file | `passenger_wsgi.py` |
| Application Entry point | `application` |
| Passenger log file | `/home/YOURUSER/logs/kaksha-api-passenger.log` (optional but strongly recommended: it is where real errors show up, because `DEBUG` stays off) |

cPanel creates the virtualenv at `/home/YOURUSER/virtualenv/kaksha-api/<version>/`. The deploy script finds it by that folder name, so keep the application root exactly `kaksha-api`. The app root sits outside `public_html`, so source code is never web-reachable.

## 3. Create the server's `.env` (once)

In **Terminal** (or File Manager, with "show hidden files"):

```bash
mkdir -p ~/kaksha-api && cd ~/kaksha-api
nano .env        # paste from .env.production.example, then fill in
```

Required: `SECRET_KEY` (generate a new one), `DEBUG=False`, `ALLOWED_HOSTS`, `FRONTEND_URL`, `TENANT_BASE_DOMAIN`, and the Razorpay and WhatsApp secrets if you use payments or WhatsApp. The webhooks refuse requests while their secrets are empty. `.env` is never deployed or overwritten by a deploy.

Also set, so the app can send mail and limit abuse (the app still starts without them, but `check --deploy` warns):

- **Email:** `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS`, `DEFAULT_FROM_EMAIL`. With `DEBUG=False` mail goes through SMTP; without `EMAIL_HOST` nothing is delivered (warning `kaksha.W004`). The console backend is only used when `DEBUG=True`; forcing it in production is an error (`kaksha.E003`).
- **Database:** SQLite by default (warning `kaksha.W003`, expected on cPanel). `DB_PATH` moves the file; `DB_ENGINE=mysql|postgres` with `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` switches engine.
- **Cache / rate limiting:** `CACHE_DIR` (default `tmp/cache` inside the app folder, which `.cpanel.yml` never deletes). It must be writable; if it is not, the app falls back to the system temp folder. Rates are tunable with `THROTTLE_*`, `LOGIN_MAX_FAILURES` (see `.env.production.example`). A school whose users share one IP may need a higher `THROTTLE_AUTH_LOGIN` / `THROTTLE_ANON`.
- **Logging:** `LOG_LEVEL` (default `INFO`); logs go to the Passenger log file.

## 4. Deploy the API

cPanel **Git Version Control → Create**:

1. Clone URL: `git@github.com:nikkuashit/kaksha-api.git` (the repo is private). Repository path: `/home/YOURUSER/repositories/kaksha-api`.
2. cPanel shows a public SSH key for the repository. In GitHub open the repo, **Settings → Deploy keys → Add deploy key**, paste it, leave write access off.
3. In cPanel open **Manage → Pull or Deploy**. Click **Update from Remote**, then **Deploy HEAD Commit**.

`.cpanel.yml` then copies the code to `~/kaksha-api` (leaving `.env`, the database, `backups/`, `media/`, `staticfiles/` and cPanel's own `.htaccess` alone) and runs `deploy/post_deploy.sh`, which:

1. installs `requirements.txt` into the virtualenv,
2. takes a consistent backup of `db.sqlite3` into `backups/` (the last 10 are kept),
3. runs `manage.py check` and `check --deploy` (the second only warns),
4. runs `migrate`,
5. runs `collectstatic`,
6. touches `tmp/restart.txt` so Passenger reloads.

**Every later release:** push to GitHub, then **Update from Remote** and **Deploy HEAD Commit**. cPanel needs a clean repository on the server, so don't edit files inside `~/repositories/kaksha-api`.

The first deploy creates `db.sqlite3` and applies all migrations. Then create the platform admin:

```bash
source /home/YOURUSER/virtualenv/kaksha-api/<version>/bin/activate
cd ~/kaksha-api
python manage.py createsuperuser
```

Do not run `create_superuser.py` (development helper; it refuses to run when `DEBUG=False` and is not deployed).

## 5. Deploy the web app

Build on your own machine and publish the result. The server does not need Node.

**With SSH:**

```bash
cd kaksha-web
DEPLOY_TARGET=YOURUSER@yourhost:/home/YOURUSER/<WEB_DOCROOT>/ ./scripts/deploy-web.sh
# non-standard SSH port: DEPLOY_SSH_PORT=2222
```

It installs, builds, checks that `index.html` and `.htaccess` are in the build, and syncs the folder. It never touches `.well-known` (certificate renewal) or `cgi-bin`.

**Without SSH:** run `npm ci --legacy-peer-deps && npm run build`, then upload **everything inside `dist/`** to `WEB_DOCROOT` with File Manager. Turn on "Show hidden files": `dist/.htaccess` must be uploaded too, or refreshing any page except the home page will give a 404.

The build reads `.env.production` (`VITE_API_BASE_URL=https://api.kaksha.curiositydesk.com`). Change it there if the API address ever changes.

## 5b. Automatic deploys from GitHub (push, then it's live)

After the one-time setup below, this happens on every push:

```
push to main (API) / develop (web)  ->  tests pass  ->  "Deploy to cPanel" workflow
  -> web only: build, commit the build to branch cpanel-dist
  -> cPanel API: "update from remote" then "deploy" (runs .cpanel.yml)
  -> wait until https://api.../health/ (or https://.../version.json) shows THIS commit
```

If the live site never reports the new commit within 10 minutes, the run goes red, so a deploy that cPanel accepted but did not actually apply cannot pass silently. Until the settings below exist, the workflow skips itself with a visible notice instead of failing.

### One-time setup

**A. A cPanel API token** (cPanel > Security > **Manage API Tokens** > Create). Name it `github-deploy` and set an expiry you can live with (for example 1 year). Copy the token when it is shown; cPanel never shows it again. **This token can control your whole cPanel account**, so it goes only into GitHub's encrypted secrets, never into chat or a file. Revoke it in the same screen if it leaks.

**B. Two read-only deploy keys, so cPanel can pull the private repos.** In cPanel **Terminal**:

```bash
ssh-keygen -t ed25519 -N "" -f ~/.ssh/kaksha_api_deploy
ssh-keygen -t ed25519 -N "" -f ~/.ssh/kaksha_web_deploy
cat >> ~/.ssh/config <<'EOF'
Host kaksha-api.github.com
  HostName github.com
  User git
  IdentityFile ~/.ssh/kaksha_api_deploy
  IdentitiesOnly yes
Host kaksha-web.github.com
  HostName github.com
  User git
  IdentityFile ~/.ssh/kaksha_web_deploy
  IdentitiesOnly yes
EOF
chmod 600 ~/.ssh/config
cat ~/.ssh/kaksha_api_deploy.pub      # copy into GitHub: kaksha-api > Settings > Deploy keys (read-only)
cat ~/.ssh/kaksha_web_deploy.pub      # copy into GitHub: kaksha-web > Settings > Deploy keys (read-only)
ssh -T git@kaksha-api.github.com          # expect: "Hi nikkuashit/kaksha-api! You've successfully authenticated"
ssh -T git@kaksha-web.github.com          # expect the same for kaksha-web
```

GitHub does not allow one key on two repos, which is why there are two keys and two host aliases. The aliases contain dots on purpose: cPanel's Git screen rejects a clone URL whose host does not look like a domain name. They are only labels in `~/.ssh/config`; the real connection goes to `github.com`.

**C. Put the repos on cPanel** (**Git Version Control > Create**):

| | API | Web |
|---|---|---|
| Clone URL | `git@kaksha-api.github.com:nikkuashit/kaksha-api.git` | `git@kaksha-web.github.com:nikkuashit/kaksha-web.git` |
| Repository path | `/home/YOURUSER/repositories/kaksha-api` | `/home/YOURUSER/repositories/kaksha-web` |
| Branch to use | `main` (default) | **`cpanel-dist`**: see the note below |

The web build branch does not exist until the web workflow has run once. So for the web app: set the GitHub settings in step D first, run **Actions > Deploy to cPanel > Run workflow** with **publish_only** ticked (it builds and creates `cpanel-dist` without calling cPanel), and only then create the web repository in cPanel and choose `cpanel-dist` under **Manage > Basic Information > Checked-Out Branch**.

**D. GitHub settings** (each repo: **Settings > Secrets and variables > Actions**):

| Name | Type | Repos | Value |
|---|---|---|---|
| `CPANEL_API_TOKEN` | **Secret** | both | the token from step A |
| `CPANEL_HOST` | Variable | both | the host name cPanel is reached on, with a valid HTTPS certificate (for example `server1.yourhost.com`; the one in your cPanel login address). Not an IP address. Port 2083 is added automatically |
| `CPANEL_USER` | Variable | both | your cPanel username |
| `WEB_DOCROOT` | Variable | web | the web app's document root **relative to your home folder**, for example `kaksha.curiositydesk.com` or `public_html/kaksha` |
| `CPANEL_API_REPO_ROOT` | Variable, optional | api | if the repository path is not `/home/USER/repositories/kaksha-api` |
| `CPANEL_WEB_REPO_ROOT` | Variable, optional | web | if the path is not `/home/USER/repositories/kaksha-web` |
| `API_URL` / `WEB_URL` | Variable, optional | api / web | if the addresses differ from `https://api.kaksha.curiositydesk.com` and `https://kaksha.curiositydesk.com` |

**E. First real run.** Run **Deploy to cPanel** by hand in the API repo and watch it. Then push any small change and confirm it deploys by itself. Check the result yourself:

```bash
curl -s https://api.kaksha.curiositydesk.com/health/        # {"status":"ok","commit":"<the commit you pushed>"}
curl -s https://kaksha.curiositydesk.com/version.json       # {"commit":"...","builtAt":"..."}
```

### Rolling back
Make a new commit that reverts the bad one (`git revert <sha>`, push). The pipeline deploys it like any other change. The manual cPanel buttons still work too. Database migrations are not undone by a code rollback; see "Backups" below.

### If the workflow fails
| Message in the run | Meaning |
|---|---|
| `Deploy skipped ... Missing: ...` (a notice, not a failure) | A setting from step D is not set yet |
| `cPanel reported failure: ["...not clean..."]` or similar | cPanel refused the update. Most often the server's repository has local changes; do not edit files inside `~/repositories/...` |
| `response was not JSON` | Wrong `CPANEL_HOST`, port 2083 blocked from GitHub, or a bad token (cPanel answers with a login page) |
| `curl: ... SSL certificate problem` | `CPANEL_HOST` does not match the certificate; use the host name from your cPanel login address |
| `still reports '...' expected '...'` | cPanel accepted the request but the new code is not live. Open Git Version Control > Manage > deployment log, and the Passenger log file from step 2 |
| Web run fails right after the first publish | You have not created the web repository in cPanel on `cpanel-dist` yet (step C) |

If your host blocks the cPanel API from outside, the manual route in section 4 and 5 keeps working unchanged.

## Push notifications (optional)

Phones get a push whenever an announcement or circular is published, exam results are published with "notify parents", or a direct message arrives. It needs a Firebase project:

1. Firebase console > Project settings > Service accounts > Generate new private key.
2. Upload the JSON outside the code folder (for example `~/kaksha-data/firebase-adminsdk.json`, permissions 600).
3. In the server `.env` add `FIREBASE_CREDENTIALS_FILE=/home/YOURUSER/kaksha-data/firebase-adminsdk.json` (or put the JSON on one line in `FIREBASE_CREDENTIALS_JSON`), then restart the app.

Without these variables push is skipped and nothing else changes. Failed or expired device tokens are switched off automatically. A push failure never fails the request that triggered it; look for `notifications.push` lines in the Passenger log.

## Notifications worker (needed for WhatsApp, SMS and voice alerts; cron every minute)

Alerts to parents are queued, then sent, held and escalated by a small worker. Without it nothing is sent except direct tests
(`send_test_notification`, "Send me a test"). In cPanel > Cron Jobs add one line that runs every minute (adjust the user name,
the app folder and the Python version to what Setup Python App shows):

```
* * * * * cd $HOME/kaksha-api && $HOME/virtualenv/kaksha-api/3.11/bin/python manage.py process_notifications --once >> $HOME/notify-worker.log 2>&1
```

Overlapping runs are harmless (a database lock). Check it works: `tail $HOME/notify-worker.log` after a minute, and the hub's Health
shows a recent worker heartbeat. Keep `NOTIFY_PROVIDER_TEST_MODE=True` until a test send and its callback have worked.

## Fee reminders (optional, needs a daily cron job)

Reminders are off for every school until an admin turns them on (Fees > Reminders). They then go out once a day from a scheduled command, and an admin can also press "Send reminders now". A fee/stage is never sent twice, so running the command more often is harmless.

In cPanel > Cron Jobs add a daily job (08:30 server time here; adjust the path to your virtualenv and app folder):

```
30 8 * * * cd $HOME/kaksha-api && $HOME/virtualenv/kaksha-api/3.13/bin/python manage.py send_fee_reminders >> $HOME/kaksha-data/fee-reminders.log 2>&1
```

Check what it would do first: `python manage.py send_fee_reminders --dry-run` (add `--org school-slug` for one school). Parents get an in-app notification and a push (push needs Firebase, see above). SMS and email are only recorded in the communication logs until a provider is connected.

## Public demo school (optional, daily reset)

`POST /tenants/demo-login/` (the website's "Try the demo" links, `/demo?role=principal|teacher|parent|student`) signs visitors into a shared, read-only "Demo Academy" with about 400 students, fees, exams, timetable and more. The data is created on the first visit and is dated relative to today, so it only goes stale slowly; reset it once a day so it always looks fresh. In cPanel > Cron Jobs add (03:30 server time):

```
30 3 * * * cd $HOME/kaksha-api && $HOME/virtualenv/kaksha-api/3.13/bin/python manage.py reset_demo >> $HOME/kaksha-data/reset-demo.log 2>&1
```

`reset_demo` wipes and reseeds the demo school (slug `demo-academy`) only; no other school is touched, and the four demo logins keep their accounts so an open session survives. It takes a few seconds. The demo school never sends real SMS, e-mail, WhatsApp or push, and online payments are disabled for it. The login endpoint is rate limited to 30 per minute and 300 per hour per IP (django-ratelimit, in-process cache; behind a proxy every visitor shares the proxy's IP unless `RATELIMIT_IP_META_KEY` is set).

## Test that email really works

Settings being present is not the same as mail being delivered. Test it after setting the `EMAIL_*` values in `.env`
(and restart the app):

1. **On the server** (cPanel Terminal, with the app's virtualenv active):

   ```
   python manage.py send_test_email you@gmail.com        # tests every step, then sends a real message
   python manage.py send_test_email --check-only          # connection and login only, sends nothing
   ```

   It prints the settings it is using (never the password) and then one line per step: `config`, `dns`, `connect`,
   `tls`, `login`, `send`. The first `FAIL` says what to fix:

   | Step fails | Usually means |
   |---|---|
   | `config` | A value is missing in `.env`, or the backend is not SMTP |
   | `dns` | `EMAIL_HOST` is spelled wrong |
   | `connect` | The port is blocked or wrong (use 587 with `EMAIL_USE_TLS=True`, or 465 with `EMAIL_USE_SSL=True`) |
   | `tls` | The port and the TLS/SSL switch do not match, or the certificate does not match `EMAIL_HOST` |
   | `login` | Wrong `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` (use the full mailbox address) |
   | `send` | `DEFAULT_FROM_EMAIL` is not allowed for this login: make it a real mailbox on the same domain |

2. **In the browser:** company console > Settings > "Send a test email" runs the same steps and shows the result.
3. **Check the received message** (Gmail: open it, "Show original"): SPF, DKIM and DMARC should all say `PASS`.
   If it landed in spam, fix the records below.

Deliverability checklist (cPanel, not verifiable from code):

- `DEFAULT_FROM_EMAIL` is a real mailbox on the domain you send from.
- **SPF:** the domain's DNS has a TXT record that includes the server's IP (cPanel adds it; see *Email Deliverability*).
- **DKIM:** enabled for the domain in cPanel > Email Deliverability, and the DNS record is published.
- **DMARC:** a `_dmarc` TXT record exists (start with `p=none`, tighten later).
- The server IP has reverse DNS (PTR) that matches its mail host name, and is not on a blocklist.
- Shared hosting limits mail per hour per domain; large campaigns should be spread out.
- Website "Request a call" alerts go to `LEAD_NOTIFY_EMAIL`; every lead also records whether that alert was sent.

## 6. Media files (student photos, certificates)

Uploads are stored in `~/kaksha-api/media/` and survive deploys. **Media is served only through `/files/`**: the API puts signed links like `https://api.../files/<token>/photo.jpg` in its responses. A link works for one file, for one school, and expires after one hour (`PRIVATE_FILE_URL_TTL_SECONDS`, default 3600). The link itself is the credential (browsers cannot send a login header from an `<img>` tag), so treat a freshly issued link like a short-lived password for that file. If a logged-in user of another school opens it, they get 403. Only the school logo and banner (`schools/logos/`, `schools/banners/`, plus `branding/`, `public/`; see `PUBLIC_MEDIA_PATH_PREFIXES`) stay public, via `/media/`. Every other path under `/media/` returns 404. `/files/` is limited to 300 requests/min per IP (`PRIVATE_FILE_RATE`).

**Do NOT link the media folder into the web root.** If an earlier version of this guide had you do that, remove the link once (the real files are not touched, only the link):

```bash
ls -ld ~/<API_DOCROOT>/media          # must show "->": it is the symlink
rm ~/<API_DOCROOT>/media              # no trailing slash; removes the link only
```

Then deploy and restart the app. Old direct URLs (`/media/students/...`) stop working; API responses already carry the new links. Because links expire after an hour, clients must re-fetch lists/details rather than store photo URLs for days.

## 7. Check it worked

```bash
curl -s https://api.kaksha.curiositydesk.com/tenants/branding/     # {"product_name":"Kaksha",...}
curl -sI https://api.kaksha.curiositydesk.com/academics/students/   # 401 (no login)
curl -sI https://api.kaksha.curiositydesk.com/swagger/              # 401 (docs are not public)
curl -sI https://kaksha.curiositydesk.com/admin/students            # 200 (page refresh works)
curl -sI http://kaksha.curiositydesk.com/                           # 301 to https
```

Then sign in on the web app. Log in as the super admin, create a school, and try one school user.

## Smoke test after a deploy (read-only)

`deploy/smoke_sweep.py` signs in as a super admin and calls **every GET endpoint** listed in the API's own schema, then reports any that fail. It is safe on production: it sends only GET requests (plus the one sign-in), skips endpoints whose names suggest side effects (send, webhook, clear, mark, approve, emergency...), and never prints or saves response data or the password.

Run it from your own computer (Python 3.8+, nothing to install), from the `kaksha-api` folder:

```bash
python3 deploy/smoke_sweep.py https://api.kaksha.curiositydesk.com --user YOUR_SUPERADMIN
```

It asks for the password with hidden typing. **Use your real super admin password, never the documentation default `admin123`**, which anyone can find in this project. Read the result like this: `5xx` is a real server error to fix; `404` means the route is in the schema but not served; `403` just means that account has no school selected. On a brand-new server with no schools, most school data endpoints will answer 403 until a school exists.

## Create the first school

A fresh server has no school. Create the first one (and its admin) in the cPanel Terminal, from `~/kaksha-api`, using the same Python as the cron lines below (`PY=$HOME/virtualenv/kaksha-api/3.13/bin/python`):

```bash
cd ~/kaksha-api
$PY manage.py bootstrap_school \
  --name "Sunrise Public School" --slug sunrise \
  --admin-username sunrise-admin --admin-email principal@sunrise.example \
  --phone 9876543210 --students-estimate 450 \
  --grades 1-10 --sections A,B          # the last line is optional
```

It creates the school, its trial subscription (same code path as public signup), the school admin, the school settings and the current academic year (April to March). The admin's **one-time random password is printed once**, and the admin must change it at first login. Copy it into a password manager or send it privately; it cannot be shown again. Optional flags: `--city`, `--state`, `--grades 1-10`, `--sections A,B`.

**Attendance style.** Each school chooses how attendance is taken: once a day in the morning (`--attendance-mode daily`, the default) or period by period (`--attendance-mode period`). The public signup form sends the same choice as `attendance_mode`. The school admin can change it later (`PATCH /academics/attendance-settings/current/`); earlier records keep their original style and new records follow the new mode. Period-by-period attendance needs the school's periods and timetable to be set up.

Running it again with the same `--slug` refuses and changes nothing. `--reuse` fills in anything missing (settings, academic year, grades) and never resets an existing admin's password. The school is then reachable with the header/subdomain `sunrise`.

## Replace the default admin password

`create_superuser.py` and parts of the docs use the public password `admin123`. On production replace it **before anything else**, using the real super admin's username:

```bash
cd ~/kaksha-api
$PY manage.py set_superuser_password --username admin          # asks twice, typing is hidden
# or, for scripts (password never appears in the command line):
read -rs KAKSHA_PW; export KAKSHA_PW
$PY manage.py set_superuser_password --username admin --from-env KAKSHA_PW; unset KAKSHA_PW
```

It refuses `admin123`, short passwords (under 12 characters), all-lowercase or digit-less ones, and anything Django's common-password check rejects. Only existing super admins can be changed. Afterwards confirm the old password no longer works.

## Backups and restore

`deploy/backup.sh` makes a consistent online copy of `db.sqlite3` (SQLite backup API, safe while the site is in use), checks the copy with `PRAGMA integrity_check`, gzips it (permissions 600), and tars the `media/` folder. It keeps the last 14 daily and 8 weekly copies (weekly = Sundays), writes `backups/scheduled/backup.log` and exits non-zero on any failure (exit 3 = local backup fine but the off-site copy failed). Files land in `~/kaksha-api/backups/scheduled/{daily,weekly}/` (the pre-deploy copies in `backups/` are separate and unchanged).

In cPanel > Cron Jobs add (02:00 server time):

```
0 2 * * * VENV=$HOME/virtualenv/kaksha-api/3.13 /bin/bash $HOME/kaksha-api/deploy/backup.sh >> $HOME/kaksha-data/backup-cron.log 2>&1
```

The fee reminder job (see "Fee reminders" above, `30 8 * * *`) is a separate line; keep both. Set cPanel's cron e-mail address so a non-zero exit is mailed to you.

`/health/` shows `"backup": {"age_hours": ..., "status": "ok"|"stale"}` once the first backup has run (stale = older than 36 hours), so an uptime monitor can alert on it. The marker is `backups/scheduled/LAST_BACKUP_OK`; override with `BACKUP_MARKER` in `.env` if you move `BACKUP_DIR`.

**Off-box copy (do this, the server disk is a single point of failure).** Create an executable script, e.g. `~/kaksha-data/offsite.sh`, which receives the backup folder as `$1`, and set `OFFSITE_HOOK=$HOME/kaksha-data/offsite.sh` in the cron line:

```bash
#!/bin/bash
# rsync to another server over SSH (key without passphrase, restricted account)
rsync -a --delete -e "ssh -i $HOME/.ssh/backup_key" "$1"/daily "$1"/weekly backupuser@other-host:kaksha-backups/
# or with rclone (after `rclone config`, remote "offsite"):
# rclone sync "$1" offsite:kaksha-backups --exclude ".tmp.*" --exclude ".lock/**"
```

Whether outbound SSH/rclone works on your shared host is not verified here; test it by hand once.

**Verify a backup** (changes nothing; do this regularly):

```bash
bash ~/kaksha-api/deploy/restore.sh ~/kaksha-api/backups/scheduled/daily/db-YYYYmmdd-HHMMSS.sqlite3.gz
```

**Restore** (database or media, detected from the file name):

```bash
bash ~/kaksha-api/deploy/restore.sh --restore ~/kaksha-api/backups/scheduled/daily/db-YYYYmmdd-HHMMSS.sqlite3.gz
```

It verifies the backup first, saves the current data to `backups/scheduled/pre-restore/` (never overwrites without that copy), asks you to type `RESTORE`, swaps the file in, and restarts the app. Everything entered after the backup is lost, so restore only when needed. Check `/health/` and sign in afterwards. A restore test on a copy (to a temp `DB_PATH`, for example `DB_PATH=/tmp/t.sqlite3 ... restore.sh --restore --yes FILE`) is the safe way to rehearse.

## Backups, rollback, and the database

- `~/kaksha-api/backups/` holds a copy of the database from before each deploy (permissions are owner-only; these files contain student data). Download a copy regularly. **A backup that lives only on the server is not a disaster-recovery plan.**
- **Roll back code:** in Git Version Control, deploy the previous commit. Database changes made by a migration are not undone, so restore a backup if a migration was the problem: stop the site, copy a file from `backups/` over `db.sqlite3`, then `touch ~/kaksha-api/tmp/restart.txt`.
- The database is **SQLite**. That is fine for one pilot school with modest traffic. For several busy schools, plan a move to MySQL first: the settings are not wired for it yet, and some constraints used by the app (partial unique indexes) are not supported by MySQL, so it needs development and testing, not just a setting.

## HTTPS hardening (after everything works)

Add to `.env` one at a time and restart: `SECURE_SSL_REDIRECT=True`, then `SECURE_HSTS_SECONDS=3600` (raise to `31536000` later). Do these only once HTTPS works on `api.`, because a wrong setting can cause a redirect loop. `check --deploy` lists what is still open.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Deploy says "no Python virtualenv found" | Create the app in Setup Python App first, with application root exactly `kaksha-api`; or run the script with `VENV=/path/to/venv` |
| Deploy says ".env is missing" | Step 3; the file lives only on the server |
| `pip install` fails building a package | Use a newer Python version in Setup Python App; send me the error |
| API shows a Passenger error page or 500 | Read the Passenger log file you set in step 2 (`~/logs/kaksha-api-passenger.log`) and cPanel's **Errors** page; `DEBUG` stays off, so the real error is only in the log |
| `DisallowedHost` / 400 | The host is missing from `ALLOWED_HOSTS` in `.env` |
| Web app loads but every request fails (CORS) | `FRONTEND_URL` doesn't match the web address exactly (scheme and host, no trailing slash) |
| Web address shows **403 Forbidden** though the files are in the folder | The web root folder got a private mode (`drwx------`, 700) and Apache can't enter it. Fix: `chmod 755 ~/public_html/<your web root>`. Deploy files from this version on keep it at 755; older generated ones copied the clone's private mode |
| Web page refresh gives 404 | `.htaccess` was not uploaded (hidden file) or `mod_rewrite` is off |
| Changes don't show after a deploy | `touch ~/kaksha-api/tmp/restart.txt`; for the web app, hard-refresh (the HTML is never cached, the JS files are) |
| Sign-in works but every page then answers "password change required" | The user's profile still has the first-login password change pending. The web and mobile apps send them to the change-password page automatically; the API blocks everything else until it is done |

## Audit log retention

Every school keeps an append-only audit trail (`/tenants/audit-log/`, school admins only): record
changes to students, fees, marks, attendance, roles, certificates and so on, plus sign-ins,
failed sign-ins and password changes. The demo school is not audited.

- Retention defaults to 730 days (`AUDIT_RETENTION_DAYS` in `.env`).
- Purge old rows (dry run without `--yes`; this is the only way rows are ever deleted):
  `python manage.py purge_audit_log --older-than-days 730 --yes`
- Suggested monthly cron: `0 3 1 * * cd ~/kaksha-api && ~/venv/bin/python manage.py purge_audit_log --yes`
- Set `AUDIT_TRUST_X_FORWARDED_FOR=True` only if a proxy you control sets `X-Forwarded-For`;
  otherwise the recorded IP is the connection address.

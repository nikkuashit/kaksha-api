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

cPanel creates the virtualenv at `/home/YOURUSER/virtualenv/kaksha-api/<version>/`. The deploy script finds it by that folder name, so keep the application root exactly `kaksha-api`. The app root sits outside `public_html`, so source code is never web-reachable.

## 3. Create the server's `.env` (once)

In **Terminal** (or File Manager, with "show hidden files"):

```bash
mkdir -p ~/kaksha-api && cd ~/kaksha-api
nano .env        # paste from .env.production.example, then fill in
```

Required: `SECRET_KEY` (generate a new one), `DEBUG=False`, `ALLOWED_HOSTS`, `FRONTEND_URL`, `TENANT_BASE_DOMAIN`, and the Razorpay and WhatsApp secrets if you use payments or WhatsApp. The webhooks refuse requests while their secrets are empty. `.env` is never deployed or overwritten by a deploy.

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

Do not run `create_superuser.py` (it uses a default password; it is not deployed).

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

## 6. Media files (student photos, certificates)

Uploads are stored in `~/kaksha-api/media/` and survive deploys. Django does not serve them when `DEBUG=False`, so let the web server do it: in Terminal, link the folder into the API subdomain's document root.

```bash
ln -s ~/kaksha-api/media ~/<API_DOCROOT>/media      # API_DOCROOT from step 1
```

This depends on your host's setup. If photos don't show up, check that link first. Be aware that anyone who has a file's URL can open it; there is no login check on media files yet.

## 7. Check it worked

```bash
curl -s https://api.kaksha.curiositydesk.com/tenants/branding/     # {"product_name":"Kaksha",...}
curl -sI https://api.kaksha.curiositydesk.com/academics/students/   # 401 (no login)
curl -sI https://api.kaksha.curiositydesk.com/swagger/              # 401 (docs are not public)
curl -sI https://kaksha.curiositydesk.com/admin/students            # 200 (page refresh works)
curl -sI http://kaksha.curiositydesk.com/                           # 301 to https
```

Then sign in on the web app. Log in as the super admin, create a school, and try one school user.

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
| API shows a Passenger error page or 500 | Look at `~/kaksha-api/stderr.log` and cPanel's **Errors** page; `DEBUG` stays off, so the real error is only in the log |
| `DisallowedHost` / 400 | The host is missing from `ALLOWED_HOSTS` in `.env` |
| Web app loads but every request fails (CORS) | `FRONTEND_URL` doesn't match the web address exactly (scheme and host, no trailing slash) |
| Web page refresh gives 404 | `.htaccess` was not uploaded (hidden file) or `mod_rewrite` is off |
| Changes don't show after a deploy | `touch ~/kaksha-api/tmp/restart.txt`; for the web app, hard-refresh (the HTML is never cached, the JS files are) |
| Sign-in works but every page then answers "password change required" | The user's profile still has the first-login password change pending. The web and mobile apps send them to the change-password page automatically; the API blocks everything else until it is done |

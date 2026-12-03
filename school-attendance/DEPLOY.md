# Putting the portal online

This puts the school portal on the internet at an address such as `https://portal.yourschool.edu.gh`, so parents can open it on their phone or computer, and the teachers' app can send attendance from anywhere.

Everything runs on one rented server: the database, the portal, HTTPS (a free certificate that renews itself) and a nightly backup. Allow about an hour the first time.

## What you need

- **A server**: any provider that rents an Ubuntu Linux server ("VPS"), for example DigitalOcean, Hetzner, Contabo, AWS Lightsail, or a Ghanaian hosting company. Choose **Ubuntu 24.04**, **2 GB of memory**, **1 or 2 CPUs** and **25 GB of disk or more**, in the region nearest Ghana that the provider offers. It costs roughly US$6 to 12 a month.
- **A web address (domain)**: for example `yourschool.edu.gh`, from a domain registrar. You can start without one (see step 5) and add it later.
- **An email account for sending (optional)**: so new parents and teachers get their temporary password by email. Without it, the office sees each temporary password on screen and hands it over.

## 1. Rent the server

Create the server with your provider. Choose sign-in with an **SSH key** if offered. Note the server's **IP address**, for example `203.0.113.25`.

From your computer, check that you can sign in (on Windows, use PowerShell):

```
ssh root@203.0.113.25
```

## 2. Point the web address at the server

At your domain registrar, add a DNS record:

| Type | Name | Value |
|---|---|---|
| A | `portal` | the server's IP address |

This makes `portal.yourschool.edu.gh` lead to the server. It can take from a few minutes to a few hours to work everywhere. You can carry on meanwhile.

## 3. Copy the portal to the server

From the folder that contains this file, on your computer, pack what the server needs (this leaves out the teachers' app, local test databases and Python files that only work on your computer):

```
tar -czf school.tar.gz --exclude=.venv --exclude=__pycache__ --exclude=.pytest_cache --exclude=*.db backend deploy docker-compose.yml .env.example
scp school.tar.gz root@203.0.113.25:/srv/
ssh root@203.0.113.25 "mkdir -p /srv/school && tar -xzf /srv/school.tar.gz -C /srv/school"
```

## 4. Set it up

On the server:

```
cd /srv/school
sh deploy/setup-server.sh
```

This installs Docker, opens only the ports the portal needs (SSH, 80 and 443), and creates the settings file `.env` with two new random secrets.

Then open the settings:

```
nano .env
```

and set at least:

```
DOMAIN=portal.yourschool.edu.gh
PORTAL_URL=https://portal.yourschool.edu.gh/portal
SCHOOL_NAME=Your School Name
```

To email temporary passwords, also fill in the `SMTP_` lines with your email provider's details. Save with Ctrl+O, Enter, then Ctrl+X.

**Keep `.env` private.** It holds the keys to every account. Never email it or put it online.

## 5. Start it

```
docker compose up -d --build
```

The first start takes a few minutes. Check that all four parts are running:

```
docker compose ps
```

You should see `db`, `backend`, `caddy` and `backup`, all "running" (the backend also shows "healthy" after a minute).

Open `https://portal.yourschool.edu.gh/portal` in a browser. The padlock appears once the domain points at the server.

**No domain yet?** To have a first look by IP address, add these two lines to `.env`:

```
CADDYFILE=Caddyfile.ip
COOKIE_SECURE=false
```

run `docker compose up -d`, and open `http://203.0.113.25/portal`. This is plain http, so use it only to look around, never with real passwords. Remove the two lines and run `docker compose up -d` again as soon as the domain works.

## 6. Create the first office account

```
docker compose exec backend python -m app.cli create-admin --email you@yourschool.edu.gh --name "Your Name"
```

It asks you to type a password. Then sign in at the portal and set up the school: Report cards, then School details (name, address, head's name), then terms, classes, subjects, teachers and students.

Do **not** run `seed-demo` on this server: it adds made-up students.

## 7. Point the teachers' app at the server

Build the teachers' app with the portal's address, so it sends attendance there (see "Run the mobile app" in README.md):

```
EXPO_PUBLIC_API_URL=https://portal.yourschool.edu.gh
```

## 8. The clock-in device for staff (optional)

In the portal, open **Staff, Devices**: it shows the exact settings to type into the device (server address, port) and the steps. In short: connect the device to the internet, set its cloud server to the portal's address, set its clock to school time, and approve its serial number in the portal. Then enrol each staff member on the device and give them the same number on **Staff, Staff list**.

## 9. The Help assistant (optional)

Everyone has a written guide under **Help**. To let people also ask questions, open an account with an AI provider that offers the OpenAI-style chat API, create an API key, and set in `.env`:

```
ASSISTANT_API_URL=https://api.openai.com/v1      (your provider's address; examples in .env.example)
ASSISTANT_MODEL=<the provider's small, cheap model>
ASSISTANT_API_KEY=<the key>
```

then run `docker compose up -d`. Set a monthly spending limit in the provider's account, so a bill can never surprise you. Help questions are short, so with a small model a few thousand questions usually cost a few dollars; check the provider's prices.

## 10. Parents

Parents open `https://portal.yourschool.edu.gh` on their phone or computer and sign in with their email address and the temporary password. On their home page there is a short guide to adding the portal to the phone's home screen, so it opens like an app.

## Backups

A full copy of the database is saved every night at 2 a.m. (school time), and once each time the server starts, in `/srv/school/backups`. Copies older than 14 days are deleted. Both can be changed in `.env` (`BACKUP_HOUR`, `BACKUP_KEEP_DAYS`).

**A backup on the same server is lost if the server is lost.** At least once a week, copy the backups somewhere else, for example to the office computer:

```
scp -r root@203.0.113.25:/srv/school/backups ./school-backups
```

To put a backup back (this replaces everything currently in the portal):

```
cd /srv/school
sh deploy/restore.sh backups/school-2026-10-16.sql.gz
```

Backups are kept for 14 days, so a former student deleted under the data retention rules is also gone from the server's backups 14 days later. Copies you take off the server keep it longer: delete old copies in line with the school's retention periods.

## Updating to a new version

Pack and copy the new files as in step 3; unpacking over the old ones leaves your `.env` and `backups` alone. Then:

```
cd /srv/school
docker compose up -d --build
```

Database changes are applied automatically when the portal starts. A backup is made on start too.

## When something is wrong

| What you see | What to do |
|---|---|
| The page does not load at all | `docker compose ps`: start anything not running with `docker compose up -d`. |
| The browser warns about the certificate | The domain does not point at the server yet (step 2), or `DOMAIN` in `.env` is not exactly the address you open. Fix it and run `docker compose up -d`. |
| Sign-in does not stick | You are on plain `http://` with `COOKIE_SECURE=true`. Use the `https://` address. |
| An error page in the portal | `docker compose logs --tail 100 backend` shows what happened. |
| A backup is missing | `docker compose logs backup` |

Keep the server's own software up to date now and then:

```
apt update && apt upgrade -y
```

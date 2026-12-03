# School Attendance

The school app: a server with a parent and admin web portal, and a mobile app for teachers that keeps working with no internet. Milestone 1 is attendance; milestone 2 adds report cards and school fees; milestone 3 adds staff attendance from biometric clock-in devices.

## What works today

**For teachers (mobile app)**
- Sign in, see the classes assigned to you, tick students as arrived or left.
- Works with no signal. Ticks are saved on the phone with the time they were made, and sent automatically when the connection returns.
- Always says in plain words whether anything is waiting to be sent.
- The class list is cached, so the app opens and works offline after the first sign-in.

**For parents (web portal, works on a phone browser)**
- Sign in with the email address the school registered. See each child's arrival and departure today, a four-week register grid, and a daily record for the last 7 days to 1 year.
- Absences come from the term calendar: a school day that is over with no arrival shows as **A** (absent), and holidays as **H**. Weekends, vacations and days outside every term are never called absent, and today is not absent until it is over. The office's Attendance page counts the absent students the same way.
- One login covers all of a parent's children, in any class. The home page shows each child with their class, today's attendance, fees balance and latest report card, and every child page has a switcher with the children's names and classes.
- The office links brothers and sisters to one parent: register a child under an existing parent (chosen from a list showing their children), or use the same email, which joins the existing login. A child registered under a second email by mistake is moved with "Change parent"; the empty login is then removed. Parents are never joined just because their names match, since two parents can share a name. The Parents page lists every family.
- Parents can change their password but not the email, so the portal stays tied to the address given at registration.

**For the school office (web portal)**
- Add classes, teachers (and choose their classes) and students (with the parent's email).
- See any class's attendance for any day, and remove a wrong tick.
- Reset a password. Remove a student: their details and all attendance are deleted, and so is the parent login if it was their only child.
- New accounts get a temporary password, shown once on screen (and emailed if you set up SMTP). The person must choose their own at first sign-in.

**Report cards (web portal)**
- The office sets up terms (with holidays and breaks), subjects, each class's subjects and class teacher, the grading scale, and the school's details for the card's header.
- A class is either **graded** (class score and exam, total and grade per subject, as in JHS) or **descriptive** (a level per learning area: CD, DA, EM or NYA, as in nursery). Its card shows only the matching section and key.
- Teachers sign in to the portal, which also works in a phone browser, and enter one subject at a time for a whole class. The class teacher writes the class teacher's remark, and the office writes the head's remark. A wrong score is pointed out and nothing on that sheet is saved until it is fixed.
- Attendance on the card is the number of school days with an arrival, out of the term's school days so far (weekdays minus holidays).
- The office publishes a class once every result is in. Parents then see the card on their child's page. A published card cannot be changed until the office unpublishes it, and it keeps the class the student was in that term.
- The card shows the term's fees and the fees balance, and its PDF has the student's bill for the term on a second page ("Report card only" leaves it out). Parents can also download the bill on its own next to each report card.
- Every card has a **Download PDF** button, for staff and for parents once it is published, and the office can download a whole class as one PDF. The server makes the PDF itself (with fpdf2, no browser needed), one A4 page per card. Printing from the browser's own Print command also works.
- The school's name and address are left blank on the card until they are filled in under Report cards, then School details.

**School fees (web portal)**
- For each term the office lists each class's fees as separate items (tuition, PTA dues, books...), or copies them from an earlier term, then bills the class. A student billed in a class keeps that bill after moving up.
- One student can get a discount or an extra charge. Changing a class's fee changes every bill in that class for the term.
- The office records each payment it receives: amount, date, cash, Mobile Money, bank or cheque, and the reference (required for Mobile Money, bank and cheque). Each payment gets a numbered receipt. Paying more than the bill leaves a credit.
- A payment entered by mistake is voided with a reason. It stays on record, marked void, and no longer counts. Payments are never deleted, except when the whole student is removed, and the confirmation says how many.
- Downloads (PDF): a receipt for each payment (A5), each student's term statement (fees, payments, balance), all statements for a class, and the list of who still owes, by class.
- The office sees who owes for a term, and the payments received over any dates, with totals by method.
- Parents see each child's fees, payments and balance on the child's page, and download the statement and receipts. Teachers have no access to fees.
- Parents cannot pay online yet: they pay as they do today and the office records it. Paying through Paystack or Hubtel can be added later.

**Staff attendance (biometric devices and the portal)**
- Teachers and other staff clock in on a fingerprint or face device at the school. The device sends each scan to the portal over the internet using the ZKTeco "push" (ADMS) connection, which many brands copy. The device calls the server, so nothing has to be opened on the school's router.
- Fingerprints and faces stay on the device. The portal only receives the person's number on the device and the time, and asks the device for nothing else.
- Only devices the office has approved (by serial number) are accepted. A new device appears under Staff, Devices, waiting; it keeps its scans and sends them once approved, so none are lost.
- The office keeps the staff list: each person's device number, job, and optionally their teacher login. Scans from a number nobody has yet are kept and shown, and count for the person once the number is given to them.
- The first scan of the day is the arrival and the last (at least 10 minutes later) the departure, so devices that do not say "in" or "out" work too. Late means arriving after the start time (default 07:30) plus any grace minutes. Absent means no scan on a school day, taken from the term calendar, so weekends, holidays and vacations never count.
- Daily register, a summary for any dates (present, absent, late, minutes late) with a PDF, and each person's last 30 days. The office can add a missed clock-in or clock-out by hand, with a reason; it is marked "by hand" with the name of who added it. Device scans cannot be changed.
- A teacher linked to the staff list sees their own clock-ins for the week when they sign in to the portal.
- No device yet? `python scripts/fake_device.py --pin 12` pretends to be one.

**Data retention (students who leave)**
- The office marks a student as left (Students, "Leaves"), with the date and reason. They leave class lists, teachers' rosters and new bills; the parent still sees the records, and unpaid fees stay on the list of who owes. Re-admitting brings everything back.
- Each kind of record is kept for the school's period after leaving, then deleted automatically by the server once a day: attendance 2 years, results and report cards 2 years, fees and payments 6 years (all changeable on the Data retention page). When nothing is left, the student is deleted completely, with the parent's login if it was their last child here, and their name, earlier names and the parent's are taken out of the activity log, whose entries are kept. Activity-log entries are themselves deleted after 6 years.
- The Data retention page shows what is due in the next three months. `python -m app.cli purge --dry-run` lists what would be deleted now.
- The full record (details, attendance by term, every report card and fee statement) downloads as one PDF, for the office and for the parent (whose copy has only published report cards), for example for a new school.
- Under Ghana's Data Protection Act (Act 843) the school is responsible for choosing periods it can justify, and for registering with the Data Protection Commission.

**Help and the Help assistant (everyone)**
- "Help" at the top of every page opens a guide written for the person's role (office, teacher, parent), with links to the right pages: `backend/app/help/*.md`. Keep these files up to date when pages change.
- With an AI provider set up, people can also ask questions ("How do I record a payment?", "Where is my child's report card?") and get short steps with links. It works with any provider that offers the common OpenAI-style chat API (OpenAI, Google Gemini, Mistral, Groq, DeepSeek, OpenRouter, or Ollama on your own server), chosen with `ASSISTANT_API_URL`, `ASSISTANT_MODEL` and `ASSISTANT_API_KEY` in `.env`. Without a key, the Help page shows the guide only.
- It only helps with using the portal. It is given the guide for the person's role and their question, never their name, email, or any student, attendance, results or fee record, so it cannot see or change data. The page asks people not to type private details.
- Answers are shown safely: no HTML from the AI is let through, and only links to pages of this portal work (no links to other sites). People can ask 30 questions a day each (`ASSISTANT_DAILY_QUESTIONS`). Conversations are kept for one day, then deleted, and "Start over" clears them at once. As the portal uses no JavaScript, the answer appears after the page reloads, in a few seconds.

**Not built:** online payment of fees (needs a provider account). Face recognition was dropped from the plan.

## How it fits together

```
 Teacher's phone (Expo app)                School server (FastAPI)              Parents and office
 ┌───────────────────────────┐   HTTPS     ┌────────────────────────┐   HTTPS    ┌──────────────────┐
 │ tick → saved on phone     │ ──────────▶ │ /api  sync, rosters    │ ◀───────── │ web portal       │
 │ queue → sends when online │ ◀────────── │ /portal  pages         │            │ (no JavaScript)  │
 └───────────────────────────┘             │ PostgreSQL             │            └──────────────────┘
                                           └────────────────────────┘
```

- `backend/`: FastAPI, SQLAlchemy, Alembic migrations, PostgreSQL (SQLite for development).
- `mobile/`: Expo (React Native) and TypeScript. The offline logic is in `mobile/src/sync/` and has no React Native code in it, so it is tested in plain Node.

## Run the server

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt

export COOKIE_SECURE=false          # only because local development is plain http
export SECRET_KEY=$(python3 -c "import secrets; print(secrets.token_urlsafe(48))")

alembic upgrade head                # creates school.db (SQLite) by default
python -m app.cli create-admin --email you@yourschool.edu.gh --name "Your Name"   # asks for a password
python -m app.cli seed-demo         # optional: fake classes, a teacher, students, a term, results and fees to try it with
uvicorn app.main:app --reload
```

Open http://localhost:8000/portal. Passwords are never taken on the command line: type one at the prompt, set `ADMIN_PASSWORD`, or add `--generate`. An admin who forgets their password is reset with `python -m app.cli reset-password --email ...` (the web portal deliberately cannot reset admins).

For PostgreSQL set `DATABASE_URL=postgresql+psycopg://user:password@host:5432/school`.

### Online, for real use

**[DEPLOY.md](DEPLOY.md)** is the step-by-step guide to putting the portal on a rented server. `docker-compose.yml` runs the database (PostgreSQL), the portal, Caddy for HTTPS (a free Let's Encrypt certificate, renewed by itself) and a nightly database backup, all on one server:

```bash
sh deploy/setup-server.sh     # installs Docker, opens ports 80/443, writes .env with random secrets
nano .env                     # set DOMAIN, PORTAL_URL, SCHOOL_NAME
docker compose up -d --build
docker compose exec backend python -m app.cli create-admin --email you@yourschool.edu.gh --name "Your Name"
```

Backups land in `./backups` on the server (copy them elsewhere too); `deploy/restore.sh` puts one back.

### On a phone's home screen

Parents and staff can add the portal to their phone's home screen (Android: menu, then Add to Home screen; iPhone: Share, then Add to Home Screen). It then opens full screen with the school's icon, like an app, with nothing to install. The icon is in `backend/app/static/icons/`; replace the PNG files with the school's own logo at the same sizes to change it.

## Run the mobile app

```bash
cd mobile
npm install
EXPO_PUBLIC_API_URL=http://192.168.1.20:8000 npx expo start     # your computer's address on the Wi-Fi
```

In PowerShell on Windows, set the address first instead:

```powershell
$env:EXPO_PUBLIC_API_URL = "http://192.168.1.20:8000"
npx expo start
```

Without `EXPO_PUBLIC_API_URL` the app looks for the server at `10.0.2.2`, which only works in the Android emulator. The phone must be on the same Wi-Fi; check it can open `http://<your address>:8000/health` in its browser first. If it cannot, allow ports 8000 (server) and 8081 (Expo) through the firewall on private networks. If the QR code does not load the app, try `npx expo start --tunnel`.

Scan the QR code with Expo Go. Use `https://` in production: iOS and Android block plain http in release builds by default. Before building for the app stores, change `com.example.schoolattendance` in `app.json` to your own identifier, and build with EAS (`npx eas-cli@latest build`).

## How the offline sync works

1. A tick is written to the phone's storage first, with a fresh id and the exact time it was made.
2. The app tries to send it soon after the tick, when the connection returns, and when the app is opened or brought back to the screen. If a try fails it waits 5s, 10s, 20s and so on, up to 5 minutes between tries.
3. The server saves each tick under its id. If the same tick arrives twice (the reply got lost), it answers "duplicate" and nothing is stored twice.
4. A tick leaves the phone only when the server confirms it. A tick the server refuses (wrong class, phone clock wrong) is moved to a "not accepted" list the teacher can see, with the reason, not thrown away.
5. A Wi-Fi sign-in page that answers `200 OK` with HTML is treated as "no connection", never as "saved".
6. An expired sign-in keeps every tick and asks the teacher to sign in again. Ticks are kept per teacher, so a shared phone never sends one teacher's ticks under another's name.

Once a tick has reached the school the teacher cannot undo it; the office removes mistakes from the Attendance page.

## Security

- Passwords: bcrypt. Accounts lock for 15 minutes after 5 wrong passwords. Resetting or changing a password signs out every other session.
- One internet address with 30 wrong passwords in 15 minutes, across any accounts, must wait before signing in again (correct passwords never count). The limit is generous on purpose: many phones on a mobile network can share one address. Both numbers are settings (`LOGIN_IP_MAX_FAILURES`, `LOGIN_IP_WINDOW_MINUTES`).
- **Activity log**: every change made by a signed-in person (office, teachers, parents) is written down automatically, in the same transaction: who, when, from which address, and old and new values (for example "class score: 20.0 -> 25.0", "void reason: Wrong child"). The office reads and searches it under Activity; nobody can change or delete it from the portal. Passwords are never written, only that one changed. Teachers' attendance ticks are not logged one by one (each tick already records who made it), but the office removing one is. It works at the database session (`backend/app/audit.py`), so new pages are covered without extra code.
- Parents get a 404, not a 403, for a child that is not theirs, so ids cannot be probed.
- Portal forms use CSRF tokens. The portal sends no JavaScript at all, and its content security policy forbids scripts, inline styles and framing.
- Set `SECRET_KEY` in production (a random one is generated on each start otherwise, which signs everyone out). With several server processes, every process must share the same value.
- The server never stores fingerprints or face images.

## Tests

```bash
cd backend && pytest                         # 201 tests, SQLite
TEST_DATABASE_URL=postgresql+psycopg://user:pw@localhost:5432/test_db pytest    # same tests on PostgreSQL
cd mobile && npm test && npm run typecheck   # 51 tests on the sync logic (3 more are skipped without a server)
./scripts/e2e.sh                             # real server + the phone's queue: offline, reconnect, lost replies, refusals (all 54)
```

Backend tests drop and recreate tables, so they ignore `DATABASE_URL` on purpose and only use `TEST_DATABASE_URL` or a temporary file.

On Windows, run `e2e.sh` from Git Bash and point it at the virtual environment's Python:

```bash
PYTHON="$PWD/backend/.venv/Scripts/python" bash scripts/e2e.sh
```

## What was and was not checked

Checked: all of the above tests, the migration on SQLite and PostgreSQL 16, the portal in a headless browser (phone and desktop sizes, no CSP violations), and the Android JavaScript bundle building from the real source.

Also checked on Windows 11 with Python 3.12 and Node 24: all the tests above, including `e2e.sh`. By hand with the demo accounts: the teacher app on a real phone through Expo Go, the parent and office portals in a browser, and the lockout after 5 wrong passwords.

Report cards (milestone 2): the tests above; the new migration on SQLite, on an existing database and down and up again; the printed cards in Microsoft Edge, saved as PDF (one A4 page per card, for graded and descriptive classes) and at phone width (no sideways scrolling); the downloaded PDFs opened and checked page by page.

School fees: the tests above; the migration on SQLite, on an existing database and down and up again; the fee pages and the receipt, statement and arrears PDFs opened and checked.

Hosting: every migration on PostgreSQL 16 (from the first schema with data, up, down and up again), all backend tests on PostgreSQL 16, a backup and restore round trip with the same `pg_dump` and `psql` commands the backup scripts use, `docker-compose.yml` checked with `docker compose config`, and the Caddyfile run with Caddy 2.8 in front of the portal (HTTPS, compression, the redirect from http, a parent signing in, the home-screen manifest).

**Not checked:** the containers themselves were not run, because Docker could not run on the development computer. The first real `docker compose up` on the server is the remaining test, and DEPLOY.md says what to look for. SMTP email and the `eas build` step were not run. The report card and fee pages have not yet been tried by hand by a teacher or the office.

## Decisions and next steps

- **The sample report card's scale disagreed with its own grades** (82.8 was marked B2 although 80 to 100 is A1). The app starts with that scale split into single grades (A1 80+, B2 75+, B3 70+, C4 65+, C5 60+, D6 50+, F9 below 50), and the office can change it on the Grading scale page. Changing it also changes older cards when they are printed again.
- **The class score and exam split** (30 and 70 by default) is set under School details and cannot be changed once any score is entered.
- **Teachers enter results on the web portal, not in the mobile app**, because results are entered at a desk and need no offline queue.
- **Offline duplicates are resolved when reading.** If two teachers tick the same student, both are stored; the portal shows the first arrival and the last departure.
- **The mobile app uses plain state for its four screens, by choice.** `mobile/AGENTS.md` comes from the Expo template and suggests Expo Router; switch to it if the app grows.
- **The teachers' app icon and splash** are the portal's register-and-tick mark on navy (`mobile/assets`, drawn to match `backend/app/static/icons`). Replace them with the school's logo at the same sizes if wanted.
- **`npm audit` reports issues in Expo's and React Native's build tools** (the Expo command line, the Metro bundler, config plugins). They run on the computer that builds the app, not in the app on phones; `npm audit fix --force` would install incompatible Expo versions. Update Expo (`npx expo install expo@latest --fix` within the same SDK) when fixes are released.
- **Staff attendance was built and tested without a real device**, against the push protocol as ZKTeco devices speak it (and a simulator, `scripts/fake_device.py`). Brands that only offer their own software or connection (some Hikvision, Suprema or Anviz models) would need extra work; check for "ADMS", "push" or "cloud server" before buying. The first real device is the remaining test.
- **Devices that cannot do HTTPS** may send to `http://<domain>/iclock/...`; only that path is served over plain http, everything else is redirected to https. Scans are then not encrypted on the way (only a staff number and a time). Use HTTPS on the device when it has the option.
- **Next milestone:** face recognition for classrooms, with parental consent.
- **Still to do before launch:** a provider account for online fee payments (Paystack or Hubtel) if wanted; the app store identifier (`com.example.schoolattendance` in `mobile/app.json`) and the `eas build`; and outside monitoring that checks `https://<domain>/health` every few minutes and emails someone when it fails (any uptime service does this).
- **Face recognition** was in the original plan and has been dropped.

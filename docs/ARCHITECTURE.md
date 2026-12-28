# Cedar Clinic architecture

This document covers what the README doesn't: how a request moves through the app, the data model, the security model, the main decisions (and the options that were rejected), known limits, and what would come next.

## Request flow

### Finding free times

Free times are computed, never stored. `Doctor.free_slots_by_day(days)` walks the doctor's `WorkingHours` for each day, stepping by `slot_minutes`, and drops slots that are already booked or in the past. It needs at most two queries however many days it covers: one for the working hours (or none when they were prefetched) and one for the booked appointments in those days.

- **Doctors list (`/`).** Shows each doctor's next three free times and the three soonest appointments across all doctors, looking 21 days ahead (`LOOKAHEAD_DAYS`, capped by the booking window). The dial at the top gets the same free times as JSON (`_dial_data`): up to seven doctors and the next five days that have any. Working hours are prefetched and the bookings for every listed doctor are loaded in one query, so the page costs a fixed number of queries rather than one per doctor per day.
- **Booking page (`/doctors/<id>/`).** A three-week calendar shows how many free times each day has, and the selected day's times are grouped into morning, afternoon and evening. `available_slots(day)` is the one-day form of the same function and is used to re-check a day after a failed booking. A time that arrives in the link (`?time=`) is shown as picked only if it is still free.

### Booking a slot

1. The patient picks a time on `/doctors/<id>/`.
2. The patient submits the form (POST, CSRF-protected, login required). The view calls `booking.services.book_appointment`, which holds all the booking rules.
3. Inside one transaction, the service:
   - checks the date is inside the booking window (`BOOKING_WINDOW_DAYS`),
   - locks the patient row and then the doctor row with `SELECT ... FOR UPDATE`, so concurrent bookings by the same patient or for the same doctor run one after another (always in that order, so two bookings can't deadlock),
   - checks the slot is still free and that the patient has no other booking that overlaps it (visits differ in length, so the check compares start and end),
   - inserts the appointment. If the database's unique constraint rejects it, the `IntegrityError` becomes a friendly "that time was just taken" message.
4. The confirmation email is queued with `transaction.on_commit`, so no email is sent for a booking that rolled back.
5. The new appointment's id goes into the session, and "My visits" uses it once to show that visit as a freshly stamped card.

### Reminders

`send_due_reminders` finds booked appointments that start within `REMINDER_HOURS_AHEAD` and have no `reminder_sent_at`. It claims each visit with a conditional `UPDATE ... WHERE status = 'booked' AND reminder_sent_at IS NULL` and only then sends the email, so two overlapping runs can't both send. A failed send clears the mark and it is retried on the next run. If the process dies between the two steps, that one reminder is lost, which is better than emailing a patient twice.

The same function is triggered three ways, depending on where the app runs:

| Where | Trigger |
|---|---|
| Docker Compose | a `reminders` service running a loop |
| Kubernetes | the `send-reminders` CronJob, every 10 minutes |
| Vercel | Vercel Cron calls `/internal/cron/send-reminders` once a day with `Authorization: Bearer $CRON_SECRET` |

### Front desk

Staff open `/staff/?date=...` for a day view with counts per status and the day's visits grouped by doctor (cancelled visits are counted but not listed). `_day_sheet` also places each visit on a shared time axis, in percent, so the timeline is plain HTML and CSS. They change a visit's status with a POST to `/staff/appointments/<id>/status/`. Cancelling from here goes through `cancel_appointment(by_staff=True)`, which skips the "only future visits" rule that applies to patients. Only a booked visit can change status, so a second click or a stale tab never emails the patient twice.

### Made-up visits on the demo

`booking/demo.py` keeps the public demo's front desk busy. `refresh_demo_visits` gives each doctor four visits on today and the next open days (three days in all, so a missed run leaves no gap), from twenty made-up patients. It deletes made-up visits older than a week and does nothing on days that already have enough.

- It runs in the daily Vercel cron call when `DEMO_VISITS` is on, and in `seed_demo`, which production runs after each deploy.
- Finished visits are marked completed, with the odd no-show, when the job runs and when someone opens the front desk. The last 90 minutes stay unmarked, so a visitor has visits to mark. That is a write on a GET request, accepted because it only touches made-up rows and only on the demo.
- The made-up patients have no email address and no usable password, so nothing is sent and nobody can log in as them. Visitors' own bookings are never touched, and if both want one time the unique index keeps the visitor's.

## Front end

Pages are rendered by Django and work without JavaScript. Two small scripts add to them, with no framework and no build step.

| File | What it does |
|---|---|
| `static/js/dial.js` | Draws the trunk slice as SVG and handles picking a time on it. It knows nothing about the pages. |
| `static/js/app.js` | Connects the dial to each page, and runs the portfolio notice, the cancel dialog and one-submit-per-click. |
| `static/css/app.css` | All styles. Colours are variables with a dark set, and nearly all motion sits in one block at the end that applies only when the visitor hasn't asked for reduced motion. |

- **Reading the dial.** The face covers twelve hours from 09:00 (earlier if a doctor starts earlier). Each ring is a doctor, and a mark is as long as the visit. A pointer snaps to the nearest ring and free time, so small marks are easy to hit on a phone.
- **Keyboard and screen readers.** The home dial is one slider: arrow keys step through the free times and Enter opens the booking. The dials on the doctor page and the cards repeat what the text and time buttons already say, so they are hidden from screen readers.
- **Without JavaScript.** The home page shows the three soonest times as links, and the time buttons are ordinary radio inputs.
- **Moving between pages.** Cross-document view transitions carry the doctor's name from the list to their page. Browsers without them load the page normally. The opt-in is inline in `base.html`, because the browser may check for it before `app.css` has loaded.
- **Portfolio notice.** `base.html` holds a `<dialog>` that opens once per browser session (`sessionStorage`), and the footer says the same on every page.

## Data model

```
Specialty 1───* Doctor 1───* WorkingHours (weekday, start_time, end_time)
                  │
                  1
                  │
                  * Appointment *───1 User (patient)
                     date, start_time, end_time, reason,
                     status: booked | cancelled | completed | no_show,
                     holds_slot (True or NULL), reminder_sent_at
```

- Slots are not stored. They are computed from `WorkingHours` and `slot_minutes` (see "Finding free times"), so changing a doctor's hours takes effect at once and there is no slot table to keep in sync.
- `Appointment` has an index on `(status, date)` for the dashboard and the reminder query.
- Doctors use `on_delete=PROTECT`, so a doctor with appointment history can't be deleted by accident. Set `is_active` to false instead.

## Security model

- **Patients** must log in to book, and they only see and cancel their own appointments. A cancel request for someone else's appointment returns 404.
- **Staff** (`is_staff`) get the front-desk dashboard and the Django admin, protected by `staff_member_required`.
- All state changes are POST-only and CSRF-protected. Cookies are `Secure` when debug is off, sign-up follows `?next=` only to a path on this site, and the app trusts `X-Forwarded-Proto` from the proxy in front of it.
- The cron endpoint is disabled (404) unless `CRON_SECRET` is set. When it is set, the bearer token is compared in constant time.
- Secrets come only from environment variables. Without `DJANGO_SECRET_KEY` the app refuses to start unless debug or test mode is on.
- Database traffic to hosted MySQL uses verified TLS (`ssl-mode=VERIFY_IDENTITY`, CA bundle from certifi).
- The Docker image runs as a non-root user.

## Key decisions

### Double booking is blocked by the database, not only by code

**Chosen:** a unique constraint on `(doctor, date, start_time, holds_slot)`. `holds_slot` is `True` while an appointment is booked and `NULL` otherwise. Unique indexes allow many `NULL`s, so any number of cancelled appointments can share a slot, but only one booked appointment can.

**Rejected:**
- *A partial unique index (`WHERE status = 'booked'`).* This is the obvious design, but MySQL doesn't support partial indexes. Django doesn't create conditional constraints on MySQL and only shows a system-check warning.
- *Code checks only.* Two requests can both see the slot as free before either one inserts. The row lock covers that in normal use, and the constraint is the guarantee for any path that doesn't lock, such as adding an appointment by hand in the Django admin.

### Free times computed in batches

**Chosen:** compute free times for a range of days per doctor in Python, from one bookings query and prefetched working hours.

**Rejected:**
- *A stored slot table.* Every change to working hours or visit length would need a migration of future slots, and the table would have to stay in sync with bookings.
- *Calling `available_slots(day)` for each day.* The first version did this. The redesigned doctors list shows three weeks for every doctor, which would have meant one query per doctor per day.

### A dial instead of a list of cards

**Chosen:** the home page opens with every doctor's free times on one clock face, drawn as a slice of cedar. It answers the visitor's real question, which is when they can be seen and by whom, and it gives the clinic a look of its own. The rows below hold the same times as ordinary links.

**Rejected:**
- *A charting library or canvas.* The dial is a few arcs, and SVG gives crisp marks at any size and CSS animation for free.
- *A 24-hour face.* It is unfamiliar as a clock, and half of it would always be empty.

### One service module for all business rules

Views, the admin's cancel action, the management commands, the cron endpoint and the tests all call `booking/services.py`. Cancelling from the admin sends the same email as cancelling from the site, because both use `cancel_appointment`.

### Email failures never break a booking

`emails._send` logs the failure and returns `False` instead of raising. A patient whose booking succeeded shouldn't see an error page because the SMTP server is down. Reminders use the return value to retry later.

### Two MySQL drivers

**Chosen:** `mysqlclient` (C extension, fastest) in the Docker image, and PyMySQL (pure Python) on Vercel, where there is no C toolchain at build time. `config/settings.py` picks whichever is installed. CI runs the full test suite on both: MySQL 8.4 with mysqlclient, and TiDB 8.5 with PyMySQL only, which matches production.

### Free hosting: Vercel Hobby + TiDB Cloud Starter

The demo must cost nothing and need no card. Options tried, in order:

| Option | Why it was dropped |
|---|---|
| Render | asks for a card even on the free plan |
| Aiven MySQL | no free MySQL for new accounts, only a 30-day trial |
| Hugging Face Docker Space | Docker Spaces are paid on this account |
| **Vercel + TiDB Cloud** | **chosen**: no card, $0 spending limit on TiDB, MySQL-compatible |

What changed to fit serverless:
- `api/index.py` exposes the WSGI app as a Python function, and `vercel.json` rewrites every path to it.
- Persistent DB connections are off (`conn_max_age=0`), because functions don't share a pool between requests.
- There is no `collectstatic` step. WhiteNoise serves static files from the app folders.
- Migrations can't run inside a build, so `migrate-production.yml` runs them from GitHub Actions after CI passes on `main`.
- The reminder loop became an authenticated cron endpoint.

Docker Compose and Kubernetes stay the main way to run the full stack. Vercel is only the free public demo.

### Kubernetes manifests with Kustomize, tested on kind

Plain manifests plus Kustomize keep it readable without Helm templating. CI deploys them to a real kind cluster on every push, waits for the migrate Job and the rollout, checks `/healthz` and runs the CronJob once, so the manifests can't quietly rot.

## Known limits

- **Reminders on Vercel run once a day.** The Hobby plan allows only daily cron jobs, so a patient gets the reminder somewhere between 0 and 24 hours before the visit, not at exactly 24 hours. Compose and Kubernetes run it every 10 minutes.
- **`DEMO_VISITS` must stay off for a real clinic.** It is on by default only on Vercel, which hosts nothing but the demo.
- **No real email on the live demo.** With no SMTP provider configured, emails go to the function logs. Setting the `EMAIL_*` variables for any SMTP service turns them on.
- **One clinic time zone.** All times use `CLINIC_TIME_ZONE`. Patients in other time zones see clinic time.
- **The doctors list looks only 21 days ahead.** A doctor with nothing free in that time shows no next free time, even if the booking window is longer.
- **The dial shows twelve hours.** Times beyond twelve hours after the first one are left off it, but the doctor's page lists them all.
- **Fixed-length visits.** Every visit with a doctor is `slot_minutes` long. There are no visit types of different lengths.
- **Cold starts.** The first request after a quiet period on Vercel can take a few seconds.
- **Demo secrets in `k8s/`.** The Kustomize secret generator holds demo values and must be replaced for a real cluster.

## What I'd do next

- Visit types with their own length, and a buffer between visits.
- Doctor leave and holidays that hide slots for a date range.
- SMS or WhatsApp reminders next to email.
- A waiting list that offers a cancelled slot to the next patient.
- Calendar invites (`.ics`) attached to the confirmation email.
- Rate limiting on sign-up and login.

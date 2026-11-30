# MedSpan prototype — provider capacity and patient matching

A small Django prototype for the MedSpan Founding CTO case study. A patient (or a referrer acting
for one) describes a knee-replacement need. The prototype then shows which providers have
**potentially** suitable capacity and why, and lets them send an information request to the
provider. The provider sees the request in an admin console and replies there.

All data is synthetic. Nothing in this prototype is a clinical recommendation or a booking.

## Run it locally

Requires Python 3.12+.

Create a fresh virtual environment. Supply DJANGO_SECRET_KEY through your private environment before running Django or pytest. Use a separate, randomly generated value for each installation.


```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo      # resets and loads the demo data
.venv/bin/python manage.py runserver
```

- Patient site: http://127.0.0.1:8000/ (sign in at `/account/login/`)
- Provider / MedSpan console: http://127.0.0.1:8000/admin/

After seeding, set each required password with `python manage.py changepassword USERNAME`. Reseeding disables all demo passwords.

Patients and staff sign in separately. Patient accounts can't open the console, and staff
accounts can't use the patient sign-in.

**Patient and referrer logins** (patient site):

| Email | Story in the demo data |
| --- | --- |
| `amelia@example.org` | 3 requests: one unread "assessment offered" reply, one "needs more information", one just sent |
| `oliver@example.org` | 2 requests: one opened by Provider A and awaiting a reply, one declined |
| `sam@example.org` | Care coordinator; 1 request to Provider A, unopened for over 48 hours |

**Console logins:**

| Login | Role |
| --- | --- |
| `admin` | MedSpan staff: sees everything and verifies providers |
| `providera` | Provider A (Clínica Atlântica, Porto) |
| `rheinhoehe` | Klinikum Rheinhöhe, Cologne |
| `sierraclara` | Hospital Sierra Clara, Valencia |
| `wisla` | Centrum Ortopedii Wisła, Kraków |
| `mavikiyi` | Mavi Kıyı Orthopaedic Hospital, Izmir |
| `nordicjoint` | Nordic Joint Clinic, Gothenburg |

Each provider login sees only its own profile, offers and enquiries.

Run the tests with `.venv/bin/pytest`.

To regenerate screenshots, set MEDSPAN_PATIENT_PASSWORD (Amelia), MEDSPAN_PROVIDER_PASSWORD (providera), and MEDSPAN_ADMIN_PASSWORD (admin) in the capture process environment to match the local accounts. With the server running, use
`.venv/bin/python docs/capture_screenshots.py`. This needs `pip install playwright` and
`python -m playwright install chromium`.

By default the app uses SQLite. To use PostgreSQL, supply DATABASE_URL through the environment.


## Deploy (Render)

`render.yaml` defines a web service and a free Postgres database. Push the repo to GitHub, then
choose **New → Blueprint** in Render and select the repo. `build.sh` installs dependencies,
collects static files (served by WhiteNoise) and runs migrations. Builds do not reset data.
For a new disposable demonstration only, explicitly run `python manage.py seed_demo` once
after migration. That command deletes and replaces demo records; do not run it against
data you need to preserve.
The app runs under gunicorn with `DJANGO_DEBUG=0`, secure cookies, an HTTPS redirect and HSTS.

## Demo script (about 2 minutes)

1. **Find care** → keep *Total knee replacement*, set *Patient lives in* to United Kingdom, tick
   *Patients on blood thinners* and *English*, enter a budget of 13000 → **Find potential matches**.
2. The results come in three groups:
   - **Meets every must-have**: Provider A, Kraków and Cologne. Kraków carries an
     expired-accreditation flag.
   - **Needs checks**: Valencia has not said whether it accepts patients on blood thinners. Its
     availability is also stale and its accreditation is self-reported. Izmir has almost no
     usable data: unknown capacity, no price, an earliest date in the past, and an unverified
     profile. It scores 12%.
   - **Excluded**: Gothenburg has 0 open slots, and the reason is shown. Add a maximum travel
     distance of 2500 km and Izmir moves to Excluded as well.
3. Open **Provider A** to see every rule, its points, the data-quality flags and the raw
   published data. Sign in as `amelia@example.org` (or create an account) and send a request; consent is required.
4. Log in as `providera` in the console and open the enquiry. Opening it marks it *viewed*.
   Reply, then set the status to *Remote assessment offered*.
5. Reload the patient's status page to see the reply, the progress steps and the audit history.

## How it is built

```
core/
  matching.py   Pure-Python matching engine (no Django). Hard filters, preference scoring, flags.
  services.py   Turns models into engine inputs, runs matches, creates enquiries and audit events.
  models.py     Procedure, Provider, Accreditation, CapacityOffer, CareNeed, Enquiry, EnquiryEvent.
  views.py      Patient journey: search → results → offer detail + request → status page.
  admin.py      Unfold console with per-provider access control.
  management/commands/seed_demo.py   Synthetic data with deliberate gaps and conflicts.
  tests/        Engine unit tests and end-to-end flow and access tests.
```

- **Stack:** Django 6.1, server-rendered templates with hand-written CSS (no JS framework),
  django-unfold for the admin, SQLite by default or Postgres via `DATABASE_URL`, and pytest.
- **Why Django alone:** one deployable. The ORM, migrations, auth, permissions and admin are built
  in, which leaves the time for the matching logic and the trust features.

### Matching

1. **Hard requirements** each come out as *pass*, *fail* or *unknown*:
   - the procedure is offered and the offer is active;
   - each required clinical capability;
   - open capacity;
   - the patient's deadline, maximum travel distance and strict budget, when they set them.

   Any *fail* puts the provider in **Excluded**, which is shown with the reason. Any *unknown*
   puts it in **Needs checks**. Otherwise it is a **Potential match**.
2. **Preferences** earn points: price 25, language 20, waiting time 20, verified accreditation
   20 and distance 15. Budget and language are included only when supplied; waiting time,
   accreditation and distance are default ranking criteria. Unknown outcomes earn 0 points
   but still count towards the total. A missing price bound stays unknown: minimum-only
   prices are shown as "From", maximum-only prices as "Up to". A known upper bound within
   budget can prove affordability; an unknown upper bound cannot earn full price points.
   The strict-budget filter checks the lowest published price, not a guaranteed final quote.
3. **Flags**:
   - availability not confirmed in the last 30 days;
   - profile not verified in the last 180 days;
   - self-reported or expired accreditations;
   - conflicts: an earliest date in the past, an inverted price range, or an accreditation
     marked verified that has expired.

   Conflicting values are treated as unknown.

### Data quality

- Nullable fields mean *unknown*.
- Capabilities are a `{code: true/false}` dict, and an undeclared capability counts as unknown.
- Each offer and profile stores when it was last confirmed. When provider staff change slots or
  dates, today's date is stamped as the confirmation date.
- Only MedSpan staff can mark an accreditation or a profile as verified.
- If provider staff change an accreditation's body, expiry or evidence, it becomes
  self-reported again and its verification date is cleared until MedSpan rechecks it.
- Availability confirmation requires a CSRF-protected POST and permission for that provider.
- Capabilities must be an object of supported codes and boolean values. Existing malformed
  records are flagged and treated as unknown rather than crashing patient searches.
- A request remains private if its patient account link is missing. Only MedSpan superusers
  may access ownerless requests. Repeated submissions for the same patient, need and offer
  reuse the original request without another notification or event.
- Every enquiry stores a snapshot of the match explanation exactly as the patient saw it, plus an
  append-only audit trail.

### Real vs simulated

| Real | Simulated or left out |
| --- | --- |
| Matching, data storage, enquiries, provider replies, audit trail, role-based access | Email delivery: notification emails are printed to the server console |
| Patient accounts, portal with unread updates, provider and MedSpan dashboards | Password reset and email verification |
|  | Document upload, payments, translation and currency feeds (fixed demo rates) |
|  | Waiting-list overflow use case |

The request page shows the latest provider reply and an event timeline, not a full conversation
or historical reply contents. Patients cannot reply or upload records here; providers should
explain a secure next step when asking for more information. Opening a request updates the
portal without email; a status change or reply triggers a simulated email.

## Technical note and verification

The technical note is [docs/technical-note.html](docs/technical-note.html), with the component
diagram in [docs/architecture.svg](docs/architecture.svg). The note records assumptions,
matching trade-offs, privacy boundaries and a phased 90-day validation plan.

Migration `0004_unique_patient_need_offer` adds database protection against duplicate owned
requests. Apply migrations before running the updated application. Existing duplicate groups
must be reviewed and resolved before that constraint can be applied; the migration does not
delete requests. No migration is applied merely by editing these files.

## Vercel client demo

Vercel configuration and Python 3.14 selection are included. Use the repository root and a dedicated PostgreSQL 15+ database. Cloud settings
require a private secret key, disable debug mode and trust exact deployment domains.
See [Vercel deployment instructions](docs/VERCEL-DEPLOYMENT.txt) for environment
variables, migration and demo-account preparation, approval steps and smoke checks.
Vercel builds do not run migrations or reset demo data.

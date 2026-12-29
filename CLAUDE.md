# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

**Chronos** (named SDBTimeline until 2026-10-09 — the older design docs and the
first migrations still say so) is a single-app Django 6.1 site that holds the chronology of a real bathroom-renovation
legal dispute: quotes, invoices, photographs of defective work, an architect's opinion, consumer-body
correspondence, formal demand letters. The **local** database on the dev PC holds the case as it
was built by hand — 30 events and 77 documents, the only copy. **Production
(`chronos.foxugly.com`, live since 2026-10-09) started empty on purpose**: the owner refills it
by forwarding mail to the dossier's alias, the PC data was not transferred. Treat data-touching
operations accordingly on both sides: back up (`manage.py sauvegarder`) before any migration, and
prefer failing loudly over guessing when an operation cannot positively identify what it is about
to modify.

The interface is **French, Dutch and English** (since 2026-10-08). French is the *source*
language: every msgid is the French text, written in the code as before. See *Architecture:
translations* before adding or changing any user-visible string.

## Commands

The project is Windows-first locally. `.venv` was built with the interpreter at
`C:\Users\Renaud\AppData\Local\Python\pythoncore-3.14-64\python.exe` (Python 3.14.4) — a previous
`.venv` pointed at a path from another machine and was unusable, so always invoke the venv's own
Python explicitly rather than relying on a `python` on PATH.

**`DJANGO_DEBUG=True` is now required for every local command.** `DEBUG` no longer defaults
to `True` (it used to fail open), and without `DEBUG` the settings refuse to start on the
development `SECRET_KEY`. Set it once per shell:

```powershell
$env:DJANGO_DEBUG="True"
.\.venv\Scripts\python.exe manage.py runserver
.\.venv\Scripts\python.exe manage.py test events admin_2fa   # whole suite (as CI)
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run   # must say "No changes detected"
```

Without it you get `ImproperlyConfigured: DJANGO_SECRET_KEY doit être défini…` — that is the
intended fail-closed behaviour, not a broken checkout. Setting `DJANGO_SECRET_KEY` instead also
works, and is what production must do.

**Migration check that actually catches things.** Two commonly-used checks are blind to an
unapplied migration, and the combination has already cost this project a broken login page
(`no such table: account_emailaddress`, because allauth's nine migrations were never applied):

- `makemigrations --check` only detects migrations that have not been **generated**. It says
  "No changes detected" while nine generated migrations sit unapplied.
- `showmigrations events` and `migrate events` are scoped to one app. A third-party app added
  to `INSTALLED_APPS` — allauth here — brings its own migrations that an app-scoped command
  never touches.
- The test suite cannot catch it either: it builds a fresh database and applies everything.

After adding any app to `INSTALLED_APPS`, run **`manage.py migrate`** with no app label, and
verify with **`manage.py showmigrations`** with no app label — the count of `[ ]` lines must be
zero.

Run one module, class, or single test:

```powershell
.\.venv\Scripts\python.exe manage.py test events.tests.test_views
.\.venv\Scripts\python.exe manage.py test events.tests.test_views.ViewAccessTests
.\.venv\Scripts\python.exe manage.py test events.tests.test_views.ViewAccessTests.test_timeline_hidden_from_stranger -v 2
```

Tests use the MD5 password hasher (`config/settings.py`, only when `sys.argv[1] == "test"`): PBKDF2
was 97 % of the suite's time (14 min → 13 s). A test checks it does not leak outside `manage.py test`.

Linter: **ruff 0.17.7** (`requirements-dev.txt`, kept at the fleet's version by Dependabot — the test only
checks it is pinned; rules in `ruff.toml` — the pre-0.16 default set),
run by the CI `lint` job: `.\.venv\Scripts\python.exe -m ruff check .`. No formatter, no front-end
build.

Dependencies: direct ones (ranges) live in **`requirements.in`**; **`requirements.txt` is a hash-pinned lock**
generated from it by uv for Linux / Python 3.14 (production), and it is what the deploy installs
(`--require-hashes --no-deps`, then `pip check`). After editing `requirements.in`, regenerate the lock with the
command in its header:
`uv pip compile requirements.in --generate-hashes --python-version 3.14 --python-platform x86_64-unknown-linux-gnu -o requirements.txt`.
On Linux (CI, prod) install in **two steps** — one hashed line puts pip in hash-checking mode for the whole
install, and the dev file has no hashes: `pip install --require-hashes -r requirements.txt` then
`pip install -r requirements-dev.txt`. **On Windows the lock does not install** (it lacks `tzdata`, a
Windows-only Django dependency), so locally use the ranges:
`.\.venv\Scripts\python.exe -m pip install -r requirements.in -r requirements-dev.txt`.

### Backups

**Before any migration, run a backup** — it replaced the hand-made `*.backup-*` copies, deleted on
2026-10-08 after checking that every file they held was still in `media/`:

```powershell
.\scripts\sauvegarde.ps1                       # or: manage.py sauvegarder [--destination D] [--garder N]
```

`manage.py sauvegarder` writes `sauvegardes/AAAAMMJJ-HHMMSS/` (SQLite backup API snapshot +
full copy of `media/` + `manifeste.json`), **re-reads it** (`PRAGMA integrity_check`, SHA-256 of
every file against the source) and only then renames it from `.partiel`. Rotation keeps 14
(`SAUVEGARDE_GARDER`) and only ever counts or deletes directories named exactly
`\d{8}-\d{6}` — never `.partiel`, never anything else in the folder.
The Windows task **"Chronos - sauvegarde"** runs the script daily at 20:00 (catches up at
next boot); results append to `sauvegardes/sauvegarde.log`.

Its tests use `TransactionTestCase`, not `TestCase`, and must stay that way: SQLite's backup API
waits forever on a connection with an uncommitted write, which is exactly what `TestCase`'s
per-test transaction is. The command refuses to run inside an atomic block for the same reason.

## Architecture: the authorization model

This is the part that needs several files to understand, and the part where a mistake is expensive.

**Data shape.** `Dossier` (a case file) → `Event` → `Document`. A `Dossier` has an `owner`
(`on_delete=PROTECT` — deleting the owner of an evidence file must be refused, not cascade) and any
number of `DossierAccess` rows granting another user `Role.READ` or `Role.WRITE`
(`on_delete=CASCADE`, unique per `(dossier, user)`).

**Four invariants. Violating any of them is how a confidentiality leak gets introduced:**

1. **The owner has NO `DossierAccess` row.** Their rights come from `Dossier.owner`. Two sources of
   truth would drift, so there is only one. The consequence is that every rights query must read
   "owner **or** access", never access alone.
2. **Never query `DossierAccess` directly** from a view, helper or template. Go through
   `Dossier.objects.accessible_by(user)` or `Dossier.objects.writable_by(user)`
   (`DossierQuerySet` in `events/models.py`), which already encode invariant 1.
3. **Refusals are `Http404`, never `PermissionDenied`.** A 403 would confirm that a dossier exists.
   This applies to read refusals, write refusals, and unknown ids alike — a reader attempting a
   write-protected view gets 404, not 403.
4. **`Document` carries its own `dossier` FK, and rights derive from it — never from an event.**
   A document may illustrate several events (`Document.events` is many-to-many), so "*the*"
   event's dossier no longer exists; picking one at random would open a leak the moment a
   document were linked across two cases. This **reverses spec decision D3**, which was correct
   only while a document had exactly one event.

   A document is also stored **once per dossier**: `UniqueConstraint(dossier, content_hash)`.
   Uploading the same bytes onto a second event of the same dossier reuses the stored file and
   adds a link. The same bytes in a **different** dossier are *not* a duplicate — a separate
   row and a separate file. Two cases never share bytes, so a deletion in one can never reach
   into the other.

   Removing a document from an event is `document_detach`, not a delete: the link goes, and the
   row and file go only when the last link does. The event comes from the URL, never inferred.
   A document **not linked** to that event is a 404 (both paths, `retirer_piece`): it used to
   journal a removal that never happened, and delete an orphan through any event id.
   **Django does not delete files when a row disappears** — the view removes the stored file
   explicitly. (Four unreferenced `.jpg` files from before this work still sit in `media/`.)

   Deleting an event (`event_delete`, `share_event_delete`, both through `supprimer_evenement`
   in `events/views/evenements.py`) applies the same rule to each of its documents: kept if another event
   still uses it, deleted with its file otherwise. Files are removed in `transaction.on_commit`,
   never before the rows are gone for good. GET only shows the confirmation (it lists which
   documents go and which stay); the deletion is POST. The journal keeps the whole event
   (`instantane`) and each document's name and hash. Its `CourrielImporte` row goes too, so a
   mail imported by mistake can be imported again.

5. **Only the owner shares.** Granting access, inviting an address and minting a share link all
   go through `get_dossier_for_owner`, never `get_dossier_for_write`. A `Role.WRITE` collaborator
   can add evidence; they cannot widen the circle that reads it. The owner also chooses a share
   link's role and its validity (unlimited is allowed) — `events/share_views.py` is a separate
   path that never reads `request.user` and bounds every query to `lien.dossier`.
   After « Créer un lien » the share page opens with `?nouveau=<pk>` and shows that link first,
   with a copy button (`_lien_tout_juste_cree`: bounded to the dossier, active links only). A
   refused form re-renders with its errors (400), never silently — until 2026-10-11 the page did
   not render the required `role` field, so every click was refused without a word. A test now
   submits exactly what the page renders.
   **Share page layout** (2026-11-18): three cards in the order of use — *Personnes ayant accès*
   (each access has an inline role select, `dossier_access_role`, POST, journaled `ACCES_MODIFIE`;
   auto-submits with JavaScript, a « Changer » button without), *Ajouter une personne* (direct
   grant by verified address, then invitation; pending invitations listed, others folded) and
   *Lien de consultation, sans compte* (active links, then « Anciens liens » folded in a native
   `<details>`). « expire bientôt » flags links and pending invitations under 7 days
   (`partage.BIENTOT`). Removing an access, revoking a link and cancelling an invitation ask
   `confirm()` (`data-confirmer`; without JavaScript the form just posts). `invitation_resend`
   re-sends a pending or expired invitation with a **new token** (the old mail stops working) and
   a new 14-day expiry, all-or-nothing with the mail like issuing. A write link shows
   `_alerte_ecriture.html` under its role select (create and edit). Add forms preselect *Lecture*.
   **Seeing and editing a link again** (2026-11-17): the list no longer prints each address; every
   active link has « Voir » (popup: address + copy, `_lien_partage_adresse.html`) and every
   non-revoked link « Modifier » (popup: label, role, validity, `_lien_partage_formulaire.html` +
   `_lien_partage_js.html`). Both buttons are `<a href>` with `data-bs-toggle="modal"`: without
   JavaScript they open `share_link_detail` / `share_link_edit` pages (owner only, 404 otherwise;
   revoked → 404). Validity is a **day** (`ShareLinkEditForm.expire_le`, valid until 23:59:59
   Brussels; empty = unlimited; shortcuts 7/30/90 days fill it). Keeping the shown day keeps the
   stored expiry to the second (no false journal entry), and an expired link's own past day is
   accepted so it can be renamed — only a *new* past day is refused. **No flatpickr `minDate`**:
   it silently blanked an expired link's past date, which then read as « sans expiration ».
   Journaled `LIEN_MODIFIE` (not `via_admin`) through `journal.etat_du_lien` / `changements`,
   shared with the admin.
   **In the admin** (2026-11-17) share links and invitations are listed (all of them, expired and
   revoked included, with a status column) **to superusers only** (`SuperutilisateurSeulMixin`:
   a staff account granted the Django permissions still gets 403); the **token is never shown**, nothing is created or
   deleted there. Invitations are read-only. A link's label, role and expiry are editable
   (journaled `LIEN_MODIFIE`, `via_admin`, `details.modele = "lien"`; dates compared in UTC to
   the second, or a re-save would log a false change); revoking and un-revoking are the actions
   « Révoquer » / « Remettre en service », never a free date field.

**`events/permissions.py` is the single gate.** Six helpers — `get_dossier_for_read` /
`_for_write`, `get_event_for_read` / `_for_write`, `get_document_for_read` / `_for_write` — each
returning the object or raising `Http404`. Views call these; views do not build rights queries
themselves. When adding a view, route it through one of these six or extend that module; do not
inline a filter.

The account views live in the **`events/views/` package**, one module per subject (`dossiers`,
`evenements`, `pieces`, `doublons`, `journal`, `parametres`, `partage`; split from a 1 756-line
`views.py` on 2026-10-11). `events/views/__init__.py` exposes only what `urls.py` routes; anything
else is imported from its module — and `mock.patch` targets the module that *uses* the name
(`events.views.parametres.relever_la_boite`). Share-link views stay in `events/share_views.py`.

Each helper makes **one** rights-filtered query, and this is not cosmetic. Loading the object and
then checking rights reports `No Document matches…` for an id that does not exist and
`No Event matches…` for one that is merely forbidden — two messages distinguishable under `DEBUG`,
which is an existence oracle on an evidence set. A single filtered query makes both cases
identical. Never write `get_object_or_404(Model…)` followed by a guard whose return value you
discard.

## Architecture: authentication

`django-allauth >= 65, < 66` — the floor is **not** negotiable. Version 65.0.0 added support for
Django's `LoginRequiredMiddleware`, decorating allauth's own views with `login_not_required`. On an
older allauth the login page would redirect to itself.

- `LoginRequiredMiddleware` sits immediately after `AuthenticationMiddleware`, so **everything is
  private by default** and exemptions are explicit. `AccountMiddleware` must stay last.
- `AUTHENTICATION_BACKENDS` contains **only** allauth's backend. Do not add `ModelBackend` for admin
  username login: allauth's docs warn against it because the admin login view is not rate-limited.
- **Signup is open, and invitations exist alongside it** (the owner chose both).
  `events/adapters.py` returns `True` from `is_open_for_signup`. Anyone may create an account;
  that account sees **nothing** until a dossier owner grants it access, so an open signup is not
  an access decision. Two other routes in: an `Invitation` (an emailed token that grants
  `READ` or `WRITE` on acceptance, with an expiry) and a `ShareLink` (an anonymous token, served
  by `events/share_views.py`). **Only the owner may create either one**, and write access never
  carries the right to share — see invariant 5 below. The invitation mail goes out in
  `Invitation.langue` (chosen by the owner, defaulting to their interface language; rendered under
  `translation.override`), while the owner's own confirmation stays in theirs.
  **Since the sharing audit (2026-11-17):** an invitation is accepted only by an account holding
  the invited address **verified** (`_adresse_invitee`; a forwarded mail or another account gets
  a « Changer de compte » page, nothing else), under `select_for_update` in one transaction (a
  double click or two accounts racing no longer give two accesses or a 500). Issuing is
  all-or-nothing with the mail: if `send_mail` fails, no invitation, no journal entry, an error
  message. Direct grants take the account's **verified address**, typed in full — the dropdown
  listed every registered account to every owner; the refusal does not tell « no account » from
  « unverified ». Every share view is `@transaction.atomic` (change + journal together), the
  token-bearing pages are `never_cache` (`_proteger` adds the headers on the share path), and
  `DossierAdmin` / `DossierAccessAdmin` are superuser-only like links and invitations;
  `DossierAccess.clean` refuses a row for the owner (invariant 1).
  **Changing a dossier's owner in the admin cancels its invitations neither accepted nor
  cancelled and revokes its non-revoked share links** (expired ones too, or the new owner could
  « Renvoyer » / « Prolonger » them), journaled `INVITATION_ANNULEE` / `LIEN_REVOQUE`,
  `via_admin`, `details.motif = "changement_de_proprietaire"` (owner's decision 2026-11-18).
  Accesses granted to accounts are kept.
- **`/accounts/email/` is shadowed to 404** in `config/urls.py`, registered *before*
  `include("allauth.urls")`. That view would otherwise let any authenticated user attach arbitrary
  unconfirmed email addresses to their account. **This protection depends on URL declaration order** —
  if you reorder `config/urls.py` and move the allauth include above the shadow, the hole reopens.
  A test in `events/tests/test_auth.py` guards it; keep it.
- **`/admin/login/` is shadowed too**, by `admin_login_redirect` in `config/urls.py`, registered
  *before* `admin.site.urls`. Django decorates its admin login view with `@login_not_required`
  (`django/contrib/admin/sites.py`), so it was anonymously reachable *and* unthrottled, while
  `/accounts/login/` is rate-limited by allauth — two doors onto the same passwords, only one of
  which counts failures. The shadow redirects to `/accounts/login/?next=/admin/`. Like
  `/accounts/email/`, **it depends on declaration order**: move `admin.site.urls` above it and the
  door reopens. Tests in `events/tests/test_auth.py` guard it. Since the admin 2FA (below), a
  staff account logged in without its second factor is sent from there to `/admin/2fa/…`
  (`needs_otp` → `redirect_to_otp`), never to `/accounts/login/` (that would loop).
- **E-mail verification is mandatory** (`ACCOUNT_EMAIL_VERIFICATION = "mandatory"`, owner's decision
  2026-10-21): an account with no verified address cannot sign in; each attempt re-sends the link.
  Migration `0026` gave every superuser a primary verified `EmailAddress` (from `user.email`) so the
  owner was not locked out. **An account created in the admin needs a verified `EmailAddress` too.**
  `templates/account/email_confirm.html` overrides allauth's only to drop its link to the shadowed
  `/accounts/email/` on an expired link.
  **An invitation survives signup + verification** (`events/tests/test_invitation_inscription.py`):
  the login page's « Créer un compte » uses allauth's `signup_url` (it carries `next`, validated),
  `ACCOUNT_LOGIN_ON_EMAIL_CONFIRMATION = True` logs in on confirmation **in the signing-up session
  only** and resumes that `next`, and when the link is opened elsewhere
  `SdbAccountAdapter.get_email_verification_redirect_url` sends the anonymous visitor to
  `/accounts/login/?next=<invitation>` if a usable invitation awaits the address just proven. Tests
  that send two confirmation mails to one address must `cache.clear()` (allauth's rate limits).
- **Dossier quota** (`events/quotas.py`, 2026-10-21): `Profil.max_dossiers` (one-to-one with the user,
  default 0, edited on the user's admin page) caps the dossiers a user **owns**; shared ones do not
  count, superusers get no bypass, no profile = 0. `dossier_creer` (`/dossiers/nouveau/`, « Ajouter un
  dossier » on the home page, disabled at the limit) creates through `creer_un_dossier`, which re-checks
  under a row lock — any future creation path (API, copy, import) must go through it too. The admin is
  exempt. Migration `0025` set 5 for `rvilain@foxugly.com`.
- **A login form sent after logging in is not an error** (2026-11-17, `config/csrf.py`,
  `CSRF_FAILURE_VIEW`): logging in rotates the CSRF token, so a second submit (double click,
  password manager) or a login tab left open elsewhere came back 403 although the user was
  logged in (prod 16 and 17/11). A CSRF failure on a POST to the login page by an
  **authenticated** user now redirects to a same-site `next` (else `/`); everywhere else, and for
  anonymous users, Django's 403 stands. The login form also submits once (`data-un-seul-envoi`,
  re-armed on `pageshow`).
- allauth does **not** use `templates/base.html` — its templates go through its self-contained
  `allauth/layouts/*` chain. Changing the project base will not restyle the login pages.

## Admin 2FA

`/admin/` requires a TOTP second factor for **every** staff account (django-otp 1.7.5 + qrcode 8.2,
app `admin_2fa/`, copied from the fleet reference Poker_server). The application itself (dossiers,
sharing, invitations) is unchanged: password only, through allauth.

- **Wiring**: `"admin_2fa.apps.OTPAdminConfig"` *replaces* `"django.contrib.admin"` (it makes
  `admin.site` an `Admin2FASite`, whose `has_permission` also needs `user.is_verified()`); plus
  `django_otp`, `otp_totp`, `otp_static`, `admin_2fa` in INSTALLED_APPS and
  `django_otp.middleware.OTPMiddleware` right after `AuthenticationMiddleware`. `OTP_TOTP_ISSUER` is
  the label in the authenticator app. A missing piece fails `manage.py check` (`admin_2fa.E001-E004`).
  `events/admin.py` keeps using `admin.site` — no custom `AdminSite`; one would have to subclass
  `Admin2FASite`.
- **Flow**: password on `/accounts/login/?next=/admin/` (allauth, rate-limited; `/admin/login/` is
  only a router) → `/admin/2fa/setup/` (first time: QR code + key, confirm one code, 10 single-use
  backup codes shown **once**) or `/admin/2fa/verify/` (TOTP code or a backup code). Admin
  templates, CSRF, `never_cache`, no inline script/style (fits the CSP).
- **Brute force**: django-otp throttles each device (1 s, 2 s, 4 s… after each wrong code) and nginx
  puts `/admin/login/` and `/admin/2fa/` in one `chronos_admin_login` zone (10 r/min per IP, burst 5).
- **Lost phone / locked out** (on the box, as the app's own unit would run it):

  ```bash
  sudo systemd-run --wait --pipe --quiet --uid=django --gid=www-data \
    -p EnvironmentFile=/run/chronos/.env -p WorkingDirectory=/var/www/django_websites/Chronos \
    /var/www/django_websites/Chronos/.venv/bin/python manage.py admin_2fa_reset <username>
  ```

  `<username>` is the Django username (case-insensitive). It deletes the user's devices
  (re-enrolment at the next admin login); `--unlock` only clears the delay.
- **Tests on admin pages**: use `admin_2fa.testing.force_admin_login(self.client, user)`, not
  `self.client.force_login` (the admin would redirect to the second factor). The generic tests
  live in `admin_2fa/tests/` — hence `manage.py test events admin_2fa`.
- **Secrets**: never log or send to Sentry the TOTP key, the QR code or a backup code — the views keep
  them in `Redacted` wrappers and the form field is named `token` (scrubbed by Sentry). Backup codes
  are stored in clear by django-otp (`otp_static_statictoken`).

## Front end

**Fleet layout** (2026-10-09): Chronos follows `foxugly-ops/STANDARD-frontend-layout.md`
(QuizOnline / FoxRunner are the references), translated to Django + Bootstrap. One stylesheet,
`static/css/chronos.css` (the standard's design tokens copied verbatim, Bootstrap colours remapped:
`btn-primary` = emerald action, `btn-success` = create, `btn-outline-info` = edit in blue,
`btn-outline-danger` = delete), plus `static/img/` (Chronos logo = favicon, Foxugly logo). In
`base.html`: skip link → dark gradient `topbar` (brand · « Mes dossiers » nav · actions in the
fixed fleet order **theme → language → user**, hamburger drawer below 1024 px) → `main.main-container`
(80 rem) → `app-footer` (Chronos · tagline · `Version` (`settings.VERSION`, `CHRONOS_VERSION` env
overrides; also `/health/`) · © Foxugly · Confidentialité). Every page header is the 3-column
`page-header` (Retour · centred `<h1>` · actions); the dossier header puts « Nouvel évènement »
there and the secondary actions in a row below. **Dark mode**: `localStorage["theme"]`, applied
before render by an inline `<head>` script **with the CSP nonce** (sets `data-bs-theme` and
`.dark-mode`); vis-timeline, FullCalendar and Quill have dark overrides in `chronos.css`. All
allauth pages share one `auth-card`, opened/closed by the `avant_contenu` / `apres_contenu`
blocks of `base.html`. `/confidentialite/` is public (owner to review the wording).

**Installable app (PWA, 2026-12-16, `docs/superpowers/specs/2026-12-16-pwa-design.md`)**: manifest served by
the view `config/pwa.py` at `/manifest.webmanifest` (public, `application/manifest+json`, 1 h cache), icons
`static/img/pwa/chronos-*-v1.png` (**versioned names**: `/static/` is cached 7 days, names are not hashed — a new
icon is a new `-v2` name), head tags in `base.html` and `templates/admin/base_site.html`, `viewport-fit=cover` with
`env(safe-area-inset-*)` padding. **No service worker** (CSP unchanged). Touch targets are 44 px under
`@media (pointer: coarse)` (`chronos.css`, `admin-mobile.css`); every page must fit 360 px with no sideways scroll.

No npm, no bundler, no build step. Bootstrap 5.3.8, Bootstrap Icons, vis-timeline (the **standalone**
UMD build, which bundles vis-data — the root build on cdnjs is deprecated), FullCalendar,
Font Awesome (CSS webfont only — its JS core, unused, was dropped from the timeline on 2026-11-22),
glightbox, Quill and flatpickr. **Scripts are self-hosted** in `static/vendor/<lib>-<version>/`
(audit 2026-10-18, M5; CSP `script-src` is `'self'` + nonce only), copied byte for byte from the CDN
and still carrying their SRI `integrity` (a test re-hashes each copy; `.gitattributes` marks them
`-text`). Stylesheets and fonts still come from the CDNs. To bump a library: download the new file,
check its hash, new versioned directory, update the tag. No jQuery.

**Four tabs per dossier** (owner's decision, 2026-10-09; `onglets` / `ONGLET_DE_LA_VUE` in
`events/views/dossiers.py`, rendered by `_entete_dossier.html`): *Chronologie* (vis-timeline, `timeline.html`),
*Calendrier* (FullCalendar, `calendrier.html` — month / week / list / timeline are chosen in **its own
toolbar**, and `history.replaceState` keeps `?vue=calendrier-…` in the URL), *Liste* (server-rendered,
`vue_liste.html`) and *Documents*. The server-rendered month and week views (`?vue=mois`, `?vue=semaine`)
are no longer tabs but are still served: they are the calendar's no-JavaScript fallback (`<noscript>`
links), link to each other, and light the *Calendrier* tab. The list is the printable view — keep it and
the documents tab working without any script. **The list is an accordion** (2026-10-11): one native
`<details data-fait>` per event (collapsed: date, title, tags, piece count; open: the rest), so it opens
without JavaScript; a search arrives expanded, printing expands everything (`beforeprint`) then restores.
The eye / edit / delete buttons sit **next to** the `<details>`, in its `data-fait-ligne` wrapper — a closed
`<details>` hides everything but its summary, and a button inside a summary toggles it. « Imprimer » (and
« Tout déployer » for the list) live on the tabs row, right-aligned, not on a row of their own. All four use the same frame (`container-xxl`) so the header,
tabs and filters never move between tabs; `base.html` reserves the scrollbar gutter for the same reason.

**Attachments field: one selection, and it is what gets sent.** `equiperChampFichiers`
(`_event_form_js.html`) keeps a single `DataTransfer` and copies it into the native
`<input name="documents" multiple>` on every change; the list on screen is built from that same
selection. Each file is checked on its own (extension, size, duplicate) and every refusal is
announced — a refused file never takes the valid ones with it. Extensions and size limit come from
the server (`contexte_des_pieces()` → `data-extensions`, `data-taille-max-ko`, `accept`), so they
cannot drift from `_save_documents`. A file dropped *outside* the drop zone is swallowed: the
browser would otherwise open it in place of the form. Without JavaScript the native multiple input
remains. **This replaced bootstrap-fileinput (and with it jQuery) on 2026-10-08**: it kept its own
file list beside the input's, and its « clear » button and its refusal of a `.exe` emptied the
input — *no* file was sent, not even valid ones — while the list still showed them. Verify such
behaviour in a browser with the POST intercepted (Playwright `route`), never against the live
database.

**FullCalendar 6.1.21, and its licence.** The page loads the *premium* bundle
(`fullcalendar-scheduler`), because the *Timeline* tab is a premium view. It runs under
`schedulerLicenseKey: "CC-Attribution-NonCommercial-NoDerivatives"`, which is valid for
**non-commercial use only** — the owner's decision on 2026-10-08, this being a private dispute.
Commercial use would need a paid licence or the removal of that tab; month, week and list are MIT.
The theme is `themeSystem: "bootstrap5"` (plugin `@fullcalendar/bootstrap5`), which needs Bootstrap
Icons. 7.x exists but was two days old when this was written; moving to it changes the theme API.

**Double-click to create** (2026-10-11): in the calendar, writers (account or write share link)
double-click an empty day or time slot → the creation form in the modal, prefilled through
`?date=AAAA-MM-JJ[&heure=HH:MM]` (`valeurs_initiales`, shared by `event_add` and `share_event_add`;
malformed values are ignored). A timed slot sets « une date et une heure », a day « une date ».
FullCalendar only reports single clicks (`dateClick`): two on the same cell within 450 ms count.

**Coming back to where you were.** Links to the form and to the detail page carry
`?retour=<current view>`; `adresse_de_retour()` (`events/views/evenements.py`) follows it only if it is a URL
of this site (`url_has_allowed_host_and_scheme`) and, on a share link, only under that link's own
prefix. The form keeps it in a hidden `retour` field; Cancel and the redirect after saving use it.

**One modal for every view** (`_modal_evenement.html` + `_detail_evenement_js.html`). Clicking an
event anywhere opens its detail; links carry `data-voir-evenement` and point at a real page
(`event_detail`), so a ctrl-click or a browser without JavaScript gets the full page instead. The
form opens in the same modal (`_formulaire_modal_js.html`, writers only): the chronology updates its
items in place after a save, the calendar reloads. Its width follows its content (`elargir` in `_detail_evenement_js.html`):
`modal-lg` for a short event, `modal-xl` (up to 90 vw / 1 500 px above 1 400 px) for an event with
documents or long text, a PDF preview, or the form; full screen below `lg`. The edit button is a `btn-outline-primary` link
with an inline SVG pencil and an `aria-label`, not a text button.

**Every external resource must carry an `integrity` hash and `crossorigin="anonymous"`.** This site
serves legal evidence; a CDN compromise injecting script is in scope. The current hashes have been
verified against the bytes the CDNs actually serve. When adding a resource, compute its hash rather
than omitting the attribute:

```bash
curl -s -o f https://cdn.example/lib.js && openssl dgst -sha384 -binary f | openssl base64 -A
```

`templates/base.html` is the shared project base and is deliberately minimal — the navigation and
visual design belong to a later lot (see the backlog). `events/templates/events/` holds the
dossier list, the timeline, and the event form.

## Architecture: dates and the current language

**Every date shown to a user follows the current language — never a format written in the code.**
The site serves French, Dutch and English (`fr`, `nl`, `en-gb`), so nothing that
touches dates may assume French. Concretely:

- **Python:** `django.utils.formats.date_format` / `time_format` with a *named* format
  (`SHORT_DATE_FORMAT`, `TIME_FORMAT`, `YEAR_MONTH_FORMAT`…), never `strftime("%d/%m/%Y")`. Month
  and day names come from `date_format(…, "F")` / `"l"` (`events/calendrier.py`), never a list.
  Phrases around dates (`periode_affichee`: « du … au … ») go through `gettext`, French msgids.
- **Templates:** `|date:"SHORT_DATE_FORMAT"`, `|time:"TIME_FORMAT"` — named formats only.
- **JavaScript libraries** take their language from `{{ langue|json_script:"langue-courante" }}`
  in `base.html`, fed by `events.context_processors.langue` (`code`, `base`, `format_date`):
  FullCalendar (`locale: langue.code`, `locales-all` bundle), vis-timeline (`locale: langue.base`,
  otherwise it follows the *browser*) and flatpickr (per-language l10n file chosen in
  `_formulaire_js.html`).
- **`strftime` stays legitimate for wire formats only**: ISO in URL parameters, JSON for the
  calendars, backup directory names.

**Form fields: the value is ISO, the display is localised.** The HTML spec requires
`<input type="date">` to carry `2026-08-05` whatever the language; `EventForm`'s widgets force
`FORMAT_DATE_HTML` / `FORMAT_HEURE_HTML`. Without that, `fr-be` (the language until 2026-10-08) rendered `value="05.08.2026"`, the
browser rejected it, and editing an event showed an **empty** date. What the user sees is
flatpickr's `altInput`, in `SHORT_DATE_FORMAT` (`05/08/2026` in fr, `5-8-2026` in nl). A native
date input cannot do this: it displays in the *browser's* language. If flatpickr fails to load,
the native input remains — correct, in the browser's format. `disableMobile` keeps flatpickr on
phones, whose native picker would follow the device's language.

**Language codes.** `fr`, not `fr-be` (whose short format is `05.08.2026` — the owner chose
`05/08/2026` on 2026-10-08); `en-gb`, not `en` (`05/08/2026`, not the American `08/05/2026`,
ambiguous in a Belgian case file); `nl` (Django has no `nl_BE` formats). `500.html` is the one page
with `lang="fr"` hard-coded: Django renders it without a request.

## Architecture: translations

- **Choosing the language:** the switcher in the navbar (`templates/_selecteur_langue.html`, modelled
  on QuizOnline's) posts to `set_language`, which sets the `django_language` cookie; otherwise
  `LocaleMiddleware` reads `Accept-Language`; otherwise `fr`. `set_language` is wrapped in
  `login_not_required` in `config/urls.py` — the language is chosen before signing in and on share
  links. It validates `next` itself (no open redirect) and only acts on POST with a CSRF token.
- **The switcher is absent from `404.html`** (`{% block selecteur_langue %}` emptied): its `next`
  field echoes the requested path, and the refusal page for a forbidden dossier must stay
  byte-identical to the one for an id that does not exist (invariant 3). A test guards it.
- **Catalogues:** `locale/nl/` and `locale/en_GB/`, both `.po` (the source to edit) and `.mo`
  (compiled, committed — there is no build step). `fr` has no catalogue. A test fails if an entry is
  empty or fuzzy.
- **Workflow** (gettext is installed in `C:\Program Files\gettext-iconv\bin`, add it to `PATH`):

  ```powershell
  .\.venv\Scripts\python.exe manage.py makemessages -l nl -l en_GB --ignore=.venv --ignore=sauvegardes --ignore=media --ignore="*.backup-*" --ignore=docs --no-obsolete
  # translate the new entries in both .po files, then:
  .\.venv\Scripts\python.exe manage.py compilemessages -l nl -l en_GB --ignore=.venv
  ```
  Without `--ignore=.venv`, `compilemessages` also recompiles every catalogue inside the venv.

**Three pitfalls, each already hit once:**

1. **`makemessages` only recognises known function names.** `gettext_lazy as _lazy` silently
   dropped 66 strings from the catalogues. Use `_` (= `gettext`) inside functions and the full
   name `gettext_lazy` at module/class level (models, forms, admin).
2. **`{{ _("…%(x)s…") }}` doubles the `%`** in a template, so `%(x)s` is never substituted
   (« Aperçu de %rapport.pdf »). A message with a placeholder goes through
   `{% translate "…" as var %}` then `"{{ var|escapejs }}"`; the `.po` stores it with `%%`. A test
   rejects any `%%(` in rendered pages.
3. **JS strings inside templates** are `"{{ _("texte")|escapejs }}"` (no placeholder) — `escapejs`
   is mandatory. Runtime values are substituted in JS and still reach the DOM through
   `textContent` only.

Translations were written in one pass on 2026-10-08 (Belgian Dutch vocabulary: *stukken*,
*gebeurtenis*, *afmelden*); a native review of `nl` is still worth doing. 
## Architecture: the journal (history of changes)

`Journal` (`events/models.py`, written through `events/journal.py`) records who did what to a
dossier, and when: events created, edited (field by field, before → after) and deleted, documents added,
detached, edited and deleted (with their SHA-256), access granted, changed and removed,
invitations, share links, dossier renames and owner changes, and exports. Everything done in the
**admin** is recorded too, flagged `via_admin` (`events/admin.py`: `save_model`, `save_related`,
`save_formset`, `delete_model`, `delete_queryset`). It starts on 2026-10-08.

- **Append-only, enforced in the model:** `save()` on an existing row, `delete()`, and queryset
  `update()`/`delete()` raise `PermissionError`; the admin is read-only. `dossier` is `PROTECT`;
  author, link and event are `SET_NULL`, and `objet` keeps the label as it was.
- **Same transaction as the change:** `consigner` is called inside the view's `atomic()` block, so a
  refused save (version conflict, rejected file) leaves no entry, and no change goes unrecorded.
- **The "before" of an edit is captured before the form:** `ModelForm.is_valid()` already copies the
  posted values onto the instance; `instantane(event)` must be taken right after loading it.
  The admin re-reads the row from the database for the same reason.
- **Visibility:** `/dossiers/<id>/journal/` for anyone who can read the dossier, but sharing entries
  (`Journal.ACTIONS_DE_PARTAGE`) only for the owner — invariant 5. Not reachable via share links.
- **A file replaced in the admin keeps its old `content_hash`** (read-only there): the export then
  flags it as different. Deliberate — a replaced piece of evidence must show, and the journal says
  when and by whom. A document deleted in the admin leaves its file on disk (Django never deletes
  files); the journal keeps its name and hash.
- A link's « consulté N fois » counts every GET of its timeline (`require_safe`: other methods get 405), not HEAD (bots, link
  previews, mail scanners).
- An anonymous share-link writer appears as the link, never as a user. Its name is **frozen** at
  write time (`consigner` stores `details["lien_nom"]`; older rows fall back to the live label), so
  renaming a link does not rewrite who did what. Only the owner sees that name — collaborators
  read « par un lien de partage », in the page and in `journal.pdf` (invariant 5).

## Architecture: export

`POST /dossiers/<id>/export/`, and `POST /partage/<token>/export/` for a share link (read or write
— the link already opens everything the archive contains; journaled under the link's label), both
built by `events/export.py`, return a zip: `chronologie.pdf` (reportlab,
standard Helvetica fonts so it renders identically on Windows and Linux; characters outside cp1252
become « ? »), `pieces/NNN-name.ext` (each document once, **ASCII file names** — accented names were
read inconsistently by unzip tools and broke `sha256sum -c`), `empreintes.sha256` and
`LISEZMOI.txt`. Every file's SHA-256 is **recomputed** and compared with `content_hash`; a mismatch
is flagged at the top of the PDF, never hidden. POST only, because each export is journaled and a
prefetched GET would log exports nobody asked for. Descriptions are converted to text with
`html.unescape(strip_tags(…))` — nh3 stores apostrophes as `&#x27;`.

## Architecture: import by email

A dossier can have an **email alias** (`Dossier.alias_courriel`, set by the owner on the dossier's
**settings page** `/dossiers/<id>/parametres/` — gear button in the header, owner only, 404 for anyone
else; the same page renames the dossier, journaled). `AliasCourrielForm` normalises (strip, lower)
*before* checking uniqueness, and refuses the import mailbox's own address (`COURRIEL_BOITE`); the
page suggests a hard-to-guess alias on that mailbox's domain and shows the `Set-Mailbox` command.
Mail forwarded to that alias lands in an Exchange Online mailbox (`hello@foxugly.com` in production,
an everyday mailbox — hence the 24 h window below); `manage.py importer_courriels` (every 10 min:
`chronos-mail-import.timer` in production, `scripts/importer_courriels.ps1` on the PC) reads it through **Microsoft Graph**
(`events/graph.py`, client credentials, stdlib only — Exchange Online refuses password IMAP) and turns
each mail into an event. Set-up on the Microsoft side: `docs/superpowers/import-courriels.md`.

- **A mail that fails to import alerts the dossier owner — once** (`events/alertes.py`, 2026-10-17).
  The failure is logged (`logger.exception` → Sentry, scrubbed by `config/sentry_filtres.py`: no
  local variables, no exception message) and the owner gets an email (subject, sender, date, error
  *type*). "Already alerted" is stored **in Outlook, not in the database**: the category
  `CATEGORIE_ECHEC` is set on the mail once the alert has gone (a failed alert is retried next run);
  removing it by hand asks for a new alert; a later successful import removes it. `--essai` alerts
  nobody. `alerter()` is the single channel point (Pushover / PushIT later).
  A mail that fails **before** it is sorted (Graph `mime`, unreadable header) is skipped and
  counted (`Releve.illisibles`, opaque Graph ids only), never stops the run; no owner is known,
  so no alert (audit 2026-10-18, M3).
- **Aliases end with a fixed suffix** (`acmebat-a1b2.chronos@foxugly.com`, owner's decision
  2026-10-09): `forms.suffixe_des_alias()` = `COURRIEL_ALIAS_SUFFIXE` if set, else
  `.chronos@<domain of COURRIEL_BOITE>`, else none (old behaviour: full address). The form takes
  the start only (an `input-group` with the suffix); `AliasCourrielForm` enforces it server-side.
  An alias from before keeps receiving and is flagged on the settings page. Wherever an alias is
  shown it goes through `_alias_affiche.html`: a `mailto:` link plus a copy button (`data-copier`,
  handled once in `base.html`).
- **Anyone who knows the alias can add an event** — the owner's decision (2026-10-09). Mitigations:
  aliases hard to guess, changeable by the owner (journaled), every import journaled with its sender.
- `events/courriels.py` is pure (bytes in, `Analyse` out) and handles three shapes: **forwarded as
  attachment** (`message/rfc822`: the original's topmost `Received` gives the true *receipt* time),
  **forwarded inline** (Outlook FR/EN/NL or Gmail header block: only the original *sent* time, read as
  Brussels time; the forwarder's own note is kept apart) and **sent directly**. **A reply quotes the
  previous message under the same « De : … Envoyé : … » block**: the block counts as a forward only if
  the subject is a forward (TR:/FW:/Fwd:/WG:/Doorst:) or a « message transféré » line announces it
  (`est_un_transfert`) — found on the owner's real samples, where three replies were read as forwards.
- **The forward's own envelope never counts, and forwards nest**: `analyser` is recursive. A mail
  forwarded to a lawyer and then to the import mailbox is unwrapped layer by layer (attachment or
  inline) down to the original; each layer's note is kept, newest first, in `commentaire` (`.md`).
  On the owner's samples, forwarding as attachment gives the *receipt* time, inline the *sent* time —
  2 to 13 minutes apart. `VraisExemplesTransferesTests` replays both on `exemples_courriels/`. Month names are matched
  next to the day and year — Gmail writes « mar. » for *mardi*, which is also *Mar*ch.
- **Every layer of a forward is an event** (owner's decision, 2026-10-09), `analyser_en_couches`:
  a demand letter received on 28/09, forwarded to the lawyer on 07/10, then that forward sent to the
  alias → two events, the forward linked to what it forwards (`Event.transfert_de`, same dossier
  only — `Event.clean`, and the detail view bounds the lookup to the dossier, since share links
  render it too). The envelope sent to the alias is a layer **only if it is also addressed to
  someone else** (To/Cc beyond the aliases and the mailbox); otherwise its note and attachments go
  to the layer below. Each layer has its own key in `CourrielImporte`: a layer already imported is
  not re-created, and the next forward links to it. Inline layers have no Message-ID — their key is
  a hash of sender, date and subject (`cle`); the origin also answers to its pre-layers key
  (`cle_ancienne`, the received mail's Message-ID). `analyser()` (one `Analyse`, the origin) is
  kept, folded over the layers.
- **Same mail, two routes; replies linked** (`events/liens.py`, 2026-10-09). A mail's
  *empreinte* is sender + subject without TR:/RE: + time **within 20 min** (sent vs received times
  differ by 2–13 min on the real samples). At import a layer is recognised by its key **or** its
  empreinte (`meme_courriel`) — the n° 1 / n° 28 duplicate can no longer happen — but never a mail
  and its own reply (same sender, same thread, minutes apart: n° 4/5). A layer that quotes a
  « De : … Envoyé : … » block is linked to the quoted mail (`Event.reponse_a`, « En réponse à »),
  upstream at import and downstream when the quoted mail arrives later (`CourrielImporte.cite_*`
  keeps what each mail quotes). The Doublons page now proposes two imported events that are the
  same mail, keeping the richer one. `manage.py relier_courriels` back-fills existing data:
  **dry run by default** (does the work in a rolled-back transaction), `--appliquer` to write; it
  never merges or deletes. `--recalculer` re-reads every mail's citations (after a reading fix).
- **Threads and missing mails** (`events/fils.py`, 2026-10-11) — **computed on read, nothing
  stored**. *Same thread*: imported mails of the dossier whose subject matches once
  `objet_normalise`d (manual events never; « (sans objet) » never), shown in the event detail
  minus what « En réponse à » / « Transfert de » already shows — it covers what no quote proves
  (n° 12 → n° 47). *Missing mail*: the mail an imported mail directly quotes (`cite_*`) when no
  imported mail of the dossier matches its empreinte; listed on `/dossiers/<id>/manquants/`
  (readers too, never via a share link) behind a header button that only appears when something
  is missing, and leaves the list by itself once the mail is imported. Only the *direct* quote
  is stored at import, so a missing older ancestor is not reported. Its recipients come from the
  quoted « À : » line (`CourrielImporte.cite_a`, migration `0023`); `relier_courriels --appliquer`
  fills `cite_a` where it is empty without recomputing an existing quote.
- **Exchange splits bodies**: when a server touches a message in transit, the rest of the body
  comes as attachments `ATT00001.txt`, `ATT00003.htm`… — the quote of the previous mail lives
  there (real n° 12, 18). `corps_en_texte` appends them (plain first, no duplicates) and
  `pieces_jointes` skips them. `liens.citations` reads **every** quoted block (and Gmail/Apple
  « … a écrit : » lines): a reply links to its direct parent if present, else to the nearest
  quoted ancestor present, and is re-centred on the parent when it arrives later.
  `Event.destinataires` (migration `0021`) keeps the mail's To/Cc, shown in detail, list, PDF.
- **Samsung Email (Android) flattens its `text/plain`** (2026-10-29): a forward's or a quote's
  « De : … Date : 27/10/26 11:25 (GMT+01:00) À : … Objet : … » block sits on **one line**, with a
  two-digit year. A forward with no readable block falls back to the HTML part (one `<div>` per
  field); a quote is read by `liens.EN_UNE_LIGNE`. The real 27/10 forward had been imported as a
  direct mail from the forwarder, then swallowed a real reply by empreinte (n° 211, deleted).
- **Every common mail client is covered** (2026-10-30, `events/tests/test_clients_courriel.py`: one
  forward and one quote per client, FR/EN/NL/DE): Outlook (desktop, web/Hotmail, mobile, Mac), Gmail,
  Yahoo (« Mail transféré », `UTC+2` after the time), Apple Mail (« Début du message réexpédié : »;
  the iPhone prefixes the forwarded block and text with `>`, stripped), Thunderbird (block **starts
  with the subject**, « Sujet » / « Pour »; US dates `8/25/26 2:31 PM` read month-first only with
  AM/PM or an impossible month), Proton (`25th`), Samsung. Dutch/German quotes name the author
  *after* the verb (`liens.SCHREEF`); Gmail may wrap a « a écrit : » line inside the address.
  Written time zones are **ignored** — everything is read as Brussels time, as before.
- **Flattened plain text gives way to HTML** (`courriels._aplati`, 2026-10-30): a Samsung body, or an
  Exchange `ATT` suite, with almost no line breaks is read from the HTML part instead; a suite already
  in the body *up to whitespace* is not appended again (ACMEBAT n° 214 showed the reply twice, then the
  quoted mail on one line). HTML → text collapses source whitespace first (only tags make lines) and a
  `blockquote` starts its own line; inside `pre`/`textarea` source newlines are kept. `liens.citees` counts a block read twice (block + one-line form) once.
- **`manage.py relire_courriels --evenement N … [--appliquer]`** redoes the description of named
  imported events from their stored `.eml` (dry run by default; journaled, version bumped; title, date,
  pieces and `.md` untouched; skipped if a user ever edited the description). `importer` and it share
  `import_courriels.description_de`.
- **`relier_courriels` / `relire_courriels --appliquer` back up first** (`events/sauvegarde.py`,
  2026-10-31, after 31 descriptions were rewritten in prod without one): a failed backup stops the command
  before any write. Command tests stub it with `test_courriels.SansSauvegardeMixin` (`sauvegarder` refuses
  a `TestCase`'s open transaction).
- **A reply's description stops at the quoted mail when that mail is in the dossier** (owner's decision,
  2026-10-30): `liens.texte_sans_citations` cuts at the first quote (block, « a écrit : » line, Samsung
  one-liner) and drops the separator above it; `import_courriels.cite_present` checks the *direct* parent
  only. A quoted mail **missing** from the dossier stays in full — the quote is its only trace — so,
  link by link, nothing disappears. The `.eml` and `.md` always keep everything (search reads the `.md`).
  A reply imported **before** its parent is shortened when the parent arrives (`import_courriels.raccourcir`,
  called for each downstream link `relier` makes; journaled, never a hand-edited description — 2026-10-31).
- **The description comes from the mail's HTML** (`events/mise_en_forme.py`, 2026-10-31): the HTML part is
  read into `Ligne`s (text, inline HTML — `strong`/`em`/`u`/`s`/`code`/`a` only — and `blockquote` depth),
  whose text splits like `_texte_de_partie`, so `bloc_en_lignes` finds the same forward blocks by line
  number. The couche is the HTML chunk (whole, above or below each block) whose **words** best match
  `Analyse.texte`, if the match is >= `RESSEMBLANCE` (0.7) **and** its first and last 30 words match
  (`_memes_bords`: a reply's text holds its whole quote chain, so the quoted mail alone scored higher than
  the reply on ACMEBAT n° 12); otherwise the description is built from the
  text as before (`>` lines become `blockquote`). `Analyse.texte` itself is unchanged: detection still
  runs on it. `sans_citations` keeps **everything** when someone wrote after the start of a *marked*
  quote (inline answers, bottom-posting); an unmarked Outlook quote is cut as before. Output still goes
  through `sanitize.nettoyer`.
- **Numeric dates and day/month order** (`courriels.lire_date`, 2026-10-31): « 05/10/2026 » is read
  day-first when the block's labels or the « a écrit » line are not English (fr/nl/de/es/it/pt —
  `champs["anglais"]`, `liens._en_anglais`); for English, the order other dates of the same text betray
  (`ordre_des_dates`), else « PM » → month-first, then the containing mail's moment (`avant`) rules out a
  reading in the future. A doubt that remains is kept as `Analyse.date_autre`, shown above the description
  (« Date d'origine ambiguë… ») and in the `.md`. Months, block labels (« Enviado el », « Inviato »,
  « Assunto »…), « escribió / ha scritto / escreveu » lines and RV:/I:/ENC: prefixes cover es/it/pt.
- **Times compare by their nature** (`liens.Empreinte.nature`, 2026-10-31): two *sent* times read in
  the text (inline layers — `couche:` keys — and quotes) must match **to the minute**; a *received*
  time (`Received`, direct / attached) must follow a sent time by −2 to +20 min; otherwise ±20 min as
  before. Paul Durand wrote twice in one thread on 03/06 (09:13, 09:27): within 20 min the second was
  taken for the first — hidden from the missing list, then filed as « déjà importé » when it arrived.
- **A quoted mail's subject is only compared when it was read** (`liens.empreinte_citee`): « … a
  écrit : » lines and one-line Samsung blocks have none, stored as an empty `cite_objet`, and match
  on sender + time alone. The reply's own subject used to stand in — wrong when the reply opens a new
  thread quoting a mail from another one (ACMEBAT n° 212 → n° 210, shown as missing although present).
- `events/import_courriels.py` creates, in **one transaction**, the event (instant, Brussels time), the
  original `.eml`, a `.md` text version (for search / AI), the attachments that pass `_verifier_fichier`
  (refused ones are named in the journal and the `.md`, the rest is still imported), a
  `CourrielImporte` row and the journal. Signature images (`Content-ID` / inline) are skipped.
- **Never twice:** `CourrielImporte` is unique per `(dossier, message_id)` of the *original* mail.
- **The import mailbox may be a shared, everyday one (hello@…).** Only mail received in the last
  24 h (`COURRIEL_FENETRE`) is read; mail addressed to a dossier alias is imported, then moved to an
  Outlook folder **named after the Chronos dossier**. Everything else is left where it is and never
  named in the logs. A mail that fails stays in the inbox and is retried while in the window.
  Re-running is safe (`CourrielImporte`). Owner's decision, 2026-10-09.
- **Alias in Bcc** (owner's decision, 2026-12-29): such a mail carries no trace of the alias.
  `import_courriels.dossier_de_la_reponse` attaches it only if its author is one of the dossier's
  `adresses_envoi` (settings page, owner only, journaled) **and** passed DMARC
  (`courriels.expediteur_authentifie`: every `dmarc=` must pass, the envelope address is copied in that
  header), and if it quotes a mail already in that dossier **and in no other**. Else left alone, as before.
- **« Relever les courriels »** (`dossier_relever`, POST, writers only, 404 otherwise) runs the same
  relève at once — `relever_la_boite()` in `events/import_courriels.py`, shared with the command.
  Both take one PostgreSQL advisory lock (`verrou_de_releve`): never two relèves at once; the timer
  steps aside if the button is running. The relève covers the whole mailbox, but the message only
  states this dossier's count — a collaborator learns nothing of other dossiers or of the mailbox.
  Journaled as `COURRIELS_RELEVES` (migration `0018`).
- `--essai` analyses without creating or moving anything; `--fichier x.eml --dossier N` imports a saved
  mail without touching the mailbox. Real sample mails go in `exemples_courriels/` (git-ignored).
- `eml` and `md` were added to `ALLOWED_DOCUMENT_EXTENSIONS`; both are served as downloads.

## Architecture: search, filters, duplicates

- **One set of filters for every view and for the export** (`events/filtres.py`): `q` (all words
  required, accent- and case-insensitive, over title, description, document names and the text of
  `.md` documents), `expediteur` (a sender **of this dossier**, or `aucun`), `du` / `au` (months
  `AAAA-MM`; an interval touching the period is kept). Invalid parameters are ignored, never an
  error. Matching is done in Python, not SQL — SQLite cannot fold accents, and `.md` text is in files.
  `vue_du_dossier` (`events/views/dossiers.py`) applies them for both the account and share-link paths; tab and
  navigation links carry them (`suffixe_filtres`).
- **The export exports what is shown**: the header's export button posts the current filters
  (`_bouton_export.html`); a filtered export contains only those events and their documents, and says
  so at the top of the PDF and in `LISEZMOI.txt` — a partial archive must not pass for the whole file.
  « Avec le journal » adds `journal.pdf`, filtered like the journal page (sharing entries for the owner
  only); never through a share link.
- **The text version of a mail (`.md`) is never displayed** (2026-10-11): `Document.est_version_texte`,
  `Event.pieces_affichees` — list, detail, form, week, duplicates, dashboard count and Documents tab all
  skip it. It stays a document (numbered, journaled, **exported**), and search still reads it: in the
  list the match reads « texte du courriel », in the Documents tab the `.eml` with the same file stem
  stands for it. Numbers therefore show gaps where `.md` files sit.
- **Documents tab** (`?vue=documents`, `vue_documents.html`, no JavaScript needed): every document
  of the dossier with its events, size and upload date (no SHA-256 column since 2026-10-11 — the
  hashes are in the export's `empreintes.sha256`). There the sender and period filters choose
  the *events* (hence their documents), but `q` searches the **document itself** (name, `.md` text), and
  `type` (pdf / image / courriel / bureautique, **repeatable**: `?type=pdf&type=image`, toggle buttons in
  the filter bar, none = all) applies to this tab only — it is not carried to the others.
  Documents linked to no event are listed when no event filter is active.
- **Duplicates** (`events/doublons.py`, `/dossiers/<id>/doublons/`, writers only): a pair sharing a
  document at most one day apart, or same day with similar titles. Sharing a document alone is *not*
  enough (an imported mail re-attaches photos filed weeks earlier); two imported mails are never
  duplicates. Merging keeps one event and pours the other in (documents, description appended under
  its original title and date, sender, colour, `CourrielImporte`), bumps `version`, and journals both
  the changes and the absorbed event in full. `PaireIgnoree` remembers pairs declared distinct.
- Journal entries written by the import (no author) read « par l'import de courriels »: marked
  `source: "courriel"` since 2026-10-09, recognised before that by their imported event.

## Architecture: exhibit numbers and tags

- **Every document has a permanent number** (`Document.numero`, « pièce 12 »), assigned in
  `Document.save()` on first save — by every path (form, email import, admin) — from a per-dossier
  counter `Dossier.dernier_numero_piece` incremented with one conditional `UPDATE … SET n = n + 1`.
  A counter, not `max()+1`: deleting the last document must not hand its number to the next one, since
  that number may already be cited in a lawyer's letter. Numbers are never changed or reused; gaps
  are expected. `UniqueConstraint(dossier, numero)`. Migration `0017` numbered the existing 77 in
  chronological order. The export uses these numbers (`pieces/012-…`), so a partial export has gaps.
- **Tags** (`Etiquette`, per dossier, many-to-many with `Event`, `events/etiquettes.py`): ticked or
  typed in the event form (case-insensitive reuse), right after the description. The input
  autocompletes the dossier's tags then the suggestions (`propositions_etiquettes`, a `datalist`);
  with JavaScript (`equiperEtiquettes`) Enter, a comma or a pick adds it — an existing tag gets
  ticked, a new one becomes a removable pill sent in a hidden `nouvelles_etiquettes` (also flushed
  on submit, in capture phase, before the modal reads the form); without it, the comma-separated
  text field, filter `etiquette` in every view, shown in list,
  detail and PDF export, renamed/deleted by the owner in Paramètres. The form posts a marker
  `etiquettes_presentes`; without it (direct POST) an event's tags are left untouched. Tags are part of
  `instantane()`, so tag changes are journaled like any field. Merging duplicates unions them.

## Architecture: colours

An event's colour is **derived, never copied**: `Event.couleur_affichee` returns the colour of its
`expediteur` (an imported mail's sender, `Expediteur`, one per dossier and address) if any, else the
event's own `couleur` (chosen from `couleurs.PALETTE` in the form), else none. Changing a sender's colour
on `/dossiers/<id>/expediteurs/` (writers; readers see it as a legend) therefore recolours all their
events at once. The header button opens it **in the shared modal** (`data-ouvrir-expediteurs`): an AJAX
GET gets the fragment `_expediteurs.html`, an AJAX POST answers `{"modifies", "erreurs"}` and the page
reloads only if something changed; the full page remains the no-JavaScript path. A new sender gets the first free palette colour.

- Colours end up in `style` attributes and in the calendars' JSON: **only `#rrggbb`** is accepted
  (`valider_couleur` on both models, palette-only choice in the form, regex in the senders view).
- Text on a coloured background is black or white by WCAG luminance (`couleur_du_texte`).
- Lists must `select_related("expediteur")` — otherwise each event costs a query (a test counts them).
- Events without a colour produce exactly the same payload as before (no colour keys).

## Architecture: output encoding

The authorization model answers *who may read a dossier*. Output encoding answers the other half:
**what a collaborator who may legitimately write into it can make the owner's browser do.** A
`Role.WRITE` grant lets a second person put arbitrary text into the only copy of the evidence; if
that text comes back as markup in the owner's session, the collaborator reads all 49 documents and
deletes them with the owner's own CSRF token — defeating from the inside the controls the
permission model enforces from the outside. Three rules, all currently enforced by tests:

1. **The timeline payload goes through `json_script`, never `json.dumps` + `|safe`.**
   `events/views/dossiers.py` puts the *list* in the context; `timeline.html` renders
   `{{ timeline_items|json_script:"timeline-items" }}` and the page reads it with
   `JSON.parse(…textContent)`. `json.dumps` escapes neither `<`, `>` nor `/`, so a title containing
   `</script>` closed the tag and opened its own.
2. **An event's detail is rendered by Django, never assembled in JavaScript.**
   `rendre_detail` (`events/views/evenements.py`, shared with `share_views.py`) renders
   `_detail_evenement.html`: the page for a plain request, the fragment alone for an
   `X-Requested-With: XMLHttpRequest` one. Autoescape covers the title, each document's title and
   the image `alt`; the only `|safe` is the description, re-sanitised by `nettoyer` at output. The
   fragment contains no `<script>`. The single `innerHTML` sink in the pages is `corpsModal`, which
   receives that server-rendered fragment (or the form's) — a test enumerates the sinks. Anything
   the scripts build themselves (messages, PDF preview) is built with `createElement` and
   `textContent`.
3. **`document_download` always answers `as_attachment=True`**, and forces
   `content_type="application/octet-stream"` for any extension outside
   `pdf jpg jpeg png doc docx xls xlsx`. The same allow-list is enforced server-side in
   `_save_documents`: the form's `accept` attribute and its pre-upload check are *client*
   comfort, and a direct POST walks straight past them. Images still render — `Content-Disposition:
   attachment` governs top-level navigation, not `<img src>`.

The rich-text editor in the backlog will need **server-side HTML sanitisation** on top of these;
rules 1 and 2 are what make the plain-text case safe today.

## Architecture: how an event sits in time

An `Event` can be **a date** ("devis signé le 02/06"), **an instant** ("mail envoyé le 21/08 à
14h32") or **an interval** ("chantier du 18 août au 28 septembre").

**There is no stored type field, and adding one would be a regression.** The kind is derived by
`Event.precision` from three optional columns — `heure`, `date_fin`, `heure_fin`:

| `heure` | `date_fin` | `precision`  |
|---------|------------|--------------|
| —       | —          | `date`       |
| set     | —          | `instant`    |
| any     | set        | `intervalle` |

A stored type could contradict the dates (an event marked "intervalle" with no end date, or the
reverse) and you would then have to decide which of the two is right. Derived, it cannot lie.
`date_fin >= date` is held by a `CheckConstraint` named `fin_apres_debut` *and* by `Event.clean()`:
the constraint guards the admin and any script writing straight to the database, `clean()` is what
produces a message the form can show.

Consequences that are easy to break:

- **`EventForm.precision` is a UI mode, not data.** It is `required=False`; when absent,
  `_mode_deduit()` reads the kind off the submitted fields, so a direct POST or an HTTP client that
  sends only dates still works. When present, it **erases** the fields that don't belong to the
  chosen mode — a leftover hour from a change of mind must not silently make the event an instant.
- **`calendrier._grouper_par_date` indexes an event on every day of `jours_couverts`.** A six-week
  renovation shown only on its first day would vanish behind one calendar cell. The list view
  deliberately does not repeat it — a chronology is not a calendar.
- **`Event.pour_calendrier()` is FullCalendar's equivalent**, and differs on purpose: no hour at
  all makes the event `allDay`, but an hour on *either* side makes it timed — the recorded hour is
  part of the evidence and must not vanish into an all-day cell.
- **`Event.pour_chronologie()` adds a day to a date-only `end`.** vis-timeline treats `end` as
  exclusive, so without it a bar stops the day before its end date.
- **`_jour()` in `models.py` normalises string dates.** `Event.objects.create(date="2026-10-05")`
  leaves the string on the in-memory object, so `jours_couverts` would break on objects that never
  made a database round trip. `calendrier._jour_de()` exists for the same reason.

## Architecture: production (AWS fleet, chronos.foxugly.com)

Target: the Foxugly EC2 fleet (Ubuntu 24.04, Python 3.14 from deadsnakes — `/usr/bin/python3.14`, PostgreSQL 16, port **8010**,
`/var/www/django_websites/Chronos`). Runbook: **`deploy/README.md`**; fleet rules: `OPERATIONS.md`.

- **Settings fail closed outside DEBUG**: `SECRET_KEY` (bare fleet name; `DJANGO_SECRET_KEY` still
  read locally), `ALLOWED_HOSTS` (never `*`), and `DB_ENGINE=postgresql` are required — no silent
  fallback to a SQLite file. HTTPS/HSTS/secure cookies, Sentry (`SENTRY_DSN`), `/health/`
  (`config/sante.py`, real `SELECT 1`, 503 when down, public).
- **Owner's standing rule: no personal data and no e-mail content ever reaches Sentry.**
  The SDK defaults are not enough (sentry-sdk still sends the request body, the full URL
  with its share token, headers and breadcrumbs — proven by probe, audit 2026-10-18). All options
  live in `config/sentry_filtres.reglages_sentry()`: `data_collection` (sentry-sdk 3; no user, cookies,
  body or local variables; sentry-sdk 3 removed its EventScrubber, so `config/sentry_scrub.py`
  re-applies its denylist), body never read, explicit integrations (`DjangoIntegration(cache_spans=False)`,
  `LoggingIntegration(level=None, event_level=ERROR)` — 3.0 no longer enables it nor makes events
  from `logger.error`), `attach_stacktrace=False`, and
  allow-list filters on events, spans (`before_send_span`) and breadcrumbs (token path segments → `[token]`,
  no query string, user = opaque id, no `extra`, anything from `events.*` keeps type + stack only).
  A test walks every URL route with `token`/`key` and a probe goes through the real WSGI handler.
- **Logs keep no token and no search**: gunicorn has no access log; nginx logs with
  `chronos_sans_jeton` (path without query string, tokens masked, no Referer); Django's console
  goes through `config/journaux.MasquerJetons`. Unicode digits (`²`) in ids → `filtres.identifiant()`.
- **Evidence is never served publicly.** No `/media/` location (nginx answers 404). `reponse_de_piece`
  (`events/views/pieces.py`, both paths) checks rights, then — when `PIECES_X_ACCEL_PREFIX` is set — answers
  `X-Accel-Redirect` to an nginx `location internal;` whose `types {}` only keep pdf/jpeg/png and send
  everything else as `application/octet-stream`. The first X-Accel use in the fleet.
- **CSP with nonces** (Django's built-in `SECURE_CSP`): every inline `<script>` carries
  `nonce="{{ csp_nonce }}"`; scripts only from self (`static/vendor`); attachments served by nginx carry
  `Content-Security-Policy: sandbox` except PDFs (browsers refuse to render a sandboxed PDF); styles may be inline
  (FullCalendar, vis, Quill inject them). Adding an inline script without the nonce breaks it in every
  browser — a test checks every page's scripts against the header.
- **Mail**: `events/courrier_graph.py` (Graph `/sendMail` through `events/graph.py`) when
  `GRAPH_SENDER` is set; console otherwise. `check --deploy` refuses the console backend
  (`mail.E001`), which is why CI sets `GRAPH_SENDER` for that step.
- **Microsoft 365 side** is scripted in `deploy/m365-setup.ps1` (run from the PC, PowerShell): two
  Entra apps (« Chronos » for Graph, « Chronos Exchange » for aliases), Exchange RBAC roles scoped
  to the import/sender mailbox only (`Application Mail.ReadWrite`, `Application Mail.Send`,
  `Mail Recipients`), SSM parameters, then a dry run and the timer on the box. Client secret and
  certificate expire **2028-10-09**.
- **The repo is public since 2026-11-09**, and its whole history was **anonymised** first: no real
  party, address or case detail may ever enter a tracked file, a commit message or a PR — test
  fixtures use invented names (ACME Bat, Paul Durand…) and `.example` domains. The GitHub repo was
  **deleted and recreated** (old PRs kept the original commits); new repo id `1451286801` (IAM trust
  of `chronos-deploy` updated), original history only in a local git-ignored bundle under
  `sauvegardes/`. The box now fetches over **HTTPS** (no deploy key; the old `github-chronos` alias
  and root key are unused).
- **Going-live facts (2026-10-09).** Port **8010** (8008 is Fabric, 8009 Facilitation). The repo was
  then private, pulled with a read-only deploy key. IAM and SSM were set up from CloudShell
  (`deploy/iam-cloudshell.sh`, `deploy/ssm-cloudshell.sh`). Units are installed by each deploy but
  were **enabled by hand once** (`chronos-env-fetch`, `chronos-gunicorn`,
  `chronos-mail-import.timer`).
- **The venv runs on `/usr/bin/python3.14`** (deadsnakes; the system `python3` stays 3.12).
  `ssm-deploy.sh` checks the venv's version before `pip install`: on a mismatch it rebuilds
  `.venv` **in place** (console-script shebangs hard-code the path), keeps the old one as
  `.venv.prev` and puts it back if the rebuild fails.
- **A failed deploy step fails the deploy.** SSM runs the command list as one script and keeps only
  the last exit code; `set -eu` comes first (`deploy.yml`), and `ssm-deploy.sh` refuses to run
  without `/run/chronos/.env`. The first deploy reported success without migrating before this
  was fixed — `/health/` only does `SELECT 1` and cannot see missing tables.
- **Exchange aliases**: `events/exchange.py` + `scripts/exchange/manage_alias.ps1` (copied verbatim
  from PushIT). Unlike PushIT, failure is not swallowed: add in Exchange first, save only on success.
  Certificate: PFX in SSM (`EXCHANGE_CERT_PFX_B64`), decoded by the env-fetch script into
  `/run/chronos/exchange.pfx` — never on disk in the app tree.
- **Backups**: `manage.py sauvegarder` handles PostgreSQL too (`pg_dump --format=custom`, read back with
  `pg_restore --list`, password via `PGPASSWORD` env only) — run it **by hand** before a risky
  migration. The scheduled backup is fleet-wide since 2026-10-15 (`OPERATIONS.md §3.23`): weekly
  `pg_dump` of every database to a locked S3 bucket + weekly EBS snapshot of the whole disk, which
  is what covers `media/` (the evidence files). `chronos-sauvegarde.timer` was retired that day.
- **CI runs on PostgreSQL 16 / Python 3.14** with production settings (`.github/workflows/ci.yml`),
  image pulled from `public.ecr.aws/docker/library/postgres:16` — Docker Hub's anonymous rate limit
  failed the CI before any test on 2026-10-09, and ECR's « Data limit exceeded » on 2026-10-11.
  PostgreSQL is therefore **not a service container** but plain steps: the image lives in the
  Actions cache (key `postgres-16-<YYYY-MM>`: one pull a month at most, three tries, last month's
  image as fallback), then `docker load` + `docker run`;
  deploy is the fleet's OIDC → SSM model (`deploy.yml`), units and nginx installed from the committed
  git blob. `.gitattributes` forces LF for everything under `deploy/` and `.github/`.
  **CodeQL** (`codeql.yml`, Python + JavaScript, `static/vendor/` excluded) runs on PR, push and weekly
  since 2026-11-09 — possible once the repo went public.
- `manage.py verifier_integrite`: counts + SHA-256 of every document; run on both sides of a transfer.
- **Retention** (audit M8): `manage.py purger_partages` (nightly, `chronos-purge.timer`, enabled by the
  deploy) erases invitations and share links dead for `RETENTION_PARTAGES_JOURS` (90) days — except a
  link that acted in the journal (its entries read the link for their author). Self-service account
  deletion at `/compte/supprimer/` (password-confirmed, refused while the account owns a dossier).
- **Sentry release**: the deploy writes `SENTRY_RELEASE=<sha>` to `/var/lib/fleet-deploy/Chronos.release.env`
  (root-only dir), read by the units as `EnvironmentFile=-…` after `.env`. No SSM parameter.
- **No `workflow_dispatch`** on the deploy: it only runs after a green CI on `main`. To redeploy, re-run CI.
- **Deploy trigger hardened (2026-11-19)**: the job also requires `workflow_run.event == 'push'` from this repo on `main`, and root refuses (before installing anything) a SHA that is not an ancestor of `main` (`merge-base --is-ancestor`); top-level `permissions: {}`.
- Local PostgreSQL 18 exists on the dev PC but its credentials are unknown; the PostgreSQL branch of
  the backup is tested with mocked `pg_dump`/`pg_restore`. The real check is CI and the server.

## Conventions and gotchas

- **Git repository since 2026-10-09** (default branch `main`). The `.gitignore` must keep
  excluding `db.sqlite3`, `media/`, `sauvegardes/`, `*.backup-*` (all hold copies of the
  evidence files), `exemples_courriels/` (real mails), `.venv/` and certificates. Before any
  `git add -A`, check that `git status` lists none of them.
- **Line endings: pre-existing files use CRLF, newer ones LF.** Preserve whatever a file already
  has; a heredoc that silently rewrites a whole file to LF turns a two-line fix into an unreadable
  diff.
- **`MAILERS` in `config/settings.py` is a legitimate Django 6.1 setting**, not a mistake — it
  replaced `EMAIL_BACKEND`. Locally it is on the console backend, so password-reset links print
  to the terminal; in production it sends through Graph.
- `SECRET_KEY`, `DEBUG` and `ALLOWED_HOSTS` read from `DJANGO_SECRET_KEY`, `DJANGO_DEBUG` and
  `DJANGO_ALLOWED_HOSTS`, and **both fail closed**. `DEBUG` is true only when `DJANGO_DEBUG` is
  exactly `"True"`, so a deployment that forgets the variable gets the safe setting rather than a
  full Django error page with its settings in it. The development `SECRET_KEY` is usable **only**
  under `DEBUG`: outside it, an unset `DJANGO_SECRET_KEY` raises `ImproperlyConfigured` instead of
  signing sessions and CSRF tokens with a key published in this repository.
- **`events/migrations/0003_event_dossier.py` is a hand-written data migration** that attached the
  pre-existing events to an initial dossier. Its forward direction is idempotent (`get_or_create`);
  it has **no reverse at all**, and that is deliberate — `migrate events 0002` stops on
  `IrreversibleError`. There is no honest reverse: dropping the column would hit *every* dossier,
  not just the one this migration created, and `CASCADE` would take with it `DossierAccess` grants
  made long afterwards. Worse, a reverse-then-forward cycle would re-attach every event in the
  database to the single initial dossier, silently merging separate cases into one chronology.
  Preserve the irreversibility; going back is a decision to take by hand, with a backup.

## Work in progress

`docs/superpowers/` carries the design record: `specs/` holds the numbered decisions (referenced in
code comments as "spec D2", "spec D5"), `plans/` holds the task-by-task plan, `decisions-l1.md` the
rulings taken during execution, and `backlog.md` what has been requested, deferred or deliberately
left out — read `backlog.md` first, it is the most current of the four.

**Lots L1 to L6 are done, plus the temporal-precision work, the robustness + backup lot of
2026-10-08, and on 2026-10-09 the go-live and the email-import work** (layers as events, the
« Relever les courriels » button, alias suffix), and on 2026-10-10 better reply/forward linking
(Exchange `ATT` suites, every quoted block, content match for a forward whose header was lost) and
`Event.destinataires`, back-filled in production by `relier_courriels --recalculer --appliquer`
(26 replies and 4 forwards linked, 47 events with recipients). The suite is at **774 tests**, green,
with no pending migrations (latest: `0023_cite_destinataires`). Delivered: a shared `base.html` with navbar and logout,
`404.html` / `500.html`, the event form as a modal (page version kept as the no-JavaScript
fallback), a Quill rich-text editor sanitised server-side by nh3 (`events/sanitize.py`), four views
(chronology, month, week, list — the last three render without JavaScript), content-hash
deduplication of documents per dossier, invitations, anonymous share links, the
date / instant / interval model described above, the event-detail modal and the FullCalendar tabs
described in *Front end*, and on 2026-10-08:

- **Optimistic locking on `Event`.** `Event.version` is sent back by the form as a hidden field;
  `EventForm.save` does `UPDATE … WHERE version = expected` in **one** query and raises
  `ValidationError` on a mismatch, which the views already turn into a form error inside their
  transaction (so the same POST's attachments are not stored either). Read-then-write would
  reopen the race. A POST with no `version` is *not* checked, like `precision`; the admin keeps
  last-write-wins but bumps the version.
- **Upload size limit** `DOCUMENT_TAILLE_MAX` (50 MB) in `_save_documents`, which now validates
  **every** file before writing any: the views' transaction rolls back rows, not files.
- `hotes_autorises()` for `ALLOWED_HOSTS`; `DossierQuerySet` returns `none()` for an anonymous
  user (`accessible_by`, `writable_by`, and `owned_by`, which `get_dossier_for_owner` now uses).

What is deliberately **not** done, and recorded in `backlog.md` (section « Ouvert »):

- Backups land on the same disk by default. `--destination` points elsewhere; choosing Dropbox
  sends the evidence to a third party, which is the owner's call, not the code's.
- Four unreferenced `.jpg` files sit in `media/`, from before this work. They are left untouched
  on purpose: on an evidence set, deleting a file nobody can currently explain is the worse error.
  (Documents removed *through the application* do have their file deleted — see invariant 4.)
- Production follow-ups (owner's side or fleet-wide): Sentry is wired since 2026-10-09
  (`chronos-backend`) and UptimeRobot watches `/health/`; `OPERATIONS.md` (repo `foxugly-ops`) lists
  Chronos since 2026-10-09. Off-box backup is covered by the fleet-wide weekly S3 dump + EBS snapshot
  (2026-10-15); HSTS is sent once, by Django (fixed 2026-10-11, `test_entetes_nginx.py`). Workflow
  actions are pinned by commit SHA (2026-11-09). `chronos-gunicorn` carries the hardening
  block of `OPERATIONS.md §3.22` since 2026-10-10 (fleet backlog #17), guarded by
  `events/tests/test_durcissement_systemd.py`.

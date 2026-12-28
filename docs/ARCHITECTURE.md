# Architecture and decisions

## 1. A separate service, simple inside

The ticket system is its **own service**: its own git repository, PostgreSQL database and Docker image.
The executive wall, Tradi, department TVs and future apps (HR app...) only use its REST API.

- *Why separate:* other apps depend on it, it is released on its own schedule, and HR data stays in one place
  with its own access rules.
- *Why not split further:* inside, it is one Django project with four small apps. More services
  (one for notifications, one for workflows...) would add network calls and deployments without benefit at our size.

```
            ┌──────────────┐   JWT    ┌───────────────────────────────┐
  people →  │ web UI / wall │ ───────▶ │  Tickets service (Django)     │──▶ PostgreSQL 16
            └──────────────┘          │  /api/v1  /board  /admin       │──▶ Redis (rate limits)
  apps   →  HR app, Tradi… ─ API key ▶│                               │
  TVs    →  /board/IT/ (viewer login) └───────────────────────────────┘
```

## 2. The model

| Concept | What it is |
| --- | --- |
| **Team** | A department (`HR`, `IT`…) or a store (code = Cegid store code, e.g. `011`). |
| **Membership** | User × team × role: `manager`, `member` or `viewer` (TV). A user can be in several teams. |
| **Super admin** | `is_superuser`. Use separate accounts for it. Sees and can do everything. |
| **WorkflowTemplate** | A known process: onboarding, offboarding, equipment request, Cegid account request. Can be confidential. *Who can send it*: departments and stores, stores only, or departments only. |
| **TemplateVersion** | Numbered; edited as a draft, then published; published versions never change. Holds the *request form* the sender fills (a `rows` field lets a store list several people), saved on `Ticket.request_data`. |
| **StepDefinition** | Position, name, team (or "the store on the ticket"), form fields, skippable. |
| **Ticket** | `TCK-2026-000123`; `status` + `current_position`; `version` for optimistic locking. |
| **TicketStep** | One queue (team **or** person), `state`, who claimed it, form data. |
| **TicketEvent** | Append-only history; also the integration feed. |
| **Comment** | Public or internal (hidden from the creator). |

**Status** (where the ticket is in its life) and **current step** (which queue holds it) are separate fields:

```
open ──claim──▶ in_progress ──last step done──▶ resolved ──creator confirms (or 7 days)──▶ closed
  ▲                │                               │
  │                └─send back from first step──▶ waiting_on_requester ──resubmit──┐
  └──────────────────────────────────────────── reopen ◀─────┘                      │
  └─────────────────────────────────────────────────────────────────────────────────┘
any unfinished status ──creator cancels──▶ cancelled
```

**Steps** run by `position`. Steps with the same position run in parallel; the next position starts when all
of them are done or skipped. Example – onboarding v1:

```
0 HR  Validate the new hire        (form: full name, job title, start date)
1 IT  Create email and accounts    (form: work email, accounts)
2 HR  Final HR validation
3 ★   Welcome the new worker        ★ = the store chosen on the ticket
```

## 3. Rules (policies.py)

| Action | Who |
| --- | --- |
| Create | Department members/managers; in a store only the store manager; super admins |
| Who is asking | A store shares one account (its mailbox), so a ticket sent from a store requires *Demandé par (nom)* (`Ticket.requested_by_name`); shown to everyone who sees the ticket and in the API as `requested_by` |
| Store supervisors | `Team.supervisor` (an area manager, member of the SUP department) follows the tickets of their stores: those the store sent, and non-confidential ones about the store. Same view as the store (where, not who), page *Mes magasins*; cannot act for the store. Next: validate or reject store requests |
| Managing people | Super admins and the managers of `PEOPLE_MANAGER_TEAMS` (HR by default) add people and stores, change teams and roles, deactivate accounts and give temporary passwords, on the **People** page (`apps/accounts/people.py`). They never change super admin or staff accounts. A temporary password is shown once; the person must choose their own at the next sign-in (`User.must_change_password`). Changes are kept in the admin history |
| Start a process | Only from the kind of team the template allows (e.g. Cegid accounts from stores, arrivals from HR); a super admin without a team may start any |
| Send to | From a store: departments only (not other stores, not people; later also its supervisor). From a department: anywhere. Same rule when a store step forwards the ticket |
| Claim | Members/managers of the step's team (confidential: managers only); a step sent to a person is theirs at once |
| Assign / reassign / release someone else | Manager of the step's team, super admin (personal steps: super admin only) |
| Complete, send back, forward | The person on the step, or the team manager (working on an unclaimed step claims it) |
| Skip | Only steps marked *skippable* in the template, by the team manager or a super admin, with a reason |
| Confirm, reopen, cancel, resubmit, edit | The creator (or a super admin) |
| Internal note | People working on the ticket, not the creator |

**Visibility.** The creator sees their tickets in *tracking* view: status, steps and queue names, comments,
no person names, no internal notes, no form data. Handlers see the *full* view: anyone who has, had or was given
a step; managers of every team the ticket went through; members of every team the ticket has reached
(not for confidential tickets); super admins.

**Sending back** returns the ticket to the previous position, to the same people who did it. From the first
position it goes back to the creator. **Forwarding** (when completing) inserts a new step right after the current one.

## 4. Safety for other apps

- **Optimistic locking:** every answer has `ETag: "<version>"`; send `If-Match` on changes → `412` if someone
  changed the ticket meanwhile. Independently, every change locks the ticket row (`SELECT … FOR UPDATE`),
  so two people can never claim the same step: the second gets `409`. Tested with real threads on PostgreSQL.
- **Idempotency-Key** on create: a retried request (store offline, timeout) never creates a second ticket.
  This is also what makes a future offline mode for stores safe: they queue requests and replay them.
- **Stable IDs:** `TCK-YYYY-NNNNNN`, from a locked counter (no duplicates, no database ids exposed).
- **One error shape:** `{"error": {"code", "message", "details"}}`.
- **Versioned API:** `/api/v1/…`; a breaking change becomes `/api/v2/` while v1 keeps working.
- **Rate limits** per tier (standard 60/min, high 600/min, unlimited) for users and API keys; the login
  endpoint is limited per IP (20/min) against password guessing.

## 5. Events, KPIs, webhooks later

Every operation writes events in the same transaction as the change: either both are saved or neither.
`TicketEvent.id` only grows, so apps poll `GET /api/v1/events/?after=<last id>`.

- **KPIs later** (time waiting per queue, time per step and department, bottlenecks) are computed from events
  and `TicketStep.activated_at / claimed_at / completed_at` – including for tickets created before the KPI screen.
- **Webhooks later:** a small worker reads the same event table with one cursor per subscriber and POSTs them.
  No change to the ticket code is needed: the event table already is the outbox.

**Personal data:** event payloads never contain form values (only field names), so HR data in
`TicketStep.data` can be deleted or anonymized after the retention period without touching the history.
Never add passwords to step forms (the admin refuses field names like `password`).

## 6. Choices to revisit later

| Topic | v1 | Later |
| --- | --- | --- |
| Users | Django admin + `import_org` CSV | Sync from the project management tool / company directory (SSO) |
| Notifications | In-app | Email, then WhatsApp/SMS from the event feed |
| SLAs | Not yet | Deadline per template step, set by the template owner; escalation job |
| Attachments | Not yet | S3-compatible storage, size limits |
| Offline stores | Retries are safe (Idempotency-Key) | Client queue synced every few hours |
| Retention | Keep everything | Proposal: 3 years; HR form values anonymized 12 months after closing (check with HR, law 18-07) |
| Translations of data | Team/template names in one language | Per-language names if needed |

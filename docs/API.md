# API v1 – guide for other apps

Interactive documentation with every field: **`/api/docs/`** (OpenAPI schema at `/api/schema/`).

## Logging in

**People** (web UI, wall):
```http
POST /api/v1/auth/token/          {"username": "...", "password": "..."}
→ {"access": "...", "refresh": "..."}        access: 30 min, refresh: 7 days
Authorization: Bearer <access>
POST /api/v1/auth/token/refresh/  {"refresh": "..."}
```

**Apps** (HR app, Tradi, scripts): a super admin creates an *API client* in the admin. The key is shown once.
```http
Authorization: Api-Key <prefix>.<secret>
```
The app acts as its *service user*: it has exactly that user's team rights, further limited by the key's scopes:
`tickets:read` (GET), `tickets:write` (POST/PATCH), `events:read` (the event feed).
For a read-everything integration (wall, KPIs), make the service user a super admin and give only read scopes.

## Endpoints

| Method | Path | What |
| --- | --- | --- |
| GET | `/me/` | Me, my teams and roles, unread notifications |
| GET | `/teams/?kind=store` | Departments and stores |
| GET | `/ticket-types/` | `general` + templates with their steps and forms |
| GET | `/tickets/` | Tickets I can see (filters below), paginated |
| POST | `/tickets/` | Create (accepts `Idempotency-Key`) |
| GET | `/tickets/{id}/` | One ticket – `view: "full"` or `"tracking"` (creator) |
| PATCH | `/tickets/{id}/` | Creator edits title/description |
| POST | `/tickets/{id}/steps/{step}/claim/` | Take the step |
| POST | `/tickets/{id}/steps/{step}/unclaim/` | Release it |
| POST | `/tickets/{id}/steps/{step}/assign/` | Manager: `{"assignee": "username"}` |
| POST | `/tickets/{id}/steps/{step}/complete/` | `{"data": {...form...}, "comment": "", "forward_to": [{"team": "HR"}]}` |
| POST | `/tickets/{id}/steps/{step}/send-back/` | `{"reason": "..."}` |
| POST | `/tickets/{id}/steps/{step}/skip/` | Manager, skippable steps: `{"reason": "..."}` |
| POST | `/tickets/{id}/resubmit/` | Creator, after a send-back: `{"comment": ""}` |
| POST | `/tickets/{id}/confirm/` | Creator closes a resolved ticket |
| POST | `/tickets/{id}/reopen/` | Creator: `{"reason": "..."}` |
| POST | `/tickets/{id}/cancel/` | Creator: `{"reason": ""}` |
| GET/POST | `/tickets/{id}/comments/` | `{"body": "...", "internal": false}`, or multipart with `files` (see below) |
| GET | `/tickets/{id}/attachments/` | Files of the ticket you may see |
| GET | `/tickets/{id}/attachments/{file}/` | Download a file (`?inline=1` shows pictures) |
| GET | `/tickets/{id}/history/` | Events (tracking view for the creator) |
| GET | `/queue/` | Steps I can take or am working on |
| GET | `/boards/{team}/` | TV board data |
| GET | `/events/?after=0&limit=100` | Integration feed (API key with `events:read`, or super admin) |
| GET | `/notifications/?unread=true` | My notifications, text in my language |
| POST | `/notifications/{id}/read/`, `/notifications/read-all/` | Mark as read |

All paths start with `/api/v1`. `{id}` is the public id, e.g. `TCK-2026-000123`.

**List filters:** `status` (repeatable), `type` (template key or `general`), `store` (Cegid code), `creator_team`,
`waiting_in` (team code), `created_by_me`, `assigned_to_me`, `created_after`, `created_before` (YYYY-MM-DD),
`search` (title or id), `page`, `page_size` (max 100).

## Creating tickets

```jsonc
// General ticket, one team after another (default) or all at once ("parallel": true)
{"title": "Caisse 2 bloquée", "description": "…", "targets": [{"team": "IT"}, {"user": "a.benali"}]}

// From a template; "store" is required when a step goes to "the store on the ticket"
{"title": "Nouvel employé : Yacine", "template": "onboarding", "store": "011"}

// If you belong to several teams, say which one you send from
{"title": "…", "targets": [{"team": "IT"}], "creator_team": "HR"}
```

## Files

Send files with a comment, as `multipart/form-data` (the body may be empty):

```bash
curl -H "Authorization: Bearer $TOKEN" \
     -F "body=Photo de l'écran" -F "files=@ecran.jpg" -F "files=@ticket.pdf" \
     https://tickets.example/api/v1/tickets/TCK-2026-000123/comments/
```

- Accepted: jpg, png, gif, webp, heic, pdf, docx, xlsx, pptx, doc, xls, csv, txt. The content is checked,
  not only the extension (a renamed program is refused).
- At most 10 MB per file and 10 files per request (`MAX_UPLOAD_MB`, `MAX_FILES_PER_UPLOAD`).
- Files posted with an internal note are internal: the requester never sees or downloads them.
- Each comment in `GET .../comments/` lists its `attachments` with a `download` path. Downloads need the same
  login as the API; there is no public link.

## Safe changes

1. Read the ticket: the answer has `ETag: "4"` (also `version` in the body).
2. Send the change with `If-Match: "4"`.
3. `412 stale_version` → someone changed it meanwhile: reload, show the user, retry.

Retrying a create after a timeout: send the same `Idempotency-Key` (any unique string, e.g. a UUID made when
the user pressed "Send"). Same key + same body → the first answer again (`Idempotent-Replayed: true`).
Same key + different body → `422`. Keys are kept 48 hours.

## Errors

```json
{"error": {"code": "conflict", "message": "Someone else already took this step.", "details": {}}}
```

| HTTP | code | Meaning |
| --- | --- | --- |
| 400 | `invalid_data` | Bad input; `details` lists fields (also step form fields) |
| 401 | `not_authenticated`, `authentication_failed`, `token_not_valid` | No, bad or expired token/key |
| 403 | `not_allowed`, `permission_denied` | Not your right, or missing API key scope |
| 404 | `not_found` | Does not exist **or** you cannot see it |
| 409 | `conflict` | Wrong state (step already taken, not active, ticket finished…) |
| 412 | `stale_version` | `If-Match` too old; `details.current_version` |
| 422 | `idempotency_key_reused` | Same key, different request |
| 429 | `throttled` | Too many requests; wait `Retry-After` seconds |

## Reading the event feed

```python
after = load_cursor()  # 0 the first time
while True:
    page = get("/api/v1/events/", params={"after": after, "limit": 200})
    for event in page["results"]:
        handle(event)  # make it safe to see the same event twice
    after = page["next_after"]
    save_cursor(after)
    if not page["results"]:
        sleep(30)
```

Event types: `ticket.created`, `ticket.updated`, `step.activated`, `step.claimed`, `step.unclaimed`,
`step.assigned`, `step.completed`, `step.skipped`, `step.added`, `ticket.sent_back`, `ticket.resubmitted`,
`ticket.resolved`, `ticket.reopened`, `ticket.closed`, `ticket.cancelled`, `ticket.commented`.
Payloads never contain form values.

## Rate limits

Per user or API key per minute: `standard` 60, `high` 600, `unlimited`. Set the tier on the user or the API
client in the admin. Login is limited per IP address (20/min).

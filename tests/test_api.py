"""The REST API as other apps and the web UI use it."""

import uuid

import pytest

URL = "/api/v1/tickets/"


def create(client, **body):
    body = {
        "title": "Printer broken",
        "targets": [{"team": "IT"}],
        "requested_by": "Lina Benali",
        **body,
    }
    return client.post(URL, body, format="json")


def detail(public_id, action=""):
    return f"{URL}{public_id}/{action}"


def step_url(public_id, step_id, action):
    return f"{URL}{public_id}/steps/{step_id}/{action}/"


@pytest.fixture
def ticket(org, api):
    """A general ticket from the store to IT; returns its JSON as the creator saw it."""
    response = create(api(org.store_boss))
    assert response.status_code == 201, response.data
    return response.data


def first_step_id(api, user, public_id):
    return api(user).get(detail(public_id)).data["steps"][0]["id"]


# --- Create -----------------------------------------------------------------


def test_create_returns_tracking_view_for_the_creator(ticket):
    assert ticket["public_id"].startswith("TCK-")
    assert ticket["view"] == "tracking"
    assert ticket["status"] == "open"
    assert ticket["where"] == ["Informatique"]
    assert ticket["store"] == "011"
    assert "claimed_by" not in ticket["steps"][0]


def test_create_from_template(org, templates, api):
    response = api(org.hr_boss).post(
        URL, {"title": "New: Yacine", "template": "onboarding", "store": "011"}, format="json"
    )
    assert response.status_code == 201
    assert response.data["type"] == "onboarding"
    assert response.data["view"] == "full"  # HR manager is also on the first step


def test_create_needs_template_or_targets(org, templates, api):
    client = api(org.hr_boss)
    assert client.post(URL, {"title": "x"}, format="json").status_code == 400
    both = {"title": "x", "template": "onboarding", "targets": [{"team": "IT"}]}
    assert client.post(URL, both, format="json").status_code == 400
    bad_target = {"title": "x", "targets": [{"team": "IT", "user": "hr_ana"}]}
    assert client.post(URL, bad_target, format="json").status_code == 400


def test_errors_have_one_shape(org, api):
    response = create(api(org.store_clerk))  # clerks cannot create
    assert response.status_code == 403
    assert response.data["error"]["code"] == "not_allowed"
    response = create(api(org.store_boss), title="")
    assert response.status_code == 400
    assert response.data["error"]["code"] == "invalid_data"
    assert "title" in response.data["error"]["details"]


def test_login_required(api):
    response = api().get(URL)
    assert response.status_code == 401
    assert response.data["error"]["code"] == "not_authenticated"


# --- Idempotency ------------------------------------------------------------


def test_same_idempotency_key_creates_once(org, api):
    client = api(org.store_boss)
    key = str(uuid.uuid4())
    first = client.post(
        URL,
        {"title": "A", "targets": [{"team": "IT"}], "requested_by": "Lina"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )
    again = client.post(
        URL,
        {"title": "A", "targets": [{"team": "IT"}], "requested_by": "Lina"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )
    assert first.status_code == again.status_code == 201
    assert first.data["public_id"] == again.data["public_id"]
    assert again["Idempotent-Replayed"] == "true"
    assert client.get(URL).data["count"] == 1


def test_idempotency_key_with_other_body_is_refused(org, api):
    client = api(org.store_boss)
    key = "offline-sync-42"
    client.post(
        URL,
        {"title": "A", "targets": [{"team": "IT"}], "requested_by": "Lina"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )
    response = client.post(
        URL,
        {"title": "B", "targets": [{"team": "IT"}], "requested_by": "Lina"},
        format="json",
        HTTP_IDEMPOTENCY_KEY=key,
    )
    assert response.status_code == 422
    assert response.data["error"]["code"] == "idempotency_key_reused"


def test_failed_request_can_be_retried_with_same_key(org, api):
    client = api(org.store_boss)
    bad = client.post(
        URL,
        {"title": "", "targets": [{"team": "IT"}], "requested_by": "Lina"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="k1",
    )
    good = client.post(
        URL,
        {"title": "Fixed", "targets": [{"team": "IT"}], "requested_by": "Lina"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="k1",
    )
    assert bad.status_code == 400 and good.status_code == 201


def test_too_long_idempotency_key(org, api):
    response = api(org.store_boss).post(
        URL,
        {"title": "A", "targets": [{"team": "IT"}], "requested_by": "Lina"},
        format="json",
        HTTP_IDEMPOTENCY_KEY="x" * 101,
    )
    assert response.status_code == 400


# --- Reading ----------------------------------------------------------------


def test_handler_sees_full_view_and_etag(org, api, ticket):
    response = api(org.it_sami).get(detail(ticket["public_id"]))
    assert response.status_code == 200
    assert response.data["view"] == "full"
    assert response["ETag"] == f'"{response.data["version"]}"'


def test_outsiders_get_404(org, api, ticket):
    response = api(org.hr_ana).get(detail(ticket["public_id"]))
    assert response.status_code == 404
    assert response.data["error"]["code"] == "not_found"


def test_list_filters(org, api, ticket):
    create(api(org.hr_ana), title="Badge reader")
    it = api(org.it_sami)
    assert it.get(URL).data["count"] == 2
    assert it.get(URL, {"store": "011"}).data["count"] == 1
    assert it.get(URL, {"search": "badge"}).data["count"] == 1
    assert it.get(URL, {"search": ticket["public_id"]}).data["count"] == 1
    assert it.get(URL, {"waiting_in": "IT"}).data["count"] == 2
    assert it.get(URL, {"waiting_in": "HR"}).data["count"] == 0
    assert it.get(URL, {"status": ["open", "resolved"]}).data["count"] == 2
    assert it.get(URL, {"type": "general"}).data["count"] == 2
    assert it.get(URL, {"type": "onboarding"}).data["count"] == 0
    assert it.get(URL, {"created_by_me": "true"}).data["count"] == 0
    assert it.get(URL, {"created_by_me": "false"}).data["count"] == 2
    assert it.get(URL, {"created_after": "2000-01-01"}).data["count"] == 2
    assert it.get(URL, {"creator_team": "HR"}).data["count"] == 1
    assert api(org.store_boss).get(URL).data["count"] == 1


def test_pagination(org, api):
    client = api(org.store_boss)
    for i in range(3):
        create(client, title=f"T{i}")
    page = client.get(URL, {"page_size": 2})
    assert page.data["count"] == 3
    assert len(page.data["results"]) == 2
    assert page.data["next"]


# --- Working ----------------------------------------------------------------


def test_claim_then_second_claim_conflicts(org, api, ticket):
    step_id = first_step_id(api, org.it_sami, ticket["public_id"])
    first = api(org.it_sami).post(step_url(ticket["public_id"], step_id, "claim"))
    assert first.status_code == 200
    assert first.data["status"] == "in_progress"
    assert first.data["steps"][0]["claimed_by"]["username"] == "it_sami"

    second = api(org.it_boss).post(step_url(ticket["public_id"], step_id, "claim"))
    assert second.status_code == 409


def test_if_match_protects_against_lost_updates(org, api, ticket):
    pid = ticket["public_id"]
    step_id = first_step_id(api, org.it_sami, pid)
    old = f'"{ticket["version"]}"'
    assert (
        api(org.it_sami).post(step_url(pid, step_id, "claim"), HTTP_IF_MATCH=old).status_code == 200
    )
    stale = api(org.it_boss).post(
        step_url(pid, step_id, "assign"), {"assignee": "it_boss"}, format="json", HTTP_IF_MATCH=old
    )
    assert stale.status_code == 412
    assert stale.data["error"]["details"]["current_version"] == ticket["version"] + 1
    bad = api(org.it_boss).post(step_url(pid, step_id, "unclaim"), HTTP_IF_MATCH="abc")
    assert bad.status_code == 400


def test_full_flow_over_http(org, api, ticket):
    pid = ticket["public_id"]
    it = api(org.it_sami)
    step_id = first_step_id(api, org.it_sami, pid)

    assert it.post(step_url(pid, step_id, "claim")).status_code == 200
    assert it.post(step_url(pid, step_id, "unclaim")).status_code == 200
    assigned = api(org.it_boss).post(
        step_url(pid, step_id, "assign"), {"assignee": "it_sami"}, format="json"
    )
    assert assigned.status_code == 200

    back = it.post(step_url(pid, step_id, "send-back"), {"reason": "Which one?"}, format="json")
    assert back.data["status"] == "waiting_on_requester"

    store = api(org.store_boss)
    again = store.post(detail(pid, "resubmit/"), {"comment": "Cash desk"}, format="json")
    assert again.data["status"] == "open"

    done = it.post(step_url(pid, step_id, "complete"), {"comment": "Toner replaced"}, format="json")
    assert done.data["status"] == "resolved"

    reopened = store.post(detail(pid, "reopen/"), {"reason": "Still streaks"}, format="json")
    assert reopened.data["status"] == "in_progress"
    it.post(step_url(pid, step_id, "complete"))
    closed = store.post(detail(pid, "confirm/"))
    assert closed.data["status"] == "closed"


def test_skip_over_http(org, templates, api):
    from apps.workflows.models import WorkflowTemplate

    version = WorkflowTemplate.objects.get(key="equipment-request").current_version()
    draft = version.copy_as_draft()
    draft.steps.update(skippable=True)
    draft.publish()
    created = api(org.store_boss).post(
        URL,
        {"title": "Scanner", "template": "equipment-request", "requested_by": "Lina"},
        format="json",
    )
    pid = created.data["public_id"]
    step_id = first_step_id(api, org.it_boss, pid)
    response = api(org.it_boss).post(
        step_url(pid, step_id, "skip"), {"reason": "ok"}, format="json"
    )
    assert response.status_code == 200
    assert response.data["steps"][0]["state"] == "skipped"


def test_edit_and_cancel(org, api, ticket):
    pid = ticket["public_id"]
    store = api(org.store_boss)
    edited = store.patch(detail(pid), {"title": "Printer 2"}, format="json")
    assert edited.status_code == 200 and edited.data["title"] == "Printer 2"
    cancelled = store.post(detail(pid, "cancel/"), {"reason": "Fixed"}, format="json")
    assert cancelled.data["status"] == "cancelled"


def test_form_errors_name_the_fields(org, templates, api):
    created = api(org.hr_boss).post(
        URL, {"title": "New", "template": "onboarding", "store": "011"}, format="json"
    )
    pid = created.data["public_id"]
    step_id = created.data["steps"][0]["id"]
    response = api(org.hr_boss).post(
        step_url(pid, step_id, "complete"), {"data": {"start_date": "soon"}}, format="json"
    )
    assert response.status_code == 400
    details = response.data["error"]["details"]
    assert set(details) == {"full_name", "job_title", "start_date"}


# --- Comments and history ---------------------------------------------------


def test_creator_does_not_see_internal_notes_or_names(org, api, ticket):
    pid = ticket["public_id"]
    it = api(org.it_sami)
    it.post(detail(pid, "comments/"), {"body": "Part ordered", "internal": True}, format="json")
    it.post(detail(pid, "comments/"), {"body": "We are on it"}, format="json")

    seen_by_creator = api(org.store_boss).get(detail(pid, "comments/")).data
    assert [c["body"] for c in seen_by_creator] == ["We are on it"]
    assert seen_by_creator[0]["author"] is None

    seen_by_it = it.get(detail(pid, "comments/")).data
    assert len(seen_by_it) == 2
    assert seen_by_it[0]["author"]["username"] == "it_sami"


def test_creator_cannot_post_internal_notes(org, api, ticket):
    response = api(org.store_boss).post(
        detail(ticket["public_id"], "comments/"), {"body": "x", "internal": True}, format="json"
    )
    assert response.status_code == 403


def test_history_views(org, api, ticket):
    pid = ticket["public_id"]
    step_id = first_step_id(api, org.it_sami, pid)
    api(org.it_sami).post(step_url(pid, step_id, "claim"))

    full = api(org.it_sami).get(detail(pid, "history/")).data
    assert [e["type"] for e in full] == ["ticket.created", "step.activated", "step.claimed"]
    assert full[2]["actor"] == "it_sami"

    tracking = api(org.store_boss).get(detail(pid, "history/")).data
    assert tracking[0]["by_you"] is True
    assert tracking[2]["queue"] == "Informatique"
    assert "actor" not in tracking[2]


# --- Other endpoints --------------------------------------------------------


def test_my_queue(org, api, ticket):
    rows = api(org.it_sami).get("/api/v1/queue/").data
    assert [r["ticket"] for r in rows] == [ticket["public_id"]]
    assert rows[0]["is_mine"] is False
    assert api(org.hr_ana).get("/api/v1/queue/").data == []


def test_me_teams_and_types(org, templates, api):
    me = api(org.store_boss).get("/api/v1/me/").data
    assert me["teams"] == [
        {"code": "011", "name": "Skechers Bab Ezzouar", "kind": "store", "role": "manager"}
    ]
    stores = api(org.store_boss).get("/api/v1/teams/", {"kind": "store"}).data
    assert [t["code"] for t in stores] == ["011"]
    types = api(org.store_boss).get("/api/v1/ticket-types/").data
    keys = [t["key"] for t in types]
    assert keys[0] == "general" and "onboarding" in keys
    onboarding = next(t for t in types if t["key"] == "onboarding")
    assert onboarding["needs_store"] is True
    assert onboarding["steps"][3]["team"] == "ticket store"


def test_unknown_api_version_is_404(org, api):
    assert api(org.store_boss).get("/api/v9/tickets/").status_code == 404


def test_openapi_schema(org, api):
    response = api(org.admin).get("/api/schema/")
    assert response.status_code == 200

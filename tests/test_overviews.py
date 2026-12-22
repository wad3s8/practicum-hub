import pytest

from tests.test_pages import PREFIX, create


@pytest.mark.parametrize("path", ["students/1/overview", "teams/1/overview"])
def test_overview_requires_auth(client, path):
    assert client.get(f"{PREFIX}/{path}").status_code == 401


def test_student_overview_multiple_teams_and_date_boundaries(client, graph):
    headers = graph["headers"]
    path = f"{PREFIX}/students/{graph['student']['id']}/overview"
    team = create(client, headers, "teams", {"name": "Second team"})
    create(client, headers, f"teams/{team['id']}/members", {
        "student_id": graph["student"]["id"], "joined_on": "2026-10-01", "left_on": "2026-11-23",
        "role": "Дизайнер",
    })
    result = client.get(path, headers=headers, params={"as_of": "2026-11-23"})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["student"] == graph["student"]
    assert body["university"] == graph["university"]
    assert body["memberships"]["total"] == 2
    first, second = body["memberships"]["items"]
    assert first["projects"][0]["project_title"] == graph["project"]["title"]
    assert second["team_name"] == "Second team"
    assert second["role"] == "Дизайнер"
    assert second["projects"] == []
    assert client.get(path, headers=headers, params={"as_of": "2026-11-24"}).json()["memberships"]["total"] == 1
    assert client.get(path, headers=headers, params={"as_of": "2026-08-31"}).json()["memberships"]["total"] == 0
    page = client.get(path, headers=headers, params={"as_of": "2026-11-23", "limit": 1, "offset": 1}).json()
    assert page["memberships"] == {"total": 2, "items": [second]}
    client.patch(f"{PREFIX}/project-teams/{graph['assignment']['id']}", headers=headers, json={"status": "paused"})
    assert client.get(path, headers=headers, params={"as_of": "2026-11-23"}).json()["memberships"]["items"][0]["projects"] == []


def test_team_overview_roster_history_period_selection_and_meetings(client, graph):
    headers = graph["headers"]
    team_id = graph["team"]["id"]
    path = f"{PREFIX}/teams/{team_id}/overview"
    other = create(client, headers, "teams", {"name": "Previous team"})
    create(client, headers, f"teams/{other['id']}/members", {
        "student_id": graph["student"]["id"], "joined_on": "2025-02-01", "left_on": "2025-05-31", "role": "Тимлид",
    })
    prior = create(client, headers, "project-teams", {
        "team_id": other["id"], "project_id": graph["project"]["id"], "period_name": "Spring 2025",
        "starts_on": "2025-01-01", "ends_on": "2025-06-30",
    })
    create(client, headers, "project-teams", {
        "team_id": other["id"], "project_id": graph["project"]["id"], "period_name": "Before joining",
        "starts_on": "2024-01-01", "ends_on": "2024-06-30",
    })
    future = create(client, headers, f"teams/{team_id}/meetings", {
        "title": "Next", "starts_at": "2099-01-01T12:00:00Z",
    })
    create(client, headers, f"teams/{team_id}/meetings", {
        "title": "Past", "starts_at": "2000-01-01T12:00:00Z",
    })
    response = client.get(path, headers=headers, params={"as_of": "2026-11-23"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["team"] == graph["team"]
    assert body["universities"] == [graph["university"]]
    assert body["next_meeting"]["id"] == future["id"]
    assert body["projects"]["total"] == 1
    assert body["projects"]["items"][0]["project_title"] == graph["project"]["title"]
    member = body["members"]["items"][0]
    assert member["student"] == graph["student"]
    assert member["is_current"] is True
    assert member["other_practicums"] == [{
        "team_id": other["id"], "team_name": "Previous team", "project_team_id": prior["id"],
        "project_title": graph["project"]["title"], "period_name": "Spring 2025",
        "starts_on": "2025-02-01", "ends_on": "2025-05-31",
    }]
    page = client.get(path, headers=headers, params={
        "as_of": "2026-11-23", "members_offset": 1, "projects_offset": 1,
    }).json()
    assert page["members"] == page["projects"] == {"total": 1, "items": []}
    assert page["universities"] == [graph["university"]]
    assert client.get(path, headers=headers, params={"as_of": "2026-08-01"}).json()["members"]["total"] == 0
    # A selected historical period includes its members even if they have since left.
    client.patch(f"{PREFIX}/teams/{team_id}/members/{graph['member']['id']}", headers=headers,
                 json={"left_on": "2026-10-01"})
    historical = client.get(path, headers=headers, params={
        "as_of": "2027-01-01", "project_team_id": graph["assignment"]["id"],
    }).json()
    assert historical["members"]["total"] == 1
    assert historical["members"]["items"][0]["is_current"] is False
    assert client.get(path, headers=headers, params={"project_team_id": prior["id"]}).status_code == 404


def test_empty_overviews_and_validation(client, graph):
    headers = graph["headers"]
    team = create(client, headers, "teams", {"name": "Empty"})
    result = client.get(f"{PREFIX}/teams/{team['id']}/overview", headers=headers)
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["members"] == body["projects"] == {"total": 0, "items": []}
    assert body["universities"] == []
    assert body["next_meeting"] is None
    student = create(client, headers, "students", {
        "full_name": "New student", "university_id": graph["university"]["id"], "study_group": "A",
    })
    assert client.get(f"{PREFIX}/students/{student['id']}/overview", headers=headers).json()["memberships"] == {"total": 0, "items": []}
    for resource in ["teams", "students"]:
        assert client.get(f"{PREFIX}/{resource}/999/overview", headers=headers).status_code == 404
        for params in [{"limit": 101}, {"as_of": "bad-date"}]:
            assert client.get(f"{PREFIX}/{resource}/1/overview", headers=headers, params=params).status_code == 422

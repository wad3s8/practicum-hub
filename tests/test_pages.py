from datetime import UTC, datetime, timedelta

import pytest

PREFIX = "/api/v1"


def create(client, headers, path, payload):
    response = client.post(f"{PREFIX}/{path}", headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.parametrize("path", ["search?q=test", "meetings", "statistics", "students/1/history"])
def test_pages_require_authentication(client, path):
    assert client.get(f"{PREFIX}/{path}").status_code == 401


def test_search_groups_counts_pagination_and_literal_wildcards(client, graph):
    headers = graph["headers"]
    for title in ["100% analytics", "100% analysis", "other"]:
        create(client, headers, "projects", {"title": title})
    create(client, headers, "teams", {"name": "100% team"})
    result = client.get(f"{PREFIX}/search", headers=headers,
                        params={"q": " 100% ", "limit": 1}).json()
    assert result["projects"]["total"] == 2
    assert len(result["projects"]["items"]) == 1
    assert result["teams"]["total"] == 1
    assert result["students"] == {"total": 0, "items": []}
    second = client.get(f"{PREFIX}/search", headers=headers,
                        params={"q": "100%", "limit": 1, "offset": 1}).json()
    assert second["projects"]["items"][0]["id"] != result["projects"]["items"][0]["id"]
    assert second["teams"] == {"total": 1, "items": []}
    for q in ["ivan", "ri-101"]:
        result = client.get(f"{PREFIX}/search", headers=headers, params={"q": q}).json()
        assert result["students"]["items"] == [graph["student"]]
    for params in [{}, {"q": " "}, {"q": ""}, {"q": "a", "limit": 101}, {"q": "a", "offset": -1}]:
        assert client.get(f"{PREFIX}/search", headers=headers, params=params).status_code == 422


def test_calendar_range_team_sorting_counts_and_validation(client, graph):
    headers = graph["headers"]
    team = graph["team"]
    other = create(client, headers, "teams", {"name": "Other"})
    meetings = [create(client, headers, f"teams/{team['id']}/meetings", {
        "title": "Review", "starts_at": stamp,
    }) for stamp in ["2026-11-24T12:00:00+05:00", "2026-11-23T12:00:00+05:00",
                     "2026-11-23T12:00:00+05:00"]]
    create(client, headers, f"teams/{other['id']}/meetings", {
        "title": "Review", "starts_at": "2026-11-23T12:00:00+05:00",
    })
    params = {"team_id": team["id"], "starts_from": "2026-11-23T07:00:00Z",
              "starts_before": "2026-11-24T07:00:00Z", "limit": 1, "offset": 1}
    response = client.get(f"{PREFIX}/meetings", headers=headers, params=params)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total"] == 2
    assert result["items"][0]["id"] == meetings[2]["id"]
    assert result["items"][0]["team_name"] == team["name"]
    assert result["items"][0]["ktalk_url"] is None
    assert client.get(f"{PREFIX}/meetings", headers=headers, params={"q": "%"}).json()["total"] == 0
    for invalid in [
        {"starts_from": "2026-11-24T12:00:00"},
        {"starts_from": "2026-11-24T12:00:00Z", "starts_before": "2026-11-24T12:00:00Z"},
        {"team_id": 0}, {"team_id": 2**63}, {"limit": 101},
    ]:
        assert client.get(f"{PREFIX}/meetings", headers=headers, params=invalid).status_code == 422
    assert client.get(f"{PREFIX}/meetings", headers=headers, params={"team_id": 999}).status_code == 404


def test_history_only_overlapping_projects_and_actual_participation_dates(client, graph):
    headers = graph["headers"]
    team_id = graph["team"]["id"]
    member_id = graph["member"]["id"]
    project_id = graph["project"]["id"]
    for start, end, period in [("2026-01-01", "2026-06-30", "Before joining"),
                               ("2027-01-01", "2027-06-30", "After leaving")]:
        create(client, headers, "project-teams", {
            "team_id": team_id, "project_id": project_id, "starts_on": start,
            "ends_on": end, "period_name": period,
        })
    response = client.patch(f"{PREFIX}/teams/{team_id}/members/{member_id}", headers=headers,
                            json={"joined_on": "2026-10-01", "left_on": "2026-11-30"})
    assert response.status_code == 200
    path = f"{PREFIX}/students/{graph['student']['id']}/history"
    result = client.get(path, headers=headers, params={"as_of": "2026-11-23"}).json()
    assert result["total"] == 1
    row = result["items"][0]
    assert row["team_name"] == "Alpha"
    assert row["project_title"] == "Bank analytics"
    assert row["starts_on"] == "2026-10-01"
    assert row["ends_on"] == "2026-11-30"
    assert row["is_current"] is True
    for as_of in ["2026-09-30", "2026-12-01"]:
        assert client.get(path, headers=headers, params={"as_of": as_of}).json()["items"][0]["is_current"] is False
    result = client.get(path, headers=headers, params={"offset": 1}).json()
    assert result == {"total": 1, "items": []}
    client.patch(f"{PREFIX}/project-teams/{graph['assignment']['id']}", headers=headers,
                 json={"status": "completed"})
    assert client.get(path, headers=headers, params={"as_of": "2026-11-23"}).json()["items"][0]["is_current"] is False
    assert client.get(f"{PREFIX}/students/999/history", headers=headers).status_code == 404


def test_history_preserves_membership_without_project(client, graph):
    headers = graph["headers"]
    other = create(client, headers, "teams", {"name": "No project"})
    create(client, headers, f"teams/{other['id']}/members", {
        "student_id": graph["student"]["id"], "joined_on": "2027-01-01", "role": "Дизайнер",
    })
    result = client.get(f"{PREFIX}/students/{graph['student']['id']}/history", headers=headers,
                        params={"as_of": "2026-11-23"}).json()
    assert result["total"] == 2
    row = result["items"][0]
    assert row["team_name"] == "No project"
    assert row["project_id"] is None
    assert row["project_team_id"] is None
    assert row["period_name"] is None
    assert row["is_current"] is False


def test_empty_statistics(client, curator):
    response = client.get(f"{PREFIX}/statistics", headers=curator[1])
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["projects_by_status"] == {"active": 0, "completed": 0, "continuing": 0}
    assert result["project_teams_by_status"] == {"active": 0, "completed": 0, "paused": 0}
    for field in ["projects_total", "project_teams_total", "teams_total", "students_total",
                  "universities_total", "meetings_upcoming"]:
        assert result[field] == 0
    assert result["students_by_university"] == []


def test_statistics_counts_entities_without_join_duplicates(client, graph):
    headers = graph["headers"]
    create(client, headers, "projects", {"title": "Done", "status": "completed"})
    empty_university = create(client, headers, "universities", {"name": "Empty"})
    create(client, headers, "project-teams", {
        "team_id": graph["team"]["id"], "project_id": graph["project"]["id"],
        "starts_on": "2025-01-01", "ends_on": "2025-06-01", "period_name": "Past", "status": "completed",
    })
    for delta in [-1, 1]:
        create(client, headers, f"teams/{graph['team']['id']}/meetings", {
            "title": "Meeting", "starts_at": (datetime.now(UTC) + timedelta(days=delta)).isoformat(),
        })
    result = client.get(f"{PREFIX}/statistics", headers=headers).json()
    assert result["projects_total"] == 2
    assert result["projects_by_status"] == {"active": 1, "completed": 1, "continuing": 0}
    assert result["project_teams_total"] == 2
    assert result["teams_total"] == result["students_total"] == result["meetings_upcoming"] == 1
    assert result["universities_total"] == 2
    assert result["students_by_university"] == [
        {"university_id": graph["university"]["id"], "university_name": "UrFU", "students_total": 1},
        {"university_id": empty_university["id"], "university_name": "Empty", "students_total": 0},
    ]

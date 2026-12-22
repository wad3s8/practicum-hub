import pytest

from tests.test_pages import PREFIX, create


@pytest.mark.parametrize("path", ["pages/teams", "pages/students", "projects/1/overview"])
def test_catalog_auth(client, path):
    assert client.get(f"{PREFIX}/{path}").status_code == 401


def test_teams_filters_and_counts(client, graph):
    headers = graph["headers"]
    path = f"{PREFIX}/pages/teams"
    params = {"as_of": "2026-11-23"}
    empty = create(client, headers, "teams", {"name": "Empty"})
    second = create(client, headers, "students", {
        "full_name": "Second", "university_id": graph["university"]["id"], "study_group": "X",
    })
    create(client, headers, f"teams/{graph['team']['id']}/members", {
        "student_id": second["id"], "joined_on": "2026-11-23", "role": "Тестировщик",
    })
    result = client.get(path, headers=headers, params=params)
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["total"] == 2
    alpha = body["items"][0]
    assert alpha["members_count"] == 2
    assert alpha["universities"] == [graph["university"]]
    assert alpha["active_projects"][0]["project_title"] == graph["project"]["title"]
    inactive = client.get(path, headers=headers, params={**params, "status": "inactive"}).json()
    assert inactive["total"] == 1
    assert inactive["items"][0]["id"] == empty["id"]
    assert inactive["items"][0]["members_count"] == 0
    assert inactive["items"][0]["universities"] == []
    filtered = client.get(path, headers=headers, params={**params, "university_id": graph["university"]["id"], "limit": 1}).json()
    assert filtered["total"] == 1
    assert filtered["items"] == [alpha]
    assert client.get(path, headers=headers, params={**params, "q": "%"}).json()["total"] == 0
    assert client.get(path, headers=headers, params={**params, "mine_only": True}).json()["total"] == 0
    create(client, headers, f"project-teams/{graph['assignment']['id']}/curators", {
        "account_id": graph["account"]["id"], "joined_on": "2026-11-23",
    })
    assert client.get(path, headers=headers, params={**params, "mine_only": True}).json()["total"] == 1
    assert client.get(path, headers=headers, params={"as_of": "2026-11-22", "mine_only": True}).json()["total"] == 0
    client.patch(f"{PREFIX}/projects/{graph['project']['id']}", headers=headers,
                 json={"curator_ids": [graph["account"]["id"]]})
    assert client.get(path, headers=headers, params={"as_of": "2026-11-22", "mine_only": True}).json()["total"] == 1
    assert client.get(path, headers=headers, params={"as_of": "2027-01-01", "status": "active"}).json()["total"] == 0
    paged = client.get(path, headers=headers, params={**params, "offset": 1, "limit": 1}).json()
    assert paged["total"] == 2 and len(paged["items"]) == 1


def test_student_periods_require_overlapping_membership_and_same_team(client, graph):
    headers = graph["headers"]
    path = f"{PREFIX}/pages/students"
    other = create(client, headers, "teams", {"name": "Past"})
    create(client, headers, f"teams/{other['id']}/members", {
        "student_id": graph["student"]["id"], "joined_on": "2025-02-01", "left_on": "2025-05-01", "role": "Тимлид",
    })
    for period, start, end in [("Spring", "2025-01-01", "2025-06-01"),
                                ("Before joining", "2024-01-01", "2024-06-01")]:
        create(client, headers, "project-teams", {
            "project_id": graph["project"]["id"], "team_id": other["id"],
            "period_name": period, "starts_on": start, "ends_on": end,
        })
    params = {"as_of": "2026-11-23"}
    response = client.get(path, headers=headers, params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1
    row = body["items"][0]
    assert row["university"] == graph["university"]
    assert len(row["current_memberships"]) == 1
    assert row["current_memberships"][0]["team_name"] == "Alpha"
    assert row["current_memberships"][0]["projects"][0]["project_title"] == graph["project"]["title"]
    assert [p["period_name"] for p in row["periods"]] == ["Autumn 2026", "Spring"]
    assert row["periods"][1]["starts_on"] == "2025-02-01"
    for filters, expected in [({"period_name": "Spring", "team_id": other["id"]}, 1),
                              ({"period_name": "Spring", "team_id": graph["team"]["id"]}, 0),
                              ({"period_name": "Before joining"}, 0), ({"team_id": other["id"]}, 0),
                              ({"q": "ri-101"}, 1), ({"q": "%"}, 0),
                              ({"university_id": 999}, 0)]:
        assert client.get(path, headers=headers, params={**params, **filters}).json()["total"] == expected
    page = client.get(path, headers=headers, params={**params, "offset": 1}).json()
    assert page["total"] == 1 and page["items"] == []


def test_project_overview_periods_curators_and_historical_universities(client, graph):
    headers = graph["headers"]
    path = f"{PREFIX}/projects/{graph['project']['id']}/overview"
    client.patch(f"{PREFIX}/projects/{graph['project']['id']}", headers=headers,
                 json={"curator_ids": [graph["account"]["id"]]})
    create(client, headers, "project-teams", {
        "project_id": graph["project"]["id"], "team_id": graph["team"]["id"],
        "period_name": "Before joining", "starts_on": "2024-01-01", "ends_on": "2024-06-01",
        "status": "completed",
    })
    response = client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project"]["id"] == graph["project"]["id"]
    assert body["curators"][0]["id"] == graph["account"]["id"]
    assert "password_hash" not in body["curators"][0]
    assert body["periods"] == ["Autumn 2026", "Before joining"]
    assert body["assignments"]["total"] == 2
    assert body["assignments"]["items"][0]["team_name"] == "Alpha"
    assert body["assignments"]["items"][0]["universities"] == [graph["university"]]
    assert body["assignments"]["items"][1]["universities"] == []
    filtered = client.get(path, headers=headers, params={"period_name": "Before joining", "status": "completed"}).json()
    assert filtered["assignments"]["total"] == 1
    assert filtered["periods"] == body["periods"]
    assert client.get(path, headers=headers, params={"offset": 2}).json()["assignments"] == {"total": 2, "items": []}


def test_empty_catalogs_and_invalid_filters(client, curator):
    headers = curator[1]
    for path in ["pages/teams", "pages/students"]:
        response = client.get(f"{PREFIX}/{path}", headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["total"] == 0 and response.json()["items"] == []
        for params in [{"limit": 101}, {"offset": -1}, {"university_id": 2**63}, {"as_of": "bad"}]:
            assert client.get(f"{PREFIX}/{path}", headers=headers, params=params).status_code == 422
    project = create(client, headers, "projects", {"title": "Empty"})
    result = client.get(f"{PREFIX}/projects/{project['id']}/overview", headers=headers).json()
    assert result["assignments"] == {"total": 0, "items": []}
    assert result["curators"] == result["periods"] == []
    assert client.get(f"{PREFIX}/projects/999/overview", headers=headers).status_code == 404
    assert client.get(f"{PREFIX}/pages/teams", headers=headers, params={"status": "paused"}).status_code == 422

from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.db import engine
from tests.conftest import PASSWORD
from tests.test_pages import PREFIX, create


def test_structured_student_names_and_cross_university_duplicates(client, graph):
    headers = graph["headers"]
    student = create(client, headers, "students", {
        "last_name": "Иванов", "first_name": "Иван", "middle_name": "Иванович",
        "university_id": graph["university"]["id"], "study_group": "A",
    })
    assert student["full_name"] == "Иванов Иван Иванович"
    result = client.patch(f"{PREFIX}/students/{student['id']}", headers=headers, json={"middle_name": None})
    assert result.status_code == 200, result.text
    assert result.json()["full_name"] == "Иванов Иван"
    for fields in ({"first_name": "А" * 195}, {"first_name": None, "last_name": None}):
        response = client.patch(f"{PREFIX}/students/{student['id']}", headers=headers, json=fields)
        assert response.status_code == 422, response.text
        assert client.get(f"{PREFIX}/students/{student['id']}", headers=headers).json() == result.json()
    other = create(client, headers, "universities", {"name": "Another"})
    second = create(client, headers, "students", {
        "full_name": "Иванов Иван", "university_id": other["id"], "study_group": "B",
    })
    duplicates = client.get(f"{PREFIX}/students/duplicates/search", headers=headers,
                            params={"full_name": " иванов иван "}).json()
    assert duplicates["total"] == 2
    assert {row["university"]["id"] for row in duplicates["items"]} == {other["id"], graph["university"]["id"]}
    assert client.get(f"{PREFIX}/students/duplicates/search", headers=headers,
                      params={"full_name": "Иванов Иван", "exclude_id": second["id"]}).json()["total"] == 1
    result = client.patch(f"{PREFIX}/students/{student['id']}", headers=headers, json={"full_name": "New Name"})
    assert result.status_code == 200
    assert result.json()["first_name"] is None and result.json()["last_name"] is None
    assert client.patch(f"{PREFIX}/students/{student['id']}", headers=headers,
                        json={"first_name": "Only"}).status_code == 422
    invalid = client.post(f"{PREFIX}/students", headers=headers, json={
        "full_name": "Mismatch", "first_name": "A", "last_name": "B",
        "university_id": other["id"], "study_group": "A",
    })
    assert invalid.status_code == 422


def test_team_members_require_a_role_from_the_lookup(client, graph):
    headers = graph["headers"]
    roles = client.get(f"{PREFIX}/lookups/team-roles", headers=headers).json()
    assert roles == [
        "Тимлид", "Аналитик", "Дизайнер", "Backend-разработчик", "Frontend-разработчик", "Тестировщик",
    ]
    teams = f"{PREFIX}/teams"
    team = f"{teams}/{graph['team']['id']}"
    member = f"{team}/members/{graph['member']['id']}"
    new = {"student_id": graph["student"]["id"], "joined_on": "2025-01-01", "left_on": "2025-02-01"}
    for fields in ({}, {"role": "member"}, {"role": "Участник"}, {"role": ""}, {"role": None}):
        body = {**new, **fields}
        assert client.post(teams, headers=headers, json={"name": "Invalid", "members": [body]}).status_code == 422
        assert client.post(team + "/members", headers=headers, json=body).status_code == 422
        assert client.patch(team, headers=headers, json={"new_members": [body]}).status_code == 422
        if fields:
            assert client.patch(member, headers=headers, json=fields).status_code == 422
            change = {"id": graph["member"]["id"], **fields}
            assert client.patch(team, headers=headers, json={"member_updates": [change]}).status_code == 422
    for role in roles:
        response = client.patch(member, headers=headers, json={"role": role})
        assert response.status_code == 200 and response.json()["role"] == role


def test_legacy_role_allows_date_changes_and_explicit_replacement(client, graph):
    headers = graph["headers"]
    member_id = graph["member"]["id"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE team_member SET role = 'member' WHERE id = :id"), {"id": member_id})
    team = f"{PREFIX}/teams/{graph['team']['id']}"
    assert client.get(team + "/form", headers=headers).json()["members"][0]["role"] == "member"
    change = {"id": member_id, "left_on": "2026-12-31"}
    assert client.patch(team, headers=headers, json={"member_updates": [change]}).status_code == 200
    result = client.patch(f"{team}/members/{member_id}", headers=headers, json={"role": "Дизайнер"})
    assert result.json()["role"] == "Дизайнер" and result.json()["left_on"] == "2026-12-31"


def test_team_form_atomic_create_edit_and_rollback(client, graph):
    headers = graph["headers"]
    team = create(client, headers, "teams", {
        "name": "Form team", "university_id": graph["university"]["id"],
        "members": [{"student_id": graph["student"]["id"], "role": "Дизайнер", "joined_on": "2026-09-01"}],
    })
    path = f"{PREFIX}/teams/{team['id']}"
    form = client.get(path + "/form", headers=headers).json()
    assert form["university_id"] == graph["university"]["id"]
    member = form["members"][0]
    # A failure late in the request must roll back both name and membership changes.
    response = client.patch(path, headers=headers, json={
        "name": "Must rollback", "member_updates": [{"id": member["id"], "role": "Тимлид"}],
        "new_members": [{"student_id": graph["student"]["id"], "joined_on": "2026-10-01", "role": "Аналитик"}],
    })
    assert response.status_code == 409, response.text
    assert client.get(path + "/form", headers=headers).json() == form
    response = client.patch(path, headers=headers, json={
        "name": "Renamed", "university_id": None,
        "member_updates": [{"id": member["id"], "left_on": "2026-10-01"}],
        "new_members": [{"student_id": graph["student"]["id"], "role": "Тимлид", "joined_on": "2026-10-02"}],
    })
    assert response.status_code == 200, response.text
    assert response.json()["university_id"] is None
    assert len(client.get(path + "/members", headers=headers).json()) == 2
    assert client.get(path + "/form", headers=headers).json()["members"][0]["role"] == "Тимлид"
    assert client.patch(path, headers=headers, json={
        "name": "Wrong team", "member_updates": [{"id": graph["member"]["id"], "role": "Аналитик"}],
    }).status_code == 404
    before = len(client.get(f"{PREFIX}/teams", headers=headers).json())
    assert client.post(f"{PREFIX}/teams", headers=headers, json={
        "name": "Invalid", "members": [{"student_id": 999, "joined_on": "2026-01-01", "role": "Тимлид"}],
    }).status_code == 404
    assert len(client.get(f"{PREFIX}/teams", headers=headers).json()) == before
    assert client.patch(path, headers=headers, json={"name": None}).status_code == 422


def test_primary_university_is_preserved_for_empty_team(client, graph):
    headers = graph["headers"]
    team = create(client, headers, "teams", {"name": "Empty university team", "university_id": graph["university"]["id"]})
    result = client.get(f"{PREFIX}/pages/teams", headers=headers, params={"q": "Empty university", "university_id": graph["university"]["id"]}).json()
    assert result["total"] == 1
    assert result["items"][0]["universities"] == [graph["university"]]
    assert client.get(f"{PREFIX}/teams/{team['id']}/overview", headers=headers).json()["universities"] == [graph["university"]]
    assert client.delete(f"{PREFIX}/universities/{graph['university']['id']}", headers=headers).status_code == 409


def test_project_table_counts_distinct_teams_and_lookups(client, graph):
    headers = graph["headers"]
    client.patch(f"{PREFIX}/projects/{graph['project']['id']}", headers=headers,
                 json={"curator_ids": [graph["account"]["id"]]})
    create(client, headers, "project-teams", {
        "project_id": graph["project"]["id"], "team_id": graph["team"]["id"],
        "starts_on": "2025-01-01", "ends_on": "2025-06-01", "period_name": "Past", "status": "completed",
    })
    result = client.get(f"{PREFIX}/pages/projects", headers=headers,
                        params={"as_of": "2026-11-23", "mine_only": True}).json()
    assert result["total"] == 1
    row = result["items"][0]
    assert row["teams_total"] == 1
    assert row["current_teams"] == [graph["team"]]
    assert row["curators"][0]["id"] == graph["account"]["id"]
    assert client.get(f"{PREFIX}/pages/projects", headers=headers, params={"status": "completed"}).json()["total"] == 0
    assert client.get(f"{PREFIX}/pages/projects", headers=headers, params={"offset": 1}).json()["items"] == []
    periods = client.get(f"{PREFIX}/lookups/periods", headers=headers, params={"team_id": graph["team"]["id"]}).json()
    assert periods == {"total": 2, "items": ["Autumn 2026", "Past"]}
    accounts = client.get(f"{PREFIX}/accounts", headers=headers, params={"system_role": "curator", "is_active": True, "q": "Curator"}).json()
    assert len(accounts) == 1
    assert client.get(f"{PREFIX}/universities", headers=headers, params={"q": "no match"}).json() == []
    assert "Дизайнер" in client.get(f"{PREFIX}/lookups/team-roles", headers=headers).json()


def test_profile_password_and_logout_revoke_tokens(client, curator):
    account, headers = curator
    response = client.patch(f"{PREFIX}/auth/me", headers=headers, json={"full_name": "Updated", "email": "NEW@example.com"})
    assert response.status_code == 200
    assert response.json()["email"] == "new@example.com"
    assert client.patch(f"{PREFIX}/auth/me", headers=headers, json={"email": "admin@example.com"}).status_code == 409
    assert client.patch(f"{PREFIX}/auth/me", headers=headers, json={"system_role": "admin"}).status_code == 422
    assert client.post(f"{PREFIX}/auth/change-password", headers=headers, json={"current_password": "wrong", "new_password": "new-password-long"}).status_code == 401
    assert client.post(f"{PREFIX}/auth/change-password", headers=headers, json={"current_password": PASSWORD, "new_password": "new-password-long"}).status_code == 204
    assert client.get(f"{PREFIX}/auth/me", headers=headers).status_code == 401
    assert client.post(f"{PREFIX}/auth/login", json={"email": "new@example.com", "password": PASSWORD}).status_code == 401
    response = client.post(f"{PREFIX}/auth/login", json={"email": "new@example.com", "password": "new-password-long"})
    assert response.status_code == 200
    fresh = {"Authorization": "Bearer " + response.json()["access_token"]}
    assert client.get(f"{PREFIX}/auth/me", headers=fresh).json()["id"] == account["id"]
    assert client.post(f"{PREFIX}/auth/logout", headers=fresh).status_code == 204
    assert client.get(f"{PREFIX}/auth/me", headers=fresh).status_code == 401


def test_home_and_meeting_description(client, graph):
    headers = graph["headers"]
    meeting = create(client, headers, f"teams/{graph['team']['id']}/meetings", {
        "title": "Review", "description": "Prepare a demo", "starts_at": (datetime.now(UTC) + timedelta(days=1)).isoformat(),
    })
    response = client.get(f"{PREFIX}/pages/home", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["upcoming_meetings"][0]["description"] == "Prepare a demo"
    assert response.json()["my_projects"]["total"] == 0
    updated = client.patch(f"{PREFIX}/meetings/{meeting['id']}", headers=headers, json={"description": ""})
    assert updated.status_code == 200 and updated.json()["description"] == ""


@pytest.mark.parametrize("path", ["pages/home", "pages/projects", "lookups/periods", "lookups/team-roles", "students/duplicates/search?full_name=Test", "teams/1/form"])
def test_new_routes_require_auth(client, path):
    assert client.get(f"{PREFIX}/{path}").status_code == 401


def test_migration_preserves_populated_core_tables(client, graph):
    config = Config("alembic.ini")
    command.downgrade(config, "0003")
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT full_name FROM student WHERE id = :id"),
                                     {"id": graph["student"]["id"]}) == graph["student"]["full_name"]
            assert connection.scalar(text("SELECT name FROM team WHERE id = :id"),
                                     {"id": graph["team"]["id"]}) == graph["team"]["name"]
    finally:
        command.upgrade(config, "head")
    assert client.get(f"{PREFIX}/students/{graph['student']['id']}", headers=graph["headers"]).json() == graph["student"]
    assert client.get(f"{PREFIX}/teams/{graph['team']['id']}", headers=graph["headers"]).json() == graph["team"]

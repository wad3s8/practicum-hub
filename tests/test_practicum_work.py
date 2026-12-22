from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from app.db import engine
from tests.test_pages import PREFIX, create


def test_new_operations_require_login(client):
    for method, path in [
        ("get", "lookups/today"), ("post", "meetings"), ("patch", "meeting-tasks/1"),
        ("get", "project-teams/1/work"), ("put", "project-teams/1/grades/1/1"),
        ("post", "project-teams/1/artifacts"), ("delete", "teams/1/members/1"),
    ]:
        assert client.request(method, f"{PREFIX}/{path}").status_code == 401


def test_practicum_clock_and_future_membership(client, graph):
    h = graph["headers"]
    zone = timezone(timedelta(hours=5))
    before = datetime.now(zone).date()
    today = client.get(f"{PREFIX}/lookups/today", headers=h).json()
    assert today in {before.isoformat(), datetime.now(zone).date().isoformat()}
    for path in ("pages/teams", "pages/students", "pages/projects", "teams/1/overview", "students/1/overview"):
        assert client.get(f"{PREFIX}/{path}", headers=h).json()["as_of"] == today
    team = create(client, h, "teams", {"name": "New"})
    path = f"teams/{team['id']}/members"
    member = create(client, h, path, {
        "student_id": 1, "joined_on": (before + timedelta(days=5)).isoformat(), "role": "Аналитик",
    })
    endpoint = f"{PREFIX}/{path}/{member['id']}"
    assert client.delete(f"{PREFIX}/teams/1/members/{member['id']}", headers=h).status_code == 404
    assert client.delete(endpoint, headers=h).status_code == 204
    assert client.get(f"{PREFIX}/{path}", headers=h).json() == []
    started = create(client, h, path, {"student_id": 1, "joined_on": today, "role": "Аналитик"})
    assert client.delete(f"{PREFIX}/{path}/{started['id']}", headers=h).status_code == 409


def test_period_boundaries_and_period_counts(client, graph):
    h = graph["headers"]
    path = f"{PREFIX}/teams/1/members"
    assert client.patch(f"{path}/1", headers=h, json={"left_on": "2026-10-10"}).status_code == 200
    for start, end in [
        ("2026-08-01", "2026-09-01"), ("2026-10-10", None),
        ("2026-08-01", "2026-12-01"), ("2026-09-05", "2026-10-06"),
    ]:
        result = client.post(path, headers=h, json={
            "student_id": 1, "joined_on": start, "left_on": end, "role": "Дизайнер",
        })
        assert result.status_code == 409, result.text
    member = create(client, h, "teams/1/members", {
        "student_id": 1, "joined_on": "2026-10-11", "role": "Тимлид",
    })
    assert client.patch(f"{path}/1", headers=h, json={"left_on": "2026-10-11"}).status_code == 409
    assert client.patch(f"{PREFIX}/teams/1", headers=h, json={
        "name": "Не должно сохраниться", "member_updates": [{"id": member["id"], "joined_on": "2026-10-01"}],
    }).status_code == 409
    period = client.get(f"{PREFIX}/teams/1/overview?project_team_id=1", headers=h).json()
    assert period["team"]["name"] == graph["team"]["name"]
    assert period["members"]["total"] == 1
    assert period["members"]["items"][0]["role"] == "Тимлид"
    assignments = client.get(f"{PREFIX}/project-teams", headers=h).json()
    assert assignments[0]["members_count"] == 1
    assert assignments[0]["mine"] is False
    basics = {"project_id": 1, "team_id": 1, "period_name": "Ещё"}
    for start in ("2026-09-02", "2026-12-31"):
        assert client.post(f"{PREFIX}/project-teams", headers=h, json={
            **basics, "starts_on": start,
        }).status_code == 409
    next_period = create(client, h, "project-teams", {**basics, "starts_on": "2027-01-01"})
    assert client.patch(f"{PREFIX}/project-teams/{next_period['id']}", headers=h, json={
        "starts_on": "2026-12-31",
    }).status_code == 409


def test_concurrent_memberships_and_assignments(client, graph):
    headers = graph["headers"]
    team = create(client, headers, "teams", {"name": "Одновременно"})
    for path, bodies in [
        (f"teams/{team['id']}/members", [
            {"student_id": 1, "joined_on": start, "left_on": "2030-07-01", "role": "Аналитик"}
            for start in ("2030-01-05", "2030-01-06")
        ]),
        ("project-teams", [
            {"project_id": 1, "team_id": team["id"], "period_name": "Лето", "starts_on": start}
            for start in ("2030-01-05", "2030-01-06")
        ]),
    ]:
        with ThreadPoolExecutor(2) as pool:
            writes = [pool.submit(client.post, f"{PREFIX}/{path}", headers=headers, json=body)
                      for body in bodies]
            assert sorted(write.result().status_code for write in writes) == [201, 409]


def test_curator_and_parent_dates_including_open_end(client, graph):
    h = graph["headers"]
    path = f"{PREFIX}/project-teams/1"
    curator = {"account_id": graph["account"]["id"]}
    for dates in [
        {"joined_on": "2026-08-31"}, {"joined_on": "2027-01-01"},
        {"joined_on": "2026-09-01", "left_on": "2027-01-02"},
    ]:
        invalid = client.post(f"{path}/curators", headers=h, json={**curator, **dates})
        assert invalid.status_code == 422, invalid.text
    record = create(client, h, "project-teams/1/curators", {**curator, "joined_on": "2026-09-01"})
    link = f"{path}/curators/{record['id']}"
    assert client.get(f"{PREFIX}/project-teams", headers=h).json()[0]["mine"] is True
    assert client.patch(link, headers=h, json={"left_on": "2027-01-02"}).status_code == 422
    assert client.patch(path, headers=h, json={"starts_on": "2026-09-02"}).status_code == 422
    assert client.patch(path, headers=h, json={"ends_on": "2026-11-30"}).status_code == 200
    assert client.patch(link, headers=h, json={"left_on": "2026-11-30"}).status_code == 200
    assert client.patch(path, headers=h, json={"ends_on": "2026-11-29"}).status_code == 422
    assert client.patch(link, headers=h, json={"joined_on": "2026-08-31"}).status_code == 422
    assert client.get(path, headers=h).json()["ends_on"] == "2026-11-30"


def test_concurrent_curator_assignment_and_shortening_period(client, graph):
    h = graph["headers"]
    path = f"{PREFIX}/project-teams/1"
    with ThreadPoolExecutor(2) as pool:
        shorter = pool.submit(client.patch, path, headers=h, json={"ends_on": "2026-10-31"})
        add = pool.submit(client.post, path + "/curators", headers=h, json={
            "joined_on": "2026-11-01", "account_id": graph["account"]["id"],
        })
    assert (shorter.result().status_code, add.result().status_code) in {(200, 422), (422, 201)}
    end = client.get(path, headers=h).json()["ends_on"]
    curators = client.get(path + "/curators", headers=h).json()
    assert all(row["joined_on"] <= end for row in curators)


def test_project_curators_keep_past_meetings_and_do_not_duplicate(client, graph):
    h = graph["headers"]
    aid = graph["account"]["id"]
    project = create(client, h, "projects", {"title": "История", "curator_ids": [aid]})
    assignment = create(client, h, "project-teams", {
        "project_id": project["id"], "team_id": 1, "period_name": "Архив",
        "starts_on": "2000-01-01", "ends_on": "2000-12-31", "status": "completed",
    })
    create(client, h, f"project-teams/{assignment['id']}/curators", {
        "account_id": aid, "joined_on": "2000-01-01", "left_on": "2000-01-31",
    })
    for day in ("2000-01-31", "2000-02-01"):
        meeting = create(client, h, "teams/1/meetings", {"title": day, "starts_at": day + "T10:00:00Z"})
        assert meeting["mine"] is True and len(meeting["curators"]) == 1
    response = client.patch(f"{PREFIX}/projects/{project['id']}", headers=h, json={"curator_ids": []})
    assert response.status_code == 200 and not response.json()["curator_ids"]
    assert client.get(f"{PREFIX}/meetings/{meeting['id']}", headers=h).json() == meeting
    assert client.get(f"{PREFIX}/project-teams?project_id={project['id']}", headers=h).json()[0]["mine"] is True


def test_shared_grade_cells_artifacts_and_author(client, graph, admin):
    h = graph["headers"]
    path = f"{PREFIX}/project-teams/1"
    assert client.get(path + "/work", headers=h).json() == {"grades": [], "artifacts": []}
    link = {"name": "Пример", "url": "https://example.org"}
    artifact = create(client, h, "project-teams/1/artifacts", link)
    assert artifact == {"id": 1, **link}
    for url in ("javascript:alert(1)", "/file", "ftp://example.org", "https://", "https://bad host"):
        res = client.post(path + "/artifacts", headers=h, json={"name": "x", "url": url})
        assert res.status_code == 422, res.text
    grades = path + "/grades/1"
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(client.put, grades + "/1", headers=h, json={"score": 0, "comment": "Проверено"})
        b = pool.submit(client.put, grades + "/2", headers=admin, json={"score": 100})
    assert a.result().json() == {"score": 0, "student_id": 1, "checkpoint": 1,
                                 "comment": "Проверено", "account_id": graph["account"]["id"]}
    assert b.result().json()["account_id"] == 1
    work = client.get(path + "/work", headers=admin).json()
    assert work == {"grades": [a.result().json(), b.result().json()], "artifacts": [artifact]}
    updated = client.put(grades + "/1", headers=admin, json={"score": None, "comment": "Дополнить"}).json()
    assert updated == {**a.result().json(), "score": None, "comment": "Дополнить", "account_id": 1}
    for point, score in [(0, 0), (4, 100), (1, -1), (2, 101), (3, 5.2), (1, "22"), (1, True)]:
        assert client.put(f"{grades}/{point}", headers=h, json={"score": score}).status_code == 422
    assert client.put(path + "/grades/999/1", headers=h, json={"score": 55}).status_code == 404
    outsider = create(client, h, "students", {"university_id": 1, "full_name": "Test", "study_group": "X"})
    assert client.put(path + f"/grades/{outsider['id']}/1", headers=h, json={"score": 55}).status_code == 422
    assert client.patch(f"{PREFIX}/teams/1/members/1", headers=h, json={
        "joined_on": "2027-01-01",
    }).status_code == 409
    assert client.get(path + "/work", headers=h).json()["grades"] == [updated, b.result().json()]
    assert client.delete(path, headers=h).status_code == 409


def test_initial_artifacts_are_atomic(client, graph):
    h = graph["headers"]
    body = {"project_id": 1, "team_id": 1, "period_name": "Весна", "starts_on": "2027-01-01"}
    path = f"{PREFIX}/project-teams"
    link = {"name": "Тест", "url": "https://example.org/v1"}
    assert client.post(path, headers=h, json={**body, "artifacts": [link, {"name": "X", "url": "bad"}]}).status_code == 422
    assert len(client.get(path, headers=h).json()) == 1
    assigned = create(client, h, "project-teams", {**body, "artifacts": [link]})
    work = client.get(f"{path}/{assigned['id']}/work", headers=h).json()
    assert work == {"grades": [], "artifacts": [{"id": 1, **link}]}
    assert client.post(path, headers=h, json={**body, "artifacts": [link]}).status_code == 409
    assert client.get(f"{path}/{assigned['id']}/work", headers=h).json() == work


def test_legacy_backfill_preserves_ambiguous_and_overlapping_records(client, graph):
    config = Config("alembic.ini")
    command.downgrade(config, "0004")
    try:
        with engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO meeting(team_id, title, starts_at, description)
                VALUES (1, 'Only one', '2026-08-31 19:00Z', 'Original'),
                       (1, 'Two', '2026-11-01 09:00Z', 'Original'),
                       (1, 'None', '2026-08-31 18:59Z', 'Original')
            """))
            conn.execute(text("""
                INSERT INTO project_team(project_id, team_id, starts_on, ends_on, period_name, status, result)
                VALUES (1, 1, '2026-10-01', '2026-11-30', 'Legacy overlap', 'active', '')
            """))
            conn.execute(text("""
                INSERT INTO team_member(team_id, student_id, joined_on, left_on, role)
                VALUES (1, 1, '2026-10-01', '2026-11-30', 'Legacy role')
            """))
    finally:
        command.upgrade(config, "head")
    h = graph["headers"]
    rows = client.get(f"{PREFIX}/teams/1/meetings", headers=h).json()
    assert [row["project_team_id"] for row in rows] == [None, 1, None]
    assert all(row["description"] == "Original" and row["version"] == 1 for row in rows)
    assert len(rows[2]["students"]) == 1
    assert len(client.get(f"{PREFIX}/teams/1/members", headers=h).json()) == 2
    assert client.get(f"{PREFIX}/teams/1/overview?as_of=2026-11-01", headers=h).json()["members"]["total"] == 1
    assert len(client.get(f"{PREFIX}/project-teams", headers=h).json()) == 2
    team = client.get(f"{PREFIX}/pages/teams?as_of=2026-11-01", headers=h).json()["items"][0]
    assert team["members_count"] == 1 and len(team["active_projects"]) == 1
    assert team["active_projects"][0]["id"] == 2
    student = client.get(f"{PREFIX}/students/1/overview?as_of=2026-11-01", headers=h).json()
    assert student["memberships"]["total"] == 1
    assert student["memberships"]["items"][0]["projects"] == team["active_projects"]
    table = client.get(f"{PREFIX}/pages/students?as_of=2026-11-01", headers=h).json()["items"]
    assert table[0]["current_memberships"] == student["memberships"]["items"]
    assert client.patch(f"{PREFIX}/meetings/{rows[2]['id']}", headers=h, json={
        "project_team_id": 2,
    }).json()["project_title"] == graph["project"]["title"]

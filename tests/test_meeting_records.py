from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from app import models as m
from app.db import SessionLocal
from tests.test_pages import PREFIX, create

START = "2026-08-31T19:00:00Z"  # September 1, 00:00 in Yekaterinburg
END = "2026-12-31T18:59:59Z"


def test_preview_and_move_meeting_preserves_marks_and_tasks(client, graph):
    h = graph["headers"]
    meeting = create(client, h, "teams/1/meetings", {
        "starts_at": START, "title": "Семинар",
        "attendance": [{"student_id": 1, "present": False}],
        "tasks": [{"title": "Демо", "student_id": 1}],
    })
    path = f"{PREFIX}/meetings/{meeting['id']}"
    team = create(client, h, "teams", {"name": "Beta"})
    roster = f"{PREFIX}/teams/{team['id']}/meeting-preview"
    assert client.get(roster, headers=h, params={"starts_at": START}).json() == {
        "students": [], "curators": [], "previous_tasks": [],
    }
    patch = {"team_id": team["id"], "version": meeting["version"], "title": "Разбор"}
    assert client.patch(path, headers=h, json=patch).status_code == 422
    assert client.get(path, headers=h).json() == meeting

    create(client, h, f"teams/{team['id']}/members", {
        "student_id": 1, "joined_on": "2026-09-01", "role": "Дизайнер",
    })
    assignment = create(client, h, "project-teams", {
        "team_id": team["id"], "project_id": 1, "period_name": "Осень", "starts_on": "2026-09-01",
    })
    create(client, h, f"project-teams/{assignment['id']}/curators", {
        "account_id": graph["account"]["id"], "joined_on": "2026-09-01",
    })
    wrong = {"project_team_id": meeting["project_team_id"]}
    assert client.get(roster, headers=h, params={"starts_at": START, **wrong}).status_code == 422
    assert client.patch(path, headers=h, json={**patch, **wrong}).status_code == 422
    preview = client.get(roster, headers=h, params={"starts_at": START}).json()
    assert preview["curators"][0]["account_id"] == graph["account"]["id"]
    assert preview["students"][0]["role"] == "Дизайнер"
    assert client.get(path, headers=h).json() == meeting
    saved = client.patch(path, headers=h, json=patch).json()
    assert saved["team_id"] == team["id"] and saved["project_team_id"] == assignment["id"]
    assert saved["attendance"] == meeting["attendance"]
    assert saved["tasks"] == [{**meeting["tasks"][0], "role": "Дизайнер"}]
    assert preview == {key: saved[key] for key in ("students", "curators", "previous_tasks")}
    assert client.patch(path, headers=h, json=patch).status_code == 409


def test_complete_previous_tasks_with_meeting_edits_atomically(client, graph):
    h = graph["headers"]
    source = create(client, h, "teams/1/meetings", {
        "title": "Первая", "starts_at": START, "tasks": [{"title": "А"}, {"title": "Б"}],
    })
    current = create(client, h, "teams/1/meetings", {
        "title": "Вторая", "starts_at": END, "tasks": [{"title": "В"}],
    })
    path = f"{PREFIX}/meetings/{current['id']}"
    source_path = f"{PREFIX}/meetings/{source['id']}"
    preview = client.get(f"{PREFIX}/teams/1/meeting-preview", headers=h, params={
        "starts_at": END, "meeting_id": current["id"],
    }).json()
    assert preview["previous_tasks"] == source["tasks"]
    ids = [task["id"] for task in source["tasks"]]
    patch = {"title": "Новое название", "completed_previous_task_ids": ids}
    invalid = {**patch, "completed_previous_task_ids": ids + [current["tasks"][0]["id"]]}
    assert client.patch(path, headers=h, json=invalid).status_code == 409
    assert client.patch(path, headers=h, json={**patch, "tasks": [
        {"title": "Нет такого исполнителя", "student_id": 999},
    ]}).status_code == 422
    assert client.get(path, headers=h).json() == current
    assert client.get(source_path, headers=h).json() == source
    saved = client.patch(path, headers=h, json=patch).json()
    assert saved["title"] == patch["title"] and saved["previous_tasks"] == []
    updated = client.get(source_path, headers=h).json()
    assert updated["version"] == source["version"] + 1
    assert all(task["done"] for task in updated["tasks"])


def test_meeting_identity_shared_records_and_rollover(client, graph, admin):
    h = graph["headers"]
    aid = graph["account"]["id"]
    student = graph["student"]
    second = create(client, h, "students", {
        "full_name": student["full_name"], "study_group": "B", "university_id": student["university_id"],
    })
    assert second["id"] == aid
    create(client, h, "teams/1/members", {
        "student_id": second["id"], "role": "Дизайнер", "joined_on": "2026-09-01",
        "left_on": "2026-09-01",
    })
    create(client, h, "project-teams/1/curators", {
        "account_id": aid, "joined_on": "2026-09-01", "left_on": "2026-09-01",
    })
    meeting = create(client, h, "meetings", {
        "team_id": 1, "starts_at": START, "ends_at": "2026-09-01T01:00:00+05:00",
        "location": "301", "title": "Собрание", "status": "inProgress", "minutes": "Итоги",
        "attendance": [{"student_id": 1, "present": False}, {"student_id": 2, "present": True}],
        "tasks": [
            {"student_id": 2, "title": "Нарисовать макет"},
            {"account_id": aid, "title": "Обсудить", "done": True},
            {"title": "Распределить задачи"},
        ],
    })
    assert meeting["project_team_id"] == 1 and meeting["project_title"] == "Bank analytics"
    assert meeting["mine"] is True
    assert meeting["ends_at"] == "2026-08-31T20:00:00Z"
    assert meeting["curators"] == [{"account_id": aid, "full_name": graph["account"]["full_name"]}]
    assert [s["study_group"] for s in meeting["students"]] == [student["study_group"], "B"]
    assert meeting["students"][1]["university_name"] == graph["university"]["name"]
    assert meeting["attendance"] == [
        {"student_id": 1, "account_id": None, "present": False},
        {"student_id": 2, "account_id": None, "present": True},
    ]
    first, done, free = meeting["tasks"]
    assert first["owner_name"] == second["full_name"] and first["role"] == "Дизайнер"
    assert done["role"] == "Куратор" and done["owner_name"] == graph["account"]["full_name"]
    assert free["role"] is free["owner_name"] is None
    path = f"{PREFIX}/meetings/{meeting['id']}"
    other = client.get(path, headers=admin).json()
    assert other == {**meeting, "mine": False}
    patch = client.patch(path, headers=admin, json={
        "attendance": [{"student_id": 2, "present": False}, {"account_id": aid, "present": True}],
        "status": "completed", "version": meeting["version"],
    })
    assert patch.status_code == 200, patch.text
    assert [a["present"] for a in patch.json()["attendance"]] == [False, True]
    assert patch.json()["tasks"] == meeting["tasks"]
    later = create(client, h, "teams/1/meetings", {"title": "Демо", "starts_at": END})
    assert later["project_team_id"] == 1 and not later["curators"]
    assert [s["student_id"] for s in later["students"]] == [1]
    assert later["previous_tasks"] == [first, free]
    assert client.patch(f"{PREFIX}/meetings/{later['id']}", headers=h, json={
        "tasks": [{"id": first["id"], "title": "Чужая задача"}],
    }).status_code == 422
    task = client.patch(f"{PREFIX}/meeting-tasks/{first['id']}", headers=h, json={"done": True})
    assert task.json() == {**first, "done": True}
    assert client.patch(path, headers=h, json={
        "version": patch.json()["version"], "tasks": [],
    }).status_code == 409
    items = client.get(f"{PREFIX}/meetings?project_team_id=1", headers=h).json()["items"]
    assert items[1]["previous_tasks"] == [free]
    assert items[0]["minutes"] == "Итоги"
    updated = client.patch(path, headers=h, json={
        "attendance": [], "tasks": [{"id": free["id"], "title": "Готово", "done": True}],
    }).json()
    assert updated["attendance"] == []
    assert updated["tasks"] == [{**free, "title": "Готово", "done": True}]
    assert client.get(f"{PREFIX}/meetings/{later['id']}", headers=admin).json()["previous_tasks"] == []
    assert client.delete(path, headers=h).status_code == 204
    with SessionLocal() as db:
        for model in (m.MeetingTask, m.MeetingAttendance):
            assert db.scalar(select(func.count()).select_from(model)) == 0


def test_invalid_meeting_update_is_atomic(client, graph):
    h = graph["headers"]
    body = {"title": "Встреча", "starts_at": START}
    mark = {"student_id": 1, "present": False}
    task = {"student_id": 1, "title": "Записать"}
    current = create(client, h, "teams/1/meetings", {
        **body, "attendance": [mark], "tasks": [task], "ends_at": END,
    })
    path = f"{PREFIX}/meetings/{current['id']}"
    for patch in (
        {"attendance": [mark, mark]}, {"attendance": [{"present": True}]},
        {"attendance": [{**mark, "account_id": 2}]}, {"attendance": [{**mark, "present": None}]},
        {"attendance": [{**mark, "present": 1}]}, {"attendance": [{"account_id": 2, "present": True}]},
        {"tasks": [{**task, "account_id": 2}]}, {"tasks": [{"title": "    "}]},
        {"tasks": [{"title": "Чужой", "student_id": 999}]}, {"tasks": [{**task, "id": 99}]},
        {"tasks": [{**task, "id": 1}, {**task, "id": 1}]},
        {"status": "finished"}, {"ends_at": START}, {"starts_at": END}, {"attendance": None},
        {"starts_at": "2026-08-31T18:59:59Z"}, {"minutes": None},
    ):
        result = client.patch(path, headers=h, json={"minutes": "Не сохранять", **patch})
        assert result.status_code == 422, (patch, result.text)
    assert client.get(path, headers=h).json() == current
    assert client.patch(f"{PREFIX}/teams/1/members/1", headers=h, json={
        "joined_on": "2026-09-02",
    }).status_code == 409
    assert client.patch(f"{PREFIX}/project-teams/1", headers=h, json={
        "starts_on": "2026-09-02",
    }).status_code == 422
    assert client.delete(f"{PREFIX}/project-teams/1", headers=h).status_code == 409
    assert client.patch(path, headers=h, json={"ends_at": None}).json()["ends_at"] is None
    assert client.post(f"{PREFIX}/teams/1/meetings", headers=h, json={
        **body, "tasks": [task, {**task, "id": 1}],
    }).status_code == 422
    assert client.get(f"{PREFIX}/meetings", headers=h).json()["total"] == 1


def test_multiple_assignments_and_unassigned_team_tasks(client, graph):
    h = graph["headers"]
    project = create(client, h, "projects", {"title": "Второй проект"})
    second = create(client, h, "project-teams", {
        "project_id": project["id"], "team_id": 1, "starts_on": "2026-09-01", "period_name": "Осень",
    })
    body = {"title": "Совещание", "starts_at": START}
    path = f"{PREFIX}/teams/1/meetings"
    assert client.post(path, headers=h, json=body).status_code == 422
    assert client.post(path, headers=h, json={**body, "project_team_id": 99}).status_code == 404
    other = create(client, h, "teams", {"name": "Beta"})
    assert client.post(f"{PREFIX}/teams/{other['id']}/meetings", headers=h, json={
        **body, "project_team_id": 1,
    }).status_code == 422
    first = create(client, h, "teams/1/meetings", {
        **body, "project_team_id": 1, "tasks": [{"title": "Из первого проекта"}],
    })
    later = create(client, h, "teams/1/meetings", {
        **body, "starts_at": END, "project_team_id": second["id"],
    })
    assert later["previous_tasks"] == [] and later["project_title"] == project["title"]
    assert client.get(f"{PREFIX}/meetings?project_team_id=1", headers=h).json()["total"] == 1
    assert client.patch(f"{PREFIX}/meetings/{first['id']}", headers=h, json={
        "starts_at": "2026-12-31T19:00:00Z", "project_team_id": 1,
    }).status_code == 422
    shifted = client.patch(f"{PREFIX}/meetings/{first['id']}", headers=h, json={
        "starts_at": "2026-12-31T19:00:00Z",
    }).json()
    assert shifted["project_team_id"] == second["id"]
    unbound = create(client, h, f"teams/{other['id']}/meetings", {
        **body, "tasks": [{"title": "Без проекта"}],
    })
    same_team = create(client, h, f"teams/{other['id']}/meetings", {**body, "starts_at": END})
    assert same_team["project_team_id"] is None and same_team["previous_tasks"] == unbound["tasks"]
    client.patch(f"{PREFIX}/meetings/{unbound['id']}", headers=h, json={"status": "canceled"})
    assert client.get(f"{PREFIX}/meetings/{same_team['id']}", headers=h).json()["previous_tasks"] == []


def test_calendar_next_and_statistics_share_status_filter(client, graph):
    h = graph["headers"]
    meetings = [
        create(client, h, "teams/1/meetings", {
            "title": status, "status": status, "starts_at": f"2099-01-0{i}T08:30:00Z",
        }) for i, status in enumerate(["canceled", "completed", "scheduled", "inProgress"], 1)
    ]
    assert client.get(f"{PREFIX}/meetings", headers=h).json()["total"] == 4
    assert client.get(f"{PREFIX}/teams/1/meetings/next", headers=h).json() == meetings[2]
    assert client.get(f"{PREFIX}/teams/1/overview", headers=h).json()["next_meeting"] == meetings[2]
    home = client.get(f"{PREFIX}/pages/home", headers=h).json()
    assert home["statistics"]["meetings_upcoming"] == 2
    assert [m["id"] for m in home["upcoming_meetings"]] == [m["id"] for m in meetings[2:]]


def test_concurrent_meeting_edits(client, graph):
    h = graph["headers"]
    item = create(client, h, "teams/1/meetings", {"title": "Start", "starts_at": START})
    path = f"{PREFIX}/meetings/{item['id']}"

    def edit(fields):
        return client.patch(path, headers=h, json=fields).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(edit, [{"minutes": "А", "version": 1}, {"minutes": "Б", "version": 1}])) == [200, 409]
        assert list(pool.map(edit, [{"status": "completed"}, {"location": "302"}])) == [200, 200]
    row = client.get(path, headers=h).json()
    assert row["location"] == "302" and row["status"] == "completed" and row["version"] == 4

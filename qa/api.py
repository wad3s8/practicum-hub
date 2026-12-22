"""Black-box regressions against the disposable stack, with independent PostgreSQL reads."""

import re
import sys
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from sqlalchemy import text

from app.db import engine

if not __debug__ or engine.url.database != "practicum_check":
    raise SystemExit("Assertions and the disposable QA database are required")

http = httpx.Client(base_url="http://127.0.0.1:8000", timeout=30, trust_env=False)
paths = http.get("/openapi.json").raise_for_status().json()["paths"]
operations = {
    (verb.upper(), path)
    for path in paths
    for verb in paths[path]
    if verb in {"get", "put", "post", "patch", "delete", "head", "options", "trace"}
}
seen, successful, codes = set(), set(), Counter()
pw = "Practicum-QA-2026!"
tag = uuid4().hex[:8]
zone = timezone(timedelta(hours=5))
today = datetime.now(zone).date()


def d(offset):
    return (today + timedelta(days=offset)).isoformat()


def at(offset, clock="00:15"):
    return f"{d(offset)}T{clock}:00+05:00"


def sql(query, **params):
    # A new transaction must see the committed changes made over HTTP.
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(query), params)]


def call(method, route, payload=None, expected=200, auth=None, **params):
    path = ("/api/v1" if route != "/health" else "") + route
    operation = next(
        (verb, pattern)
        for verb, pattern in operations
        if verb == method and re.fullmatch(re.sub(r"{\w+}", "[0-9]+", pattern), path)
    )
    seen.add(operation)
    res = http.request(
        method, path, headers=curator if auth is None else auth, params=params, json=payload
    )
    codes[res.status_code] += 1
    if res.is_success:
        successful.add(operation)
    print(f"{method} {route} {params or ''} -> {res.status_code}")
    if res.status_code != expected:
        # Never dump auth responses or request bodies.
        detail = res.text[:350] if not res.is_success and not route.startswith("/auth") else ""
        raise AssertionError(f"{method} {route} expected {expected}, got {res.status_code} {detail}")
    if expected == 204:
        assert not res.content
        return None
    data = res.json()
    if expected >= 400:
        assert data.get("detail"), (route, expected)
    return data


def get(path, **kw):
    return call("GET", path, **kw)


def post(path, values, expected=201, **kw):
    return call("POST", path, values, expected, **kw)


def patch(path, values, expected=200, **kw):
    return call("PATCH", path, values, expected, **kw)


def put(path, values, expected=200, **kw):
    return call("PUT", path, values, expected, **kw)


def delete(path, expected=204, **kw):
    return call("DELETE", path, expected=expected, **kw)


def login(email, password=pw):
    token = post("/auth/login", dict(email=email, password=password), 200, auth={})
    return {"Authorization": "Bearer " + token["access_token"]}


def sessions():
    assert get("/health", auth={}) == {"status": "ok"}
    get("/students", expected=401, auth={})
    post("/auth/login", dict(email="inactive@example.com", password=pw), 401, auth={})
    user = dict(full_name="Тест Сотрудник", email=f"qa-{tag}@example.com", password=pw)
    employee = post("/auth/register", user, auth=admin)
    post("/auth/register", user, 409, auth=admin)
    assert get("/accounts", q=user["email"], auth=admin) == [employee]
    old = login(user["email"])
    assert get("/auth/me", auth=old) == employee
    post("/auth/register", user, 403, auth=old)
    access = f"/accounts/{employee['id']}/access"
    patch(access, {"is_active": False}, 403, auth=old)
    patch("/accounts/1/access", {"is_active": False}, 409, auth=admin)
    assert not patch(access, {"is_active": False}, auth=admin)["is_active"]
    get("/auth/me", auth=old, expected=401)
    assert patch(access, {"is_active": True}, auth=admin)["is_active"]
    get("/auth/me", auth=old, expected=401)
    get("/meetings", auth=old, expected=401)
    fresh = login(user["email"])
    assert get("/auth/me", auth=fresh) == employee
    get("/auth/me", auth=old, expected=401)
    name = "Тест Сотрудник Второй"
    assert patch("/auth/me", {"full_name": name}, auth=fresh)["full_name"] == name
    post("/auth/change-password", {"current_password": pw, "new_password": pw + "1"}, 204, auth=fresh)
    get("/auth/me", auth=fresh, expected=401)
    fresh = login(user["email"], pw + "1")
    post("/auth/logout", {}, 204, auth=fresh)
    get("/auth/me", auth=fresh, expected=401)


def catalog():
    assert get("/lookups/today") == d(0)
    assert sql("select (now() at time zone 'Asia/Yekaterinburg')::date") == [(today,)]
    for route in ("/pages/students", "/pages/teams", "/pages/projects",
                  "/teams/1/overview", "/students/1/overview"):
        assert get(route)["as_of"] == d(0), route
    mine = {r["id"] for r in get("/pages/teams", mine_only=True)["items"]}
    assert mine & set(range(1, 9)) == {1, 2, 3, 5}
    owners = {r["id"] for r in get("/projects", mine_only=True)}
    assert owners & set(range(1, 8)) == {1, 2}
    assignments = {r["id"]: r for r in get("/project-teams", limit=100)}
    assert {i for i in (1, 2, 3, 6, 7, 8) if assignments[i]["mine"]} == {1, 2, 3, 7}
    for aid, count in [(1, 5), (4, 6), (5, 5)]:
        assert assignments[aid]["members_count"] == count
    for team, ids in [(1, [1, 2, 3, 4, 5, 32]), (2, [])]:
        past = get("/pages/students", team_id=team, period_name="Прошлый семестр")
        assert past["total"] == len(ids) and sorted(r["id"] for r in past["items"]) == ids
    archived = get("/meetings/10")
    assert archived["project_team_id"] == 4 and archived["project_title"] == "Карта отделений"
    assert sorted(s["student_id"] for s in archived["students"]) == [1, 2, 3, 4, 5, 32]
    assert archived["curators"] == [{"account_id": 3, "full_name": "Орлова Елена"}]
    assert not archived["mine"] and get("/meetings/10", auth=mentor)["mine"]
    assert get("/meetings/5")["mine"]
    assert sql("select project_team_id from meeting where id <= 12 order by id") == [
        (a,) for a in [1, 2, 1, 3, 7, 1, 3, 8, 9, 4, 2, 7]
    ]
    assert get("/search", q="вОЛкОВА")["students"]["total"] == 2
    assert get("/students/duplicates/search", full_name="волкова анна игоревна")["total"] == 2
    get("/search", q="  ", expected=422)
    get("/projects", limit=101, expected=422)
    get("/pages/teams", offset=-1, expected=422)
    get("/teams/999999", expected=404)
    assert "Дизайнер" in get("/lookups/team-roles")
    assert "Прошлый семестр" in get("/lookups/periods")["items"]
    pages = [get("/pages/students", limit=100, offset=o) for o in (0, 100)]
    assert len({r["id"] for page in pages for r in page["items"]}) == pages[0]["total"]
    assert get("/pages/students", offset=pages[0]["total"])["items"] == []


def statistics():
    stats = get("/statistics")
    home = get("/pages/home")
    assert stats == home["statistics"]
    for label, table in [
        ("students", "student"), ("teams", "team"), ("projects", "project"),
        ("project_teams", "project_team"), ("universities", "university"),
    ]:
        assert sql(f"select count(*) from {table}") == [(stats[label + "_total"],)], label
    assert sql(
        "select count(*) from meeting where starts_at>=now() "
        "and status not in ('canceled','completed')"
    ) == [(stats["meetings_upcoming"],)]
    assert all(m["status"] not in ("canceled", "completed") for m in home["upcoming_meetings"])
    assert sum(u["students_total"] for u in stats["students_by_university"]) == stats["students_total"]
    print("SQL totals", {k: v for k, v in stats.items() if isinstance(v, int)})


def names():
    uni = post("/universities", {"name": "Филиал " + tag})["id"]
    upath = f"/universities/{uni}"
    assert get("/universities", q=tag)[0]["id"] == uni
    patch(upath, {"name": "Факультет " + tag})
    person = dict(first_name="Даниил", last_name="Синицын", university_id=uni, study_group=tag)
    s = post("/students", person)["id"]
    spath = f"/students/{s}"
    post("/students", person, 409)
    dup = post("/students", person, allow_duplicate=True)
    delete("/students/" + str(dup["id"]))
    assert get(spath)["full_name"] == "Синицын Даниил"
    assert get("/students", university_id=uni)[0]["id"] == s
    patch(spath, {"middle_name": "Петрович"})
    initial = patch(spath, {"middle_name": None})
    max_first = 200 - len(person["last_name"]) - 1
    too_long = "А" * (max_first + 1)
    post("/students", dict(person, first_name=too_long), 422)
    for invalid in [{"first_name": too_long}, {"first_name": None, "last_name": None},
                    {"first_name": None}, {"last_name": "  "}, {"full_name": ""}]:
        patch(spath, invalid, 422)
        assert get(spath) == initial
    assert len(patch(spath, {"first_name": "А" * max_first})["full_name"]) == 200
    delete(upath, 409)
    delete(spath)
    delete(upath)


def crud():
    team = post("/teams", {"name": "Практика " + tag})["id"]
    tp = f"/teams/{team}"
    p = post("/projects", {"title": "Задача " + tag, "curator_ids": [2, 3]})["id"]
    pp = f"/projects/{p}"
    patch(pp, {"curator_ids": [2, 2]}, 422)
    patch(pp, {"curator_ids": [5]}, 422)
    patch(pp, {"description": "Обновление"})
    assert get(pp)["curator_ids"] == [2, 3]
    payload = dict(team_id=team, project_id=p, period_name="Семестр " + tag,
                   starts_on=d(1), ends_on=d(14))
    a = post("/project-teams", payload)["id"]
    ap = f"/project-teams/{a}"
    assert get(ap + "/work") == {"artifacts": [], "grades": []}
    post("/project-teams", payload, 409)
    patch(ap, {"status": "paused", "result": "Тест"})
    patch(ap, {"ends_on": d(0)}, 422)
    assert get(ap)["ends_on"] == d(14)
    assert get("/project-teams", project_id=p)[0]["status"] == "paused"
    delete(pp, 409)
    delete(tp, 409)
    delete(ap)
    delete(pp)
    delete(tp)
    get(tp, expected=404)


def memberships():
    name = "Состав " + tag
    team = post("/teams", {"name": name})["id"]
    tp = f"/teams/{team}"
    members = tp + "/members"
    assert get("/teams", q=name)[0]["id"] == team
    member = post(members, dict(student_id=1, joined_on=d(-10), role="Аналитик"))["id"]
    mp = f"{members}/{member}"
    post(members, dict(student_id=1, joined_on=d(-7)), 422)
    post(members, dict(student_id=1, joined_on=d(-7), role="member"), 422)
    post(members, dict(student_id=1, joined_on=d(-7), role="Тимлид"), 409)
    delete(mp, 409)
    patch(mp, {"left_on": d(-11)}, 422)
    patch(tp, {
        "name": "Потерянное изменение",
        "member_updates": [{"id": member, "role": "Дизайнер"}],
        "new_members": [dict(student_id=1, joined_on=d(-3), role="Тимлид")],
    }, 409)
    assert get(tp)["name"] == name and get(tp + "/form")["members"][0]["role"] == "Аналитик"
    patch(tp, {"name": name, "member_updates": [{"id": member, "role": "Тимлид"}]})
    patch(mp, {"left_on": d(1)})
    for start, end in [(-5, None), (1, 2), (-12, -10), (-8, -8)]:
        post(members, dict(student_id=1, joined_on=d(start), left_on=d(end) if end else None, role="Аналитик"), 409)
    patch(tp, {"new_members": [dict(student_id=1, joined_on=d(1), role="Аналитик")]}, 409)
    assert len(get(members)) == 1
    assert get(tp + "/overview", as_of=d(1))["members"]["total"] == 1
    assert get(tp + "/overview", as_of=d(2))["members"]["total"] == 0
    count = get(tp + "/overview")["members"]["total"]
    catalog_count = get("/pages/teams", q=name)["items"][0]["members_count"]
    assert count == catalog_count == 1, (count, catalog_count)
    assert sql("select count(*) from team_member where team_id=:t", t=team) == [(1,)]
    later = post(members, dict(student_id=1, joined_on=d(2), role="Аналитик"))["id"]
    patch(mp, {"left_on": d(2)}, 409)
    patch(f"{members}/{later}", {"joined_on": d(1)}, 409)
    assert get(tp + "/overview", as_of=d(2))["members"]["total"] == 1
    delete(f"/teams/1/members/{later}", 404)
    delete(f"{members}/{later}", auth={}, expected=401)
    delete(f"{members}/{later}")
    assert get(tp + "/overview", as_of=d(2))["members"]["total"] == 0
    assert member in {r["id"] for r in get("/students/1/memberships")}
    assert member in {r["id"] for r in get("/students/1/overview")["memberships"]["items"]}
    assert member in {r["membership_id"] for r in get("/students/1/history")["items"]}
    print("API-01 roster totals", count, catalog_count, "future participation canceled")


def assignments():
    name = "Периоды " + tag
    team = post("/teams", {"name": name})["id"]
    project = post("/projects", {"title": name})["id"]
    values = dict(team_id=team, project_id=project, period_name=name, starts_on=d(-14), ends_on=d(14))
    a = post("/project-teams", values)["id"]
    ap = f"/project-teams/{a}"
    for start, end in [(-13, 14), (14, 17), (-18, -14), (-20, 20)]:
        post("/project-teams", dict(values, starts_on=d(start), ends_on=d(end)), 409)
    post("/project-teams", dict(values, period_name="Иное название", starts_on=d(-3)), 409)
    assert get(f"/projects/{project}/overview")["assignments"]["total"] == 1
    assert len(get("/pages/teams", q=name)["items"][0]["active_projects"]) == 1
    assert len(get("/pages/projects", q=name)["items"][0]["current_teams"]) == 1
    following = post("/project-teams", dict(values, starts_on=d(15), ends_on=d(16)))
    patch(ap, {"ends_on": d(15)}, 409)
    patch(f"/project-teams/{following['id']}", {"starts_on": d(14)}, 409)
    assert get(ap)["ends_on"] == d(14)
    people = ap + "/curators"
    for start, end in [(-15, None), (30, None), (1, 15)]:
        post(people, dict(account_id=3, joined_on=d(start), left_on=d(end) if end else None), 422)
    for invalid in [1, 5]:
        post(people, dict(account_id=invalid, joined_on=d(0)), 422)
    first = post(people, dict(account_id=2, joined_on=d(-14)))
    person = f"{people}/{first['id']}"
    post(people, dict(account_id=2, joined_on=d(-12)), 409)
    patch(person, dict(left_on=d(-3)))
    patch(person, dict(left_on=d(15)), 422)
    patch(person, dict(joined_on=d(-15)), 422)
    last = post(people, dict(account_id=3, joined_on=d(14), left_on=d(14)))
    patch(ap, {"starts_on": d(-13)}, 422)
    patch(ap, {"ends_on": d(13)}, 422)
    assert get(ap)["starts_on"] == d(-14) and get(ap)["ends_on"] == d(14)
    assert {r["id"] for r in get(people)} == {first["id"], last["id"]}
    assert get(people, active_only=True) == []
    delete(ap, 409)


def work():
    name = "Материалы " + tag
    team = post("/teams", {"name": name, "members": [
        dict(student_id=1, joined_on=d(-20), left_on=d(-10), role="Аналитик"),
        dict(student_id=2, joined_on=d(10), role="Тимлид"),
        dict(student_id=3, joined_on=d(11), role="Дизайнер"),
    ]})["id"]
    # A returning student counts once over the whole period.
    post(f"/teams/{team}/members", dict(student_id=1, joined_on=d(1), role="Аналитик"))
    values = dict(team_id=team, project_id=5, period_name=name, starts_on=d(-10), ends_on=d(10))
    ref = dict(name="Репозиторий", url=f"https://example.org/{tag}")
    post("/project-teams", dict(values, artifacts=[ref, dict(ref, url="relative")]), 422)
    assert not get("/project-teams", team_id=team)
    assert not sql("select id from artifact where url=:url", url=ref["url"])
    a = post("/project-teams", dict(values, artifacts=[ref]))["id"]
    ap = f"/project-teams/{a}"
    assert get("/project-teams", team_id=team)[0]["members_count"] == 2
    path = ap + "/work"
    get(path, auth={}, expected=401)
    get("/project-teams/999999/work", expected=404)
    data = get(path, auth=mentor)
    assert data["grades"] == [] and len(data["artifacts"]) == 1
    item = data["artifacts"][0]
    assert item["id"] > 0 and item == dict(ref, id=item["id"])
    artifacts = ap + "/artifacts"
    post(artifacts, ref, 401, auth={})
    for invalid in [dict(ref, name=" "), dict(ref, name="я" * 201), dict(ref, url="ftp://test.ru"),
                    dict(ref, url="http://"), dict(ref, url="https://a.org/" + "a" * 2080)]:
        post(artifacts, invalid, 422)
    other = post(artifacts, dict(name="План", url="http://example.org/plan"), auth=mentor)
    assert other["id"] != item["id"]
    assert sorted(get(path)["artifacts"], key=lambda r: r["id"]) == [item, other]
    assert sql("select name,url from artifact where project_team_id=:a order by id", a=a) == [
        (r["name"], r["url"]) for r in [item, other]
    ]

    grades = ap + "/grades"
    cell = grades + "/1/1"
    grade = dict(score=0, comment="Проверено")
    put(cell, grade, 401, auth={})
    for point in (0, 4):
        put(f"{grades}/1/{point}", grade, 422)
    put(grades + "/3/1", grade, 422)
    for bad in (-1, 101, 2.5, True, "33"):
        put(cell, dict(grade, score=bad), 422)
    put(cell, dict(grade, comment="я" * 20001), 422)
    assert get(path)["grades"] == []
    zero = put(cell, grade)
    assert zero == dict(grade, account_id=2, student_id=1, checkpoint=1)
    assert get(path, auth=mentor)["grades"] == [zero]
    full = put(grades + "/2/3", dict(score=100, comment="Итог"), auth=mentor)
    assert full == dict(score=100, comment="Итог", account_id=3, student_id=2, checkpoint=3)
    blank = put(cell, dict(score=None, comment="На доработку"), auth=mentor)
    assert blank == dict(zero, score=None, comment="На доработку", account_id=3)
    # A recorded grade cannot disappear by shortening the assignment or canceling participation.
    patch(ap, {"ends_on": d(9)}, 409)
    future = next(m for m in get(f"/teams/{team}/members") if m["student_id"] == 2)
    delete(f"/teams/{team}/members/{future['id']}", 409)
    assert get(ap)["ends_on"] == d(10)
    assert sorted(get(path)["grades"], key=lambda r: r["student_id"]) == [blank, full]
    assert sql("select student_id,checkpoint,score,comment,account_id from grade "
               "where project_team_id=:a order by student_id", a=a) == [
        (1, 1, None, "На доработку", 3), (2, 3, 100, "Итог", 3)
    ]
    print("SQL and two accounts agree", a, get(path))


def example(teamsuffix):
    name = f"Встречи {teamsuffix} {tag}"
    team = post("/teams", {"name": name, "members": [
        dict(student_id=1, role="Тимлид", joined_on=d(-5)),
        dict(student_id=2, role="Аналитик", joined_on=d(1), left_on=d(4)),
        dict(student_id=5, role="Тестировщик", joined_on=d(1)),
    ]})["id"]
    project = post("/projects", dict(title=name, curator_ids=[2]))["id"]
    values = dict(project_id=project, team_id=team, starts_on=d(1), ends_on=d(4), period_name=name)
    a = post("/project-teams", values)["id"]
    post(f"/project-teams/{a}/curators", dict(account_id=3, joined_on=d(1), left_on=d(2)))
    return team, a, name


def calendar():
    team, a, name = example("даты")
    tp = f"/teams/{team}"
    path = tp + "/meetings"
    mt = dict(title="Демо " + tag, starts_at=at(1))
    post(path, dict(mt, starts_at=d(1) + "T00:15:00"), 422)
    post("/meetings", dict(mt, team_id=team), 401, auth={})
    for invalid in [dict(ends_at=at(1)), dict(ends_at=at(0)), dict(ends_at="2027-01-01T10:00"),
                    dict(status="cancelled"), dict(project_team_id=1), dict(title=" "),
                    dict(location="М" * 20001), dict(minutes="П" * 20001)]:
        post(path, dict(mt, **invalid), 422)
    row = post(path, mt)
    mid = row["id"]
    mp = f"/meetings/{mid}"
    assert row["starts_at"].startswith(d(0) + "T19:15:00")
    assert row["project_team_id"] == a and row["project_title"] == name
    assert row["status"] == "scheduled" and row["ends_at"] is None
    assert row["location"] == row["minutes"] == row["description"] == ""
    assert row["attendance"] == row["tasks"] == row["previous_tasks"] == []
    assert row["mine"] and get(mp, auth=mentor)["mine"]
    assert sorted(p["account_id"] for p in row["curators"]) == [2, 3]
    assert get(mp) == get(path + "/next") == get(path)[0] == row
    assert get(tp + "/overview")["next_meeting"]["id"] == mid
    assert get("/meetings", team_id=team, starts_from=at(1))["items"] == [dict(row, team_name=name)]
    assert get("/meetings", team_id=team, starts_before=at(1))["total"] == 0
    get("/meetings", starts_from=at(1), starts_before=at(1), expected=422)
    get("/meetings", starts_before=d(0) + "T00:00:00", expected=422)
    for invalid in [dict(ends_at=at(1)), dict(status=None), dict(attendance=None),
                    dict(tasks=None), dict(minutes=None), dict(project_team_id=1)]:
        patch(mp, invalid, 422)
    assert get(mp) == row
    saved = patch(mp, dict(ends_at=at(2), location="УрФУ", version=row["version"]))
    assert saved["version"] > row["version"]
    patch(mp, {"starts_at": at(2)}, 422)
    patch(mp, {"location": "Потеря", "version": row["version"]}, 409, auth=mentor)
    assert get(mp) == saved
    # Inclusive final local day, after the assignment curator left.
    last = post("/meetings", dict(mt, team_id=team, starts_at=at(4), project_team_id=a))
    assert {s["student_id"] for s in last["students"]} == {1, 2, 5}
    assert [s["account_id"] for s in last["curators"]] == [2]
    assert not get(f"/meetings/{last['id']}", auth=mentor)["mine"]
    original = get("/statistics")["meetings_upcoming"]
    for status in ("canceled", "completed"):
        patch(mp, dict(status=status))
        assert get(path + "/next")["id"] == last["id"]
        assert get(tp + "/overview")["next_meeting"]["id"] == last["id"]
        assert get("/statistics")["meetings_upcoming"] == original - 1
        assert mid not in {m["id"] for m in get("/pages/home")["upcoming_meetings"]}
        assert get("/meetings", project_team_id=a)["items"][0]["status"] == status
    patch(mp, dict(status="scheduled", ends_at=None, starts_at=at(3), description="После переноса"))
    assert get(path + "/next")["id"] == mid
    assert get("/statistics")["meetings_upcoming"] == original
    put(mp + "/ktalk-room", None, 503)
    moved = patch(mp, dict(starts_at=at(5), project_team_id=None))
    assert moved["project_team_id"] is None and moved["project_title"] is None
    assert {s["student_id"] for s in moved["students"]} == {1, 5}
    assert [r["id"] for r in get(path)] == [last["id"], mid]
    delete(mp)
    delete(f"/meetings/{last['id']}")
    get(mp, expected=404)
    assert get(path + "/next") is None


def records():
    team, a, _ = example("протокол")
    path = f"/teams/{team}/meetings"
    mt = dict(title="Протокол " + tag, starts_at=at(1), ends_at=at(1, "01:40"),
              location="Кабинет 11", minutes="Строка 1\nСтрока 2", status="inProgress")
    marks = [dict(student_id=1, present=True), dict(student_id=5, present=False),
             dict(student_id=2, present=False), dict(account_id=2, present=True)]
    tasks = [dict(title="Общий заголовок", student_id=2, done=False),
             dict(title="Общий заголовок", account_id=2, done=False),
             dict(title="Без исполнителя", done=True)]
    for invalid in [
        dict(attendance=[marks[0], marks[0]]),
        dict(attendance=[dict(student_id=1, account_id=2, present=True)]),
        dict(attendance=[dict(present=True)]), dict(attendance=[dict(student_id=1, present="false")]),
        dict(attendance=[dict(student_id=3, present=True)]),
        dict(attendance=[dict(account_id=4, present=True)]),
        dict(tasks=[dict(title=" ")]), dict(tasks=[dict(title="А" * 20001)]),
        dict(tasks=[dict(tasks[0], account_id=2)]), dict(tasks=[dict(tasks[0], student_id=3)]),
        dict(tasks=[dict(tasks[1], account_id=4)]),
    ]:
        post(path, dict(mt, **invalid), 422)
    assert get(path) == []
    row = post(path, dict(mt, attendance=marks, tasks=tasks))
    mid = row["id"]
    mp = f"/meetings/{mid}"
    assert row == get(mp, auth=mentor)
    assert sql("select project_team_id,status,location,minutes,starts_at,ends_at from meeting "
               "where id=:m", m=mid) == [
        (a, "inProgress", mt["location"], mt["minutes"],
         datetime.fromisoformat(mt["starts_at"]), datetime.fromisoformat(mt["ends_at"]))
    ]
    expected_marks = {(1, None, True), (5, None, False), (2, None, False), (None, 2, True)}
    assert {(p["student_id"], p["account_id"], p["present"]) for p in row["attendance"]} == expected_marks
    assert set(sql("select student_id,account_id,present from meeting_attendance "
                   "where meeting_id=:m", m=mid)) == expected_marks
    named, staff, free = row["tasks"]
    assert len({r["id"] for r in row["tasks"]}) == 3
    assert all(r["meeting_id"] == mid for r in row["tasks"])
    assert (named["student_id"], named["account_id"], named["role"], named["owner_name"]) == (
        2, None, "Аналитик", "Белов Артём"
    )
    assert (staff["student_id"], staff["account_id"], staff["role"], staff["owner_name"]) == (
        None, 2, "Куратор", "Миронов Никита"
    )
    assert free["role"] is None and free["owner_name"] is None and free["done"]
    assert sql("select id,title,student_id,account_id,done from meeting_task where meeting_id=:m "
               "order by position", m=mid) == [
        (r["id"], r["title"], r["student_id"], r["account_id"], r["done"]) for r in row["tasks"]
    ]
    patch(mp, dict(title="Не сохранять", attendance=[], tasks=[dict(title="Чужой", student_id=3)]), 422)
    assert get(mp) == row
    saved = patch(mp, dict(status="completed", version=row["version"]))
    assert saved["tasks"] == row["tasks"] and saved["attendance"] == row["attendance"]
    assert saved["minutes"] == mt["minutes"]
    second = post(path, dict(title="Следующая", starts_at=at(2)))
    next_path = f"/meetings/{second['id']}"
    existing = dict(tasks[0], id=named["id"])
    patch(next_path, dict(tasks=[existing]), 422)
    patch(mp, dict(tasks=[existing, existing]), 422)
    patch(mp, dict(starts_at=at(5), ends_at=None, project_team_id=None), 422)
    assert get(mp) == saved
    assert {r["id"] for r in second["previous_tasks"]} == {named["id"], staff["id"]}
    assert get(mp)["previous_tasks"] == []
    tp = f"/meeting-tasks/{named['id']}"
    patch(tp, dict(done=True), 401, auth={})
    patch(tp, dict(done=1), 422)
    patch("/meeting-tasks/999999", dict(done=True), 404)
    assert patch(tp, dict(done=True), auth=mentor) == dict(named, done=True)
    assert get(next_path)["previous_tasks"] == [staff]
    assert get(mp)["version"] > saved["version"]
    patch(mp, dict(version=saved["version"], tasks=[]), 409)
    assert get(mp)["tasks"][0]["done"]
    edited = dict(id=named["id"], title="Доделать", student_id=2, done=False)
    updated = patch(mp, dict(tasks=[edited], attendance=[marks[1]]))
    assert updated["tasks"] == [dict(named, title="Доделать")]
    assert updated["attendance"] == [dict(marks[1], account_id=None)]
    assert get(next_path)["previous_tasks"] == updated["tasks"]
    patch(mp, dict(status="canceled"))
    assert get(next_path)["previous_tasks"] == []
    patch(mp, dict(tasks=[], attendance=[]))
    assert get(mp)["tasks"] == get(mp)["attendance"] == []
    patch(mp, dict(tasks=tasks, attendance=marks))
    delete(mp)
    for table in ("meeting_task", "meeting_attendance"):
        assert not sql(f"select id from {table} where meeting_id=:m", m=mid)
    print("SQL meeting, typed attendance and tasks match API; cleared and cascade-deleted", mid)


def parallel_assignments():
    team, a, _ = example("параллельные")
    values = dict(team_id=team, project_id=5, period_name="Смежный", starts_on=d(2), ends_on=d(4))
    b = post("/project-teams", values)["id"]
    path = f"/teams/{team}/meetings"
    first = post(path, dict(title="Первый", starts_at=at(1), tasks=[dict(title="Только A")]))
    post(path, dict(title="Неоднозначно", starts_at=at(2)), 422)
    post(path, dict(title="Вне дат", starts_at=at(1), project_team_id=b), 422)
    other = post(path, dict(title="Второй", starts_at=at(2), project_team_id=b))
    assert other["project_team_id"] == b and other["previous_tasks"] == []
    same = post(path, dict(title="Третий", starts_at=at(3), project_team_id=a))
    assert same["previous_tasks"] == first["tasks"]
    assert get("/meetings", project_team_id=b)["total"] == 1
    assert get("/meetings", project_team_id=a)["total"] == 2
    standalone = post(path, dict(title="Отдельно", starts_at=at(5), tasks=[dict(title="Общее")]))
    later = post(path, dict(title="Позднее", starts_at=at(6)))
    assert standalone["project_team_id"] is None and standalone["previous_tasks"] == []
    assert later["previous_tasks"] == standalone["tasks"]
    different = post("/teams/7/meetings", dict(title="Другая команда", starts_at=at(6)))
    assert different["previous_tasks"] == []


def historical_curators():
    name = "Архив " + tag
    team = post("/teams", {"name": name, "members": [
        dict(student_id=1, joined_on=d(-4), left_on=d(-1), role="Аналитик"),
        dict(student_id=5, joined_on=d(0), role="Тимлид"),
    ]})["id"]
    project = post("/projects", dict(title=name, curator_ids=[2]))["id"]
    a = post("/project-teams", dict(team_id=team, project_id=project, period_name=name,
                                    starts_on=d(-3), ends_on=d(3)))["id"]
    ap = f"/project-teams/{a}"
    post(ap + "/curators", dict(account_id=3, joined_on=d(-3), left_on=d(-1)))
    path = f"/teams/{team}/meetings"
    old = post(path, dict(title="Вчера", starts_at=at(-1), status="completed",
                          attendance=[dict(account_id=2, present=True)]))
    current = post(path, dict(title="Сегодня", starts_at=at(0)))
    patch(f"/projects/{project}", dict(curator_ids=[4]))
    before = get(f"/meetings/{old['id']}")
    after = get(f"/meetings/{current['id']}")
    assert before == old and before["mine"] and not after["mine"]
    assert sorted(c["account_id"] for c in before["curators"]) == [2, 3]
    assert [c["account_id"] for c in after["curators"]] == [4]
    assert [s["student_id"] for s in before["students"]] == [1]
    assert [s["student_id"] for s in after["students"]] == [5]
    patch(ap, {"ends_on": d(-1)}, 422)
    assert get(ap)["ends_on"] == d(3)
    print("Archive survived curator replacement", before["curators"], after["curators"])


def browser_writes():
    """Verify UI changes before any of the API suites make writes."""
    expected = [
        ("meetings", "select id,project_team_id,status,location,minutes,description,"
         "ends_at-starts_at from meeting where id=1",
         [(1, 1, "completed", "Аудитория 101", "Тестовый протокол", "Обсудили спринт",
           timedelta(minutes=75))]),
        ("draft", "select status,minutes,location from meeting where id=2",
         [("inProgress", "Черновик протокола", "Новая аудитория")]),
        ("attendance", "select student_id,account_id,present from meeting_attendance "
         "where meeting_id=1 order by student_id", [(1, None, True), (5, None, False)]),
        ("curators", "select student_id,account_id,present from meeting_attendance "
         "where meeting_id=3 order by account_id", [(None, 2, True), (None, 3, False)]),
        ("task", "select title,student_id,role,done from meeting_task where meeting_id=1",
         [("Проверить выгрузку", 3, "Дизайнер", True)]),
        ("mobile grades", "select checkpoint,score,account_id from grade "
         "where project_team_id=1 and student_id=3 order by checkpoint",
         [(1, 0, 3), (2, 100, 3), (3, 80, 3)]),
        ("shared grades", "select checkpoint,score,comment,account_id from grade "
         "where student_id=108 order by checkpoint",
         [(1, 76, "Второй куратор", 3), (3, 85, "Демо", 2)]),
        ("artifacts", "select name,url from artifact where project_team_id in "
         "(select project_team_id from grade where student_id=108) order by id",
         [("Демо", "https://example.com/demo"), ("Отчёт", "https://example.com/docs")]),
        ("concurrent writes", "select g.score,g.account_id,a.name,a.url from grade g "
         "join artifact a using (project_team_id) where g.project_team_id=1 "
         "and g.student_id=2 and g.checkpoint=3",
         [(91, 2, "Совместная запись", "https://example.com/concurrent")]),
    ]
    failed = []
    for label, query, rows in expected:
        result = sql(query)
        print("Browser -> PostgreSQL", label, result)
        if rows != result:
            failed.append((label, rows, result))
    assert not failed, failed


curator = login("curator@example.com")
mentor = login("mentor@example.com")
admin = login("admin@example.com")
suites = {
    "API-02 sessions": sessions,
    "UI-03 UI-04 UI-05 UI-10 UI-11 projection": catalog,
    "API-03 names": names,
    "CRUD": crud,
    "API-01 memberships": memberships,
    "API-04 assignments": assignments,
    "grades and artifacts": work,
    "UI-07 UI-12 calendar": calendar,
    "UI-01 UI-02 UI-08 shared meetings": records,
    "project assignment isolation": parallel_assignments,
    "UI-04 curator history": historical_curators,
    "statistics": statistics,
}
if "--browser" in sys.argv:
    suites = {"browser SQL": browser_writes, **suites}
failures = []
for title, test in suites.items():
    print("\nTEST", title)
    try:
        test()
    except Exception:
        failures.append(title)
        print("FAIL", title)
        traceback.print_exc(file=sys.stdout)
    else:
        print("PASS", title)

http.close()
print("\nHTTP status totals:", dict(sorted(codes.items())))
for method, pattern in sorted(operations):
    state = "2xx" if (method, pattern) in successful else "called" if (method, pattern) in seen else "missing"
    print(f"{state:7} {method:6} {pattern}")
print("Operations covered:", len(seen), "/", len(operations), "2xx:", len(successful))
print("No 2xx:", sorted(operations - successful), "failed suites:", failures)
expected_unavailable = {("PUT", "/api/v1/meetings/{meeting_id}/ktalk-room")}
assert not failures and operations == seen and operations - successful == expected_unavailable

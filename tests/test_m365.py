"""Microsoft 365 code against tests/fake_graph.py (no real tenant needed)."""
import os, sys, tempfile, time
from datetime import date, datetime, timedelta, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fake_graph
from sysvane.core import m365

url, state, srv = fake_graph.start()
g = m365.Graph(lambda: fake_graph.TOKEN, base=url, timeout=5)

# profile
assert m365.profile(g)["displayName"] == "Alex Morgan"

# calendar: paging, cancelled filtered, ordering, all-day, Teams, response states
start = datetime.combine(date.today(), datetime.min.time()).astimezone()
evs = m365.list_events(g, start, start + timedelta(days=7))
ids = [e.id for e in evs]
print(ids)
assert "cancel1" not in ids and len(evs) == 8, ids
first_today = next(e for e in evs if e.start.date() == date.today())
assert first_today.id == "allday1", "all-day events sort first in their day"
cal_req = [r for r in state.requests if r[1].endswith("/calendarView")]
assert len(cal_req) == 2, "followed @odata.nextLink"
assert cal_req[0][2].get("Prefer") == 'outlook.timezone="UTC"'
by = {e.id: e for e in evs}
now = datetime.now().astimezone()
assert by["now1"].state(now) == "now" and by["past1"].state(now) == "past" and by["soon1"].state(now) == "upcoming"
assert by["now1"].is_teams and by["now1"].is_organizer and not by["now1"].needs_response
assert by["soon1"].needs_response and by["soon1"].show_as == "tentative"
assert by["later1"].location == "Conference room B" and not by["later1"].join_url
assert by["allday1"].all_day and by["allday1"].start.date() == date.today()
assert by["allday1"].start.hour == 0 and (by["allday1"].end - by["allday1"].start) == timedelta(days=1)
assert (by["trip"].end.date() - by["trip"].start.date()).days == 3
assert abs((by["soon1"].start - now).total_seconds() - 12 * 60) < 90
assert by["now1"].start.tzinfo is not None

# datetime parsing with 7-digit fractions
assert m365._parse_dt("2026-12-15T16:00:00.1234567") == datetime(2026, 12, 15, 16, 0, 0, 123456)

# mail
ms = m365.mail_summary(g)
assert ms.unread == 37 and len(ms.items) == 4
assert ms.items[0].subject.startswith("Pipeline") and ms.items[1].important and ms.items[3].attachments

# create event (Teams) and the body we send
ne = m365.NewEvent("Design review", datetime(2026, 12, 18, 14, 0), datetime(2026, 12, 18, 14, 30),
                   attendees=["a@x.com"], teams=True, location="Room 4", notes="bring laptops")
created = m365.create_event(g, ne)
sent = state.created[-1]
assert created.subject == "Design review" and created.is_teams
assert sent["onlineMeetingProvider"] == "teamsForBusiness" and sent["isOnlineMeeting"] is True
assert sent["attendees"][0]["emailAddress"]["address"] == "a@x.com" and sent["location"]["displayName"] == "Room 4"
assert sent["start"]["timeZone"] == "UTC"
body_win = ne.to_graph("Mountain Standard Time")
assert body_win["start"] == {"dateTime": "2026-12-18T14:00:00", "timeZone": "Mountain Standard Time"}
allday = m365.NewEvent("Off", datetime(2026, 12, 24, 9), datetime(2026, 12, 24, 10), all_day=True).to_graph("X")
assert allday["start"]["dateTime"] == "2026-12-24T00:00:00" and allday["end"]["dateTime"] == "2026-12-25T00:00:00"

# respond
m365.respond(g, "AAMk/abc=", "tentative")
assert state.responses[-1] == ("AAMk/abc=", "tentativelyAccept")

# throttling is retried, 401 -> AuthRequired, 403 -> friendly error
state.throttle_once = True
assert m365.profile(g)["displayName"] == "Alex Morgan"
state.expired = True
try:
    m365.profile(g); raise SystemExit("expected AuthRequired")
except m365.AuthRequired:
    pass
state.expired = False
try:
    g.request("GET", "/forbidden"); raise SystemExit("expected 403")
except m365.M365Error as e:
    assert "Access is denied" in str(e) and not isinstance(e, m365.AuthRequired)

# snapshot (mail failure doesn't sink the calendar)
snap = m365.fetch_snapshot(g, start, 7, personal=False)
assert snap.name == "Alex Morgan" and snap.mail.unread == 37 and len(snap.events) == 8

# token store round trip + Auth setup checks
with tempfile.TemporaryDirectory() as d:
    ts = m365.TokenStore(os.path.join(d, "t.bin"))
    assert ts.load() is None
    ts.save('{"a": 1}')
    assert ts.load() == '{"a": 1}'
    if os.name != "nt":                       # on Windows the file is DPAPI-encrypted instead
        oct_mode = oct(os.stat(ts.path).st_mode & 0o777)
        assert oct_mode == "0o600", oct_mode
    ts.clear()
    assert ts.load() is None
    try:
        m365.Auth("", store=ts); raise SystemExit("expected SetupNeeded")
    except m365.SetupNeeded:
        pass
    t0 = time.time()
    a = m365.Auth("11111111-2222-3333-4444-555555555555", "common", store=m365.TokenStore(os.path.join(d, "c.bin")))
    assert time.time() - t0 < 1 and a.app is None, "creating Auth must not touch the network"
    # online: no cached account -> None / AuthRequired; offline: a friendly M365Error. Never a crash.
    try:
        assert a.account() is None
    except m365.M365Error as e:
        assert "internet" in str(e), e
    try:
        a.token(); raise SystemExit("expected AuthRequired or offline error")
    except m365.M365Error:
        pass
    a.sign_out()   # must not raise, online or offline

assert m365.Auth.is_personal({"home_account_id": "x." + m365.CONSUMER_TENANT})
assert not m365.Auth.is_personal({"home_account_id": "x.72f988bf-86f1-41af-91ab-2d7cd011db47"})
assert "redirect URI" in m365.friendly_aad_error("AADSTS50011: The redirect URI ... does not match")
srv.shutdown()
print("M365 TESTS PASSED")

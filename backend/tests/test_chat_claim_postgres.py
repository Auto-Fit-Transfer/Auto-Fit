"""Real DB concurrency tests. Set AUTOFIT_TEST_PG_BIN to a PostgreSQL bin
directory and install psycopg[binary] in the test environment. Each run creates
a disposable cluster on a private Unix socket. No external DB URL is accepted.
"""

import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import main
from backend.tests.test_main import TEST_SETTINGS


PG_BIN = os.environ.get("AUTOFIT_TEST_PG_BIN")
pytestmark = pytest.mark.skipif(not PG_BIN, reason="requires an isolated PostgreSQL installation")
ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "supabase/migrations"
ANSWER = {"intent": "general_information", "content": "모의 답변", "response_source": "general_ai",
          "needs_more_data": False, "evidence": [], "required_data": []}


def apply_chat_schema(db):
    db.execute("create role anon; create role authenticated; create role service_role bypassrls")
    # The surrounding account lifecycle and workout session tables are fixtures.
    # Chat storage, quotas, exercise proposal, retention and claim RPCs are real.
    db.execute("""
        create schema autofit_integrity;
        create function autofit_integrity.check_account_writable() returns trigger
          language plpgsql as $$ begin return new; end $$;
        create table exercise_sessions(exercise_session_id uuid primary key, user_id uuid,
          plan_session_id uuid, exercise_recommendation_id uuid, updated_at timestamptz, status text);
        create table exercise_items(exercise_item_id uuid, plan_session_id uuid, exercise_recommendation_id uuid);
    """)
    base = (MIGRATIONS / "20260901055003_remote_schema.sql").read_text()
    for table in ("chats", "chat_messages"):
        start = base.index(f'CREATE TABLE "public"."{table}" (')
        db.execute(base[start:base.index("\n);", start) + 3])
    pending = (MIGRATIONS / "20261109042659_exercise_chat_event_and_pending_storage.sql").read_text()
    db.execute(pending[pending.index("create table public.exercise_chat_pending_actions"):])
    db.execute("alter table chats enable row level security; alter table chat_messages enable row level security")
    db.execute("grant select, insert, update, delete on all tables in schema public to service_role")
    for path in (
        MIGRATIONS / "20260908012312_chat_message_storage.sql",
        ROOT / "backend/sql/chat_rate_limits.sql",
        ROOT / "backend/sql/chat_retention_30_days.sql",
        MIGRATIONS / "20261109042801_exercise_chat_message_actions.sql",
        MIGRATIONS / "20261109042905_exercise_chat_proposal_exchange.sql",
        MIGRATIONS / "20261110014003_exercise_chat_pending_retention.sql",
        MIGRATIONS / "20261130075455_claim_chat_exchange_before_generation.sql",
        MIGRATIONS / "20261130084314_trace_chat_ai_requests.sql",
    ):
        db.execute(path.read_text())


@pytest.fixture(scope="module")
def pg_socket():
    import psycopg

    binaries = Path(PG_BIN)
    with tempfile.TemporaryDirectory(prefix="fitpg-", dir="/tmp") as directory:
        data = Path(directory) / "data"
        subprocess.run([binaries / "initdb", "-D", data, "-A", "trust", "-U", "postgres",
                        "-E", "UTF8", "--no-locale"], check=True, stdout=subprocess.DEVNULL)
        ctl = [binaries / "pg_ctl", "-D", data, "-w"]
        subprocess.run([*ctl, "-l", Path(directory) / "postgres.log", "-o",
                        f"-h '' -k {directory} -p 5432", "start"], check=True)
        try:
            with psycopg.connect(host=directory, port=5432, user="postgres", dbname="postgres",
                                 autocommit=True) as db:
                apply_chat_schema(db)
            yield directory
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True)


@pytest.fixture
def db(pg_socket):
    import psycopg
    with psycopg.connect(host=pg_socket, port=5432, user="postgres", dbname="postgres", autocommit=True) as db:
        yield db


def chat_fixture(db):
    user, chat, key = (str(uuid4()) for _ in range(3))
    db.execute("insert into chats(user_id, chat_id) values (%s, %s)", (user, chat))
    return user, chat, key


def call(db, user, chat, key, token, *, text="일반 질문", answer=None, pending=None, ai_id=None):
    from psycopg.types.json import Jsonb
    return db.execute("select process_chat_exchange(%s,%s,%s,%s,%s,%s,%s,%s)",
                      (user, chat, key, text, token, None if answer is None else Jsonb(answer),
                       None if pending is None else Jsonb(pending), ai_id or uuid4())).fetchone()[0]


def send_from_worker(socket, user, chat, key, start_claim, waiter_seen, model_calls, responses):
    """One FastAPI application, one database connection and one request per OS process."""
    import psycopg

    with psycopg.connect(host=socket, port=5432, user="postgres", dbname="postgres", autocommit=True) as db:
        db.execute("set role service_role")
        first_claim = True
        outbound_ids = []

        def postgrest(req):
            nonlocal first_claim
            path = req.url.path.rsplit("/", 1)[-1]
            if path == "chats":
                return httpx.Response(200, json=[{"chat_id": chat}])
            if path == "chat_messages":
                return httpx.Response(200, json=[])
            args = json.loads(req.content)
            if path == "consume_chat_rate_limit":
                result = db.execute("select consume_chat_rate_limit(%s,%s)",
                                    (args["p_user_id"], args["p_bucket"])).fetchone()[0]
            else:
                assert path == "process_chat_exchange"
                if first_claim:
                    first_claim = False
                    start_claim.wait(timeout=10)
                result = call(db, args["p_user_id"], args["p_chat_id"], args["p_client_message_id"],
                              args["p_claim_token"], text=args["p_content"], answer=args["p_answer"],
                              pending=args["p_pending_payload"], ai_id=args["p_ai_request_id"])
                if result["state"] == "pending":
                    waiter_seen.set()
            return httpx.Response(200, json=result)

        async def model(_transport, request):
            assert str(request.url) == "https://ai.example/chat"
            outbound_ids.append(request.headers["X-Request-ID"])
            with model_calls.get_lock():
                model_calls.value += 1
            assert waiter_seen.wait(10), "the other process did not observe the in-flight claim"
            return httpx.Response(200, json={"answer": ANSWER["content"], "model": "test"},
                                  headers={"X-Request-ID": outbound_ids[-1], "X-AutoFit-Call-ID": str(uuid4())})

        os.environ.update(CHAT_AI_ENABLED="true", CHAT_AI_URL="https://ai.example/chat", CHAT_AI_API_KEY="x" * 32)
        httpx.AsyncHTTPTransport.handle_async_request = model
        main.app.dependency_overrides[main.get_current_user] = lambda: main.AuthenticatedUser(id=user)
        main.app.dependency_overrides[main.get_settings] = lambda: TEST_SETTINGS
        main.app.state.supabase_http_client = httpx.AsyncClient(transport=httpx.MockTransport(postgrest))
        result = TestClient(main.app).post(f"/api/chats/{chat}/messages",
                                           json={"content": "일반 질문", "client_message_id": key})
        responses.put((os.getpid(), result.status_code, result.json(), outbound_ids))


def test_two_processes_generate_charge_and_store_once(pg_socket, db):
    user, chat, key = chat_fixture(db)
    ctx = multiprocessing.get_context("spawn")
    replies, waiter_seen, calls = ctx.Queue(), ctx.Event(), ctx.Value("i", 0)
    start_claim = ctx.Barrier(2)
    workers = [ctx.Process(target=send_from_worker, args=(pg_socket, user, chat, key, start_claim, waiter_seen, calls, replies))
               for _ in range(2)]
    try:
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(20)
            assert worker.exitcode == 0
        results = [replies.get(timeout=2) for _ in workers]
    finally:
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(5)
        replies.close()
    assert len({pid for pid, _, _, _ in results}) == 2
    assert sorted(status for _, status, _, _ in results) == [200, 201]
    assert len({body["assistant_message"]["message_id"] for _, _, body, _ in results}) == 1
    for _, status, body, ids in results:
        assert len(ids) == (1 if status == 201 else 0)
        assert "ai_request_id" not in body["user_message"]
    sent_id, = [rid for _, _, _, ids in results for rid in ids]
    assert sent_id not in (key, user, chat)
    assert db.execute("select ai_request_id::text from chat_messages where user_id=%s and sender_type='user'",
                      (user,)).fetchone() == (sent_id,)
    assert waiter_seen.is_set() and calls.value == 1
    counts = dict(db.execute("select bucket, count(*) from chat_rate_limit_events where user_id=%s group by bucket",
                             (user,)).fetchall())
    assert counts == {"answers": 1, "requests": 2}
    assert db.execute("select count(*) from chat_messages where user_id=%s", (user,)).fetchone() == (2,)
    assert db.execute("select count(*) from chat_generation_claims where user_id=%s", (user,)).fetchone() == (0,)


def test_claim_conflict_fencing_and_crash_recovery(db):
    import psycopg

    user, chat, key = chat_fixture(db)
    owner, other = uuid4(), uuid4()
    initial_id = uuid4()
    assert call(db, user, chat, key, owner, ai_id=initial_id)["state"] == "claimed"
    with pytest.raises(psycopg.Error, match="IDEMPOTENCY_CONFLICT"):
        call(db, user, chat, key, other, text="다른 질문")
    with pytest.raises(psycopg.Error, match="CHAT_NOT_FOUND"):
        call(db, uuid4(), chat, key, other)
    other_chat = uuid4()
    db.execute("insert into chats(user_id, chat_id) values (%s, %s)", (user, other_chat))
    with pytest.raises(psycopg.Error, match="IDEMPOTENCY_CONFLICT"):
        call(db, user, other_chat, key, other)
    other_user, owned_chat, _ = chat_fixture(db)
    assert call(db, other_user, owned_chat, key, other)["state"] == "claimed"
    with pytest.raises(psycopg.Error, match="CHAT_CLAIM_LOST"):
        call(db, user, chat, key, other, answer=ANSWER)
    db.execute("update chat_generation_claims set claimed_at=now()-interval '91 seconds' where user_id=%s", (user,))
    recovered = call(db, user, chat, key, other)["exchange"]
    assert recovered["user_message"]["ai_request_id"] == str(initial_id)
    assert recovered["is_replay"] and recovered["assistant_message"]["required_data"] == ["request_interrupted"]
    assert call(db, user, chat, key, owner, answer=ANSWER)["exchange"] == recovered
    assert db.execute("select count(*) from chat_rate_limit_events where user_id=%s", (user,)).fetchone() == (1,)


def test_quota_denial_does_not_leave_a_claim(db):
    user, chat, key = chat_fixture(db)
    db.execute("insert into chat_rate_limit_events(user_id,bucket) select %s,'answers' from generate_series(1,10)",
               (user,))
    limited = call(db, user, chat, key, uuid4())
    assert limited["state"] == "rate_limited" and limited["quota"]["retry_after"] > 0
    assert db.execute("select count(*) from chat_generation_claims where user_id=%s", (user,)).fetchone() == (0,)


def test_existing_archived_exchange_replays_without_charging(db):
    from psycopg.types.json import Jsonb

    user, chat, key = chat_fixture(db)
    old = db.execute("select save_chat_exchange(%s,%s,%s,%s,%s)",
                     (user, chat, key, "일반 질문", Jsonb(ANSWER))).fetchone()[0]
    db.execute("update chats set status='archived' where chat_id=%s", (chat,))
    replay = call(db, user, chat, key, uuid4())["exchange"]
    assert replay["is_replay"] and replay["assistant_message"] == old["assistant_message"]
    assert db.execute("select count(*) from chat_rate_limit_events where user_id=%s", (user,)).fetchone() == (0,)


def test_proposal_write_and_claim_release_are_atomic(db):
    import psycopg

    user, chat, key = chat_fixture(db)
    token, session, plan, card = (str(uuid4()) for _ in range(4))
    call(db, user, chat, key, token)
    answer = {**ANSWER, "action": "confirm_exercise_adjustment", "action_status": "awaiting_confirmation",
              "requires_backend_apply": False, "pending_action_id": card}
    version = "2026-11-30T00:00:00Z"
    pending = {"action": "exercise_session_adjust", "session_id": session, "plan_session_id": plan,
               "session_version": version, "adjustment_strategy": "reduce_remaining_volume",
               "symptom_type": "pain", "body_areas": []}
    with pytest.raises(psycopg.Error, match="SESSION_VERSION_CONFLICT"):
        call(db, user, chat, key, token, answer=answer, pending=pending)
    assert db.execute("select count(*) from chat_messages where user_id=%s", (user,)).fetchone() == (0,)
    assert call(db, user, chat, key, uuid4())["state"] == "pending"
    db.execute("insert into exercise_sessions(exercise_session_id,user_id,plan_session_id,updated_at,status) "
               "values(%s,%s,%s,%s,'in_progress')", (session, user, plan, version))
    result = call(db, user, chat, key, token, answer=answer, pending=pending)["exchange"]
    assert not result["is_replay"] and result["assistant_message"]["pending_action_id"] == card
    assert call(db, user, chat, key, uuid4())["exchange"]["is_replay"]
    assert db.execute("select count(*) from exercise_chat_pending_actions where user_id=%s", (user,)).fetchone() == (1,)
    assert db.execute("select count(*) from chat_generation_claims where user_id=%s", (user,)).fetchone() == (0,)


def test_claim_permissions_and_retention(db):
    user, chat, key = chat_fixture(db)
    signature = "public.process_chat_exchange(uuid,uuid,uuid,text,uuid,jsonb,jsonb)"
    for role in ("anon", "authenticated"):
        assert db.execute("select has_function_privilege(%s,%s,'execute'), "
                          "has_table_privilege(%s,'public.chat_generation_claims','select')",
                          (role, signature, role)).fetchone() == (False, False)
    call(db, user, chat, key, uuid4())
    db.execute("update chat_generation_claims set claimed_at=now()-interval '31 days' where user_id=%s", (user,))
    assert db.execute("select autofit_maintenance.purge_expired_chat_messages()").fetchone()[0]["deleted_generation_claims"] == 1
    assert db.execute("select count(*) from chat_generation_claims where user_id=%s", (user,)).fetchone() == (0,)


def test_message_trace_survives_commit_replay_and_changes_for_next_message(db):
    user, chat, key = chat_fixture(db)
    used_ids = []
    for message_key in (key, uuid4()):
        token, rid = uuid4(), uuid4()
        assert call(db, user, chat, message_key, token, ai_id=rid)["state"] == "claimed"
        assert db.execute("select ai_request_id from chat_generation_claims where user_id=%s and client_message_id=%s",
                          (user, message_key)).fetchone() == (rid,)
        for result in (call(db, user, chat, message_key, token, answer=ANSWER),
                       call(db, user, chat, message_key, uuid4())):
            assert result["exchange"]["user_message"]["ai_request_id"] == str(rid)
        used_ids.append(rid)
    assert len(set(used_ids)) == 2


def test_decision_attempts_share_only_the_matching_logical_request(pg_socket, db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    import psycopg

    user, chat, key = chat_fixture(db)
    card, session, plan, source_key = (uuid4() for _ in range(4))
    db.execute("insert into exercise_sessions(exercise_session_id,user_id,plan_session_id) values(%s,%s,%s)",
               (session, user, plan))
    db.execute("""insert into chat_messages(user_id,chat_id,sender_type,client_message_id,content,pending_action_id)
        values(%s,%s,'assistant',%s,'모의 확인 카드',%s)""", (user, chat, source_key, card))
    db.execute("""insert into exercise_chat_pending_actions
        (pending_action_id,user_id,chat_id,source_client_message_id,session_id,plan_session_id,session_version,payload)
        values(%s,%s,%s,%s,%s,%s,'1','{}')""", (card, user, chat, source_key, session, plan))
    sql = "select begin_exercise_chat_ai_attempt(%s,%s,%s,%s,%s,%s)"
    sync = Barrier(2)

    def attempt(candidate):
        with psycopg.connect(host=pg_socket, port=5432, user="postgres", dbname="postgres", autocommit=True) as conn:
            conn.execute("set role service_role")
            sync.wait(timeout=5)
            return conn.execute(sql, (user, chat, card, key, "confirm", candidate)).fetchone()[0]

    candidates = [uuid4(), uuid4()]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, candidates))
    ids = {r["ai_request_id"] for r in results}
    assert len(ids) == 1 and ids <= {str(candidate) for candidate in candidates}
    assert sorted(r["attempt_number"] for r in results) == [1, 2]
    for new_key, decision in ((key, "cancel"), (uuid4(), "confirm")):
        rid = uuid4()
        assert db.execute(sql, (user, chat, card, new_key, decision, rid)).fetchone()[0] == {
            "ai_request_id": str(rid), "attempt_number": 1,
        }
    with pytest.raises(psycopg.Error, match="PENDING_ACTION_NOT_FOUND"):
        db.execute(sql, (uuid4(), chat, card, key, "confirm", uuid4()))
    for role in ("anon", "authenticated"):
        for signature in ("begin_exercise_chat_ai_attempt(uuid,uuid,uuid,uuid,text,uuid)",
                          "process_chat_exchange(uuid,uuid,uuid,text,uuid,jsonb,jsonb,uuid)"):
            assert not db.execute("select has_function_privilege(%s,%s,'execute')", (role, signature)).fetchone()[0]
        assert not db.execute("select has_table_privilege(%s,'exercise_chat_decision_ai_traces','select')",
                              (role,)).fetchone()[0]
    db.execute("delete from exercise_chat_pending_actions where pending_action_id=%s", (card,))
    assert db.execute("select count(*) from exercise_chat_decision_ai_traces where pending_action_id=%s",
                      (card,)).fetchone() == (0,)

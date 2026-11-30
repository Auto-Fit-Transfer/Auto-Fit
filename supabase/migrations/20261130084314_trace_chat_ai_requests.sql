-- Historical rows stay NULL. Only a worker that actually acquired a new
-- generation claim may associate its independently generated UUID with it.
alter table public.chat_generation_claims add column ai_request_id uuid;
alter table public.chat_messages add column ai_request_id uuid;
grant update (ai_request_id) on public.chat_generation_claims to service_role;
grant update (ai_request_id) on public.chat_messages to service_role;

create function public.process_chat_exchange(
  p_user_id uuid, p_chat_id uuid, p_client_message_id uuid, p_content text,
  p_claim_token uuid, p_answer jsonb, p_pending_payload jsonb, p_ai_request_id uuid
) returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  stored_id uuid;
  result jsonb;
begin
  -- Use the existing exchange lock before inspecting the claim. The original
  -- RPC can delete it on finalization, including recovery by another worker.
  perform pg_advisory_xact_lock(hashtextextended(p_user_id::text || ':' || p_client_message_id::text, 0));
  select ai_request_id into stored_id from public.chat_generation_claims
    where user_id = p_user_id and client_message_id = p_client_message_id;
  result := public.process_chat_exchange(p_user_id, p_chat_id, p_client_message_id,
    p_content, p_claim_token, p_answer, p_pending_payload);
  if result->>'state' = 'claimed' then
    update public.chat_generation_claims set ai_request_id = p_ai_request_id
      where user_id = p_user_id and client_message_id = p_client_message_id;
  elsif result->>'state' = 'completed' and stored_id is not null then
    update public.chat_messages set ai_request_id = stored_id
      where user_id = p_user_id and chat_id = p_chat_id and client_message_id = p_client_message_id
        and sender_type = 'user' and ai_request_id is null;
    result := jsonb_set(result, '{exchange,user_message,ai_request_id}', to_jsonb(stored_id));
  end if;
  return result;
end;
$$;
revoke all on function public.process_chat_exchange(uuid,uuid,uuid,text,uuid,jsonb,jsonb,uuid)
  from public, anon, authenticated;
grant execute on function public.process_chat_exchange(uuid,uuid,uuid,text,uuid,jsonb,jsonb,uuid)
  to service_role;

-- An unconsumed decision may already have reached AI before a timeout. Keep
-- its trace and allocate distinct attempt numbers without changing its outcome.
create table public.exercise_chat_decision_ai_traces (
  pending_action_id uuid not null references public.exercise_chat_pending_actions on delete cascade,
  decision text not null check (decision in ('confirm','cancel')),
  idempotency_key uuid not null,
  ai_request_id uuid not null,
  attempt_number bigint not null default 1 check (attempt_number > 0),
  primary key (pending_action_id, decision, idempotency_key)
);
alter table public.exercise_chat_decision_ai_traces enable row level security;
revoke all on public.exercise_chat_decision_ai_traces from public, anon, authenticated;
grant select, insert, update (attempt_number) on public.exercise_chat_decision_ai_traces to service_role;

create function public.begin_exercise_chat_ai_attempt(
  p_user_id uuid, p_chat_id uuid, p_pending_action_id uuid, p_idempotency_key uuid,
  p_decision text, p_ai_request_id uuid
) returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  result jsonb;
begin
  insert into public.exercise_chat_decision_ai_traces as t
    (pending_action_id, decision, idempotency_key, ai_request_id)
    select p.pending_action_id, p_decision, p_idempotency_key, p_ai_request_id
      from public.exercise_chat_pending_actions p where p.pending_action_id = p_pending_action_id
        and p.user_id = p_user_id and p.chat_id = p_chat_id
    on conflict (pending_action_id, decision, idempotency_key)
      do update set attempt_number = t.attempt_number + 1
    returning jsonb_build_object('ai_request_id', t.ai_request_id, 'attempt_number', t.attempt_number)
      into result;
  if result is null then raise exception 'PENDING_ACTION_NOT_FOUND'; end if;
  return result;
end;
$$;
revoke all on function public.begin_exercise_chat_ai_attempt(uuid,uuid,uuid,uuid,text,uuid)
  from public, anon, authenticated;
grant execute on function public.begin_exercise_chat_ai_attempt(uuid,uuid,uuid,uuid,text,uuid)
  to service_role;

notify pgrst, 'reload schema';

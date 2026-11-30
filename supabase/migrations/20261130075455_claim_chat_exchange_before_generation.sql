-- Deploy this migration first. Drain in-flight requests and stop ALL legacy
-- workers before admitting chat traffic to the new workers: legacy clients of
-- save_chat_exchange do not participate in generation claims.
-- Completed exchanges use the existing message pair for replay.
create table public.chat_generation_claims (
  user_id uuid not null,
  client_message_id uuid not null,
  chat_id uuid not null references public.chats(chat_id) on delete cascade,
  content_hash bytea not null,
  claim_token uuid not null,
  claimed_at timestamptz not null default clock_timestamp(),
  primary key (user_id, client_message_id)
);
create index chat_generation_claims_chat_idx on public.chat_generation_claims(chat_id);
create index chat_generation_claims_age_idx on public.chat_generation_claims(claimed_at);
alter table public.chat_generation_claims enable row level security;
create trigger zzz_check_account_writable before insert on public.chat_generation_claims
  for each row execute function autofit_integrity.check_account_writable();
revoke all on public.chat_generation_claims from public, anon, authenticated;
grant select, insert, delete on public.chat_generation_claims to service_role;

create function public.process_chat_exchange(
  p_user_id uuid, p_chat_id uuid, p_client_message_id uuid, p_content text,
  p_claim_token uuid, p_answer jsonb, p_pending_payload jsonb
) returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  claim public.chat_generation_claims%rowtype;
  exchange jsonb;
  quota jsonb;
  answer jsonb := p_answer;
begin
  if p_claim_token is null or (p_pending_payload is not null and answer is null) then
    raise exception 'CHAT_INVALID_INPUT';
  end if;
  -- The existing RPC validates ownership, content, archived chats and legacy
  -- replays, and holds its per-(user,request) lock until THIS transaction ends.
  exchange := public.save_chat_exchange(p_user_id, p_chat_id, p_client_message_id, p_content, null);
  if exchange is not null then
    -- Also discard any interrupted claim if a legacy writer completed it.
    delete from public.chat_generation_claims where user_id = p_user_id and client_message_id = p_client_message_id;
    return jsonb_build_object('state', 'completed', 'exchange', exchange);
  end if;

  select * into claim from public.chat_generation_claims
    where user_id = p_user_id and client_message_id = p_client_message_id;
  if not found then
    if answer is not null then raise exception 'CHAT_CLAIM_LOST'; end if;
    quota := public.consume_chat_rate_limit(p_user_id, 'answers');
    if not (quota->>'allowed')::boolean then
      return jsonb_build_object('state', 'rate_limited', 'quota', quota);
    end if;
    insert into public.chat_generation_claims(user_id, client_message_id, chat_id, content_hash, claim_token)
      values (p_user_id, p_client_message_id, p_chat_id, sha256(convert_to(p_content, 'UTF8')), p_claim_token);
    return jsonb_build_object('state', 'claimed');
  end if;

  if claim.chat_id <> p_chat_id or claim.content_hash <> sha256(convert_to(p_content, 'UTF8')) then
    raise exception 'IDEMPOTENCY_CONFLICT';
  end if;
  if answer is null then
    -- The API wall timeout is 70s. After a crash we cannot establish whether
    -- the provider billed the call or an action ran. Never dispatch it again.
    if claim.claimed_at > clock_timestamp() - interval '90 seconds' then
      return jsonb_build_object('state', 'pending');
    end if;
    answer := jsonb_build_object(
      'intent', 'clarification', 'response_source', 'need_more_data', 'needs_more_data', true,
      'content', '이전 요청의 처리 결과를 확인할 수 없습니다. 변경을 요청했다면 현재 상태를 확인한 뒤 다시 시도해 주세요.',
      'evidence', '[]'::jsonb, 'required_data', jsonb_build_array('request_interrupted'));
  elsif claim.claim_token <> p_claim_token then
    raise exception 'CHAT_CLAIM_LOST';
  end if;

  if p_pending_payload is null then
    exchange := public.save_chat_exchange(p_user_id, p_chat_id, p_client_message_id, p_content, answer);
  else
    exchange := public.save_exercise_chat_proposal(p_user_id, p_chat_id, p_client_message_id,
      p_content, answer, (answer->>'pending_action_id')::uuid, p_pending_payload);
  end if;
  delete from public.chat_generation_claims where user_id = p_user_id and client_message_id = p_client_message_id;
  if p_answer is null then
    exchange := exchange || '{"is_replay":true}'::jsonb;
  end if;
  return jsonb_build_object('state', 'completed', 'exchange', exchange);
end;
$$;
revoke all on function public.process_chat_exchange(uuid,uuid,uuid,text,uuid,jsonb,jsonb)
  from public, anon, authenticated;
grant execute on function public.process_chat_exchange(uuid,uuid,uuid,text,uuid,jsonb,jsonb)
  to service_role;

-- The scheduled retention job also removes abandoned claims that nobody retried.
create or replace function autofit_maintenance.purge_expired_chat_messages()
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  result jsonb;
  deleted_pending bigint;
  deleted_claims bigint;
begin
  result := autofit_maintenance.purge_expired_chat_messages_core();
  if coalesce((result->>'skipped')::boolean, false) then
    return result || jsonb_build_object('deleted_pending_actions', 0, 'deleted_generation_claims', 0);
  end if;
  delete from public.exercise_chat_pending_actions where created_at <= transaction_timestamp() - interval '720 hours';
  get diagnostics deleted_pending = row_count;
  delete from public.chat_generation_claims where claimed_at <= transaction_timestamp() - interval '720 hours';
  get diagnostics deleted_claims = row_count;
  return result || jsonb_build_object('deleted_pending_actions', deleted_pending, 'deleted_generation_claims', deleted_claims);
end;
$$;

notify pgrst, 'reload schema';

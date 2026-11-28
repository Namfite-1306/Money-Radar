-- Foreign Flow Radar: cloud schema.
-- Run once in the Supabase SQL editor (or `supabase db push`).
--
-- Access model: every table has row level security enabled and NO policies, so the public
-- anon/authenticated keys can read and write nothing. Only the server side (the collector
-- worker and the Vercel functions) use the service_role key, which bypasses RLS. Never ship
-- that key to a browser.

-- Pre-computed dashboard responses (gzip + base64) published by the collector worker.
create table if not exists public.radar_payloads (
  source     text        not null check (source in ('ssi', 'demo')),
  day        text        not null,
  scope      text        not null,
  noise      boolean     not null default false,
  payload_gz text        not null,
  byte_size  integer     not null,
  digest     text        not null,
  updated_at timestamptz not null default now(),
  primary key (source, day, scope, noise)
);
create index if not exists radar_payloads_latest on public.radar_payloads (source, scope, noise, day desc);

-- Cumulative evaluation (small JSON).
create table if not exists public.radar_evaluations (
  scope      text        not null,
  noise      boolean     not null default false,
  payload    jsonb       not null,
  updated_at timestamptz not null default now(),
  primary key (scope, noise)
);

-- Detected events mirrored from the worker; reviews reference these.
create table if not exists public.radar_events (
  id          text primary key,
  source      text        not null,
  day         text        not null,
  board       text        not null,
  symbol      text        not null,
  slot        text        not null,
  fingerprint text        not null,
  evidence    jsonb       not null,
  updated_at  timestamptz not null default now()
);
create index if not exists radar_events_session on public.radar_events (source, day);

create table if not exists public.event_evidence_versions (
  event_id    text        not null references public.radar_events (id) on delete cascade,
  fingerprint text        not null,
  evidence    jsonb       not null,
  recorded_at timestamptz not null default now(),
  primary key (event_id, fingerprint)
);

create table if not exists public.event_reviews (
  event_id    text primary key references public.radar_events (id) on delete cascade,
  state       text        not null check (state in ('new', 'reviewing', 'verified', 'dismissed')),
  note        text        not null,
  revision    integer     not null check (revision >= 0),
  fingerprint text        not null,
  updated_at  timestamptz not null default now()
);

create table if not exists public.event_audit (
  id          bigint generated always as identity primary key,
  event_id    text        not null references public.radar_events (id) on delete cascade,
  old_state   text        not null,
  new_state   text        not null,
  note        text        not null,
  revision    integer     not null,
  fingerprint text        not null,
  at          timestamptz not null default now()
);
create index if not exists event_audit_event on public.event_audit (event_id, id desc);

alter table public.radar_payloads          enable row level security;
alter table public.radar_evaluations       enable row level security;
alter table public.radar_events            enable row level security;
alter table public.event_evidence_versions enable row level security;
alter table public.event_reviews           enable row level security;
alter table public.event_audit             enable row level security;

revoke all on public.radar_payloads, public.radar_evaluations, public.radar_events,
              public.event_evidence_versions, public.event_reviews, public.event_audit
  from anon, authenticated;

-- Atomic, optimistic review step; mirrors events.review_event in the local app.
-- PostgREST turns SQLSTATE PTnnn into HTTP status nnn.
create or replace function public.review_event(
  p_id text, p_state text, p_note text, p_revision integer, p_fingerprint text
) returns jsonb
language plpgsql
set search_path = public
as $$
declare
  ev        public.radar_events%rowtype;
  prior     public.event_reviews%rowtype;
  old_state text;
  clean     text := regexp_replace(coalesce(p_note, ''), '^\s+|\s+$', '', 'g');
  stamp     timestamptz := now();
begin
  if p_state is null or p_state not in ('new', 'reviewing', 'verified', 'dismissed')
     or length(coalesce(p_note, '')) > 1000 then
    raise exception 'Trạng thái hoặc ghi chú không hợp lệ (tối đa 1.000 ký tự).' using errcode = 'PT400';
  end if;
  if p_revision is null or p_revision < 0 then
    raise exception 'Phiên bản rà soát không hợp lệ.' using errcode = 'PT400';
  end if;
  if p_state in ('verified', 'dismissed') and clean = '' then
    raise exception 'Cần ghi lý do khi xác nhận hoặc loại sự kiện.' using errcode = 'PT400';
  end if;

  -- Locking the event row serialises concurrent reviewers, including the very first review.
  select * into ev from public.radar_events where id = p_id for update;
  if not found then
    raise exception 'Không tìm thấy sự kiện đã phát hiện.' using errcode = 'PT404';
  end if;
  select * into prior from public.event_reviews where event_id = p_id;

  if p_revision <> coalesce(prior.revision, 0) or p_fingerprint is distinct from ev.fingerprint then
    raise exception 'Sự kiện đã thay đổi. Tải lại hồ sơ trước khi lưu.' using errcode = 'PT409';
  end if;

  old_state := coalesce(prior.state, 'new');
  if p_state in ('verified', 'dismissed') and old_state not in ('reviewing', p_state) then
    raise exception 'Chuyển sang Đang rà soát trước khi kết luận.' using errcode = 'PT400';
  end if;

  insert into public.event_reviews (event_id, state, note, revision, fingerprint, updated_at)
  values (p_id, p_state, clean, p_revision + 1, p_fingerprint, stamp)
  on conflict (event_id) do update
    set state = excluded.state, note = excluded.note, revision = excluded.revision,
        fingerprint = excluded.fingerprint, updated_at = excluded.updated_at;

  insert into public.event_audit (event_id, old_state, new_state, note, revision, fingerprint, at)
  values (p_id, old_state, p_state, clean, p_revision + 1, p_fingerprint, stamp);

  return jsonb_build_object('state', p_state, 'note', clean, 'revision', p_revision + 1,
                            'updated_at', stamp, 'evidence_changed', false);
end;
$$;

revoke all on function public.review_event(text, text, text, integer, text) from public, anon, authenticated;
grant execute on function public.review_event(text, text, text, integer, text) to service_role;

-- 초안의 가설과 소식 반영 제목 생략 사유. 가설은 에이전트의 추론이라 research_facts(출처 있는 사실)에 넣지 않고 메일에 붙여 둔다.
-- 적용: Supabase SQL Editor에 통째로 붙여 넣고 실행한다. 여러 번 실행해도 안전하다.

alter table public.messages
  add column if not exists hypotheses jsonb not null default '[]',          -- ["채용 확대로 입사 처리가 늘고 있을 수 있다", ...]
  add column if not exists subject_hook_omitted_reason text;                -- 소식 반영 제목을 만들지 않은 이유

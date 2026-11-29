-- 워크핏 영업 전환: 리드 유입 경로에 조사 대상 목록(target_list)을 더한다. 인바운드는 demo_request, web_inquiry, seminar뿐이고
-- 나머지(business_card, other, target_list)는 아웃바운드다.
-- 적용: Supabase SQL Editor에 통째로 붙여 넣고 실행한다. 여러 번 실행해도 안전하다.

alter table public.leads drop constraint if exists leads_source_check;
alter table public.leads
  add constraint leads_source_check
  check (source in ('demo_request', 'web_inquiry', 'seminar', 'business_card', 'other', 'target_list'));

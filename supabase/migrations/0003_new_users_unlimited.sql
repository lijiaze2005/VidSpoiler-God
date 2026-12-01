-- 新注册账号默认无限额度；管理员后台仍可随时改成有限额度或关闭额度。

alter table public.profiles
  alter column quota_mode set default 'unlimited';

create or replace function public.handle_new_user()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
  insert into public.profiles (id, phone, nickname, quota_mode)
  values (
    new.id,
    coalesce(
      nullif(new.raw_user_meta_data ->> 'phone', ''),
      split_part(coalesce(new.email, ''), '@', 1)
    ),
    coalesce(new.raw_user_meta_data ->> 'nickname', ''),
    'unlimited'
  )
  on conflict (id) do nothing;
  return new;
end;
$$;

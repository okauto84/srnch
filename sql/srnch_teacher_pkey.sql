-- srnch_teacher 기본 키를 (year, teacher_name, part, member_type1)로 바꾼다.
-- Supabase SQL Editor에서 실행한다.
-- 네 값 중 하나라도 비어 있거나, 같은 조합이 두 행 이상이면 중단된다.
-- part는 기본 키에 들어가므로 null일 수 없다.

begin;

alter table public.srnch_teacher
    add column if not exists member_type1 text;

alter table public.srnch_teacher
    add column if not exists part integer;

do $$
begin
    if exists (
        select 1
        from public.srnch_teacher
        where year is null
           or teacher_name is null
           or btrim(teacher_name) = ''
           or part is null
           or member_type1 is null
           or btrim(member_type1) = ''
    ) then
        raise exception
            'year, teacher_name, part, member_type1 이 비어 있는 행이 있습니다. 값을 채운 뒤 다시 실행하세요.';
    end if;

    if exists (
        select 1
        from public.srnch_teacher
        group by year, teacher_name, part, member_type1
        having count(*) > 1
    ) then
        raise exception
            'year, teacher_name, part, member_type1 이 같은 행이 둘 이상입니다. 중복을 지운 뒤 다시 실행하세요.';
    end if;
end $$;

alter table public.srnch_teacher
    alter column year set not null,
    alter column teacher_name set not null,
    alter column part set not null,
    alter column member_type1 set not null;

-- 기존 기본 키와 고유 제약을 제거한다.
do $$
declare
    cons_name text;
begin
    for cons_name in
        select con.conname
        from pg_constraint con
        join pg_class rel on rel.oid = con.conrelid
        join pg_namespace nsp on nsp.oid = rel.relnamespace
        where nsp.nspname = 'public'
          and rel.relname = 'srnch_teacher'
          and con.contype in ('p', 'u')
    loop
        execute format(
            'alter table public.srnch_teacher drop constraint %I',
            cons_name
        );
    end loop;
end $$;

-- 제약으로 잡히지 않은 고유 인덱스가 남아 있으면 제거한다.
do $$
declare
    idx_name text;
begin
    for idx_name in
        select idx.relname
        from pg_index ix
        join pg_class idx on idx.oid = ix.indexrelid
        join pg_class tbl on tbl.oid = ix.indrelid
        join pg_namespace nsp on nsp.oid = tbl.relnamespace
        where nsp.nspname = 'public'
          and tbl.relname = 'srnch_teacher'
          and ix.indisunique
    loop
        execute format('drop index if exists public.%I', idx_name);
    end loop;
end $$;

alter table public.srnch_teacher
    add constraint srnch_teacher_pkey
    primary key (year, teacher_name, part, member_type1);

commit;

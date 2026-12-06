-- srnch_teacher 테이블을 만든다.
-- Supabase SQL Editor에서 실행한다.
-- 기본 키는 year, teacher_name, part, member_type1 이다.
-- class는 예약어라 큰따옴표로 둔다.

create table public.srnch_teacher (
    year integer not null,
    teacher_name text not null,
    part integer not null,
    grade integer,
    "class" integer,
    member_type1 text not null,
    member_type2 text,
    phone text,
    address text,
    create_at date not null default current_date,
    update_at date not null default current_date,
    constraint srnch_teacher_pkey
        primary key (year, teacher_name, part, member_type1),
    constraint srnch_teacher_year_positive
        check (year >= 1),
    constraint srnch_teacher_part_positive
        check (part >= 1),
    constraint srnch_teacher_grade_positive
        check (grade is null or grade >= 1),
    constraint srnch_teacher_class_positive
        check ("class" is null or "class" >= 1),
    constraint srnch_teacher_name_not_blank
        check (btrim(teacher_name) <> ''),
    constraint srnch_teacher_type1_options
        check (member_type1 in ('담임', '기섬부', '행정팀', '찬양팀', '새친구팀', '사랑팀', '예배지원팀', '공과팀'))
);

comment on table public.srnch_teacher is '담임 정보';
comment on column public.srnch_teacher.year is '연도';
comment on column public.srnch_teacher.teacher_name is '이름';
comment on column public.srnch_teacher.part is '부';
comment on column public.srnch_teacher.grade is '학년. 비울 수 있다.';
comment on column public.srnch_teacher."class" is '반. 비울 수 있다.';
comment on column public.srnch_teacher.member_type1 is '유형1';
comment on column public.srnch_teacher.member_type2 is '유형2';
comment on column public.srnch_teacher.phone is '연락처';
comment on column public.srnch_teacher.address is '주소';
comment on column public.srnch_teacher.create_at is '저장일';
comment on column public.srnch_teacher.update_at is '수정일';

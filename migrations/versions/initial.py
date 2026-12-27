from alembic import op

revision = "001"
down_revision = None


def upgrade():
    op.execute("""
 create schema vault;
 create table message(id text primary key, scope text not null, mailbox text not null, mid text not null, unique(scope,mailbox,mid));
 create table message_version(id text primary key, message text references message, meta jsonb not null, sent timestamptz not null, loaded timestamptz default now(), seq bigserial);
 create table locator(version text references message_version,folder text,path text, primary key(version,folder,path));
 create table folder(scope text,name text,cursor text, synced timestamptz,error text, primary key(scope,name));
 create table vault.blob(id text primary key,raw bytea not null);
 create table run(version text primary key references message_version, state text default 'ready', tries int default 0, error text, started timestamptz, finished timestamptz, config jsonb);
 create table source_part(id text primary key, version text references message_version, ord bigserial, name text, mime text, meta jsonb, blob text references vault.blob, parent text, duplicate text, state text default 'ready', reason text, ms int default 0);
 create index parts_by_version on source_part(version,ord);
 create table recognition(id text primary key,result jsonb);
 create table fragment(id text primary key,part text references source_part, ord bigserial, location text, body text, context_only boolean, state text default 'ready', issues jsonb default '[]', image text references vault.blob);
 create index fragments_by_part on fragment(part,ord);
 create table model_call(id bigserial primary key,fragment text references fragment,request_hash text,model text, bytes int, ms int, usage jsonb, result text, at timestamptz default now());
 create table event(id text primary key,version text references message_version, seq bigserial, at timestamptz, loaded timestamptz default now(), data jsonb not null);
 create table evidence(event text references event,fragment text references fragment,quote text);
 create table correction(id bigserial primary key,scope text,actor text,at timestamptz default now(), revision text, reason text, before_data jsonb, after_data jsonb);
 create table snapshot(id text primary key,scope text, at timestamptz,created timestamptz default clock_timestamp(),data jsonb);
 create index snapshots_scope on snapshot(scope,created desc);
 create table delivery(scope text,day date, audience text,snapshot text references snapshot, state text,updated timestamptz default now(),primary key(scope,day,audience));
 create table access_log(id bigserial primary key,scope text, actor text, path text,status int,at timestamptz default now());
 create view question as select id,version,data from event where data->>'kind'='request';
 create view question_zrds as select id,jsonb_array_elements_text(data->'z') as z from question;
 create view zrds as select distinct jsonb_array_elements_text(data->'z') as z from event;
 create view bank_decision as select * from event where data->>'kind'='bank';
 create view risk as select * from event where data->>'kind'='risk';
 """)


def downgrade():
    op.execute(
        "drop view risk,bank_decision,zrds,question_zrds,question; drop table access_log,delivery,snapshot,correction,evidence,event,model_call,fragment,recognition,source_part,run,vault.blob,folder,locator,message_version,message; drop schema vault"
    )

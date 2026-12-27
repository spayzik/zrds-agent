from alembic import op

revision = "002"
down_revision = "001"
indexes = {
    "version_message_seq": "message_version(message,seq desc)",
    "event_version_at": "event(version,at,seq)",
    "part_blob": "source_part(blob,ord)",
    "model_fragment": "model_call(fragment)",
    "event_proof": "evidence(event)",
    "correction_scope": "correction(scope,id)",
    "message_scope": "message(scope,id)",
    "queue_state": "run(state,version)",
}


def upgrade():
    for name, target in indexes.items():
        op.execute(f"create index {name} on {target}")


def downgrade():
    for name in indexes:
        op.execute(f"drop index {name}")

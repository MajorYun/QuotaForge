"""skill management, version snapshots, connectors and extension installs

Revision ID: 9d4e6f8a1b23
Revises: 7c1a9e5d2b04
Create Date: 2026-12-30 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '9d4e6f8a1b23'
down_revision: Union[str, None] = '7c1a9e5d2b04'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'skill_records',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('key', sa.String(length=64), nullable=False),
        sa.Column('name', sa.String(length=160), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False),
        sa.Column('summary', sa.Text(), nullable=False),
        sa.Column('scenarios', sa.JSON(), nullable=False),
        sa.Column('example', sa.Text(), nullable=False),
        sa.Column('source', sa.String(length=40), nullable=False),
        sa.Column('source_ref', sa.String(length=400), nullable=False),
        sa.Column('source_id', sa.Integer(), nullable=True),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('license', sa.String(length=80), nullable=False),
        sa.Column('dependencies', sa.JSON(), nullable=False),
        sa.Column('permissions', sa.JSON(), nullable=False),
        sa.Column('platforms', sa.JSON(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('skill_records', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_skill_records_key'), ['key'], unique=True)

    op.create_table(
        'skill_versions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('skill_key', sa.String(length=64), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('note', sa.String(length=240), nullable=False),
        sa.Column('snapshot_dir', sa.String(length=500), nullable=False),
        sa.Column('manifest', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('skill_versions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_skill_versions_skill_key'), ['skill_key'], unique=False)

    op.create_table(
        'skill_scopes',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('skill_key', sa.String(length=64), nullable=False),
        sa.Column('expert_ids', sa.JSON(), nullable=False),
        sa.Column('project_ids', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('skill_scopes', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_skill_scopes_skill_key'), ['skill_key'], unique=True)

    op.create_table(
        'mcp_versions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('server_id', sa.Integer(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('note', sa.String(length=240), nullable=False),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('mcp_versions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_mcp_versions_server_id'), ['server_id'], unique=False)

    op.create_table(
        'trusted_source_versions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('source_id', sa.Integer(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('note', sa.String(length=240), nullable=False),
        sa.Column('snapshot', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('trusted_source_versions', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_trusted_source_versions_source_id'), ['source_id'], unique=False)

    op.create_table(
        'connectors',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('kind', sa.String(length=40), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('auth_mode', sa.String(length=20), nullable=False),
        sa.Column('credential_ref', sa.String(length=120), nullable=False),
        sa.Column('config', sa.JSON(), nullable=False),
        sa.Column('last_checked_at', sa.DateTime(), nullable=True),
        sa.Column('last_error', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('connectors', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_connectors_kind'), ['kind'], unique=True)

    op.create_table(
        'extension_installs',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('kind', sa.String(length=30), nullable=False),
        sa.Column('source_id', sa.Integer(), nullable=True),
        sa.Column('source_name', sa.String(length=200), nullable=False),
        sa.Column('version', sa.String(length=60), nullable=False),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('local_dir', sa.String(length=500), nullable=False),
        sa.Column('files', sa.JSON(), nullable=False),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('extension_installs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_extension_installs_name'), ['name'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('extension_installs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_extension_installs_name'))
    op.drop_table('extension_installs')
    with op.batch_alter_table('connectors', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_connectors_kind'))
    op.drop_table('connectors')
    with op.batch_alter_table('trusted_source_versions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_trusted_source_versions_source_id'))
    op.drop_table('trusted_source_versions')
    with op.batch_alter_table('mcp_versions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_mcp_versions_server_id'))
    op.drop_table('mcp_versions')
    with op.batch_alter_table('skill_scopes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_skill_scopes_skill_key'))
    op.drop_table('skill_scopes')
    with op.batch_alter_table('skill_versions', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_skill_versions_skill_key'))
    op.drop_table('skill_versions')
    with op.batch_alter_table('skill_records', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_skill_records_key'))
    op.drop_table('skill_records')

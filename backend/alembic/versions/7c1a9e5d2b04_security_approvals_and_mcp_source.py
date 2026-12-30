"""security approvals and mcp source binding

Revision ID: 7c1a9e5d2b04
Revises: 218ef69601ca
Create Date: 2026-12-30 11:05:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '7c1a9e5d2b04'
down_revision: Union[str, None] = '218ef69601ca'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'security_approvals',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('action', sa.String(length=80), nullable=False),
        sa.Column('target', sa.String(length=160), nullable=False),
        sa.Column('scope', sa.String(length=80), nullable=False),
        sa.Column('risk', sa.String(length=20), nullable=False),
        sa.Column('requested_permission', sa.String(length=200), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('state', sa.String(length=20), nullable=False),
        sa.Column('decided_by', sa.String(length=60), nullable=False),
        sa.Column('decided_at', sa.DateTime(), nullable=True),
        sa.Column('note', sa.Text(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('security_approvals', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_security_approvals_action'), ['action'], unique=False)
        batch_op.create_index(batch_op.f('ix_security_approvals_state'), ['state'], unique=False)
        batch_op.create_index(batch_op.f('ix_security_approvals_target'), ['target'], unique=False)

    with op.batch_alter_table('mcp_servers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('source_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_mcp_servers_source_id'), ['source_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('mcp_servers', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_mcp_servers_source_id'))
        batch_op.drop_column('source_id')

    with op.batch_alter_table('security_approvals', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_security_approvals_target'))
        batch_op.drop_index(batch_op.f('ix_security_approvals_state'))
        batch_op.drop_index(batch_op.f('ix_security_approvals_action'))

    op.drop_table('security_approvals')

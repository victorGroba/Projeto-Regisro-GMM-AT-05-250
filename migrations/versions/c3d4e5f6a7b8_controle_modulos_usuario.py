"""Adiciona controle de acesso por modulo (Termometros e pHmetros) em Usuario.

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-03 11:50:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'c3d4e5f6a7b8'
down_revision = 'b2c3d4e5f6a7'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        'usuario',
        sa.Column('acesso_temperatura', sa.Boolean(), nullable=False, server_default=sa.text('1')),
    )
    op.add_column(
        'usuario',
        sa.Column('acesso_phmetro', sa.Boolean(), nullable=False, server_default=sa.text('1')),
    )


def downgrade():
    op.drop_column('usuario', 'acesso_phmetro')
    op.drop_column('usuario', 'acesso_temperatura')

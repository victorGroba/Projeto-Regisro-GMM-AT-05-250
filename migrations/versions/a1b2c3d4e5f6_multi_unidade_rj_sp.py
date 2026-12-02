"""Multi-unidade RJ e SP com acesso_global para admins legados

Revision ID: a1b2c3d4e5f6
Revises: 99dfe0bece60
Create Date: 2026-12-01 16:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a1b2c3d4e5f6'
down_revision = '99dfe0bece60'
branch_labels = None
depends_on = None


def upgrade():
    # Operações puramente aditivas (ALTER TABLE ADD COLUMN) — 100% seguras no SQLite,
    # sem recriação de tabelas nem perda de dados históricos em instance/temperatura.db.
    op.add_column(
        'termometro',
        sa.Column('unidade', sa.String(length=10), nullable=False, server_default='RJ')
    )
    op.create_index('ix_termometro_unidade', 'termometro', ['unidade'], unique=False)

    op.add_column(
        'usuario',
        sa.Column('unidade', sa.String(length=10), nullable=False, server_default='RJ')
    )
    op.add_column(
        'usuario',
        sa.Column('acesso_global', sa.Boolean(), nullable=False, server_default=sa.text('0'))
    )
    op.create_index('ix_usuario_unidade', 'usuario', ['unidade'], unique=False)

    op.create_index(
        'ix_verificacao_termometro_data',
        'verificacao',
        ['termometro_id', 'data_hora'],
        unique=False
    )

    # Todos os administradores legados do RJ tornam-se Admin Global automaticamente.
    op.execute("UPDATE usuario SET acesso_global = 1 WHERE is_admin = 1")


def downgrade():
    op.drop_index('ix_verificacao_termometro_data', table_name='verificacao')
    op.drop_index('ix_usuario_unidade', table_name='usuario')
    op.drop_index('ix_termometro_unidade', table_name='termometro')

    with op.batch_alter_table('usuario', schema=None) as batch_op:
        batch_op.drop_column('acesso_global')
        batch_op.drop_column('unidade')

    with op.batch_alter_table('termometro', schema=None) as batch_op:
        batch_op.drop_column('unidade')

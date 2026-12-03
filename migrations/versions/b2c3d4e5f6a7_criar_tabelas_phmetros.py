"""Criar tabelas do módulo de Controle de Equipamentos / pHmetros (MM-05-AT-161)

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-03 10:52:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b2c3d4e5f6a7'
down_revision = 'a1b2c3d4e5f6'
branch_labels = None
depends_on = None


def upgrade():
    # Operações puramente aditivas — não altera nenhuma tabela existente.
    op.create_table(
        'equipamento_phmetro',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('unidade', sa.String(length=10), nullable=False, server_default='RJ'),
        sa.Column('identificacao', sa.String(length=100), nullable=False),
        sa.Column('modelo', sa.String(length=100), nullable=True),
        sa.Column('numero_serie', sa.String(length=100), nullable=True),
        sa.Column('validade_calibracao', sa.Date(), nullable=True),
        sa.Column('criterio_aceitacao', sa.String(length=200), nullable=True),
        sa.Column('criterio_tolerancia', sa.Float(), nullable=True),
        sa.Column('slop_tipo', sa.String(length=20), nullable=False, server_default='microbiologia'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_equipamento_phmetro_unidade', 'equipamento_phmetro', ['unidade'], unique=False)

    op.create_table(
        'padrao_phmetro',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('equipamento_id', sa.Integer(), nullable=False),
        sa.Column('nome', sa.String(length=100), nullable=False),
        sa.Column('valor_convencional', sa.Float(), nullable=False),
        sa.Column('lote', sa.String(length=100), nullable=True),
        sa.Column('fabricante', sa.String(length=100), nullable=True),
        sa.Column('validade_padrao', sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(['equipamento_id'], ['equipamento_phmetro.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_padrao_phmetro_equipamento_id', 'padrao_phmetro', ['equipamento_id'], unique=False)

    op.create_table(
        'verificacao_phmetro',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('equipamento_id', sa.Integer(), nullable=False),
        sa.Column('padrao_id', sa.Integer(), nullable=True),
        sa.Column('data_hora', sa.DateTime(), nullable=True),
        sa.Column('valor_padrao', sa.Float(), nullable=False),
        sa.Column('resultado_obtido', sa.Float(), nullable=False),
        sa.Column('diferenca', sa.Float(), nullable=False),
        sa.Column('slop_curva', sa.Float(), nullable=True),
        sa.Column('status', sa.String(length=30), nullable=False),
        sa.Column('responsavel', sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(['equipamento_id'], ['equipamento_phmetro.id']),
        sa.ForeignKeyConstraint(['padrao_id'], ['padrao_phmetro.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_verificacao_phmetro_data_hora', 'verificacao_phmetro', ['data_hora'], unique=False)
    op.create_index(
        'ix_verificacao_phmetro_equip_data',
        'verificacao_phmetro',
        ['equipamento_id', 'data_hora'],
        unique=False,
    )


def downgrade():
    op.drop_index('ix_verificacao_phmetro_equip_data', table_name='verificacao_phmetro')
    op.drop_index('ix_verificacao_phmetro_data_hora', table_name='verificacao_phmetro')
    op.drop_table('verificacao_phmetro')

    op.drop_index('ix_padrao_phmetro_equipamento_id', table_name='padrao_phmetro')
    op.drop_table('padrao_phmetro')

    op.drop_index('ix_equipamento_phmetro_unidade', table_name='equipamento_phmetro')
    op.drop_table('equipamento_phmetro')

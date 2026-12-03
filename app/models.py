from datetime import datetime
import pytz
from werkzeug.security import generate_password_hash, check_password_hash
from . import db

UNIDADES_VALIDAS = ('RJ', 'SP')
UNIDADES_LABELS = {
    'RJ': 'Rio de Janeiro (RJ)',
    'SP': 'São Paulo (SP)',
}
SP_TZ = pytz.timezone('America/Sao_Paulo')


class Usuario(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    senha_hash = db.Column(db.String(256), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    unidade = db.Column(db.String(10), nullable=False, default='RJ', server_default='RJ', index=True)
    acesso_global = db.Column(db.Boolean, nullable=False, default=False, server_default=db.text('0'))
    acesso_temperatura = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text('1'))
    acesso_phmetro = db.Column(db.Boolean, nullable=False, default=True, server_default=db.text('1'))

    def set_senha(self, senha):
        self.senha_hash = generate_password_hash(senha)

    def check_senha(self, senha):
        return check_password_hash(self.senha_hash, senha)

    @property
    def is_admin_global(self):
        return bool(self.is_admin and self.acesso_global)

    @property
    def tem_acesso_temperatura(self):
        return bool(self.is_admin_global or self.acesso_temperatura)

    @property
    def tem_acesso_phmetro(self):
        return bool(self.is_admin_global or self.acesso_phmetro)

    @property
    def modulos_ativos(self):
        mods = []
        if self.tem_acesso_temperatura:
            mods.append('Termômetros')
        if self.tem_acesso_phmetro:
            mods.append('pHmetros')
        return mods

    @property
    def perfil_label(self):
        if self.is_admin and self.acesso_global:
            return 'Admin Global'
        if self.is_admin:
            return f'Admin ({self.unidade})'
        return f'Operador ({self.unidade})'

    def __repr__(self):
        return f'<Usuario {self.username} ({self.unidade})>'


class Termometro(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    unidade = db.Column(db.String(10), nullable=False, default='RJ', server_default='RJ', index=True)
    setor = db.Column(db.String(100))
    equipamento = db.Column(db.String(100))
    especificacao = db.Column(db.String(100))
    identificacao = db.Column(db.String(50))
    padrao_identificacao = db.Column(db.String(50))

    verificacoes = db.relationship(
        'Verificacao',
        backref='termometro',
        lazy=True,
        cascade='all, delete-orphan'
    )

    def __repr__(self):
        return f'<Termometro {self.id} {self.identificacao} ({self.unidade})>'


class Verificacao(db.Model):
    __table_args__ = (
        db.Index('ix_verificacao_termometro_data', 'termometro_id', 'data_hora'),
    )

    id = db.Column(db.Integer, primary_key=True)
    data_hora = db.Column(db.DateTime, default=datetime.utcnow)
    temperatura_atual = db.Column(db.Float)
    temperatura_max = db.Column(db.Float)
    temperatura_min = db.Column(db.Float)
    responsavel = db.Column(db.String(100))
    observacao = db.Column(db.String(100))
    termometro_id = db.Column(db.Integer, db.ForeignKey('termometro.id'))

    def get_data_hora_sp(self):
        """Converte data_hora (UTC naive ou aware) para horário de São Paulo."""
        if self.data_hora is None:
            return None
        dt = self.data_hora
        if dt.tzinfo is None:
            dt = pytz.utc.localize(dt)
        else:
            dt = dt.astimezone(pytz.utc)
        return dt.astimezone(SP_TZ)

    def __repr__(self):
        return f'<Verificacao {self.id}>'


SLOP_TIPOS_VALIDOS = ('microbiologia', 'fisico_quimico', 'na')
SLOP_TIPOS_LABELS = {
    'microbiologia': 'Microbiologia (95% a 105%)',
    'fisico_quimico': 'Físico-químico (92% a 102%)',
    'na': 'N/A',
}
STATUS_PHMETRO_VALIDOS = ('Aprovado', 'Reprovado')


class EquipamentoPhmetro(db.Model):
    __tablename__ = 'equipamento_phmetro'

    id = db.Column(db.Integer, primary_key=True)
    unidade = db.Column(db.String(10), nullable=False, default='RJ', server_default='RJ', index=True)
    identificacao = db.Column(db.String(100), nullable=False)
    modelo = db.Column(db.String(100))
    numero_serie = db.Column(db.String(100))
    validade_calibracao = db.Column(db.Date)
    criterio_aceitacao = db.Column(db.String(200))
    criterio_tolerancia = db.Column(db.Float)
    slop_tipo = db.Column(
        db.String(20),
        nullable=False,
        default='microbiologia',
        server_default='microbiologia',
    )

    padroes = db.relationship(
        'PadraoPhmetro',
        backref='equipamento',
        lazy=True,
        cascade='all, delete-orphan',
    )
    verificacoes = db.relationship(
        'VerificacaoPhmetro',
        backref='equipamento',
        lazy=True,
        cascade='all, delete-orphan',
    )

    @property
    def slop_tipo_label(self):
        return SLOP_TIPOS_LABELS.get(self.slop_tipo, self.slop_tipo)

    def __repr__(self):
        return f'<EquipamentoPhmetro {self.id} {self.identificacao} ({self.unidade})>'


class PadraoPhmetro(db.Model):
    __tablename__ = 'padrao_phmetro'

    id = db.Column(db.Integer, primary_key=True)
    equipamento_id = db.Column(
        db.Integer,
        db.ForeignKey('equipamento_phmetro.id'),
        nullable=False,
        index=True,
    )
    nome = db.Column(db.String(100), nullable=False)
    valor_convencional = db.Column(db.Float, nullable=False)
    lote = db.Column(db.String(100))
    fabricante = db.Column(db.String(100))
    validade_padrao = db.Column(db.Date)

    verificacoes = db.relationship('VerificacaoPhmetro', backref='padrao', lazy=True)

    def __repr__(self):
        return f'<PadraoPhmetro {self.id} {self.nome} ({self.valor_convencional})>'


class VerificacaoPhmetro(db.Model):
    __tablename__ = 'verificacao_phmetro'
    __table_args__ = (
        db.Index('ix_verificacao_phmetro_equip_data', 'equipamento_id', 'data_hora'),
    )

    id = db.Column(db.Integer, primary_key=True)
    equipamento_id = db.Column(
        db.Integer,
        db.ForeignKey('equipamento_phmetro.id'),
        nullable=False,
    )
    padrao_id = db.Column(
        db.Integer,
        db.ForeignKey('padrao_phmetro.id'),
        nullable=True,
    )
    data_hora = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    valor_padrao = db.Column(db.Float, nullable=False)
    resultado_obtido = db.Column(db.Float, nullable=False)
    diferenca = db.Column(db.Float, nullable=False)
    slop_curva = db.Column(db.Float)
    status = db.Column(db.String(30), nullable=False, default='Aprovado')
    responsavel = db.Column(db.String(100), nullable=False)

    def get_data_hora_sp(self):
        """Converte data_hora (UTC naive ou aware) para horário de São Paulo."""
        if self.data_hora is None:
            return None
        dt = self.data_hora
        if dt.tzinfo is None:
            dt = pytz.utc.localize(dt)
        else:
            dt = dt.astimezone(pytz.utc)
        return dt.astimezone(SP_TZ)

    def __repr__(self):
        return f'<VerificacaoPhmetro {self.id} eq={self.equipamento_id} status={self.status}>'


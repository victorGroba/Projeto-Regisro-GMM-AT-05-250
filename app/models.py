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

    def set_senha(self, senha):
        self.senha_hash = generate_password_hash(senha)

    def check_senha(self, senha):
        return check_password_hash(self.senha_hash, senha)

    @property
    def is_admin_global(self):
        return bool(self.is_admin and self.acesso_global)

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

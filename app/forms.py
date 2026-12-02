from flask_wtf import FlaskForm
from wtforms import StringField, FloatField, SubmitField, PasswordField, SelectField, BooleanField
from wtforms.validators import DataRequired, InputRequired, Optional, Length, EqualTo
from wtforms.fields import DateTimeLocalField

UNIDADE_CHOICES = [
    ('RJ', 'Rio de Janeiro (RJ)'),
    ('SP', 'São Paulo (SP)'),
]


class TermometroForm(FlaskForm):
    unidade = SelectField('Unidade', choices=UNIDADE_CHOICES, default='RJ', validators=[Optional()])
    setor = StringField('Setor', validators=[DataRequired()])
    equipamento = StringField('Equipamento', validators=[DataRequired()])
    especificacao = StringField('Especificação', validators=[Optional()])
    identificacao = StringField('Identificação do Termômetro', validators=[DataRequired()])
    padrao_identificacao = StringField('Identificação do Termômetro Padrão', validators=[Optional()])
    submit = SubmitField('Cadastrar')


class VerificacaoForm(FlaskForm):
    temperatura_atual = FloatField(
        'Temperatura Atual (°C)',
        validators=[InputRequired(message='Informe a temperatura atual.')]
    )
    temperatura_max = FloatField('Temperatura Máxima (°C)', validators=[Optional()])
    temperatura_min = FloatField('Temperatura Mínima (°C)', validators=[Optional()])
    responsavel = StringField('Responsável', validators=[DataRequired()])
    observacao_personalizada = StringField('Descreva a observação', validators=[Optional()])

    data_manual = DateTimeLocalField(
        'Data/Hora (somente para administradores)',
        format='%Y-%m-%dT%H:%M',
        validators=[Optional()]
    )

    observacao = SelectField('Observação (opcional)', choices=[
        ('Nenhuma', 'Nenhuma'),
        ('A', 'A. Descongelamento/Limpeza'),
        ('B', 'B. Verificação Vedação'),
        ('C', 'C. Verificação Validade de Insumos'),
        ('D', 'D. Solicitação Manutenção Corretiva'),
        ('E', 'E. Interrupção Energia Elétrica'),
        ('F', 'F. Religagem do termostato'),
        ('G', 'G. Porta muito tempo aberta'),
        ('H', 'H. Limpeza após contaminação'),
        ('I', 'I. Outro (verificar observações)')
    ])

    submit = SubmitField('Registrar Verificação')


class LoginForm(FlaskForm):
    username = StringField('Usuário', validators=[DataRequired()])
    senha = PasswordField('Senha', validators=[DataRequired()])
    submit = SubmitField('Entrar')


class UsuarioForm(FlaskForm):
    username = StringField('Usuário', validators=[DataRequired(), Length(min=2, max=64)])
    senha = PasswordField('Senha', validators=[DataRequired(), Length(min=6, message='A senha deve ter pelo menos 6 caracteres.')])
    unidade = SelectField('Unidade', choices=UNIDADE_CHOICES, default='RJ', validators=[Optional()])
    is_admin = BooleanField('Administrador')
    acesso_global = BooleanField('Admin Global (todas as unidades)')
    submit = SubmitField('Cadastrar')


class ResetarSenhaForm(FlaskForm):
    nova_senha = PasswordField(
        'Nova Senha',
        validators=[DataRequired(), Length(min=6, message='A senha deve ter pelo menos 6 caracteres.')]
    )
    confirmar_senha = PasswordField(
        'Confirmar Nova Senha',
        validators=[DataRequired(), EqualTo('nova_senha', message='As senhas não conferem.')]
    )
    submit = SubmitField('Redefinir Senha')

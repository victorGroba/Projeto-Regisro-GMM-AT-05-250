from flask_wtf import FlaskForm
from wtforms import StringField, FloatField, SubmitField, PasswordField, SelectField, BooleanField
from wtforms.validators import DataRequired, InputRequired, Optional, Length, EqualTo
from wtforms.fields import DateField, DateTimeLocalField

UNIDADE_CHOICES = [
    ('RJ', 'Rio de Janeiro (RJ)'),
    ('SP', 'São Paulo (SP)'),
]


class DecimalFloatField(FloatField):
    """Aceita ponto, vírgula e sinal negativo Unicode (−) em temperaturas."""

    def process_formdata(self, valuelist):
        if valuelist:
            valuelist = [
                v.strip().replace(',', '.').replace('\u2212', '-') if isinstance(v, str) else v
                for v in valuelist
            ]
        return super().process_formdata(valuelist)


class TermometroForm(FlaskForm):
    unidade = SelectField('Unidade', choices=UNIDADE_CHOICES, default='RJ', validators=[Optional()])
    setor = StringField('Setor', validators=[DataRequired()])
    equipamento = StringField('Equipamento', validators=[DataRequired()])
    especificacao = StringField('Especificação', validators=[Optional()])
    identificacao = StringField('Identificação do Termômetro', validators=[DataRequired()])
    padrao_identificacao = StringField('Identificação do Termômetro Padrão', validators=[Optional()])
    submit = SubmitField('Cadastrar')


class VerificacaoForm(FlaskForm):
    temperatura_atual = DecimalFloatField(
        'Temperatura Atual (°C)',
        validators=[InputRequired(message='Informe a temperatura atual.')]
    )
    temperatura_max = DecimalFloatField('Temperatura Máxima (°C)', validators=[Optional()])
    temperatura_min = DecimalFloatField('Temperatura Mínima (°C)', validators=[Optional()])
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
    acesso_temperatura = BooleanField('Termômetros (MM-05-AT-250)', default=True)
    acesso_phmetro = BooleanField('pHmetros (MM-05-AT-161)', default=True)
    submit = SubmitField('Cadastrar')


class EditarUsuarioForm(FlaskForm):
    unidade = SelectField('Unidade', choices=UNIDADE_CHOICES, default='RJ', validators=[Optional()])
    is_admin = BooleanField('Administrador')
    acesso_global = BooleanField('Admin Global (todas as unidades)')
    acesso_temperatura = BooleanField('Termômetros (MM-05-AT-250)', default=True)
    acesso_phmetro = BooleanField('pHmetros (MM-05-AT-161)', default=True)
    submit = SubmitField('Salvar permissões')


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


SLOP_TIPO_CHOICES = [
    ('microbiologia', 'Microbiologia (95% a 105%)'),
    ('fisico_quimico', 'Físico-químico (92% a 102%)'),
    ('na', 'Não Aplicável (N/A)'),
]

STATUS_PHMETRO_CHOICES = [
    ('Aprovado', 'Aprovado'),
    ('Reprovado', 'Reprovado'),
]


class PhmetroForm(FlaskForm):
    unidade = SelectField('Unidade', choices=UNIDADE_CHOICES, default='RJ', validators=[Optional()])
    identificacao = StringField('Identificação', validators=[DataRequired(), Length(max=100)])
    modelo = StringField('Modelo', validators=[Optional(), Length(max=100)])
    numero_serie = StringField('Nº de Série', validators=[Optional(), Length(max=100)])
    validade_calibracao = DateField('Validade da Calibração', format='%Y-%m-%d', validators=[Optional()])
    criterio_aceitacao = StringField('Critério de Aceitação', validators=[Optional(), Length(max=200)])
    criterio_tolerancia = FloatField('Critério de Tolerância (±)', validators=[Optional()])
    slop_tipo = SelectField(
        'Tipo de Slop da Curva',
        choices=SLOP_TIPO_CHOICES,
        default='microbiologia',
        validators=[DataRequired()],
    )
    submit = SubmitField('Salvar Equipamento')


class PadraoPhmetroForm(FlaskForm):
    nome = StringField('Nome / Solução Padrão', validators=[DataRequired(), Length(max=100)])
    valor_convencional = FloatField(
        'Valor Convencional',
        validators=[InputRequired(message='Informe o valor convencional.')],
    )
    lote = StringField('Lote', validators=[Optional(), Length(max=100)])
    fabricante = StringField('Fabricante', validators=[Optional(), Length(max=100)])
    validade_padrao = DateField('Validade do Padrão', format='%Y-%m-%d', validators=[Optional()])
    submit = SubmitField('Adicionar Padrão')


class VerificacaoPhmetroForm(FlaskForm):
    padrao_id = SelectField('Padrão Utilizado', coerce=int, default=0, validators=[Optional()])
    valor_padrao = FloatField(
        'Valor do Padrão',
        validators=[InputRequired(message='Informe o valor do padrão.')],
    )
    resultado_obtido = FloatField(
        'Resultado Obtido',
        validators=[InputRequired(message='Informe o resultado obtido.')],
    )
    slop_curva = FloatField('Slop da Curva (%)', validators=[Optional()])
    status = SelectField(
        'Status',
        choices=STATUS_PHMETRO_CHOICES,
        default='Aprovado',
        validators=[DataRequired()],
    )
    responsavel = StringField('Responsável', validators=[DataRequired(), Length(max=100)])
    data_manual = DateTimeLocalField(
        'Data/Hora (somente para administradores)',
        format='%Y-%m-%dT%H:%M',
        validators=[Optional()],
    )
    submit = SubmitField('Registrar Verificação')


import io
import re
import statistics
from collections import defaultdict
from datetime import datetime, time, timedelta
from functools import wraps
from pathlib import Path

import pandas as pd
import pytz
import qrcode
from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)

from . import db
from .forms import (
    LoginForm,
    ResetarSenhaForm,
    TermometroForm,
    UsuarioForm,
    VerificacaoForm,
)
from .models import SP_TZ, UNIDADES_VALIDAS, Termometro, Usuario, Verificacao

bp = Blueprint('main', __name__)

UNIDADES_SELETOR_GLOBAL = ('RJ', 'SP', 'TODAS')
EXCEL_INVALID_CHARS_RE = re.compile(r'[:\\/?*\[\]]')


# =========================
# Helpers de Sessão, Unidade e Timezone
# =========================
def get_usuario_atual():
    """Carrega o usuário logado do banco (com cache por request) e sincroniza a sessão."""
    if hasattr(g, '_usuario_atual_loaded'):
        return g._usuario_atual

    usuario_id = session.get('usuario_id')
    usuario = db.session.get(Usuario, usuario_id) if usuario_id else None

    if usuario_id and usuario is None:
        session.clear()
    elif usuario is not None:
        session['usuario_nome'] = usuario.username
        session['is_admin'] = bool(usuario.is_admin)
        session['usuario_unidade'] = usuario.unidade
        session['acesso_global'] = bool(usuario.is_admin and usuario.acesso_global)

    g._usuario_atual = usuario
    g._usuario_atual_loaded = True
    return usuario


def is_admin_global():
    usuario = get_usuario_atual()
    return bool(usuario and usuario.is_admin and usuario.acesso_global)


def get_unidade_ativa():
    """Resolve a unidade ativa respeitando rigorosamente o isolamento multi-unidade."""
    usuario = get_usuario_atual()

    if usuario is not None:
        if usuario.is_admin and usuario.acesso_global:
            req_unidade = request.args.get('unidade', '').strip().upper()
            if req_unidade in UNIDADES_SELETOR_GLOBAL:
                session['unidade_ativa'] = req_unidade
            ativa = session.get('unidade_ativa', usuario.unidade)
            if ativa not in UNIDADES_SELETOR_GLOBAL:
                ativa = usuario.unidade
            return ativa
        # Usuário não-global (Operador ou Admin de Unidade) fica estritamente preso à sua unidade
        return usuario.unidade

    # Visitante não autenticado (ex: tela inicial pública) — nunca mistura RJ e SP
    req_unidade = request.args.get('unidade', '').strip().upper()
    if req_unidade in UNIDADES_VALIDAS:
        return req_unidade
    return 'RJ'


def pode_acessar_unidade(unidade):
    usuario = get_usuario_atual()
    if usuario is None:
        return False
    if usuario.is_admin and usuario.acesso_global:
        return True
    return usuario.unidade == unidade


def verificar_acesso_termometro(termometro):
    if not pode_acessar_unidade(termometro.unidade):
        abort(403)


def intervalo_dia_sp_utc_naive(data_ref=None):
    """Retorna (inicio_utc_naive, fim_utc_naive) para o dia atual no fuso America/Sao_Paulo."""
    hoje_sp = data_ref or datetime.now(SP_TZ).date()
    inicio_local = SP_TZ.localize(datetime.combine(hoje_sp, time.min))
    inicio_utc = inicio_local.astimezone(pytz.utc).replace(tzinfo=None)
    fim_utc = (inicio_local + timedelta(days=1)).astimezone(pytz.utc).replace(tzinfo=None)
    return inicio_utc, fim_utc


def utc_now_naive():
    return datetime.now(pytz.utc).replace(tzinfo=None)


def sp_naive_to_utc_naive(dt_naive):
    """Converte DateTimeLocalField (naive em America/Sao_Paulo) para UTC naive."""
    if dt_naive.tzinfo is None:
        dt_sp = SP_TZ.localize(dt_naive)
    else:
        dt_sp = dt_naive.astimezone(SP_TZ)
    return dt_sp.astimezone(pytz.utc).replace(tzinfo=None)


def parse_mes_ano(mes_ano_str):
    """Aceita MM-YYYY, MM/YYYY ou YYYY-MM e retorna (mes, ano) ou None."""
    valor = (mes_ano_str or '').strip()
    m = re.match(r'^(\d{2})[-/](\d{4})$', valor)
    if m:
        mes, ano = int(m.group(1)), int(m.group(2))
        if 1 <= mes <= 12:
            return mes, ano
    m = re.match(r'^(\d{4})[-/](\d{2})$', valor)
    if m:
        ano, mes = int(m.group(1)), int(m.group(2))
        if 1 <= mes <= 12:
            return mes, ano
    return None


def sanitizar_nome_aba(nome_base, usados):
    """Sanitiza caracteres inválidos do Excel e garante unicidade dentro do limite de 31 chars."""
    limpo = EXCEL_INVALID_CHARS_RE.sub('_', (nome_base or '').strip())
    limpo = limpo.strip("'") or 'Termometro'
    candidato = limpo[:31]
    contador = 2
    while candidato.lower() in usados:
        sufixo = f'_{contador}'
        candidato = f'{limpo[:31 - len(sufixo)]}{sufixo}'
        contador += 1
    usados.add(candidato.lower())
    return candidato


# =========================
# Decorators
# =========================
def login_requerido(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if get_usuario_atual() is None:
            flash('Você precisa estar logado para acessar esta página.', 'warning')
            return redirect(url_for('main.login'))
        return f(*args, **kwargs)
    return decorated_function


def admin_requerido(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        usuario = get_usuario_atual()
        if usuario is None:
            flash('Você precisa estar logado para acessar esta página.', 'warning')
            return redirect(url_for('main.login'))
        if not usuario.is_admin:
            flash('Acesso restrito a administradores.', 'danger')
            return redirect(url_for('main.index'))
        return f(*args, **kwargs)
    return decorated_function


def admin_global_requerido(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        usuario = get_usuario_atual()
        if usuario is None:
            flash('Você precisa estar logado para acessar esta página.', 'warning')
            return redirect(url_for('main.login'))
        if not (usuario.is_admin and usuario.acesso_global):
            abort(403)
        return f(*args, **kwargs)
    return decorated_function


# =========================
# Rotas
# =========================
@bp.route('/selecionar-unidade/<string:unidade>', methods=['GET', 'POST'])
@login_requerido
def selecionar_unidade(unidade):
    if not is_admin_global():
        abort(403)

    unidade_norm = unidade.strip().upper()
    if unidade_norm not in UNIDADES_SELETOR_GLOBAL:
        flash('Unidade inválida.', 'danger')
        return redirect(url_for('main.index'))

    session['unidade_ativa'] = unidade_norm
    return redirect(request.referrer or url_for('main.index'))


@bp.route('/')
def index():
    unidade_ativa = get_unidade_ativa()
    termo_busca = request.args.get('q', '').strip()
    setor_filtro = request.args.get('setor', '').strip()
    status_filtro = request.args.get('status', '').strip().lower()

    base_query = Termometro.query
    if unidade_ativa != 'TODAS':
        base_query = base_query.filter(Termometro.unidade == unidade_ativa)

    # Setores disponíveis apenas da unidade ativa
    setores_rows = (
        base_query.with_entities(Termometro.setor)
        .filter(Termometro.setor.isnot(None))
        .distinct()
        .order_by(Termometro.setor.asc())
        .all()
    )
    setores = [s[0] for s in setores_rows if s[0]]

    # KPIs da unidade ativa (calculados sobre todos os termômetros da unidade antes do filtro de status)
    todos_unidade = base_query.all()
    ids_unidade = [t.id for t in todos_unidade]

    inicio_utc, fim_utc = intervalo_dia_sp_utc_naive()
    verificacoes_hoje = []
    if ids_unidade:
        verificacoes_hoje = (
            Verificacao.query.filter(
                Verificacao.termometro_id.in_(ids_unidade),
                Verificacao.data_hora >= inicio_utc,
                Verificacao.data_hora < fim_utc,
            )
            .order_by(Verificacao.data_hora.asc())
            .all()
        )

    # Agrupa verificações de hoje por termômetro (se alguma tiver máx/mín, considera completo)
    verificacoes_por_termometro = defaultdict(list)
    for v in verificacoes_hoje:
        verificacoes_por_termometro[v.termometro_id].append(v)

    termometros_atrasados = []
    termometros_incompletos = []
    termometros_em_dia = []

    for termo in todos_unidade:
        leituras = verificacoes_por_termometro.get(termo.id)
        if not leituras:
            termometros_atrasados.append(termo.id)
        elif any(v.temperatura_max is not None and v.temperatura_min is not None for v in leituras):
            termometros_em_dia.append(termo.id)
        else:
            termometros_incompletos.append(termo.id)

    # Query filtrada para exibição na tabela
    query = base_query
    if setor_filtro:
        query = query.filter(Termometro.setor == setor_filtro)

    if termo_busca:
        termo_like = f'%{termo_busca}%'
        query = query.filter(
            (Termometro.identificacao.ilike(termo_like))
            | (Termometro.equipamento.ilike(termo_like))
        )

    termometros = query.order_by(Termometro.unidade.asc(), Termometro.setor.asc(), Termometro.identificacao.asc()).all()

    if status_filtro == 'atrasados':
        atrasados_set = set(termometros_atrasados)
        termometros = [t for t in termometros if t.id in atrasados_set]
    elif status_filtro == 'incompletos':
        incompletos_set = set(termometros_incompletos)
        termometros = [t for t in termometros if t.id in incompletos_set]
    elif status_filtro == 'em_dia':
        em_dia_set = set(termometros_em_dia)
        termometros = [t for t in termometros if t.id in em_dia_set]

    return render_template(
        'index.html',
        termometros=termometros,
        setores=setores,
        setor_filtro=setor_filtro,
        termo_busca=termo_busca,
        status_filtro=status_filtro,
        termometros_atrasados=termometros_atrasados,
        termometros_incompletos=termometros_incompletos,
        total_termometros=len(todos_unidade),
        total_em_dia=len(termometros_em_dia),
        total_incompletos=len(termometros_incompletos),
        total_atrasados=len(termometros_atrasados),
    )


@bp.route('/cadastrar', methods=['GET', 'POST'])
@login_requerido
def cadastrar():
    usuario = get_usuario_atual()
    form = TermometroForm()

    if request.method == 'GET':
        unidade_padrao = get_unidade_ativa()
        if unidade_padrao not in UNIDADES_VALIDAS:
            unidade_padrao = usuario.unidade
        form.unidade.data = unidade_padrao

    if form.validate_on_submit():
        if is_admin_global() and form.unidade.data in UNIDADES_VALIDAS:
            unidade_destino = form.unidade.data
        else:
            unidade_destino = usuario.unidade

        termometro = Termometro(
            unidade=unidade_destino,
            setor=form.setor.data.strip(),
            equipamento=form.equipamento.data.strip(),
            especificacao=(form.especificacao.data or '').strip(),
            identificacao=form.identificacao.data.strip(),
            padrao_identificacao=(form.padrao_identificacao.data or '').strip(),
        )
        db.session.add(termometro)
        db.session.commit()

        # Geração automática do QR Code com nome seguro {unidade}_{id}.png
        url = url_for('main.verificar', id=termometro.id, _external=True)
        img = qrcode.make(url)

        qr_dir = Path(current_app.root_path) / 'static' / 'qrcodes'
        qr_dir.mkdir(parents=True, exist_ok=True)
        qr_path = qr_dir / f'{termometro.unidade}_{termometro.id}.png'
        img.save(qr_path)

        flash('Termômetro cadastrado e QR Code gerado com sucesso!', 'success')
        return redirect(url_for('main.index'))

    return render_template('cadastrar_termometro.html', form=form, editar=False)


@bp.route('/historico/<int:id>')
@login_requerido
def historico(id):
    termometro = db.session.get(Termometro, id) or abort(404)
    verificar_acesso_termometro(termometro)

    verificacoes = Verificacao.query.filter_by(termometro_id=termometro.id).all()

    agrupado_temp = defaultdict(list)
    for v in verificacoes:
        data_sp = v.get_data_hora_sp()
        chave_ordem = (data_sp.year, data_sp.month)
        agrupado_temp[chave_ordem].append(v)

    # Ordenação cronológica (mês mais recente primeiro)
    historico_mensal = {}
    for (ano, mes) in sorted(agrupado_temp.keys(), reverse=True):
        mes_str = f'{mes:02d}/{ano}'
        lista_ordenada = sorted(agrupado_temp[(ano, mes)], key=lambda v: v.get_data_hora_sp())
        valores_mes = [v.temperatura_atual for v in lista_ordenada if v.temperatura_atual is not None]

        if valores_mes:
            media_mes = statistics.mean(valores_mes)
            desvio_mes = statistics.stdev(valores_mes) if len(valores_mes) > 1 else 0.0
        else:
            media_mes = 0.0
            desvio_mes = 0.0

        historico_mensal[mes_str] = {
            'lista': lista_ordenada,
            'media': media_mes,
            'desvio': desvio_mes,
        }

    return render_template(
        'historico.html',
        termometro=termometro,
        historico_mensal=historico_mensal,
    )


@bp.route('/exportar_excel/<int:id>')
@login_requerido
def exportar_excel(id):
    termometro = db.session.get(Termometro, id) or abort(404)
    verificar_acesso_termometro(termometro)

    verificacoes = (
        Verificacao.query.filter_by(termometro_id=termometro.id)
        .order_by(Verificacao.data_hora.asc())
        .all()
    )

    data = []
    for v in verificacoes:
        dt_sp = v.get_data_hora_sp()
        data.append({
            'Unidade': termometro.unidade,
            'Data': dt_sp.strftime('%d/%m/%Y'),
            'Hora': dt_sp.strftime('%H:%M'),
            'Responsável': v.responsavel,
            'Temperatura Atual (ºC)': v.temperatura_atual,
            'Temperatura Máxima (ºC)': v.temperatura_max,
            'Temperatura Mínima (ºC)': v.temperatura_min,
            'Observação': v.observacao,
        })

    df = pd.DataFrame(data)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        df.to_excel(writer, index=False, sheet_name='Verificações')

    output.seek(0)
    filename = f'controle_temperatura_{termometro.unidade}_{termometro.id}.xlsx'
    return send_file(output, download_name=filename, as_attachment=True)


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if get_usuario_atual() is not None:
        return redirect(url_for('main.index'))

    form = LoginForm()
    if form.validate_on_submit():
        usuario = Usuario.query.filter_by(username=form.username.data.strip()).first()
        if usuario and usuario.check_senha(form.senha.data):
            session.clear()
            session['usuario_id'] = usuario.id
            session['usuario_nome'] = usuario.username
            session['is_admin'] = bool(usuario.is_admin)
            session['usuario_unidade'] = usuario.unidade
            session['acesso_global'] = bool(usuario.is_admin and usuario.acesso_global)
            session['unidade_ativa'] = usuario.unidade
            flash('Login efetuado com sucesso.', 'success')
            return redirect(url_for('main.index'))
        flash('Usuário ou senha incorretos.', 'danger')

    return render_template('login.html', form=form)


@bp.route('/logout')
@login_requerido
def logout():
    session.clear()
    flash('Você saiu da sessão.', 'info')
    return redirect(url_for('main.login'))


@bp.route('/excluir-verificacao/<int:id>', methods=['POST'])
@admin_requerido
def excluir_verificacao(id):
    verificacao = db.session.get(Verificacao, id) or abort(404)
    verificar_acesso_termometro(verificacao.termometro)

    termometro_id = verificacao.termometro_id
    db.session.delete(verificacao)
    db.session.commit()
    flash('Verificação excluída com sucesso!', 'success')
    return redirect(request.referrer or url_for('main.historico', id=termometro_id))


@bp.route('/verificacao/<int:id>/editar', methods=['GET', 'POST'])
@admin_requerido
def editar_verificacao(id):
    verificacao = db.session.get(Verificacao, id) or abort(404)
    verificar_acesso_termometro(verificacao.termometro)
    form = VerificacaoForm(obj=verificacao)

    if form.validate_on_submit():
        observacao_final = form.observacao.data
        if observacao_final == 'I' and form.observacao_personalizada.data:
            observacao_final = form.observacao_personalizada.data.strip()

        verificacao.temperatura_atual = form.temperatura_atual.data
        verificacao.temperatura_max = form.temperatura_max.data
        verificacao.temperatura_min = form.temperatura_min.data
        verificacao.responsavel = form.responsavel.data.strip()
        verificacao.observacao = observacao_final
        if form.data_manual.data:
            verificacao.data_hora = sp_naive_to_utc_naive(form.data_manual.data)
        db.session.commit()
        flash('Verificação atualizada com sucesso!', 'success')
        return redirect(url_for('main.historico', id=verificacao.termometro_id))

    return render_template(
        'verificar_temperatura.html',
        form=form,
        termometro=verificacao.termometro,
        exigir_maxmin=False,
        editar=True,
    )


@bp.route('/usuarios')
@admin_requerido
def listar_usuarios():
    usuario_logado = get_usuario_atual()
    unidade_ativa = get_unidade_ativa()

    query = Usuario.query
    if is_admin_global():
        if unidade_ativa != 'TODAS':
            query = query.filter(Usuario.unidade == unidade_ativa)
    else:
        # Admin de Unidade vê apenas usuários da sua unidade que não sejam Admin Global
        query = query.filter(
            Usuario.unidade == usuario_logado.unidade,
            Usuario.acesso_global.is_(False),
        )

    usuarios = query.order_by(Usuario.unidade.asc(), Usuario.username.asc()).all()
    return render_template('listar_usuarios.html', usuarios=usuarios)


@bp.route('/cadastrar_usuario', methods=['GET', 'POST'])
@admin_requerido
def cadastrar_usuario():
    usuario_logado = get_usuario_atual()
    form = UsuarioForm()

    if request.method == 'GET':
        unidade_padrao = get_unidade_ativa()
        if unidade_padrao not in UNIDADES_VALIDAS:
            unidade_padrao = usuario_logado.unidade
        form.unidade.data = unidade_padrao

    if form.validate_on_submit():
        username_limpo = form.username.data.strip()
        if Usuario.query.filter_by(username=username_limpo).first():
            flash(f'Já existe um usuário cadastrado com o nome "{username_limpo}".', 'warning')
            return render_template('cadastrar_usuario.html', form=form)

        if is_admin_global():
            unidade_destino = form.unidade.data if form.unidade.data in UNIDADES_VALIDAS else usuario_logado.unidade
            eh_global = bool(form.is_admin.data and form.acesso_global.data)
        else:
            # Admin de Unidade cria usuários SOMENTE na própria unidade e nunca com acesso_global
            unidade_destino = usuario_logado.unidade
            eh_global = False

        novo_usuario = Usuario(
            username=username_limpo,
            is_admin=bool(form.is_admin.data),
            unidade=unidade_destino,
            acesso_global=eh_global,
        )
        novo_usuario.set_senha(form.senha.data)
        db.session.add(novo_usuario)
        db.session.commit()
        flash('Usuário cadastrado com sucesso!', 'success')
        return redirect(url_for('main.listar_usuarios'))

    return render_template('cadastrar_usuario.html', form=form)


@bp.route('/usuarios/<int:id>/resetar-senha', methods=['GET', 'POST'])
@admin_requerido
def resetar_senha(id):
    usuario_logado = get_usuario_atual()
    alvo = db.session.get(Usuario, id) or abort(404)

    if not is_admin_global():
        if alvo.unidade != usuario_logado.unidade or alvo.acesso_global:
            abort(403)

    form = ResetarSenhaForm()
    if form.validate_on_submit():
        alvo.set_senha(form.nova_senha.data)
        db.session.commit()
        flash(f'Senha do usuário "{alvo.username}" redefinida com sucesso!', 'success')
        return redirect(url_for('main.listar_usuarios'))

    return render_template('resetar_senha.html', form=form, usuario=alvo)


@bp.route('/excluir-termometro/<int:id>', methods=['POST'])
@admin_requerido
def excluir_termometro(id):
    termometro = db.session.get(Termometro, id) or abort(404)
    verificar_acesso_termometro(termometro)

    db.session.delete(termometro)
    db.session.commit()
    flash('Termômetro excluído com sucesso!', 'success')
    return redirect(url_for('main.index'))


@bp.route('/verificar/<int:id>', methods=['GET', 'POST'])
@login_requerido
def verificar(id):
    usuario = get_usuario_atual()
    termometro = db.session.get(Termometro, id) or abort(404)
    verificar_acesso_termometro(termometro)

    form = VerificacaoForm()

    # Força o responsável para usuários comuns (tanto no GET quanto no POST)
    if not usuario.is_admin:
        form.responsavel.data = usuario.username

    inicio_utc, fim_utc = intervalo_dia_sp_utc_naive()

    primeira = (
        Verificacao.query.filter(
            Verificacao.termometro_id == id,
            Verificacao.data_hora >= inicio_utc,
            Verificacao.data_hora < fim_utc,
        )
        .order_by(Verificacao.data_hora.asc())
        .first()
    )

    exigir_maxmin = bool(primeira)

    # Pré-preenche na 2ª leitura do dia (GET)
    if request.method == 'GET' and exigir_maxmin and primeira:
        form.temperatura_atual.data = primeira.temperatura_atual
        form.temperatura_max.data = primeira.temperatura_max
        form.temperatura_min.data = primeira.temperatura_min
        choices_keys = dict(form.observacao.choices).keys()
        if primeira.observacao in choices_keys:
            form.observacao.data = primeira.observacao
            form.observacao_personalizada.data = ''
        elif primeira.observacao:
            form.observacao.data = 'I'
            form.observacao_personalizada.data = primeira.observacao

    if form.validate_on_submit():
        observacao_final = form.observacao.data
        if observacao_final == 'I' and form.observacao_personalizada.data:
            observacao_final = form.observacao_personalizada.data.strip()

        responsavel_final = form.responsavel.data.strip() if usuario.is_admin else usuario.username

        if not exigir_maxmin:
            # 1ª leitura do dia
            if usuario.is_admin and form.data_manual.data:
                data_hora_utc = sp_naive_to_utc_naive(form.data_manual.data)
            else:
                data_hora_utc = utc_now_naive()

            v = Verificacao(
                temperatura_atual=form.temperatura_atual.data,
                temperatura_max=form.temperatura_max.data,
                temperatura_min=form.temperatura_min.data,
                responsavel=responsavel_final,
                observacao=observacao_final,
                data_hora=data_hora_utc,
                termometro_id=id,
            )
            db.session.add(v)
            db.session.commit()
            flash('Leitura registrada com sucesso!', 'success')
            return redirect(url_for('main.historico', id=id))

        # 2ª leitura do dia (atualiza com Máx/Mín)
        primeira.temperatura_atual = form.temperatura_atual.data
        primeira.temperatura_max = form.temperatura_max.data
        primeira.temperatura_min = form.temperatura_min.data
        primeira.observacao = observacao_final
        db.session.commit()
        flash('Leitura final do dia atualizada com Máx/Mín.', 'success')
        return redirect(url_for('main.historico', id=id))

    if request.method == 'POST' and form.errors:
        flash('Verifique os campos obrigatórios do formulário.', 'danger')

    return render_template(
        'verificar_temperatura.html',
        form=form,
        termometro=termometro,
        exigir_maxmin=exigir_maxmin,
        editar=False,
    )


@bp.route('/editar-termometro/<int:id>', methods=['GET', 'POST'])
@admin_requerido
def editar_termometro(id):
    usuario = get_usuario_atual()
    termometro = db.session.get(Termometro, id) or abort(404)
    verificar_acesso_termometro(termometro)

    form = TermometroForm(obj=termometro)

    if form.validate_on_submit():
        if is_admin_global() and form.unidade.data in UNIDADES_VALIDAS:
            termometro.unidade = form.unidade.data
        else:
            termometro.unidade = usuario.unidade

        termometro.setor = form.setor.data.strip()
        termometro.equipamento = form.equipamento.data.strip()
        termometro.especificacao = (form.especificacao.data or '').strip()
        termometro.identificacao = form.identificacao.data.strip()
        termometro.padrao_identificacao = (form.padrao_identificacao.data or '').strip()
        db.session.commit()
        flash('Termômetro atualizado com sucesso!', 'success')
        return redirect(url_for('main.index'))

    return render_template('cadastrar_termometro.html', form=form, editar=True, termometro=termometro)


@bp.route('/exportar_planilha_geral')
@admin_requerido
def exportar_planilha_geral():
    unidade_ativa = get_unidade_ativa()
    query = Termometro.query
    if unidade_ativa != 'TODAS':
        query = query.filter(Termometro.unidade == unidade_ativa)

    termometros = query.order_by(Termometro.unidade.asc(), Termometro.identificacao.asc()).all()

    output = io.BytesIO()
    abas_usadas = set()

    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        if not termometros:
            pd.DataFrame([]).to_excel(writer, sheet_name='Sem_Dados', index=False)
        else:
            for termometro in termometros:
                verificacoes = (
                    Verificacao.query.filter_by(termometro_id=termometro.id)
                    .order_by(Verificacao.data_hora.asc())
                    .all()
                )
                dados = []
                for v in verificacoes:
                    dt_sp = v.get_data_hora_sp()
                    dados.append({
                        'Unidade': termometro.unidade,
                        'Data': dt_sp.strftime('%d/%m/%Y'),
                        'Hora': dt_sp.strftime('%H:%M'),
                        'Responsável': v.responsavel,
                        'T Atual (°C)': v.temperatura_atual,
                        'T Máx (°C)': v.temperatura_max,
                        'T Mín (°C)': v.temperatura_min,
                        'Observação': v.observacao,
                    })

                df = pd.DataFrame(dados)
                base_nome = termometro.identificacao or f'Termometro_{termometro.id}'
                if unidade_ativa == 'TODAS':
                    base_nome = f'{termometro.unidade}_{base_nome}'
                aba = sanitizar_nome_aba(base_nome, abas_usadas)
                df.to_excel(writer, sheet_name=aba, index=False)

    output.seek(0)
    sufixo = unidade_ativa.lower()
    return send_file(output, download_name=f'dados_termometros_{sufixo}.xlsx', as_attachment=True)


@bp.route('/qr/<int:id>')
@login_requerido
def gerar_qr(id):
    termometro = db.session.get(Termometro, id) or abort(404)
    verificar_acesso_termometro(termometro)

    url = url_for('main.verificar', id=termometro.id, _external=True)
    img = qrcode.make(url)

    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)

    return send_file(
        buffer,
        mimetype='image/png',
        download_name=f'termometro_{termometro.unidade}_{termometro.id}_qr.png',
    )


@bp.route('/dados_carta_controle/<int:id>/<string:mes_ano_str>')
@login_requerido
def dados_carta_controle(id, mes_ano_str):
    termometro = db.session.get(Termometro, id) or abort(404)
    verificar_acesso_termometro(termometro)

    parsed = parse_mes_ano(mes_ano_str)
    if parsed is None:
        return jsonify({'erro': 'Formato de mês/ano inválido. Use MM-YYYY.'}), 400

    mes, ano = parsed
    inicio_sp = SP_TZ.localize(datetime(ano, mes, 1, 0, 0, 0))
    if mes == 12:
        fim_sp = SP_TZ.localize(datetime(ano + 1, 1, 1, 0, 0, 0))
    else:
        fim_sp = SP_TZ.localize(datetime(ano, mes + 1, 1, 0, 0, 0))

    inicio_utc = inicio_sp.astimezone(pytz.utc).replace(tzinfo=None)
    fim_utc = fim_sp.astimezone(pytz.utc).replace(tzinfo=None)

    verificacoes = (
        Verificacao.query.filter(
            Verificacao.termometro_id == id,
            Verificacao.data_hora >= inicio_utc,
            Verificacao.data_hora < fim_utc,
        )
        .order_by(Verificacao.data_hora.asc())
        .all()
    )

    valores = [v.temperatura_atual for v in verificacoes if v.temperatura_atual is not None]
    datas = [v.get_data_hora_sp().strftime('%d/%m') for v in verificacoes if v.temperatura_atual is not None]

    if len(valores) > 1:
        media = statistics.mean(valores)
        desvio = statistics.stdev(valores)
    else:
        media = valores[0] if valores else 0.0
        desvio = 0.0

    s3_sup = media + (3 * desvio)
    s2_sup = media + (2 * desvio)
    s1_sup = media + (1 * desvio)
    s1_inf = media - (1 * desvio)
    s2_inf = media - (2 * desvio)
    s3_inf = media - (3 * desvio)

    qtd = len(datas)

    return jsonify({
        'mes_ano': f'{mes:02d}/{ano}',
        'unidade': termometro.unidade,
        'labels': datas,
        'datasets': [
            {
                'label': 'Resultado (°C)',
                'data': valores,
                'borderColor': 'black',
                'borderWidth': 2,
                'pointBackgroundColor': 'blue',
                'tension': 0,
            },
            {'label': '+3S (NC)', 'data': [s3_sup] * qtd, 'borderColor': 'red', 'borderWidth': 1, 'pointRadius': 0},
            {'label': '-3S (NC)', 'data': [s3_inf] * qtd, 'borderColor': 'red', 'borderWidth': 1, 'pointRadius': 0},
            {'label': '+2S (NA)', 'data': [s2_sup] * qtd, 'borderColor': '#FFD700', 'borderWidth': 1, 'pointRadius': 0, 'borderDash': [5, 5]},
            {'label': '-2S (NA)', 'data': [s2_inf] * qtd, 'borderColor': '#FFD700', 'borderWidth': 1, 'pointRadius': 0, 'borderDash': [5, 5]},
            {'label': '+1S', 'data': [s1_sup] * qtd, 'borderColor': 'green', 'borderWidth': 0.5, 'pointRadius': 0},
            {'label': '-1S', 'data': [s1_inf] * qtd, 'borderColor': 'green', 'borderWidth': 0.5, 'pointRadius': 0},
            {'label': 'Média', 'data': [media] * qtd, 'borderColor': 'orange', 'borderWidth': 2, 'pointRadius': 0, 'borderDash': [2, 2]},
        ],
        'estatisticas': {
            'media': round(media, 2),
            'desvio': round(desvio, 4),
            'nc_sup': round(s3_sup, 2),
            'nc_inf': round(s3_inf, 2),
        },
    })


@bp.route('/manual')
def manual():
    return render_template('manual.html')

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
    EditarUsuarioForm,
    LoginForm,
    PadraoPhmetroForm,
    PhmetroForm,
    ResetarSenhaForm,
    TermometroForm,
    UsuarioForm,
    VerificacaoForm,
    VerificacaoPhmetroForm,
)
from .models import (
    SLOP_TIPOS_VALIDOS,
    SP_TZ,
    STATUS_PHMETRO_VALIDOS,
    UNIDADES_VALIDAS,
    EquipamentoPhmetro,
    PadraoPhmetro,
    Termometro,
    Usuario,
    Verificacao,
    VerificacaoPhmetro,
)

bp = Blueprint('main', __name__)

UNIDADES_SELETOR_GLOBAL = ('RJ', 'SP', 'TODAS')
EXCEL_INVALID_CHARS_RE = re.compile(r'[:\\/?*\[\]]')

ENDPOINTS_TEMPERATURA = {
    'main.index',
    'main.cadastrar',
    'main.historico',
    'main.exportar_excel',
    'main.excluir_verificacao',
    'main.editar_verificacao',
    'main.excluir_termometro',
    'main.verificar',
    'main.editar_termometro',
    'main.exportar_planilha_geral',
    'main.gerar_qr',
    'main.dados_carta_controle',
}

ENDPOINTS_PHMETRO = {
    'main.phmetros_index',
    'main.phmetros_cadastrar',
    'main.phmetros_editar',
    'main.phmetros_excluir',
    'main.phmetro_detalhe',
    'main.phmetros_adicionar_padrao',
    'main.phmetros_excluir_padrao',
    'main.phmetros_verificar',
    'main.phmetros_editar_verificacao',
    'main.phmetros_excluir_verificacao',
    'main.phmetros_qr',
    'main.phmetros_exportar_excel',
}


@bp.before_request
def verificar_acesso_modulo():
    """Restringe acesso de usuários autenticados somente aos módulos habilitados."""
    usuario = get_usuario_atual()
    if usuario is None:
        return None

    ep = request.endpoint
    if ep in ENDPOINTS_TEMPERATURA and not usuario.tem_acesso_temperatura:
        if ep == 'main.index' and usuario.tem_acesso_phmetro:
            return redirect(url_for('main.phmetros_index'))
        abort(403)

    if ep in ENDPOINTS_PHMETRO and not usuario.tem_acesso_phmetro:
        if ep == 'main.phmetros_index' and usuario.tem_acesso_temperatura:
            flash('Seu usuário não possui permissão para o módulo de pHmetros.', 'warning')
            return redirect(url_for('main.index'))
        abort(403)
    return None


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


def verificar_acesso_unidade(unidade):
    if not pode_acessar_unidade(unidade):
        abort(403)


def verificar_acesso_termometro(termometro):
    verificar_acesso_unidade(termometro.unidade)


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
            'Temperatura Atual (°C)': v.temperatura_atual,
            'Temperatura Máxima (°C)': v.temperatura_max,
            'Temperatura Mínima (°C)': v.temperatura_min,
            'Observação': v.observacao,
        })

    df = pd.DataFrame(data, columns=[
        'Unidade', 'Data', 'Hora', 'Responsável',
        'Temperatura Atual (°C)', 'Temperatura Máxima (°C)',
        'Temperatura Mínima (°C)', 'Observação',
    ])
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        sheet_name = 'Verificações'
        df.to_excel(writer, index=False, sheet_name=sheet_name, startrow=4, header=False)
        wb = writer.book
        ws = writer.sheets[sheet_name]

        fmt_title = wb.add_format({
            'bold': True, 'font_size': 13, 'font_color': '#FFFFFF',
            'bg_color': '#142E34', 'align': 'left', 'valign': 'vcenter',
        })
        fmt_meta = wb.add_format({
            'font_size': 10, 'font_color': '#172426', 'bg_color': '#F6F8F9',
            'align': 'left', 'valign': 'vcenter', 'border': 1, 'border_color': '#DCE3E5',
        })
        fmt_header = wb.add_format({
            'bold': True, 'font_size': 10, 'font_color': '#FFFFFF',
            'bg_color': '#142E34', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'border_color': '#142E34', 'text_wrap': True,
        })
        fmt_cell = wb.add_format({
            'font_size': 10, 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'border_color': '#E2E8F0',
        })
        fmt_left = wb.add_format({
            'font_size': 10, 'align': 'left', 'valign': 'vcenter',
            'border': 1, 'border_color': '#E2E8F0',
        })
        fmt_num = wb.add_format({
            'font_size': 10, 'align': 'center', 'valign': 'vcenter',
            'num_format': '0.0', 'border': 1, 'border_color': '#E2E8F0',
        })
        fmt_max = wb.add_format({
            'font_size': 10, 'align': 'center', 'valign': 'vcenter', 'bold': True,
            'num_format': '0.0', 'font_color': '#9A3412', 'bg_color': '#FFF7ED',
            'border': 1, 'border_color': '#E2E8F0',
        })
        fmt_min = wb.add_format({
            'font_size': 10, 'align': 'center', 'valign': 'vcenter', 'bold': True,
            'num_format': '0.0', 'font_color': '#075985', 'bg_color': '#F0F9FF',
            'border': 1, 'border_color': '#E2E8F0',
        })

        ws.set_row(0, 26)
        ws.merge_range(
            'A1:H1',
            f'  Lab Mattos — Controle de Temperatura (MM-05-AT-483) · {termometro.identificacao}',
            fmt_title,
        )
        ws.set_row(1, 20)
        ws.merge_range(
            'A2:D2',
            f'Unidade: {termometro.unidade or "RJ"}  |  Setor: {termometro.setor}  |  Equipamento: {termometro.equipamento}',
            fmt_meta,
        )
        ws.merge_range(
            'E2:H2',
            f'Especificação: {termometro.especificacao or "—"}  |  Padrão: {termometro.padrao_identificacao or "—"}',
            fmt_meta,
        )

        ws.set_row(3, 24)
        for col_idx, col_name in enumerate(df.columns):
            ws.write(3, col_idx, col_name, fmt_header)

        for row_idx, row in df.iterrows():
            excel_row = row_idx + 4
            ws.set_row(excel_row, 19)
            ws.write(excel_row, 0, row['Unidade'], fmt_cell)
            ws.write(excel_row, 1, row['Data'], fmt_cell)
            ws.write(excel_row, 2, row['Hora'], fmt_cell)
            ws.write(excel_row, 3, row['Responsável'], fmt_left)
            if pd.notna(row['Temperatura Atual (°C)']):
                ws.write_number(excel_row, 4, float(row['Temperatura Atual (°C)']), fmt_num)
            else:
                ws.write(excel_row, 4, '—', fmt_cell)
            if pd.notna(row['Temperatura Máxima (°C)']):
                ws.write_number(excel_row, 5, float(row['Temperatura Máxima (°C)']), fmt_max)
            else:
                ws.write(excel_row, 5, '—', fmt_max)
            if pd.notna(row['Temperatura Mínima (°C)']):
                ws.write_number(excel_row, 6, float(row['Temperatura Mínima (°C)']), fmt_min)
            else:
                ws.write(excel_row, 6, '—', fmt_min)
            ws.write(excel_row, 7, row['Observação'] or 'Nenhuma', fmt_left)

        col_widths = [10, 12, 9, 22, 18, 18, 18, 28]
        for idx, width in enumerate(col_widths):
            ws.set_column(idx, idx, width)
        ws.freeze_panes(4, 0)
        ws.set_landscape()
        ws.fit_to_pages(1, 0)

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
            if not usuario.tem_acesso_temperatura and usuario.tem_acesso_phmetro:
                return redirect(url_for('main.phmetros_index'))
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

        acesso_temp = True if eh_global else bool(form.acesso_temperatura.data)
        acesso_ph = True if eh_global else bool(form.acesso_phmetro.data)
        if not acesso_temp and not acesso_ph:
            flash('Selecione pelo menos um módulo de acesso para o usuário.', 'warning')
            return render_template('cadastrar_usuario.html', form=form)

        novo_usuario = Usuario(
            username=username_limpo,
            is_admin=bool(form.is_admin.data),
            unidade=unidade_destino,
            acesso_global=eh_global,
            acesso_temperatura=acesso_temp,
            acesso_phmetro=acesso_ph,
        )
        novo_usuario.set_senha(form.senha.data)
        db.session.add(novo_usuario)
        db.session.commit()
        flash('Usuário cadastrado com sucesso!', 'success')
        return redirect(url_for('main.listar_usuarios'))

    return render_template('cadastrar_usuario.html', form=form)


@bp.route('/usuarios/<int:id>/editar', methods=['GET', 'POST'])
@admin_requerido
def editar_usuario(id):
    usuario_logado = get_usuario_atual()
    alvo = db.session.get(Usuario, id) or abort(404)

    if not is_admin_global():
        if alvo.unidade != usuario_logado.unidade or alvo.acesso_global:
            abort(403)

    form = EditarUsuarioForm(obj=alvo)

    if form.validate_on_submit():
        if is_admin_global():
            unidade_destino = form.unidade.data if form.unidade.data in UNIDADES_VALIDAS else alvo.unidade
            eh_global = bool(form.is_admin.data and form.acesso_global.data)
        else:
            unidade_destino = alvo.unidade
            eh_global = False

        acesso_temp = True if eh_global else bool(form.acesso_temperatura.data)
        acesso_ph = True if eh_global else bool(form.acesso_phmetro.data)
        if not acesso_temp and not acesso_ph:
            flash('O usuário precisa ter acesso a pelo menos um módulo.', 'warning')
            return render_template('editar_usuario.html', form=form, usuario=alvo)

        alvo.unidade = unidade_destino
        alvo.is_admin = bool(form.is_admin.data)
        alvo.acesso_global = eh_global
        alvo.acesso_temperatura = acesso_temp
        alvo.acesso_phmetro = acesso_ph
        db.session.commit()
        flash(f'Permissões do usuário "{alvo.username}" atualizadas com sucesso!', 'success')
        return redirect(url_for('main.listar_usuarios'))

    return render_template('editar_usuario.html', form=form, usuario=alvo)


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

    verifs_validas = [v for v in verificacoes if v.temperatura_atual is not None]
    valores = [v.temperatura_atual for v in verifs_validas]
    valores_max = [v.temperatura_max for v in verifs_validas]
    valores_min = [v.temperatura_min for v in verifs_validas]
    datas = [v.get_data_hora_sp().strftime('%d/%m') for v in verifs_validas]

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

    datasets = [
        {
            'label': 'Atual (°C)',
            'data': valores,
            'borderColor': '#142E34',
            'borderWidth': 2,
            'pointBackgroundColor': '#142E34',
            'pointRadius': 3,
            'tension': 0,
        },
        {
            'label': 'Máxima (°C)',
            'data': valores_max,
            'borderColor': '#DC2626',
            'backgroundColor': '#DC2626',
            'borderWidth': 1.5,
            'borderDash': [4, 3],
            'pointBackgroundColor': '#DC2626',
            'pointRadius': 2.5,
            'spanGaps': True,
            'tension': 0,
        },
        {
            'label': 'Mínima (°C)',
            'data': valores_min,
            'borderColor': '#0284C7',
            'backgroundColor': '#0284C7',
            'borderWidth': 1.5,
            'borderDash': [4, 3],
            'pointBackgroundColor': '#0284C7',
            'pointRadius': 2.5,
            'spanGaps': True,
            'tension': 0,
        },
        {'label': '+3S (NC)', 'data': [s3_sup] * qtd, 'borderColor': '#EF4444', 'borderWidth': 1, 'pointRadius': 0},
        {'label': '-3S (NC)', 'data': [s3_inf] * qtd, 'borderColor': '#EF4444', 'borderWidth': 1, 'pointRadius': 0},
        {'label': '+2S (NA)', 'data': [s2_sup] * qtd, 'borderColor': '#EAB308', 'borderWidth': 1, 'pointRadius': 0, 'borderDash': [5, 5]},
        {'label': '-2S (NA)', 'data': [s2_inf] * qtd, 'borderColor': '#EAB308', 'borderWidth': 1, 'pointRadius': 0, 'borderDash': [5, 5]},
        {'label': '+1S', 'data': [s1_sup] * qtd, 'borderColor': '#10B981', 'borderWidth': 0.7, 'pointRadius': 0},
        {'label': '-1S', 'data': [s1_inf] * qtd, 'borderColor': '#10B981', 'borderWidth': 0.7, 'pointRadius': 0},
        {'label': 'Média', 'data': [media] * qtd, 'borderColor': '#F97316', 'borderWidth': 1.8, 'pointRadius': 0, 'borderDash': [2, 2]},
    ]

    max_validos = [x for x in valores_max if x is not None]
    min_validos = [x for x in valores_min if x is not None]

    return jsonify({
        'mes_ano': f'{mes:02d}/{ano}',
        'unidade': termometro.unidade,
        'labels': datas,
        'datasets': datasets,
        'estatisticas': {
            'media': round(media, 2),
            'desvio': round(desvio, 4),
            'nc_sup': round(s3_sup, 2),
            'nc_inf': round(s3_inf, 2),
            'max_mes': round(max(max_validos), 1) if max_validos else None,
            'min_mes': round(min(min_validos), 1) if min_validos else None,
        },
    })


# =========================================================
# Módulo: Controle de Equipamentos / pHmetros (MM-05-AT-161)
# =========================================================
def _gerar_qr_phmetro_arquivo(equipamento):
    """Gera e salva QR code ph_{unidade}_{id}.png apontando para a verificação do pHmetro."""
    url = url_for('main.phmetros_verificar', id=equipamento.id, _external=True)
    img = qrcode.make(url)
    qr_dir = Path(current_app.root_path) / 'static' / 'qrcodes'
    qr_dir.mkdir(parents=True, exist_ok=True)
    qr_path = qr_dir / f'ph_{equipamento.unidade}_{equipamento.id}.png'
    img.save(qr_path)
    return img


def _tem_alerta_validade_phmetro(equipamento, hoje, dias_aviso=30):
    limite = hoje + timedelta(days=dias_aviso)
    if equipamento.validade_calibracao and equipamento.validade_calibracao <= limite:
        return True
    for padrao in equipamento.padroes:
        if padrao.validade_padrao and padrao.validade_padrao <= limite:
            return True
    return False


def _popular_padroes_form(form, padroes):
    form.padrao_id.choices = [(0, '— Informar valor manualmente —')] + [
        (p.id, f'{p.nome} ({p.valor_convencional})') for p in padroes
    ]


@bp.route('/phmetros')
def phmetros_index():
    unidade_ativa = get_unidade_ativa()
    termo_busca = request.args.get('q', '').strip()
    status_filtro = request.args.get('status', '').strip().lower()

    base_query = EquipamentoPhmetro.query
    if unidade_ativa != 'TODAS':
        base_query = base_query.filter(EquipamentoPhmetro.unidade == unidade_ativa)

    todos_unidade = base_query.all()
    ids_unidade = [eq.id for eq in todos_unidade]

    hoje = datetime.now(SP_TZ).date()
    inicio_utc, fim_utc = intervalo_dia_sp_utc_naive(hoje)

    verificados_hoje_ids = set()
    if ids_unidade:
        rows = (
            VerificacaoPhmetro.query.with_entities(VerificacaoPhmetro.equipamento_id)
            .filter(
                VerificacaoPhmetro.equipamento_id.in_(ids_unidade),
                VerificacaoPhmetro.data_hora >= inicio_utc,
                VerificacaoPhmetro.data_hora < fim_utc,
            )
            .distinct()
            .all()
        )
        verificados_hoje_ids = {r[0] for r in rows}

    phmetros_em_dia = []
    phmetros_pendentes = []
    phmetros_alertas_validade = []

    for eq in todos_unidade:
        if eq.id in verificados_hoje_ids:
            phmetros_em_dia.append(eq.id)
        else:
            phmetros_pendentes.append(eq.id)

        if _tem_alerta_validade_phmetro(eq, hoje):
            phmetros_alertas_validade.append(eq.id)

    query = base_query
    if termo_busca:
        termo_like = f'%{termo_busca}%'
        query = query.filter(
            (EquipamentoPhmetro.identificacao.ilike(termo_like))
            | (EquipamentoPhmetro.modelo.ilike(termo_like))
            | (EquipamentoPhmetro.numero_serie.ilike(termo_like))
        )

    phmetros = query.order_by(
        EquipamentoPhmetro.unidade.asc(),
        EquipamentoPhmetro.identificacao.asc(),
    ).all()

    if status_filtro == 'em_dia':
        em_dia_set = set(phmetros_em_dia)
        phmetros = [eq for eq in phmetros if eq.id in em_dia_set]
    elif status_filtro == 'pendentes':
        pendentes_set = set(phmetros_pendentes)
        phmetros = [eq for eq in phmetros if eq.id in pendentes_set]
    elif status_filtro == 'alertas_validade':
        alertas_set = set(phmetros_alertas_validade)
        phmetros = [eq for eq in phmetros if eq.id in alertas_set]

    return render_template(
        'phmetros_index.html',
        phmetros=phmetros,
        termo_busca=termo_busca,
        status_filtro=status_filtro,
        phmetros_em_dia=phmetros_em_dia,
        phmetros_pendentes=phmetros_pendentes,
        phmetros_alertas_validade=phmetros_alertas_validade,
        total_phmetros=len(todos_unidade),
        total_em_dia=len(phmetros_em_dia),
        total_pendentes=len(phmetros_pendentes),
        total_alertas_validade=len(phmetros_alertas_validade),
        hoje=hoje,
    )


@bp.route('/phmetros/cadastrar', methods=['GET', 'POST'])
@login_requerido
def phmetros_cadastrar():
    usuario = get_usuario_atual()
    form = PhmetroForm()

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

        slop_tipo = form.slop_tipo.data if form.slop_tipo.data in SLOP_TIPOS_VALIDOS else 'microbiologia'

        eq = EquipamentoPhmetro(
            unidade=unidade_destino,
            identificacao=form.identificacao.data.strip(),
            modelo=(form.modelo.data or '').strip(),
            numero_serie=(form.numero_serie.data or '').strip(),
            validade_calibracao=form.validade_calibracao.data,
            criterio_aceitacao=(form.criterio_aceitacao.data or '').strip(),
            criterio_tolerancia=form.criterio_tolerancia.data,
            slop_tipo=slop_tipo,
        )
        db.session.add(eq)
        db.session.commit()

        _gerar_qr_phmetro_arquivo(eq)

        flash('Equipamento/pHmetro cadastrado e QR Code gerado com sucesso!', 'success')
        return redirect(url_for('main.phmetro_detalhe', id=eq.id))

    return render_template('phmetros_form.html', form=form, editar=False)


@bp.route('/phmetros/<int:id>/editar', methods=['GET', 'POST'])
@admin_requerido
def phmetros_editar(id):
    usuario = get_usuario_atual()
    eq = db.session.get(EquipamentoPhmetro, id) or abort(404)
    verificar_acesso_unidade(eq.unidade)

    form = PhmetroForm(obj=eq)

    if form.validate_on_submit():
        if is_admin_global() and form.unidade.data in UNIDADES_VALIDAS:
            eq.unidade = form.unidade.data
        else:
            eq.unidade = usuario.unidade

        eq.identificacao = form.identificacao.data.strip()
        eq.modelo = (form.modelo.data or '').strip()
        eq.numero_serie = (form.numero_serie.data or '').strip()
        eq.validade_calibracao = form.validade_calibracao.data
        eq.criterio_aceitacao = (form.criterio_aceitacao.data or '').strip()
        eq.criterio_tolerancia = form.criterio_tolerancia.data
        if form.slop_tipo.data in SLOP_TIPOS_VALIDOS:
            eq.slop_tipo = form.slop_tipo.data

        db.session.commit()
        flash('Equipamento/pHmetro atualizado com sucesso!', 'success')
        return redirect(url_for('main.phmetro_detalhe', id=eq.id))

    return render_template('phmetros_form.html', form=form, editar=True, equipamento=eq)


@bp.route('/phmetros/<int:id>/excluir', methods=['POST'])
@admin_requerido
def phmetros_excluir(id):
    eq = db.session.get(EquipamentoPhmetro, id) or abort(404)
    verificar_acesso_unidade(eq.unidade)

    db.session.delete(eq)
    db.session.commit()
    flash('Equipamento/pHmetro excluído com sucesso!', 'success')
    return redirect(url_for('main.phmetros_index'))


@bp.route('/phmetros/<int:id>')
@login_requerido
def phmetro_detalhe(id):
    eq = db.session.get(EquipamentoPhmetro, id) or abort(404)
    verificar_acesso_unidade(eq.unidade)

    hoje = datetime.now(SP_TZ).date()
    padroes = PadraoPhmetro.query.filter_by(equipamento_id=eq.id).order_by(PadraoPhmetro.nome.asc()).all()

    todas_verificacoes = (
        VerificacaoPhmetro.query.filter_by(equipamento_id=eq.id)
        .order_by(VerificacaoPhmetro.data_hora.asc())
        .all()
    )

    meses_chaves = set()
    for v in todas_verificacoes:
        dt_sp = v.get_data_hora_sp()
        if dt_sp:
            meses_chaves.add((dt_sp.year, dt_sp.month))

    meses_disponiveis = [f'{mes:02d}-{ano}' for (ano, mes) in sorted(meses_chaves, reverse=True)]
    mes_param = request.args.get('mes', '').strip()

    if mes_param:
        parsed = parse_mes_ano(mes_param)
        if parsed:
            mes_sel, ano_sel = parsed
            mes_selecionado = f'{mes_sel:02d}-{ano_sel}'
        else:
            mes_selecionado = meses_disponiveis[0] if meses_disponiveis else hoje.strftime('%m-%Y')
    else:
        mes_selecionado = meses_disponiveis[0] if meses_disponiveis else hoje.strftime('%m-%Y')

    parsed_sel = parse_mes_ano(mes_selecionado)
    if parsed_sel:
        mes_num, ano_num = parsed_sel
        verificacoes = [
            v for v in todas_verificacoes
            if v.get_data_hora_sp()
            and v.get_data_hora_sp().month == mes_num
            and v.get_data_hora_sp().year == ano_num
        ]
    else:
        verificacoes = todas_verificacoes

    form_padrao = PadraoPhmetroForm()

    return render_template(
        'phmetros_detalhe.html',
        equipamento=eq,
        padroes=padroes,
        verificacoes=verificacoes,
        meses_disponiveis=meses_disponiveis,
        mes_selecionado=mes_selecionado,
        form_padrao=form_padrao,
        hoje=hoje,
    )


@bp.route('/phmetros/<int:id>/padroes/adicionar', methods=['POST'])
@login_requerido
def phmetros_adicionar_padrao(id):
    eq = db.session.get(EquipamentoPhmetro, id) or abort(404)
    verificar_acesso_unidade(eq.unidade)

    form = PadraoPhmetroForm()
    if form.validate_on_submit():
        padrao = PadraoPhmetro(
            equipamento_id=eq.id,
            nome=form.nome.data.strip(),
            valor_convencional=form.valor_convencional.data,
            lote=(form.lote.data or '').strip(),
            fabricante=(form.fabricante.data or '').strip(),
            validade_padrao=form.validade_padrao.data,
        )
        db.session.add(padrao)
        db.session.commit()
        flash('Solução padrão adicionada com sucesso!', 'success')
    else:
        flash('Verifique os campos obrigatórios ao adicionar o padrão.', 'danger')

    return redirect(url_for('main.phmetro_detalhe', id=eq.id))


@bp.route('/phmetros/padroes/<int:pid>/excluir', methods=['POST'])
@admin_requerido
def phmetros_excluir_padrao(pid):
    padrao = db.session.get(PadraoPhmetro, pid) or abort(404)
    eq = padrao.equipamento
    verificar_acesso_unidade(eq.unidade)

    # Preserva verificações históricas desvinculando o padrao_id antes de excluir
    VerificacaoPhmetro.query.filter_by(padrao_id=padrao.id).update({'padrao_id': None})
    db.session.delete(padrao)
    db.session.commit()
    flash('Padrão excluído com sucesso!', 'success')
    return redirect(url_for('main.phmetro_detalhe', id=eq.id))


@bp.route('/phmetros/<int:id>/verificar', methods=['GET', 'POST'])
@login_requerido
def phmetros_verificar(id):
    usuario = get_usuario_atual()
    eq = db.session.get(EquipamentoPhmetro, id) or abort(404)
    verificar_acesso_unidade(eq.unidade)

    padroes = PadraoPhmetro.query.filter_by(equipamento_id=eq.id).order_by(PadraoPhmetro.nome.asc()).all()
    padroes_valores = {p.id: p.valor_convencional for p in padroes}

    form = VerificacaoPhmetroForm()
    _popular_padroes_form(form, padroes)

    if not usuario.is_admin:
        form.responsavel.data = usuario.username

    if form.validate_on_submit():
        padrao_id_sel = form.padrao_id.data or 0
        if padrao_id_sel and padrao_id_sel in padroes_valores:
            padrao_id_final = padrao_id_sel
        else:
            padrao_id_final = None

        valor_padrao = form.valor_padrao.data
        resultado_obtido = form.resultado_obtido.data
        diferenca = round(resultado_obtido - valor_padrao, 4)

        status_final = form.status.data if form.status.data in STATUS_PHMETRO_VALIDOS else 'Aprovado'
        responsavel_final = form.responsavel.data.strip() if usuario.is_admin else usuario.username

        if usuario.is_admin and form.data_manual.data:
            data_hora_utc = sp_naive_to_utc_naive(form.data_manual.data)
        else:
            data_hora_utc = utc_now_naive()

        verificacao = VerificacaoPhmetro(
            equipamento_id=eq.id,
            padrao_id=padrao_id_final,
            data_hora=data_hora_utc,
            valor_padrao=valor_padrao,
            resultado_obtido=resultado_obtido,
            diferenca=diferenca,
            slop_curva=form.slop_curva.data,
            status=status_final,
            responsavel=responsavel_final,
        )
        db.session.add(verificacao)
        db.session.commit()
        flash('Verificação do pHmetro registrada com sucesso!', 'success')
        return redirect(url_for('main.phmetro_detalhe', id=eq.id))

    if request.method == 'POST' and form.errors:
        flash('Verifique os campos obrigatórios do formulário.', 'danger')

    return render_template(
        'phmetros_verificar.html',
        form=form,
        equipamento=eq,
        padroes=padroes,
        padroes_valores=padroes_valores,
        editar=False,
    )


@bp.route('/phmetros/verificacao/<int:vid>/editar', methods=['GET', 'POST'])
@admin_requerido
def phmetros_editar_verificacao(vid):
    verificacao = db.session.get(VerificacaoPhmetro, vid) or abort(404)
    eq = verificacao.equipamento
    verificar_acesso_unidade(eq.unidade)

    padroes = PadraoPhmetro.query.filter_by(equipamento_id=eq.id).order_by(PadraoPhmetro.nome.asc()).all()
    padroes_valores = {p.id: p.valor_convencional for p in padroes}

    form = VerificacaoPhmetroForm(obj=verificacao)
    _popular_padroes_form(form, padroes)

    if request.method == 'GET':
        form.padrao_id.data = verificacao.padrao_id or 0
        dt_sp = verificacao.get_data_hora_sp()
        if dt_sp:
            form.data_manual.data = dt_sp.replace(tzinfo=None)

    if form.validate_on_submit():
        padrao_id_sel = form.padrao_id.data or 0
        verificacao.padrao_id = padrao_id_sel if padrao_id_sel in padroes_valores else None
        verificacao.valor_padrao = form.valor_padrao.data
        verificacao.resultado_obtido = form.resultado_obtido.data
        verificacao.diferenca = round(form.resultado_obtido.data - form.valor_padrao.data, 4)
        verificacao.slop_curva = form.slop_curva.data
        if form.status.data in STATUS_PHMETRO_VALIDOS:
            verificacao.status = form.status.data
        verificacao.responsavel = form.responsavel.data.strip()
        if form.data_manual.data:
            verificacao.data_hora = sp_naive_to_utc_naive(form.data_manual.data)

        db.session.commit()
        flash('Verificação do pHmetro atualizada com sucesso!', 'success')
        return redirect(url_for('main.phmetro_detalhe', id=eq.id))

    return render_template(
        'phmetros_verificar.html',
        form=form,
        equipamento=eq,
        padroes=padroes,
        padroes_valores=padroes_valores,
        editar=True,
        verificacao=verificacao,
    )


@bp.route('/phmetros/verificacao/<int:vid>/excluir', methods=['POST'])
@admin_requerido
def phmetros_excluir_verificacao(vid):
    verificacao = db.session.get(VerificacaoPhmetro, vid) or abort(404)
    eq = verificacao.equipamento
    verificar_acesso_unidade(eq.unidade)

    db.session.delete(verificacao)
    db.session.commit()
    flash('Verificação do pHmetro excluída com sucesso!', 'success')
    return redirect(request.referrer or url_for('main.phmetro_detalhe', id=eq.id))


@bp.route('/phmetros/<int:id>/qr')
@login_requerido
def phmetros_qr(id):
    eq = db.session.get(EquipamentoPhmetro, id) or abort(404)
    verificar_acesso_unidade(eq.unidade)

    img = _gerar_qr_phmetro_arquivo(eq)

    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)

    return send_file(
        buffer,
        mimetype='image/png',
        download_name=f'ph_{eq.unidade}_{eq.id}.png',
    )


@bp.route('/phmetros/<int:id>/exportar-excel')
@login_requerido
def phmetros_exportar_excel(id):
    eq = db.session.get(EquipamentoPhmetro, id) or abort(404)
    verificar_acesso_unidade(eq.unidade)

    query = VerificacaoPhmetro.query.filter_by(equipamento_id=eq.id)
    mes_param = request.args.get('mes', '').strip()
    if mes_param:
        parsed = parse_mes_ano(mes_param)
        if parsed:
            mes_num, ano_num = parsed
            inicio_sp = SP_TZ.localize(datetime(ano_num, mes_num, 1, 0, 0, 0))
            fim_sp = SP_TZ.localize(
                datetime(ano_num + 1, 1, 1, 0, 0, 0) if mes_num == 12 else datetime(ano_num, mes_num + 1, 1, 0, 0, 0)
            )
            query = query.filter(
                VerificacaoPhmetro.data_hora >= inicio_sp.astimezone(pytz.utc).replace(tzinfo=None),
                VerificacaoPhmetro.data_hora < fim_sp.astimezone(pytz.utc).replace(tzinfo=None),
            )

    verificacoes = query.order_by(VerificacaoPhmetro.data_hora.asc()).all()

    dados_verif = []
    for v in verificacoes:
        dt_sp = v.get_data_hora_sp()
        dados_verif.append({
            'Unidade': eq.unidade,
            'Data': dt_sp.strftime('%d/%m/%Y') if dt_sp else '',
            'Hora': dt_sp.strftime('%H:%M') if dt_sp else '',
            'Padrão': v.padrao.nome if v.padrao else 'Manual',
            'Valor Padrão': v.valor_padrao,
            'Resultado Obtido': v.resultado_obtido,
            'Diferença': v.diferenca,
            'Slop da Curva (%)': v.slop_curva,
            'Status': v.status,
            'Responsável': v.responsavel,
        })

    dados_padroes = []
    for p in eq.padroes:
        dados_padroes.append({
            'Equipamento': eq.identificacao,
            'Modelo': eq.modelo or '',
            'Nº Série': eq.numero_serie or '',
            'Validade Calibração': eq.validade_calibracao.strftime('%d/%m/%Y') if eq.validade_calibracao else '',
            'Padrão': p.nome,
            'Valor Convencional': p.valor_convencional,
            'Lote': p.lote or '',
            'Fabricante': p.fabricante or '',
            'Validade Padrão': p.validade_padrao.strftime('%d/%m/%Y') if p.validade_padrao else '',
        })

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine='xlsxwriter') as writer:
        pd.DataFrame(dados_verif).to_excel(writer, index=False, sheet_name='Verificações')
        pd.DataFrame(dados_padroes).to_excel(writer, index=False, sheet_name='Padrões')

    output.seek(0)
    filename = f'phmetro_{eq.unidade}_{eq.id}.xlsx'
    return send_file(output, download_name=filename, as_attachment=True)



@bp.route('/manual')
def manual():
    return render_template('manual.html')

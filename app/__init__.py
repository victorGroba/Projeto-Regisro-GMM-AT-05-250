import logging
import os
import click
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

db = SQLAlchemy()
migrate = Migrate()
csrf = CSRFProtect()

logger = logging.getLogger(__name__)


def create_app(test_config=None):
    app = Flask(__name__)

    secret_key = os.environ.get('SECRET_KEY')
    if not secret_key:
        secret_key = 'dev-secret-key-troque-em-producao'
        if not (test_config and test_config.get('TESTING')):
            logger.warning(
                'SECRET_KEY não definida no ambiente; usando chave de desenvolvimento. '
                'Configure a variável de ambiente SECRET_KEY em produção!'
            )

    app.config['SECRET_KEY'] = secret_key
    app.config['SQLALCHEMY_DATABASE_URI'] = os.environ.get('DATABASE_URL', 'sqlite:///temperatura.db')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    app.config['SESSION_COOKIE_SECURE'] = os.environ.get('SESSION_COOKIE_SECURE', '0') == '1'

    if test_config:
        app.config.update(test_config)

    # Suporte a HTTPS / domínio real atrás de proxy reverso Nginx
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    db.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)

    from . import routes
    app.register_blueprint(routes.bp)

    @app.context_processor
    def inject_unidade_context():
        from .models import UNIDADES_VALIDAS, UNIDADES_LABELS
        usuario = routes.get_usuario_atual()
        return {
            'unidade_ativa': routes.get_unidade_ativa(),
            'usuario_unidade': usuario.unidade if usuario else None,
            'acesso_global': routes.is_admin_global(),
            'usuario_atual': usuario,
            'unidades_disponiveis': UNIDADES_VALIDAS,
            'unidades_labels': UNIDADES_LABELS,
            'pode_temperatura': usuario.tem_acesso_temperatura if usuario else True,
            'pode_phmetro': usuario.tem_acesso_phmetro if usuario else True,
        }

    @app.cli.command('criar-admin-sp')
    def criar_admin_sp_cmd():
        """Cria ou garante o usuário administrador da unidade SP (Guilherme)."""
        from .models import Usuario
        usuario, criado = garantir_admin_sp()
        status = 'criado' if criado else 'atualizado/verificado'
        click.echo(
            f"Admin SP '{usuario.username}' {status} com sucesso "
            f"(unidade={usuario.unidade}, is_admin={usuario.is_admin}, acesso_global={usuario.acesso_global})."
        )

    return app


def garantir_admin_sp(username='Guilherme', senha=None, unidade='SP'):
    """Garante de forma idempotente a existência do Admin de Unidade de SP."""
    from .models import Usuario

    senha_final = senha or os.environ.get('ADMIN_SP_SENHA', 'Mattos@2026!')
    usuario = Usuario.query.filter_by(username=username).first()
    criado = False

    if usuario is None:
        usuario = Usuario(
            username=username,
            unidade=unidade,
            is_admin=True,
            acesso_global=False,
        )
        usuario.set_senha(senha_final)
        db.session.add(usuario)
        criado = True
    else:
        usuario.unidade = unidade
        usuario.is_admin = True
        usuario.acesso_global = False
        if not usuario.check_senha(senha_final):
            usuario.set_senha(senha_final)

    db.session.commit()
    return usuario, criado

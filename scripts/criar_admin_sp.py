#!/usr/bin/env python3
"""Script idempotente para criar/garantir o usuário Admin de Unidade de SP (Guilherme).

Uso:
    python3 scripts/criar_admin_sp.py
    # ou via CLI do Flask:
    flask --app run criar-admin-sp
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app, garantir_admin_sp


def main():
    app = create_app()
    with app.app_context():
        usuario, criado = garantir_admin_sp(
            username='Guilherme',
            unidade='SP',
        )
        acao = 'criado' if criado else 'atualizado/verificado'
        print(
            f"[OK] Usuário '{usuario.username}' {acao} com sucesso: "
            f"unidade={usuario.unidade}, is_admin={usuario.is_admin}, "
            f"acesso_global={usuario.acesso_global}"
        )


if __name__ == '__main__':
    main()

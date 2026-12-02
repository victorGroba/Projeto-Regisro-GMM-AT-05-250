/* ==========================================================================
   Lab Mattos — Utilitários leves de UI (Cmd+K / Formulários)
   ========================================================================== */

document.addEventListener('DOMContentLoaded', function () {
  // 0. Sidebar retrátil no desktop com persistência em localStorage
  const sidebarToggle = document.getElementById('sidebar-toggle-btn');
  if (sidebarToggle) {
    sidebarToggle.addEventListener('click', function () {
      const collapsed = document.documentElement.classList.toggle('lm-sb-collapsed');
      try {
        localStorage.setItem('lm_sidebar_collapsed', collapsed ? '1' : '0');
      } catch (_) {}
    });
  }

  // 1. Atalho global Cmd+K / Ctrl+K para focar o campo de busca no header
  const globalSearch = document.getElementById('global-search-input');
  if (globalSearch) {
    document.addEventListener('keydown', function (e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        globalSearch.focus();
        globalSearch.select();
      }
    });
  }

  // 2. Toggle do campo "Observação personalizada" em verificar_temperatura.html
  const obsSelect = document.getElementById('observacao-select');
  const obsCustomGroup = document.getElementById('observacao-custom');

  if (obsSelect && obsCustomGroup) {
    const syncObsCustom = () => {
      const show = obsSelect.value === 'I';
      obsCustomGroup.style.display = show ? 'block' : 'none';
      const input = obsCustomGroup.querySelector('input, textarea');
      if (input) {
        input.required = show;
      }
    };
    obsSelect.addEventListener('change', syncObsCustom);
    syncObsCustom();
  }

  // 3. Toggle visual do campo "Unidade" quando "Admin Global" está marcado (cadastrar_usuario.html)
  const globalCheck = document.getElementById('acesso-global-check');
  const adminCheck = document.getElementById('is-admin-check');
  const unidadeGroup = document.getElementById('usuario-unidade-group');

  if (globalCheck && unidadeGroup) {
    const syncGlobal = () => {
      const isGlobal = globalCheck.checked;
      unidadeGroup.style.opacity = isGlobal ? '0.55' : '1';
      if (isGlobal && adminCheck) {
        adminCheck.checked = true;
      }
    };
    globalCheck.addEventListener('change', syncGlobal);
    syncGlobal();
  }

  // 4. Normalização de vírgula -> ponto em campos numéricos de temperatura (teclados PT-BR mobile)
  document.querySelectorAll('input[data-decimal="true"]').forEach(function (input) {
    input.addEventListener('input', function () {
      if (this.value.includes(',')) {
        this.value = this.value.replace(',', '.');
      }
    });
  });
});

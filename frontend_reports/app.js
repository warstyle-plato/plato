(() => {
  'use strict';
  const section = document.querySelector('meta[name="developaid-reports-page"]')?.content;
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const inApp = section === 'home' || standalone || new URLSearchParams(location.search).get('app') === 'reports'
    || (location.pathname === '/cabinet/login' && ['sales', 'market'].includes(section));
  if (inApp) {
    document.documentElement.classList.add('reports-mode');
    document.querySelector('.reports-nav')?.removeAttribute('hidden');
    const brand = document.querySelector('.management-brand');
    if (brand) brand.href = '/reports/';
    const appPaths = new Set(Array.from(document.querySelectorAll('.reports-nav a'),
      (link) => new URL(link.href).pathname));
    // Keep existing report-to-GPR links and their hashes inside browser app mode.
    document.addEventListener('click', (event) => {
      const link = event.target.closest?.('a[href]');
      if (!link || link.hasAttribute('download')) return;
      let url;
      try { url = new URL(link.getAttribute('href'), location.href); }
      catch (_) { return; }
      if (url.origin === location.origin && appPaths.has(url.pathname) && url.pathname !== '/reports/') {
        url.searchParams.set('app', 'reports');
        link.href = url.href;
      }
    });
    const form = document.querySelector('form[action="/cabinet/login"]');
    const target = document.querySelector('.reports-nav [aria-current="page"]')?.getAttribute('href');
    if (form && target) {
      const next = document.createElement('input');
      next.type = 'hidden';
      next.name = 'next';
      next.value = target;
      form.append(next);
    }
  } else {
    const header = document.querySelector('.management-page-header');
    if (header) {
      const link = document.createElement('a');
      link.href = '/reports/';
      link.className = 'management-back reports-open-app';
      link.textContent = 'Приложение с отчётами';
      header.append(link);
    }
  }

  function connection() {
    const online = navigator.onLine;
    const indicator = document.getElementById('reportsConnection');
    if (indicator) {
      indicator.classList.toggle('is-offline', !online);
      indicator.replaceChildren(Object.assign(document.createElement('span'), {ariaHidden: 'true'}),
        document.createTextNode(online ? 'Есть подключение' : 'Нет подключения'));
    }
    const notice = document.querySelector('.reports-offline');
    if (notice) notice.hidden = online || !inApp;
  }
  window.addEventListener('online', connection);
  window.addEventListener('offline', connection);
  connection();

  const button = document.getElementById('reportsInstall');
  const dialog = document.getElementById('reportsInstallDialog');
  let installPrompt;
  if (button && standalone) button.hidden = true;
  window.addEventListener('beforeinstallprompt', (event) => {
    event.preventDefault();
    installPrompt = event;
  });
  window.addEventListener('appinstalled', () => {
    installPrompt = undefined;
    if (button) button.hidden = true;
    if (dialog?.open) dialog.close();
  });
  button?.addEventListener('click', async () => {
    if (installPrompt) {
      const prompt = installPrompt;
      installPrompt = undefined;
      try {
        await prompt.prompt();
        const choice = await prompt.userChoice;
        if (choice.outcome === 'accepted') button.hidden = true;
      } catch (_) {
        showInstructions();
      }
    } else showInstructions();
  });
  function showInstructions() {
    if (!dialog) return;
    const apple = /iPhone|iPad|iPod/.test(navigator.userAgent)
      || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const steps = apple
      ? ['Откройте эту страницу в Safari.', 'Нажмите «Поделиться» (квадрат со стрелкой вверх).',
        'Выберите «На экран Домой» и нажмите «Добавить».']
      : ['Откройте эту страницу в Chrome или Edge.',
        'В меню браузера выберите «Установить приложение» или «Добавить на главный экран».',
        'Подтвердите установку. Название пункта зависит от браузера.'];
    const list = document.createElement('ol');
    for (const step of steps) {
      const item = document.createElement('li');
      item.textContent = step;
      list.append(item);
    }
    document.getElementById('reportsInstallInstructions').replaceChildren(list);
    dialog.showModal();
  }
  document.getElementById('reportsInstallClose')?.addEventListener('click', () => dialog.close());
  dialog?.addEventListener('click', (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right
      || event.clientY < rect.top || event.clientY > rect.bottom) dialog.close();
  });

  // No credentials, report bodies or project names are read or stored here.
  if (inApp && 'serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('/reports/sw.js', {scope: '/', updateViaCache: 'none'})
      .then((registration) => registration.update().catch(() => {}))
      .catch(() => {
        const notice = document.createElement('p');
        notice.className = 'reports-worker-error';
        notice.setAttribute('role', 'status');
        notice.textContent = 'Не удалось подготовить установку приложения. Отчёты доступны в браузере; попробуйте обновить страницу.';
        document.querySelector('.reports-intro')?.append(notice);
      });
  }
})();

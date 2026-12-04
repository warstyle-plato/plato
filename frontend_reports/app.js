(() => {
  'use strict';
  const section = document.querySelector('meta[name="developaid-reports-page"]')?.content;
  const budgetView = section === 'budget';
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

  if (budgetView) {
    document.documentElement.classList.add('reports-budget');
    document.title = 'DevelopAid · Бюджет: план и факт';
    const title = document.querySelector('.management-title');
    if (title) title.textContent = 'Бюджет: план и факт';
    const note = document.querySelector('.management-sub');
    if (note) note.textContent = 'План по БДДС, фактические оплаты по РСС и отклонения по статьям и месяцам.';
    for (const link of document.querySelectorAll('.reports-nav a')) {
      if (link.dataset.reportsSection === 'budget') link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    const dateLabel = document.getElementById('cut')?.closest('.field')?.querySelector('label');
    if (dateLabel) dateLabel.textContent = 'Дата бюджета';
    const period = document.getElementById('reportKind')?.closest('.field');
    if (period) period.hidden = true;
    const box = document.getElementById('reportBox');
    const focusBudget = () => {
      if (!box?.querySelector('#block-budget')) return;
      let inside = false;
      // These are the existing renderer's explicit section ids. Keep its actual
      // nodes, money, sources and missing-data notes; no second budget calculation.
      for (const child of box.children) {
        const heading = child.matches('h2.block') ? child : child.querySelector('h2.block');
        if (heading) inside = heading.id === 'block-budget';
        child.hidden = !inside;
      }
      // On phones, the same source cells become labelled rows so plan and
      // paid amounts are visible together, without horizontal scrolling.
      for (const table of box.querySelectorAll('table.articles')) {
        const headers = Array.from(table.querySelectorAll('th'), (cell) => cell.textContent.trim());
        table.querySelector('th')?.parentElement.classList.add('reports-articles-head');
        for (const row of table.rows) {
          for (let i = 0; i < row.cells.length; i++) {
            if (row.cells[i].tagName === 'TD') row.cells[i].dataset.label = headers[i] || '';
          }
        }
      }
    };
    if (box) {
      focusBudget();
      new MutationObserver(focusBudget).observe(box, {childList: true});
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

  // The app never persists credentials, report bodies or project names.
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

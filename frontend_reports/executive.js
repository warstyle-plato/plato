/* One viewer session and one in-memory snapshot. No report or credential storage. */
(() => {
  'use strict';
  const sections = new Map([
    ['report', ['Сводка руководству', 'Главное о проекте и вопросы, требующие внимания.']],
    ['gpr', ['График производства работ', 'Сроки, ход строительства и отклонения от плана.']],
    ['budget', ['Бюджет: план и факт', 'План, фактические оплаты и история по месяцам.']],
    ['sales', ['Отчёт о продажах', 'Результаты продаж и динамика проекта.']],
    ['market', ['Отчёт о рынке', 'Окружение проекта, цены и темп продаж.']],
  ]);
  const $ = (id) => document.getElementById(id);
  const content = (key) => $(key === 'budget' ? 'reportBox' : 'reportsContent-' + key);
  let section = readSection();
  let authenticated = false;
  let bundle = null;
  let epoch = 0;
  let activeRequest;
  let expiryTimer;
  let requestedContext;

  function readSection() {
    const key = new URLSearchParams(location.search).get('section');
    return sections.has(key) ? key : 'report';
  }
  function selectSection(key, {history = false, scroll = false} = {}) {
    if (!sections.has(key)) return;
    section = key;
    window.closeReportsBudgetDetail?.();
    document.documentElement.classList.toggle('reports-budget', key === 'budget');
    $('reportsSectionTitle').textContent = sections.get(key)[0];
    $('reportsSectionDescription').textContent = sections.get(key)[1];
    $('reportsSectionNumber').textContent = String(Array.from(sections.keys()).indexOf(key) + 1).padStart(2, '0') + ' / 05';
    document.title = 'DevelopAid · ' + sections.get(key)[0];
    for (const id of sections.keys()) $('reportsPanel-' + id).hidden = id !== key;
    for (const link of $('reportsNavigation').querySelectorAll('a')) {
      if (link.dataset.section === key) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    if (history) window.history.pushState(null, '', '/reports/?section=' + key);
    if (scroll) window.scrollTo({top: 0, behavior: 'instant'});
  }
  function invalidate() {
    epoch += 1;
    activeRequest?.abort();
    activeRequest = undefined;
    return epoch;
  }
  function clearResults() {
    bundle = null;
    window.closeReportsBudgetDetail?.();
    const search = $('reportBox').querySelector('.budget-filters input');
    if (search) { search.value = ''; search.dispatchEvent(new Event('input', {bubbles: true})); }
    $('reportBox').querySelector('.budget-filters button[aria-pressed="true"]')?.click();
    $('reportsPanel-budget').querySelector('#budget-section-overview')?.click();
    window.hideReportsBudgetNavigation?.();
    for (const key of sections.keys()) content(key).replaceChildren();
    for (const key of sections.keys()) delete content(key).dataset.state;
    $('reportsFreshness').textContent = '';
    $('reportsResults').hidden = true;
    $('reportsLoading').hidden = true;
    $('reportsFailure').hidden = true;
    $('reportsLoadingMessage').textContent = '';
    $('reportsFailureMessage').textContent = '';
  }
  function loginBusy(busy) {
    $('reportsLoginLabel').textContent = busy ? 'Открываем…' : 'Открыть отчёты';
    $('reportsLoginArrow').hidden = busy;
  }
  function showLogin(message = '', configured = true) {
    invalidate();
    clearTimeout(expiryTimer);
    authenticated = false;
    requestedContext = undefined;
    clearResults();
    $('reportsProject').replaceChildren();
    $('reportsDate').value = '';
    $('reportsPeriod').value = 'week';
    $('reportsContextMessage').textContent = '';
    $('reportsPassword').value = '';
    $('reportsBoot').hidden = true;
    $('reportsWorkspace').hidden = true;
    $('reportsNavigation').hidden = true;
    $('reportsLogout').hidden = true;
    $('reportsLogin').hidden = false;
    $('reportsLoginMessage').textContent = message;
    $('reportsPassword').disabled = !configured;
    $('reportsLoginSubmit').disabled = !configured;
    loginBusy(false);
    document.documentElement.classList.remove('reports-budget');
    document.title = 'DevelopAid · Отчёты';
    window.scrollTo({top: 0, behavior: 'instant'});
  }
  async function api(path, {body, signal} = {}) {
    const response = await fetch('/reports/api/' + path, {
      method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin', cache: 'no-store', signal,
      headers: body === undefined ? {Accept: 'application/json'} : {'Content-Type': 'application/json', Accept: 'application/json'},
      ...(body === undefined ? {} : {body: JSON.stringify(body)}),
    });
    const data = response.status === 204 ? {} : await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(typeof data.detail === 'string' ? data.detail : 'Сервер не смог выполнить запрос. Попробуйте ещё раз.');
      error.status = response.status;
      error.code = data.code;
      throw error;
    }
    return data;
  }
  function waitForResult(signal) {
    return new Promise((resolve, reject) => {
      const stop = () => { clearTimeout(timer); reject(new DOMException('Aborted', 'AbortError')); };
      const timer = setTimeout(() => { signal.removeEventListener('abort', stop); resolve(); }, 1200);
      signal.addEventListener('abort', stop, {once: true});
      if (signal.aborted) stop();
    });
  }
  function errorMessage(error) {
    return error instanceof TypeError ? 'Нет связи с сервером. Проверьте подключение и повторите загрузку.' : error.message;
  }
  function expired() { showLogin('Срок доступа истёк. Введите пароль ещё раз.'); }
  function startExpiry(expiresAt) {
    clearTimeout(expiryTimer);
    if (!Number.isFinite(expiresAt)) return;
    const milliseconds = expiresAt < 1e12 ? expiresAt * 1000 : expiresAt;
    expiryTimer = setTimeout(expired, Math.max(0, Math.min(milliseconds - Date.now(), 2147483647)));
  }
  function adoptSession(data) {
    if (!data.authenticated || !/^\d{4}-\d{2}-\d{2}$/.test(data.today) || !Array.isArray(data.projects)) {
      throw new Error('Сервер вернул неполные параметры доступа. Обновите страницу.');
    }
    authenticated = true;
    $('reportsProject').replaceChildren();
    for (const item of data.projects) {
      if (!item || typeof item.project !== 'string' || !item.project) continue;
      const option = document.createElement('option');
      option.value = item.project;
      option.textContent = item.project;
      $('reportsProject').append(option);
    }
    $('reportsDate').value = data.today;
    $('reportsPeriod').value = 'week';
    $('reportsBoot').hidden = true;
    $('reportsLogin').hidden = true;
    $('reportsLoginMessage').textContent = '';
    $('reportsWorkspace').hidden = false;
    $('reportsNavigation').hidden = false;
    $('reportsLogout').hidden = false;
    startExpiry(data.expires_at);
    selectSection(section);
    if (!$('reportsProject').options.length) {
      $('reportsContextMessage').textContent = 'Пока нет доступных проектов для просмотра.';
      $('reportsRefresh').disabled = true;
      return;
    }
    $('reportsRefresh').disabled = false;
    loadCurrent();
  }
  async function checkSession() {
    const current = invalidate();
    const controller = new AbortController();
    activeRequest = controller;
    try {
      const data = await api('session', {signal: controller.signal});
      if (current !== epoch) return;
      adoptSession(data);
    } catch (error) {
      if (current !== epoch || error.name === 'AbortError') return;
      if (error.code === 'not_configured') showLogin(error.message, false);
      else if (error.status === 401) showLogin();
      else showLogin(errorMessage(error));
    }
  }
  $('reportsLoginForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    if (!$('reportsLoginForm').reportValidity()) return;
    const password = $('reportsPassword').value;
    const current = invalidate();
    const controller = new AbortController();
    activeRequest = controller;
    $('reportsLoginSubmit').disabled = true;
    loginBusy(true);
    $('reportsLoginMessage').textContent = '';
    try {
      const request = api('login', {body: {password}, signal: controller.signal});
      $('reportsPassword').value = '';
      await request;
      if (current !== epoch) return;
      const data = await api('session', {signal: controller.signal});
      if (current !== epoch) return;
      adoptSession(data);
    } catch (error) {
      if (current !== epoch || error.name === 'AbortError') return;
      showLogin(errorMessage(error), error.code !== 'not_configured');
      if (error.code !== 'not_configured') $('reportsPassword').focus();
    } finally {
      if (current === epoch) {
        $('reportsPassword').value = '';
        $('reportsLoginSubmit').disabled = false;
        loginBusy(false);
      }
    }
  });
  $('reportsLogout').addEventListener('click', async () => {
    showLogin('Вы вышли из просмотра отчётов.');
    const current = epoch;
    // Hide private results before waiting for the server to close the cookie session.
    $('reportsLoginSubmit').disabled = true;
    try { await api('logout', {body: {}}); }
    catch (error) {
      if (current !== epoch) return;
      if (error.code === 'not_configured') showLogin(error.message, false);
      else $('reportsLoginMessage').textContent = 'Отчёты закрыты на этом экране. Не удалось завершить сеанс на сервере: ' + errorMessage(error);
    }
    finally { if (current === epoch) $('reportsLoginSubmit').disabled = false; }
  });
  function renderBundle(data) {
    bundle = data;
    for (const key of sections.keys()) {
      const item = bundle.sections?.[key];
      const node = content(key);
      if (item && typeof item.html === 'string' && item.html.trim()) {
        // The same-origin endpoint owns sanitisation and read-only source rendering.
        node.innerHTML = item.html;
      } else {
        const empty = document.createElement('div');
        empty.className = 'executive-empty';
        const title = document.createElement('h2');
        title.textContent = 'Раздел пока недоступен';
        const message = document.createElement('p');
        message.textContent = typeof item?.reason === 'string' && item.reason ? item.reason : 'В этой сборке нет готового результата для раздела.';
        empty.append(title, message);
        node.append(empty);
      }
      node.dataset.state = item?.state || 'missing';
    }
    for (const table of $('reportBox').querySelectorAll('table.articles')) window.setupReportsBudgetTable?.(table);
    window.setupReportsBudgetDashboard?.($('reportBox'));
    const built = typeof data.built_at === 'number' ? new Date(data.built_at < 1e12 ? data.built_at * 1000 : data.built_at) : new Date(data.built_at);
    $('reportsFreshness').textContent = Number.isFinite(built.getTime()) ? 'Собрано ' + new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Moscow'}).format(built) + ' · Москва' : 'Результаты загружены';
    $('reportsLoading').hidden = true;
    $('reportsResults').hidden = false;
    selectSection(section);
  }
  async function loadCurrent(force = true) {
    if (!authenticated) return;
    const project = $('reportsProject').value;
    const date = $('reportsDate').value;
    const period = $('reportsPeriod').value;
    const context = JSON.stringify([project, date, period]);
    if (!force && requestedContext === context) return;
    requestedContext = context;
    const current = invalidate();
    clearResults();
    $('reportsContextMessage').textContent = '';
    if (!project || !/^\d{4}-\d{2}-\d{2}$/.test(date) || !['week', 'month'].includes(period)) {
      $('reportsContextMessage').textContent = 'Выберите проект, дату и период сводки.';
      return;
    }
    const controller = new AbortController();
    activeRequest = controller;
    $('reportsLoading').hidden = false;
    $('reportsLoadingMessage').textContent = 'Загружаем сводку, ГПР, бюджет, продажи и рынок.';
    $('reportsResults').setAttribute('aria-busy', 'true');
    try {
      let data = await api('snapshot', {body: {project, date, period}, signal: controller.signal});
      if (current !== epoch) return;
      const ticket = data.ticket;
      if (typeof ticket !== 'string' || !ticket) throw new Error('Сервер не подтвердил сборку отчётов. Повторите загрузку.');
      while (data.pending) {
        if (typeof data.detail === 'string' && data.detail) $('reportsLoadingMessage').textContent = data.detail;
        await waitForResult(controller.signal);
        data = await api('result', {body: {ticket}, signal: controller.signal});
        if (current !== epoch) return;
      }
      if (data.ticket !== ticket || data.project !== project || data.date !== date || data.period !== period || !data.sections) {
        throw new Error('Сборка не соответствует выбранному проекту и дате. Повторите загрузку.');
      }
      renderBundle(data);
    } catch (error) {
      if (current !== epoch || error.name === 'AbortError') return;
      if (error.status === 401 || error.code === 'not_configured') { showLogin(error.message, error.code !== 'not_configured'); return; }
      clearResults();
      $('reportsFailureMessage').textContent = errorMessage(error);
      $('reportsFailure').hidden = false;
    } finally {
      if (current === epoch) $('reportsResults').removeAttribute('aria-busy');
    }
  }
  $('reportsContext').addEventListener('submit', (event) => event.preventDefault());
  for (const id of ['reportsProject', 'reportsDate', 'reportsPeriod']) $(id).addEventListener('change', () => loadCurrent(false));
  $('reportsRefresh').addEventListener('click', loadCurrent);
  $('reportsRetry').addEventListener('click', loadCurrent);
  $('reportsNavigation').addEventListener('click', (event) => {
    const link = event.target.closest('a[data-section]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (section !== link.dataset.section) selectSection(link.dataset.section, {history: true, scroll: true});
  });
  $('reportsHome').addEventListener('click', (event) => { if (authenticated) { event.preventDefault(); selectSection('report', {history: true, scroll: true}); } });
  $('reportsResults').addEventListener('click', (event) => {
    const link = event.target.closest('a[href]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const url = new URL(link.href, location.href);
    const key = url.searchParams.get('section');
    if (url.origin === location.origin && url.pathname === '/reports/' && sections.has(key)) {
      event.preventDefault();
      selectSection(key, {history: true, scroll: true});
      if (url.hash) document.getElementById(url.hash.slice(1))?.scrollIntoView();
    }
  });
  window.addEventListener('popstate', () => selectSection(readSection(), {scroll: true}));
  window.addEventListener('pageshow', (event) => { if (event.persisted) { showLogin(); $('reportsBoot').hidden = false; $('reportsLogin').hidden = true; checkSession(); } });
  window.history.replaceState(null, '', '/reports/?section=' + section);
  selectSection(section);

  function connection() {
    const online = navigator.onLine;
    $('reportsConnection').classList.toggle('is-offline', !online);
    $('reportsConnection').replaceChildren(Object.assign(document.createElement('span'), {ariaHidden: 'true'}), document.createTextNode(online ? 'Есть подключение' : 'Нет подключения'));
    $('reportsOffline').hidden = online;
  }
  window.addEventListener('online', connection);
  window.addEventListener('offline', connection);
  connection();
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
  const install = $('reportsInstall');
  const dialog = $('reportsInstallDialog');
  let installPrompt;
  if (standalone) install.hidden = true;
  window.addEventListener('beforeinstallprompt', (event) => { event.preventDefault(); installPrompt = event; });
  window.addEventListener('appinstalled', () => { installPrompt = undefined; install.hidden = true; if (dialog.open) dialog.close(); });
  function showInstructions() {
    const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
    const steps = apple ? ['Откройте эту страницу в Safari.', 'Нажмите «Поделиться» (квадрат со стрелкой вверх).', 'Выберите «На экран Домой» и нажмите «Добавить».'] : ['Откройте эту страницу в Chrome или Edge.', 'В меню браузера выберите «Установить приложение» или «Добавить на главный экран».', 'Подтвердите установку. Название пункта зависит от браузера.'];
    const list = document.createElement('ol');
    for (const step of steps) { const item = document.createElement('li'); item.textContent = step; list.append(item); }
    $('reportsInstallInstructions').replaceChildren(list);
    dialog.showModal();
  }
  install.addEventListener('click', async () => {
    if (!installPrompt) { showInstructions(); return; }
    const prompt = installPrompt;
    installPrompt = undefined;
    try { await prompt.prompt(); if ((await prompt.userChoice).outcome === 'accepted') install.hidden = true; }
    catch (_) { showInstructions(); }
  });
  $('reportsInstallClose').addEventListener('click', () => dialog.close());
  dialog.addEventListener('click', (event) => {
    if (event.target !== dialog) return;
    const box = dialog.getBoundingClientRect();
    if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
  });
  if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('/reports/sw.js', {scope: '/', updateViaCache: 'none'})
      .then((registration) => registration.update().catch(() => {}))
      .catch(() => { const notice = document.createElement('p'); notice.className = 'executive-worker-error'; notice.setAttribute('role', 'status'); notice.textContent = 'Не удалось подготовить установку приложения. Отчёты доступны в браузере; попробуйте обновить страницу.'; document.querySelector('.executive-footer').before(notice); });
  }
  checkSession();
})();

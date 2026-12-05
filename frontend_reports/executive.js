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
  let financeView = readFinanceView(section);
  let authenticated = false;
  let bundle = null;
  let epoch = 0;
  let activeRequest;
  let expiryTimer;
  let requestedContext;
  let financeRequest;
  let financeRequestEpoch = 0;
  let financeBlobUrl;
  let financeRevokeTimer;
  let commentaryRequest;
  let commentaryEpoch = 0;
  let commentaryResult;
  let commentarySnapshotTicket;
  const commentarySources = new Map([
    ['report', ['Сводка', '/reports/?section=report#reportsPanel-report']],
    ['gpr', ['ГПР', '/reports/?section=gpr#reportsPanel-gpr']],
    ['budget', ['Бюджет', '/reports/?section=budget#reportsPanel-budget']],
    ['sales', ['Продажи', '/reports/?section=sales#reportsPanel-sales']],
    ['market', ['Рынок', '/reports/?section=market#reportsPanel-market']],
    ['finance', ['Финмодель', '/reports/?section=budget&detail=finance#reportsFinanceModel']],
  ]);

  function readSection() {
    const key = new URLSearchParams(location.search).get('section');
    return sections.has(key) ? key : 'report';
  }
  function readFinanceView(key) {
    return key === 'budget' && new URLSearchParams(location.search).get('detail') === 'finance';
  }
  function selectSection(key, {finance = false, history = false, scroll = false, focus = false} = {}) {
    if (!sections.has(key)) return;
    section = key;
    financeView = key === 'budget' && finance;
    window.closeReportsBudgetDetail?.();
    document.documentElement.classList.toggle('reports-budget', key === 'budget');
    $('reportsSectionTitle').textContent = financeView ? 'Утверждённая финмодель' : sections.get(key)[0];
    $('reportsSectionDescription').textContent = financeView ? 'Короткий свод утверждённой модели и её исходный файл.' : sections.get(key)[1];
    $('reportsSectionNumber').textContent = String(Array.from(sections.keys()).indexOf(key) + 1).padStart(2, '0') + ' / 05';
    document.title = 'DevelopAid · ' + $('reportsSectionTitle').textContent;
    for (const id of sections.keys()) $('reportsPanel-' + id).hidden = id !== key;
    $('reportsBudgetContent').hidden = financeView;
    $('reportsFinanceModel').hidden = !financeView;
    for (const link of $('reportsNavigation').querySelectorAll('a')) {
      if (link.dataset.section === key) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    if (history) window.history.pushState(null, '', '/reports/?section=' + key + (financeView ? '&detail=finance' : ''));
    if (scroll) window.scrollTo({top: 0, behavior: 'instant'});
    if (focus) {
      const target = financeView ? $('reportsSectionTitle')
        : $('reportBox').querySelector('[data-executive-finance-open]') || $('reportsFinanceOpen');
      target.focus({preventScroll: financeView});
    }
  }
  function cancelFinanceDownload() {
    financeRequestEpoch += 1;
    financeRequest?.abort();
    financeRequest = undefined;
    clearTimeout(financeRevokeTimer);
    if (financeBlobUrl) URL.revokeObjectURL(financeBlobUrl);
    financeBlobUrl = undefined;
    $('reportsFinanceDownload').disabled = false;
    $('reportsFinanceDownloadLabel').textContent = 'Открыть файл Excel';
  }
  function cancelCommentary() {
    commentaryEpoch += 1;
    commentaryRequest?.abort();
    commentaryRequest = undefined;
  }
  function clearCommentary() {
    cancelCommentary();
    commentaryResult = undefined;
    commentarySnapshotTicket = undefined;
    $('reportsCommentary').hidden = true;
    $('reportsCommentary').removeAttribute('aria-busy');
    $('reportsCommentaryItems').replaceChildren();
    $('reportsCommentaryItems').hidden = true;
    $('reportsCommentaryMessage').textContent = '';
    $('reportsCommentaryAnnouncement').textContent = '';
    $('reportsCommentaryMeta').textContent = '';
    $('reportsCommentaryStatus').hidden = false;
    $('reportsCommentaryStatus').classList.remove('is-error');
    $('reportsCommentarySpinner').hidden = true;
    $('reportsCommentaryRetry').hidden = true;
    $('reportsCommentaryButton').hidden = true;
    $('reportsCommentaryButton').disabled = true;
    $('reportsCommentaryButton').removeAttribute('aria-busy');
    $('reportsCommentaryButtonLabel').textContent = 'Комментарий Платона';
  }
  function invalidate() {
    epoch += 1;
    activeRequest?.abort();
    activeRequest = undefined;
    cancelFinanceDownload();
    cancelCommentary();
    return epoch;
  }
  function clearResults() {
    cancelFinanceDownload();
    clearCommentary();
    bundle = null;
    window.closeReportsBudgetDetail?.();
    const search = $('reportBox').querySelector('.budget-filters input');
    if (search) { search.value = ''; search.dispatchEvent(new Event('input', {bubbles: true})); }
    $('reportBox').querySelector('.budget-filters button[aria-pressed="true"]')?.click();
    window.hideReportsBudgetNavigation?.();
    for (const key of sections.keys()) content(key).replaceChildren();
    for (const key of sections.keys()) delete content(key).dataset.state;
    $('reportsFinanceContent').replaceChildren();
    delete $('reportsFinanceContent').dataset.state;
    $('reportsFinanceSource').replaceChildren();
    $('reportsFinanceSource').hidden = true;
    $('reportsFinanceMessage').textContent = '';
    $('reportsFinanceMessage').classList.remove('is-error');
    $('reportsFinanceDownload').hidden = true;
    $('reportsFinanceOpen').hidden = true;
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
  async function api(path, {body, signal, raw = false} = {}) {
    const response = await fetch('/reports/api/' + path, {
      method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin', cache: 'no-store', signal,
      headers: body === undefined ? {Accept: 'application/json'} : {'Content-Type': 'application/json', Accept: raw ? 'application/octet-stream' : 'application/json'},
      ...(body === undefined ? {} : {body: JSON.stringify(body)}),
    });
    if (response.ok && raw) return response;
    const data = response.status === 204 ? {} : await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(typeof data.detail === 'string' ? data.detail : 'Сервер не смог выполнить запрос. Попробуйте ещё раз.');
      error.status = response.status;
      error.code = data.code;
      throw error;
    }
    return data;
  }
  function renderCommentary(model) {
    const list = $('reportsCommentaryItems');
    list.replaceChildren();
    for (const [index, item] of model.items.entries()) {
      const row = document.createElement('li');
      row.className = 'executive-commentary-item';
      if (item.priority === 'attention') row.classList.add('is-attention');
      const number = document.createElement('span');
      number.className = 'executive-commentary-number';
      number.textContent = String(index + 1).padStart(2, '0');
      number.setAttribute('aria-hidden', 'true');
      const body = document.createElement('div');
      if (item.priority === 'attention') {
        const priority = document.createElement('p');
        priority.className = 'executive-commentary-priority';
        priority.textContent = 'Требует внимания';
        body.append(priority);
      }
      const title = document.createElement('h3'); title.textContent = item.title;
      const observation = document.createElement('p'); observation.textContent = item.observation;
      const action = document.createElement('p');
      action.className = 'executive-commentary-action';
      const label = document.createElement('span'); label.textContent = 'Что сделать';
      action.append(label, document.createTextNode(item.action));
      body.append(title, observation, action);
      const links = document.createElement('div');
      links.className = 'executive-commentary-sources';
      const included = new Set();
      for (const source of item.sources) {
        if (!source || !commentarySources.has(source.id) || included.has(source.id)) continue;
        included.add(source.id);
        const [text, href] = commentarySources.get(source.id);
        const link = document.createElement('a');
        link.textContent = text;
        link.href = href;
        links.append(link);
      }
      if (links.children.length) body.append(links);
      row.append(number, body);
      list.append(row);
    }
    $('reportsCommentaryMeta').textContent = 'По ключевым показателям · срез ' + sourceDate(bundle.date)
      + ' · разбор от ' + sourceDate(model.built_at, true) + ' · Москва';
    $('reportsCommentaryStatus').hidden = true;
    $('reportsCommentaryRetry').hidden = true;
    $('reportsCommentaryItems').hidden = false;
    $('reportsCommentary').hidden = false;
    $('reportsCommentaryAnnouncement').textContent = 'Комментарий Платона готов.';
  }
  async function requestCommentary() {
    if (!authenticated || !bundle) return;
    if (commentaryResult && commentarySnapshotTicket === bundle.ticket) {
      $('reportsCommentary').scrollIntoView({block: 'start'});
      $('reportsCommentaryTitle').focus({preventScroll: true});
      return;
    }
    if (commentaryRequest) return;
    cancelCommentary();
    const current = epoch;
    const currentBundle = bundle;
    const currentCommentary = commentaryEpoch;
    const controller = new AbortController();
    commentaryRequest = controller;
    const isCurrent = () => authenticated && current === epoch && currentCommentary === commentaryEpoch
      && bundle === currentBundle && bundle?.ticket === currentBundle.ticket;
    $('reportsCommentary').hidden = false;
    $('reportsCommentaryAnnouncement').textContent = '';
    $('reportsCommentary').setAttribute('aria-busy', 'true');
    $('reportsCommentaryItems').replaceChildren();
    $('reportsCommentaryItems').hidden = true;
    $('reportsCommentaryMeta').textContent = 'По сводке и ключевым показателям проекта';
    $('reportsCommentaryStatus').hidden = false;
    $('reportsCommentaryStatus').classList.remove('is-error');
    $('reportsCommentarySpinner').hidden = false;
    $('reportsCommentaryMessage').textContent = 'Платон комментирует готовые показатели. Отчётами можно пользоваться, пока он работает.';
    $('reportsCommentaryRetry').hidden = true;
    $('reportsCommentaryButton').disabled = true;
    $('reportsCommentaryButton').setAttribute('aria-busy', 'true');
    $('reportsCommentaryButtonLabel').textContent = 'Платон разбирает…';
    try {
      let data = await api('commentary', {body: {ticket: currentBundle.ticket}, signal: controller.signal});
      if (!isCurrent()) return;
      const ticket = data.ticket;
      const boundToSnapshot = (required = true) => data.ticket === ticket
        && (data.snapshot_ticket === currentBundle.ticket || (!required && data.snapshot_ticket === undefined));
      if (typeof ticket !== 'string' || !ticket || !boundToSnapshot()) throw new Error('Сервер не подтвердил разбор выбранного снимка. Повторите разбор.');
      while (data.pending) {
        await waitForResult(controller.signal);
        data = await api('commentary/result', {body: {ticket}, signal: controller.signal});
        if (!isCurrent()) return;
        if (!boundToSnapshot(data.pending !== true)) throw new Error('Разбор не соответствует текущим результатам. Повторите разбор.');
      }
      const model = data.commentary;
      if (data.pending !== false || !boundToSnapshot() || data.project !== currentBundle.project || data.date !== currentBundle.date
        || data.period !== currentBundle.period || model?.state !== 'ok' || typeof model.built_at !== 'string'
        || !Number.isFinite(new Date(model.built_at).getTime()) || !Array.isArray(model.items)
        || model.items.length < 1 || model.items.length > 5 || model.items.some((item) => !item
          || !['title', 'observation', 'action'].every((field) => typeof item[field] === 'string' && item[field].trim())
          || !['normal', 'attention'].includes(item.priority) || !Array.isArray(item.sources))) {
        throw new Error('Сервер вернул неполный разбор. Повторите попытку.');
      }
      commentaryResult = model;
      commentarySnapshotTicket = currentBundle.ticket;
      renderCommentary(model);
    } catch (error) {
      if (!isCurrent() || error.name === 'AbortError') return;
      if (error.status === 401 || error.code === 'not_configured') { showLogin(error.message, error.code !== 'not_configured'); return; }
      commentaryResult = undefined;
      commentarySnapshotTicket = undefined;
      $('reportsCommentaryStatus').classList.add('is-error');
      $('reportsCommentaryMessage').textContent = errorMessage(error);
      $('reportsCommentaryRetry').hidden = false;
    } finally {
      if (isCurrent()) {
        commentaryRequest = undefined;
        $('reportsCommentarySpinner').hidden = true;
        $('reportsCommentary').removeAttribute('aria-busy');
        $('reportsCommentaryButton').disabled = false;
        $('reportsCommentaryButton').removeAttribute('aria-busy');
        $('reportsCommentaryButtonLabel').textContent = 'Комментарий Платона';
      }
    }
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
    selectSection(section, {finance: financeView});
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
  function sourceDate(value, withTime = false) {
    if (typeof value !== 'string' && typeof value !== 'number') return '';
    if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) return value.split('-').reverse().join('.');
    const date = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
    if (!Number.isFinite(date.getTime())) return String(value);
    return new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'long', year: 'numeric',
      ...(withTime ? {hour: '2-digit', minute: '2-digit'} : {}), timeZone: 'Europe/Moscow'}).format(date);
  }
  function renderFinanceModel(model) {
    const node = $('reportsFinanceContent');
    if (typeof model?.html === 'string' && model.html.trim()) node.innerHTML = model.html;
    else {
      const empty = document.createElement('div');
      empty.className = 'executive-empty';
      const title = document.createElement('h2');
      title.textContent = 'Финмодель пока недоступна';
      const message = document.createElement('p');
      message.textContent = 'В этой сборке нет готового свода утверждённой финмодели.';
      empty.append(title, message);
      node.append(empty);
    }
    node.dataset.state = model?.state || 'missing';
    const source = model?.source;
    for (const [label, value] of [['Исходный файл', source?.file], ['Данные на дату', sourceDate(source?.data_date)
      || (model?.state === 'ok' ? 'Дата не указана. Соответствие выбранному срезу не подтверждено.' : '')], ['Загружен', sourceDate(source?.uploaded_at, true)]]) {
      if (typeof value !== 'string' || !value) continue;
      const row = document.createElement('div');
      const name = document.createElement('dt'); name.textContent = label;
      const text = document.createElement('dd'); text.textContent = value;
      row.append(name, text);
      $('reportsFinanceSource').append(row);
    }
    $('reportsFinanceSource').hidden = !$('reportsFinanceSource').children.length;
    $('reportsFinanceDownload').hidden = model?.download_available !== true;
    $('reportsFinanceOpen').hidden = !!$('reportBox').querySelector('[data-executive-finance-open]');
    for (const trigger of $('reportsResults').querySelectorAll('[data-executive-finance-open]')) {
      trigger.setAttribute('aria-controls', 'reportsFinanceModel');
      if (!trigger.hasAttribute('aria-label')) trigger.setAttribute('aria-label', trigger === $('reportsFinanceOpen')
        ? 'Открыть утверждённую финмодель' : 'Открыть утверждённую финмодель: ' + trigger.textContent.trim());
      if (trigger.matches('a')) trigger.href = '/reports/?section=budget&detail=finance';
      else if (!trigger.matches('button')) { trigger.setAttribute('role', 'button'); trigger.tabIndex = 0; }
    }
  }
  $('reportsFinanceBack').addEventListener('click', () => selectSection('budget', {history: true, scroll: true, focus: true}));
  $('reportsFinanceDownload').addEventListener('click', async () => {
    if (!authenticated || !bundle || bundle.finance_model?.download_available !== true) return;
    cancelFinanceDownload();
    const current = epoch;
    const currentBundle = bundle;
    const downloadEpoch = financeRequestEpoch;
    const controller = new AbortController();
    financeRequest = controller;
    let needsRefresh = false;
    $('reportsFinanceMessage').textContent = '';
    $('reportsFinanceMessage').classList.remove('is-error');
    $('reportsFinanceDownload').disabled = true;
    $('reportsFinanceDownloadLabel').textContent = 'Открываем файл…';
    try {
      const response = await api('finance/file', {body: {ticket: currentBundle.ticket}, signal: controller.signal, raw: true});
      const blob = await response.blob();
      if (current !== epoch || downloadEpoch !== financeRequestEpoch || currentBundle !== bundle) return;
      const url = URL.createObjectURL(blob);
      financeBlobUrl = url;
      const link = document.createElement('a');
      link.href = url;
      const originalName = typeof currentBundle.finance_model.source?.file === 'string' ? currentBundle.finance_model.source.file.split(/[\\/]/).pop() : '';
      link.download = originalName?.replace(/[\x00-\x1f<>:"|?*]/g, '_') || 'Утверждённая финмодель.xlsx';
      link.hidden = true;
      document.body.append(link);
      link.click();
      link.remove();
      $('reportsFinanceMessage').textContent = 'Файл передан браузеру. Его можно открыть в Excel.';
      financeRevokeTimer = setTimeout(() => { URL.revokeObjectURL(url); if (financeBlobUrl === url) financeBlobUrl = undefined; }, 1000);
    } catch (error) {
      if (current !== epoch || downloadEpoch !== financeRequestEpoch || error.name === 'AbortError') return;
      if (error.status === 401 || error.code === 'not_configured') { showLogin(error.message, error.code !== 'not_configured'); return; }
      needsRefresh = error.status === 409;
      $('reportsFinanceMessage').classList.add('is-error');
      $('reportsFinanceMessage').textContent = needsRefresh ? error.message + ' Обновите результаты и попробуйте ещё раз.' : errorMessage(error);
    } finally {
      if (current === epoch && downloadEpoch === financeRequestEpoch) {
        financeRequest = undefined;
        $('reportsFinanceDownload').disabled = needsRefresh;
        $('reportsFinanceDownloadLabel').textContent = 'Открыть файл Excel';
      }
    }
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
    renderFinanceModel(bundle.finance_model);
    for (const table of $('reportBox').querySelectorAll('table.articles')) window.setupReportsBudgetTable?.(table);
    window.setupReportsBudgetDashboard?.($('reportBox'));
    // Reset only after real panels exist; clicking the old empty navigation
    // during logout makes the native helper fall back to the articles panel.
    if ($('reportBox').querySelector('[data-budget-panel="overview"]')) {
      $('reportsPanel-budget').querySelector('#budget-section-overview:not(:disabled)')?.click();
    }
    const built = typeof data.built_at === 'number' ? new Date(data.built_at < 1e12 ? data.built_at * 1000 : data.built_at) : new Date(data.built_at);
    $('reportsFreshness').textContent = Number.isFinite(built.getTime()) ? 'Собрано ' + new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Moscow'}).format(built) + ' · Москва' : 'Результаты загружены';
    $('reportsLoading').hidden = true;
    $('reportsResults').hidden = false;
    $('reportsCommentaryButton').hidden = false;
    $('reportsCommentaryButton').disabled = false;
    selectSection(section, {finance: financeView});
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
  $('reportsCommentaryButton').addEventListener('click', requestCommentary);
  $('reportsCommentaryRetry').addEventListener('click', requestCommentary);
  $('reportsNavigation').addEventListener('click', (event) => {
    const link = event.target.closest('a[data-section]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (section !== link.dataset.section || financeView) selectSection(link.dataset.section, {history: true, scroll: true});
  });
  $('reportsHome').addEventListener('click', (event) => { if (authenticated) { event.preventDefault(); selectSection('report', {history: true, scroll: true}); } });
  $('reportsResults').addEventListener('click', (event) => {
    const finance = event.target.closest('[data-executive-finance-open]');
    if (finance && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
      selectSection('budget', {finance: true, history: true, scroll: true, focus: true});
      return;
    }
    const link = event.target.closest('a[href]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const url = new URL(link.href, location.href);
    const key = url.searchParams.get('section');
    if (url.origin === location.origin && url.pathname === '/reports/' && sections.has(key)) {
      event.preventDefault();
      selectSection(key, {finance: key === 'budget' && url.searchParams.get('detail') === 'finance', history: true, scroll: true});
      if (url.hash) document.getElementById(url.hash.slice(1))?.scrollIntoView();
    }
  });
  $('reportsResults').addEventListener('keydown', (event) => {
    const trigger = event.target.closest('[data-executive-finance-open][role="button"]');
    if (!trigger || !['Enter', ' '].includes(event.key)) return;
    event.preventDefault();
    selectSection('budget', {finance: true, history: true, scroll: true, focus: true});
  });
  window.addEventListener('popstate', () => { const key = readSection(); selectSection(key, {finance: readFinanceView(key), scroll: true}); });
  window.addEventListener('pageshow', (event) => { if (event.persisted) { showLogin(); $('reportsBoot').hidden = false; $('reportsLogin').hidden = true; checkSession(); } });
  window.history.replaceState(null, '', '/reports/?section=' + section + (financeView ? '&detail=finance' : ''));
  selectSection(section, {finance: financeView});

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

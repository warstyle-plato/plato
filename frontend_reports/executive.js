/* One viewer session and one in-memory snapshot. No report or credential storage. */
(() => {
  'use strict';
  const sections = new Map([
    ['report', ['Обзор проекта', 'Главное о проекте и вопросы, требующие внимания.']],
    ['gpr', ['График производства работ', 'Сроки, ход строительства и отклонения от плана.']],
    ['budget', ['Бюджет: план и факт', 'План, фактические оплаты и история по месяцам.']],
    ['sales', ['Отчёт о продажах', 'Результаты продаж и динамика проекта.']],
    ['market', ['Отчёт о рынке', 'Окружение проекта, цены и темп продаж.']],
  ]);
  const $ = (id) => document.getElementById(id);
  const content = (key) => $(key === 'budget' ? 'reportBox' : 'reportsContent-' + key);
  const SNAPSHOT_SOFT_WAIT_MS = 120000;
  const SNAPSHOT_HARD_WAIT_MS = 600000;
  let section = readSection();
  let financeView = readFinanceView(section);
  let authenticated = false;
  let authorized = false;
  let account;
  let sessionExpiresAt;
  let sessionRequest;
  let sessionEpoch = 0;
  let heartbeatTimer;
  let authRequest;
  let authEpoch = 0;
  let authPollTimer;
  let authExpiryTimer;
  let challengeActive = false;
  let challengeExpiresAt = 0;
  let resumeAfterAuth = false;
  let backgrounded = false;
  let manualSignedOut = false;
  let logoutPending = false;
  let bundle = null;
  let epoch = 0;
  let activeRequest;
  let expiryTimer;
  let requestedContext;
  let lastLoadRefresh = false;
  let financeRequest;
  let financeRequestEpoch = 0;
  let financeBlobUrl;
  let financeRevokeTimer;
  let financePresentation = {refresh() {}, cleanup() {}};
  let commentaryRequest;
  let marketRequest;
  let marketEpoch = 0;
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
    document.documentElement.classList.toggle('reports-finance', financeView);
    const actions = document.querySelector('.executive-section-actions');
    let disclosure = document.querySelector('.executive-finance-context-details');
    if (financeView && actions && !disclosure) {
      disclosure = document.createElement('details');
      disclosure.className = 'executive-finance-context-details';
      const summary = document.createElement('summary'); summary.textContent = 'Другие действия';
      actions.before(disclosure); disclosure.append(summary, actions);
    } else if (!financeView && disclosure && actions) disclosure.replaceWith(actions);
    $('reportsSectionTitle').textContent = financeView ? 'Утверждённая финмодель' : sections.get(key)[0];
    $('reportsSectionDescription').textContent = financeView ? 'ФЭП и расшифровка статей из утверждённой модели.' : sections.get(key)[1];
    $('reportsSectionNumber').textContent = String(Array.from(sections.keys()).indexOf(key) + 1).padStart(2, '0') + ' / 05';
    document.title = 'DevelopAid · ' + $('reportsSectionTitle').textContent;
    for (const id of sections.keys()) $('reportsPanel-' + id).hidden = id !== key;
    $('reportsContext').hidden = !!bundle || !!activeRequest;
    $('reportsProjectCurrent').hidden = !bundle;
    $('reportsProjectName').textContent = $('reportsProject').value;
    $('reportsBudgetContent').hidden = financeView;
    $('reportsFinanceModel').hidden = !financeView;
    financePresentation.refresh();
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
    if (key === 'market' && bundle?.sections?.market?.state === 'loading') requestMarket();
  }
  function cancelMarket() {
    marketEpoch += 1;
    marketRequest?.abort();
    marketRequest = undefined;
  }
  function renderMarket(item) {
    const node = content('market');
    node.innerHTML = typeof item?.html === 'string' ? item.html : '';
    containReportTables(node);
    node.dataset.state = item?.state || 'missing';
    const note = document.createElement('p');
    note.className = 'missing';
    const month = item?.source_as_of?.pulse_month;
    note.textContent = (typeof month === 'string' && /^20\d\d-(0[1-9]|1[0-2])$/.test(month) ? `Выгрузка «Пульса»: ${month.slice(5)}.${month.slice(0, 4)}. ` : '')
      + 'Даты рыночных источников указаны в отчёте. Если дата источника отсутствует, его актуальность не подтверждена.';
    const refresh = document.createElement('button');
    refresh.type = 'button';
    refresh.dataset.executiveMarketRefresh = '';
    refresh.textContent = 'Обновить рыночные данные';
    refresh.disabled = item?.state === 'loading';
    node.append(note, refresh);
  }
  async function requestMarket() {
    if (!authenticated || !authorized || !bundle || marketRequest) return;
    cancelMarket();
    const current = epoch;
    const currentMarket = marketEpoch;
    const currentBundle = bundle;
    const controller = new AbortController();
    marketRequest = controller;
    const isCurrent = () => authenticated && authorized && epoch === current && marketEpoch === currentMarket
      && bundle === currentBundle && !controller.signal.aborted;
    renderMarket({state: 'loading', html: '<p class="missing">Загружаем рыночные данные. Сводка и финансовые расчёты доступны.</p>'});
    const timer = setTimeout(() => controller.abort(), 45000);
    let stop;
    const interrupted = new Promise((resolve, reject) => {
      stop = () => reject(new DOMException('Aborted', 'AbortError'));
      controller.signal.addEventListener('abort', stop, {once: true});
    });
    try {
      await Promise.race([interrupted, (async () => {
        let data = await api('market', {body: {core_ticket: currentBundle.ticket}, signal: controller.signal});
        if (!isCurrent()) return;
        const ticket = data.ticket;
        if (typeof ticket !== 'string' || data.core_ticket !== currentBundle.ticket) throw new Error('Рыночный отчёт относится к другой сводке. Откройте раздел заново.');
        while (data.pending === true) {
          await waitForResult(controller.signal);
          if (!isCurrent()) return;
          data = await api('market/result', {body: {ticket, core_ticket: currentBundle.ticket}, signal: controller.signal});
          if (!isCurrent()) return;
          if (data.ticket !== ticket || data.core_ticket !== currentBundle.ticket) throw new Error('Рыночный отчёт относится к другой сводке. Откройте раздел заново.');
        }
        if (!isCurrent()) return;
        if (data.pending !== false || !data.market || typeof data.market.html !== 'string') throw new Error('Рыночный отчёт не получен. Повторите запрос.');
        currentBundle.sections.market = data.market;
        renderMarket(data.market);
      })()]);
    } catch (error) {
      if (epoch !== current || marketEpoch !== currentMarket || bundle !== currentBundle) return;
      if (handleAccessFailure(error)) return;
      const message = controller.signal.aborted ? 'Источник рынка не ответил вовремя. Сводка и финансовые расчёты доступны.' : errorMessage(error);
      const node = document.createElement('p');
      node.className = 'missing';
      node.textContent = message;
      const item = {state: 'error', html: node.outerHTML};
      currentBundle.sections.market = item;
      renderMarket(item);
    } finally {
      clearTimeout(timer);
      controller.signal.removeEventListener('abort', stop);
      if (epoch === current && marketEpoch === currentMarket) marketRequest = undefined;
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
    cancelMarket();
    return epoch;
  }
  function setProgress(value, label) {
    // The server exposes readiness, not a measurable completion percentage.
    if (value === null) $('reportsProgress').removeAttribute('value');
    else $('reportsProgress').value = value;
    $('reportsProgressText').textContent = label || String(value) + '%';
  }
  function clearResults() {
    financePresentation.cleanup();
    financePresentation = {refresh() {}, cleanup() {}};
    cancelFinanceDownload();
    clearCommentary();
    bundle = null;
    window.closeReportsBudgetDetail?.();
    const search = $('reportBox').querySelector('.budget-filters input');
    if (search) { search.value = ''; search.dispatchEvent(new Event('input', {bubbles: true})); }
    $('reportBox').querySelector('.budget-filters button[aria-pressed="true"]')?.click();
    window.hideReportsBudgetNavigation?.();
    for (const key of sections.keys()) content(key).replaceChildren();
    $('reportsProjectName').textContent = '';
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
    $('reportsContext').hidden = false;
    $('reportsProjectCurrent').hidden = true;
    $('reportsSectionHeading').hidden = true;
    $('reportsNavigation').hidden = true;
    setProgress(null, 'Запрашиваем отчёт');
    $('reportsLoadingElapsed').textContent = '';
    $('reportsResults').hidden = true;
    $('reportsLoading').hidden = true;
    $('reportsFailure').hidden = true;
    $('reportsLoadingMessage').textContent = '';
    $('reportsFailureMessage').textContent = '';
  }
  function clearChallenge() {
    authEpoch += 1;
    authRequest?.abort();
    authRequest = undefined;
    clearTimeout(authPollTimer);
    clearTimeout(authExpiryTimer);
    challengeActive = false;
    challengeExpiresAt = 0;
    resumeAfterAuth = false;
    $('reportsAuthChallenge').hidden = true;
    $('reportsAuthCode').textContent = '';
    $('reportsTelegramLink').removeAttribute('href');
    $('reportsTelegramStart').hidden = false;
    $('reportsTelegramStart').disabled = false;
    $('reportsTelegramStartLabel').textContent = 'Войти через Telegram';
    $('reportsAuthClaim').disabled = false;
  }
  function cancelSessionCheck() {
    sessionEpoch += 1;
    sessionRequest?.abort();
    sessionRequest = undefined;
  }
  function clearPrivateView() {
    invalidate();
    requestedContext = undefined;
    clearResults();
    $('reportsProject').replaceChildren();
    $('reportsDate').value = '';
    $('reportsPeriod').value = 'week';
    $('reportsContextMessage').textContent = '';
    $('reportsWorkspace').hidden = true;
    $('reportsNavigation').hidden = true;
    document.documentElement.classList.remove('reports-budget');
  }
  function setLoginMessage(message, error = false) {
    $('reportsLoginMessage').textContent = message;
    $('reportsLoginMessage').classList.toggle('is-error', error);
  }
  function showLogin(message = '', error = false) {
    cancelSessionCheck();
    clearTimeout(heartbeatTimer);
    clearTimeout(expiryTimer);
    clearChallenge();
    authenticated = false;
    authorized = false;
    account = undefined;
    sessionExpiresAt = undefined;
    clearPrivateView();
    $('reportsBoot').hidden = true;
    $('reportsAccessPending').hidden = true;
    $('reportsAccountIdentity').textContent = '';
    $('reportsAccessMessage').textContent = '';
    $('reportsLogout').hidden = true;
    $('reportsLogin').hidden = false;
    setLoginMessage(message, error);
    $('reportsSessionRetry').hidden = true;
    document.title = 'DevelopAid · Отчёты';
    window.scrollTo({top: 0, behavior: 'instant'});
  }
  function displayAccount(value) {
    $('reportsAccountIdentity').textContent = (value.name || 'Аккаунт Telegram') + ' · ID ' + value.id;
  }
  function showAccessPending(data, message = 'Администратор ещё не выдал доступ к отчётам.', title = 'Аккаунт подтверждён') {
    clearChallenge();
    clearPrivateView();
    authenticated = true;
    authorized = false;
    account = {id: String(data.account.id), name: typeof data.account.name === 'string' ? data.account.name : ''};
    sessionExpiresAt = data.expires_at;
    if (!startExpiry(sessionExpiresAt)) return;
    $('reportsBoot').hidden = true;
    $('reportsLogin').hidden = true;
    setLoginMessage('');
    $('reportsAccessPending').hidden = false;
    $('reportsAccessTitle').textContent = title;
    $('reportsAccessMessage').textContent = message;
    displayAccount(account);
    $('reportsAccessCheck').disabled = false;
    $('reportsLogout').hidden = false;
    document.title = 'DevelopAid · Доступ к отчётам';
    scheduleHeartbeat();
  }
  function blockPrivateSession(message) {
    cancelSessionCheck();
    if (authenticated && account) {
      showAccessPending({account, expires_at: sessionExpiresAt}, message, 'Нужно проверить доступ');
    } else {
      showLogin(message, true);
      $('reportsSessionRetry').hidden = false;
    }
  }
  function handleAccessFailure(error) {
    if (error.status !== 401 && error.status !== 403 && error.code !== 'not_configured' && error.code !== 'access_revoked' && error.code !== 'access_denied') return false;
    if (error.status === 403 && authenticated && account) {
      cancelSessionCheck();
      showAccessPending({account, expires_at: sessionExpiresAt}, error.message);
      checkSession();
    } else showLogin(error.message, true);
    return true;
  }
  class ReportsTransportError extends Error {}
  async function readResponseBody(response, format) {
    try { return await response[format](); }
    catch (error) {
      if (error instanceof TypeError) throw new ReportsTransportError();
      throw error;
    }
  }
  async function api(path, {body, signal, raw = false} = {}) {
    const options = {
      method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin', cache: 'no-store', signal,
      headers: body === undefined ? {Accept: 'application/json'} : {'Content-Type': 'application/json', Accept: raw ? 'application/octet-stream' : 'application/json'},
      ...(body === undefined ? {} : {body: JSON.stringify(body)}),
    };
    let response;
    try { response = await fetch('/reports/api/' + path, options); }
    catch (error) {
      if (error instanceof TypeError) throw new ReportsTransportError();
      throw error;
    }
    if (response.ok && raw) return response;
    let data = {};
    if (response.status !== 204) {
      try { data = await readResponseBody(response, 'json'); }
      catch (error) {
        if (error.name === 'AbortError') throw error;
        // A known HTTP error still carries its access/status meaning when its body is unreadable.
        if (response.ok) {
          if (error instanceof ReportsTransportError) throw error;
          throw new Error('Сервер вернул некорректный ответ. Повторите загрузку.');
        }
      }
    }
    if (!response.ok) {
      const error = new Error(typeof data?.detail === 'string' ? data.detail : 'Сервер не смог выполнить запрос. Попробуйте ещё раз.');
      error.status = response.status;
      error.code = data?.code;
      throw error;
    }
    return data;
  }
  async function loginApi(path, {signal, timeoutMessage = 'Не удалось вовремя проверить вход. Повторите вход или проверку подтверждения.', ...options} = {}) {
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const controller = new AbortController();
    let rejectStopped;
    const stopped = new Promise((_, reject) => { rejectStopped = reject; });
    const cancel = () => { controller.abort(); rejectStopped(new DOMException('Aborted', 'AbortError')); };
    signal?.addEventListener('abort', cancel, {once: true});
    let timedOut = false;
    const deadline = setTimeout(() => {
      timedOut = true; controller.abort(); rejectStopped(new Error(timeoutMessage));
    }, 10000);
    try { return await Promise.race([api(path, {...options, signal: controller.signal}), stopped]); }
    catch (error) {
      if (timedOut) throw new Error(timeoutMessage);
      throw error;
    } finally {
      clearTimeout(deadline);
      signal?.removeEventListener('abort', cancel);
    }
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
    if (!authenticated || !authorized || !bundle) return;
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
    const isCurrent = () => authenticated && authorized && current === epoch && currentCommentary === commentaryEpoch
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
      if (handleAccessFailure(error)) return;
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
    if (error instanceof ReportsTransportError) return 'Нет связи с сервером. Проверьте подключение и повторите загрузку.';
    return error instanceof TypeError ? 'Не удалось отобразить данные. Повторите загрузку.' : error.message;
  }
  function expired() { showLogin('Срок входа истёк. Войдите через Telegram ещё раз.', true); }
  function startExpiry(expiresAt) {
    clearTimeout(expiryTimer);
    if (!Number.isFinite(expiresAt)) return false;
    const milliseconds = expiresAt < 1e12 ? expiresAt * 1000 : expiresAt;
    const remaining = milliseconds - Date.now();
    if (remaining <= 0) { expired(); return false; }
    expiryTimer = setTimeout(() => startExpiry(expiresAt), Math.min(remaining, 2147483647));
    return true;
  }
  function scheduleHeartbeat() {
    clearTimeout(heartbeatTimer);
    if (authenticated && !document.hidden && navigator.onLine) heartbeatTimer = setTimeout(() => checkSession(), 30000);
  }
  function adoptSession(data) {
    const identity = data.account;
    if (data.authenticated !== true || typeof data.authorized !== 'boolean' || !identity
      || !['string', 'number'].includes(typeof identity.id) || !String(identity.id) || !Number.isFinite(data.expires_at)) {
      throw new Error('Сервер вернул неполные параметры входа. Проверьте вход ещё раз.');
    }
    if (!data.authorized) { showAccessPending(data); return; }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(data.today) || !Array.isArray(data.projects)) {
      throw new Error('Сервер не подтвердил список доступных отчётов. Повторите проверку доступа.');
    }
    const projects = data.projects.filter((item) => item && typeof item.project === 'string' && item.project);
    const previousProject = $('reportsProject').value;
    const reuse = authenticated && authorized && account?.id === String(identity.id)
      && (!previousProject || projects.some((item) => item.project === previousProject));
    if (!reuse) clearPrivateView();
    clearChallenge();
    authenticated = true;
    authorized = true;
    account = {id: String(identity.id), name: typeof identity.name === 'string' ? identity.name : ''};
    sessionExpiresAt = data.expires_at;
    if (!startExpiry(sessionExpiresAt)) return;
    const placeholder = document.createElement('option');
    placeholder.value = ''; placeholder.textContent = 'Выберите проект'; placeholder.disabled = true;
    $('reportsProject').replaceChildren(placeholder);
    for (const item of projects) {
      const option = document.createElement('option'); option.value = item.project; option.textContent = item.project;
      $('reportsProject').append(option);
    }
    $('reportsDate').max = data.today;
    if (reuse) $('reportsProject').value = previousProject;
    else {
      $('reportsProject').value = typeof data.selected_project === 'string' && projects.some((item) => item.project === data.selected_project) ? data.selected_project : '';
      $('reportsDate').value = data.today; $('reportsDate').max = data.today; $('reportsPeriod').value = 'week';
    }
    $('reportsBoot').hidden = true;
    $('reportsLogin').hidden = true;
    setLoginMessage('');
    $('reportsAccessPending').hidden = true;
    $('reportsAccountIdentity').textContent = '';
    $('reportsAccessMessage').textContent = '';
    $('reportsWorkspace').hidden = false;
    $('reportsNavigation').hidden = !bundle;
    $('reportsLogout').hidden = false;
    $('reportsAccessCheck').disabled = false;
    selectSection(section, {finance: financeView});
    scheduleHeartbeat();
    $('reportsLoad').disabled = !projects.length;
    $('reportsRebuild').disabled = !projects.length;
    if (!projects.length) { $('reportsContextMessage').textContent = 'Пока нет доступных проектов для просмотра.'; return; }
  }
  async function checkSession({block = false, explicit = false} = {}) {
    if (logoutPending || (manualSignedOut && !explicit)) return;
    if (explicit) manualSignedOut = false;
    if (document.hidden) return;
    if (!navigator.onLine) { blockPrivateSession('Нет подключения. Чтобы открыть отчёты, нужно проверить доступ на сервере.'); return; }
    if (authRequest && challengeActive) { resumeAfterAuth = true; return; }
    if (block && authenticated) { $('reportsWorkspace').hidden = true; $('reportsNavigation').hidden = true; if (authorized) $('reportsBoot').hidden = false; }
    if (sessionRequest) return;
    clearTimeout(authPollTimer);
    const current = ++sessionEpoch;
    const controller = new AbortController(); sessionRequest = controller;
    $('reportsAccessCheck').disabled = true;
    try {
      const data = await loginApi('session', {signal: controller.signal,
        timeoutMessage: 'Не удалось вовремя проверить доступ. Проверьте подключение и повторите проверку.'});
      if (current !== sessionEpoch) return;
      adoptSession(data);
    } catch (error) {
      if (current !== sessionEpoch || error.name === 'AbortError') return;
      if (error.status === 401 || error.code === 'access_revoked') {
        showLogin(error.code === 'access_revoked' ? error.message : '', error.code === 'access_revoked');
        if (error.code !== 'access_revoked') restorePendingAuth();
      } else blockPrivateSession(errorMessage(error));
    } finally {
      if (current === sessionEpoch) { sessionRequest = undefined; $('reportsAccessCheck').disabled = false; scheduleHeartbeat(); }
    }
  }
  function scheduleClaim(delay = 2000) {
    clearTimeout(authPollTimer);
    if (challengeActive && !document.hidden && navigator.onLine) authPollTimer = setTimeout(claimAuth, delay);
  }
  function challengeExpiry() {
    clearTimeout(authExpiryTimer);
    const remaining = challengeExpiresAt - Date.now();
    if (remaining <= 0) { showLogin('Время подтверждения истекло. Начните вход через Telegram ещё раз.', true); return; }
    authExpiryTimer = setTimeout(challengeExpiry, Math.min(remaining, 2147483647));
  }
  function adoptChallenge(data) {
    let link;
    try { link = new URL(data.link); } catch (_) { throw new Error('Сервер не вернул ссылку для входа. Попробуйте ещё раз.'); }
    if (link.protocol !== 'https:' || !['t.me', 'telegram.me'].includes(link.hostname) || link.username || link.password
      || typeof data.display_code !== 'string' || !data.display_code || !Number.isFinite(data.ttl_seconds) || data.ttl_seconds <= 0) {
      throw new Error('Сервер вернул неполные параметры входа через Telegram. Попробуйте ещё раз.');
    }
    challengeActive = true;
    challengeExpiresAt = Date.now() + data.ttl_seconds * 1000;
    $('reportsBoot').hidden = true;
    $('reportsLogin').hidden = false;
    $('reportsTelegramStart').hidden = true;
    $('reportsAuthChallenge').hidden = false;
    $('reportsAuthCode').textContent = data.display_code;
    $('reportsTelegramLink').href = link.href;
    setLoginMessage('Ждём подтверждения в Telegram.');
    challengeExpiry();
    scheduleClaim();
  }
  async function restorePendingAuth() {
    const current = authEpoch;
    const controller = new AbortController(); authRequest = controller;
    $('reportsTelegramStart').disabled = true;
    try {
      const data = await loginApi('auth/pending', {signal: controller.signal});
      if (current !== authEpoch) return;
      adoptChallenge(data);
    } catch (error) {
      if (current !== authEpoch || error.name === 'AbortError') return;
      if (error.status === 410) setLoginMessage('Время подтверждения истекло. Начните вход через Telegram ещё раз.', true);
      else if (error.status !== 404) setLoginMessage(errorMessage(error), true);
    } finally {
      if (current === authEpoch) { authRequest = undefined; $('reportsTelegramStart').disabled = false; }
    }
  }
  async function startAuth() {
    if (logoutPending) return;
    manualSignedOut = false;
    showLogin();
    const current = authEpoch;
    const controller = new AbortController(); authRequest = controller;
    $('reportsTelegramStart').disabled = true;
    $('reportsTelegramStartLabel').textContent = 'Готовим вход…';
    try {
      const data = await loginApi('auth/start', {body: {}, signal: controller.signal});
      if (current !== authEpoch) return;
      adoptChallenge(data);
    } catch (error) {
      if (current === authEpoch && error.name !== 'AbortError') setLoginMessage(errorMessage(error), true);
    } finally {
      if (current === authEpoch) { authRequest = undefined; $('reportsTelegramStart').disabled = false; $('reportsTelegramStartLabel').textContent = 'Войти через Telegram'; }
    }
  }
  async function claimAuth() {
    clearTimeout(authPollTimer);
    if (!challengeActive || authRequest || sessionRequest || document.hidden || !navigator.onLine) return;
    if (Date.now() >= challengeExpiresAt) { challengeExpiry(); return; }
    const current = authEpoch;
    const controller = new AbortController(); authRequest = controller;
    $('reportsAuthClaim').disabled = true;
    let delay = 2000;
    try {
      const data = await loginApi('auth/claim', {body: {}, signal: controller.signal});
      if (current !== authEpoch) return;
      if (data.ready === true) { clearChallenge(); if (!document.hidden) checkSession({block: true}); return; }
      if (data.ready !== false) throw new Error('Не удалось подтвердить вход. Повторите проверку.');
      setLoginMessage('Подтвердите вход в боте. Затем нажмите «Я подтвердил» или вернитесь к приложению.');
    } catch (error) {
      if (current !== authEpoch || error.name === 'AbortError') return;
      if ([401, 404, 410].includes(error.status)) { showLogin(error.message, true); return; }
      setLoginMessage(errorMessage(error), true); delay = 5000;
    } finally {
      if (current === authEpoch) {
        authRequest = undefined; $('reportsAuthClaim').disabled = false;
        if (resumeAfterAuth && !document.hidden) { resumeAfterAuth = false; checkSession({block: true}); }
        else scheduleClaim(delay);
      }
    }
  }
  async function cancelAuth() {
    manualSignedOut = true;
    showLogin();
    const current = authEpoch;
    const controller = new AbortController(); authRequest = controller;
    $('reportsTelegramStart').disabled = true;
    try { await loginApi('auth/cancel', {body: {}, signal: controller.signal}); }
    catch (error) { if (current === authEpoch && error.name !== 'AbortError') setLoginMessage(errorMessage(error), true); }
    finally { if (current === authEpoch) { authRequest = undefined; $('reportsTelegramStart').disabled = false; } }
  }
  async function logout() {
    if (logoutPending) return;
    logoutPending = true;
    manualSignedOut = true;
    showLogin('Вы вышли из просмотра отчётов.');
    const current = authEpoch;
    $('reportsTelegramStart').disabled = true;
    try { await loginApi('logout', {body: {}}); }
    catch (error) { if (current === authEpoch) setLoginMessage('Отчёты закрыты на этом экране. Не удалось завершить сеанс на сервере: ' + errorMessage(error), true); }
    finally { logoutPending = false; if (current === authEpoch) $('reportsTelegramStart').disabled = false; }
  }
  $('reportsTelegramStart').addEventListener('click', startAuth);
  $('reportsAuthClaim').addEventListener('click', claimAuth);
  $('reportsAuthCancel').addEventListener('click', cancelAuth);
  $('reportsAccessCheck').addEventListener('click', () => checkSession({block: true, explicit: true}));
  $('reportsSessionRetry').addEventListener('click', () => checkSession({block: true, explicit: true}));
  $('reportsLogout').addEventListener('click', logout);
  $('reportsAccessLogout').addEventListener('click', logout);
  function sourceDate(value, withTime = false) {
    if (typeof value !== 'string' && typeof value !== 'number') return '';
    if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) return value.split('-').reverse().join('.');
    const date = new Date(typeof value === 'number' && value < 1e12 ? value * 1000 : value);
    if (!Number.isFinite(date.getTime())) return String(value);
    return new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'long', year: 'numeric',
      ...(withTime ? {hour: '2-digit', minute: '2-digit'} : {}), timeZone: 'Europe/Moscow'}).format(date);
  }
  function prepareFinanceTables(root) {
    const updates = [], cleanups = [];
    const mobile = window.matchMedia('(max-width: 700px)');
    // Build a read-only projection of the labelled ФЭП block. Values and
    // display units come from the rendered workbook, never from arithmetic.
    function compactBudget(table) {
      const viewport = table.closest('.executive-table-scroll');
      if (!viewport) return;
      const rows = [...table.rows];
      function text(cell) {
        if (!cell) return '';
        const copy = cell.cloneNode(true);
        copy.querySelectorAll('br').forEach(br => br.replaceWith(' '));
        return copy.textContent.trim();
      }
      const col = cell => cell.dataset.sourceCell?.match(/^[A-Z]+/)?.[0];
      const title = rows.flatMap(row => [...row.cells]).find(c => /^фэп$/i.test(text(c)));
      if (!title) return;
      const label = col(title);
      const start = rows.indexOf(title.parentElement);
      const header = rows.slice(start, start + 5).find(row =>
        [...row.cells].some(c => /^итого(?:\s|$|,)/i.test(text(c))));
      if (!header) return;
      const headings = [...header.cells];
      const first = headings.findIndex(c => col(c) === label);
      if (first < 0) return;
      const fields = headings.slice(first + 1);
      const boundary = fields.findIndex(c => /^(?:показатель|наименование|статья|тэп)(?:\s|$)/i.test(text(c)));
      const block = boundary < 0 ? fields : fields.slice(0, boundary);
      function field(rx, percent = false) {
        const matches = block.filter(c => {
          const value = text(c);
          return rx.test(value) && !/\/|м²|кв\.\s*м|NSA|GBA/i.test(value) && value.includes('%') === percent;
        });
        return matches.length === 1 ? matches[0] : null;
      }
      const total = field(/^итого(?:\s|$|,)/i);
      if (!total) return;
      const budget = field(/^бюджет(?:\s|$|,)/i);
      const delta = /^(?:откл|разниц|дельта|Δ)/i;
      const amount = field(delta);
      const percentColumns = block.filter(c => /^%$/.test(text(c)));
      const ratio = field(delta, true) || (amount && percentColumns.length === 1
        && block.indexOf(percentColumns[0]) === block.indexOf(amount) + 1 ? percentColumns[0] : null);
      const panel = document.createElement('div');
      panel.className = 'finance-mobile-summary';
      const toggle = document.createElement('button');
      toggle.type = 'button'; toggle.className = 'executive-text-button';
      const list = document.createElement('div');
      function line(name, values, heading = false) {
        const row = document.createElement('div');
        row.className = 'finance-mobile-line';
        const article = document.createElement('strong');
        article.textContent = name;
        row.append(article);
        for (const value of values) {
          const cell = document.createElement('span');
          cell.textContent = value || '—';
          row.append(cell);
        }
        if (heading) row.classList.add('finance-mobile-head');
        list.append(row);
      }
      line('ФЭП', [text(total), text(budget) || 'Бюджет', text(amount) || text(ratio) || 'Отклонение'], true);
      for (const row of rows.slice(rows.indexOf(header) + 1)) {
        const cells = new Map([...row.cells].map(c => [col(c), c]));
        const name = text(cells.get(label));
        if (/^(?:расшифров|тэп|показатель$|технико-эконом)/i.test(name)) break;
        if (!name) continue;
        const read = key => key ? text(cells.get(col(key))) : '';
        const values = [read(total), read(budget), [read(amount), read(ratio)].filter(Boolean).join('\n')];
        if (values.some(Boolean) || cells.get(col(total))?.colSpan === 1) line(name, values);
      }
      if (list.childElementCount < 2) return;
      let full = false;
      function display() {
        panel.hidden = !mobile.matches;
        viewport.hidden = mobile.matches && !full;
        list.hidden = full;
        toggle.textContent = full ? 'Кратко' : 'Подробно · все столбцы и расшифровка';
        toggle.setAttribute('aria-expanded', String(full));
      }
      toggle.addEventListener('click', () => { full = !full; updates.forEach(fn => fn()); });
      panel.append(toggle, list);
      viewport.before(panel);
      cleanups.push(() => { panel.remove(); viewport.hidden = false; });
      return display;
    }
    // A formatted zero or other value may intentionally display no text. Such
    // a format is never evidence that its source column is empty.
    function mayHideValue(format) {
      const sections = ['']; let quoted = false;
      for (let i = 0; i < format.length; i += 1) {
        const char = format[i];
        if (char === '\\') { if (i + 1 >= format.length) return true; sections[sections.length - 1] += format[++i]; }
        else if (char === '"') quoted = !quoted;
        else if (quoted) sections[sections.length - 1] += char;
        else if (char === '[') {
          const end = format.indexOf(']', i + 1); if (end < 0) return true;
          const token = format.slice(i + 1, end);
          if (/^[<>=]/.test(token)) return true;
          if (token.startsWith('$')) sections[sections.length - 1] += token.slice(1).split('-')[0];
          i = end;
        } else if (char === '_' || char === '*') { if (++i >= format.length) return true; }
        else if (char === ';') sections.push('');
        else sections[sections.length - 1] += char;
      }
      return quoted || sections.slice(0, 3).some(section => !section.trim());
    }
    for (const table of root.querySelectorAll('table.executive-approved-report')) {
      const columns = [...table.querySelectorAll(':scope > colgroup > col[data-source-column]')];
      const indices = new Map(columns.map((column, index) => [column.dataset.sourceColumn, index]));
      const entries = [...table.querySelectorAll('[data-source-cell]')].map(cell => ({
        cell, start: indices.get(cell.dataset.sourceCell.match(/^([A-Z]+)\d+$/)?.[1]), span: cell.colSpan || 1,
      }));
      if (!columns.length || entries.some(entry => entry.start === undefined || entry.start + entry.span > columns.length)) continue;
      const used = new Set();
      for (const entry of entries) {
        if (entry.cell.textContent.trim() || mayHideValue(entry.cell.dataset.sourceNumberFormat || 'General')) {
          for (let index = entry.start; index < entry.start + entry.span; index += 1) used.add(index);
        }
      }
      const visible = columns.map((_, index) => index).filter(index => used.has(index));
      if (!visible.length) continue;
      for (const [index, column] of columns.entries()) column.classList.toggle('executive-finance-empty-column', !used.has(index));
      for (const entry of entries) {
        entry.remaining = Array.from({length: entry.span}, (_, index) => entry.start + index).filter(index => used.has(index)).length;
        entry.cell.classList.toggle('executive-finance-empty-cell', !entry.remaining);
        entry.cell.classList.toggle('executive-finance-label-cell', entry.start === visible[0]);
        entry.cell.dataset.financeOriginalColspan = String(entry.span);
      }
      const viewport = table.closest('.executive-table-scroll');
      const display = root.id === 'reportsFinanceContent' ? compactBudget(table) : null;
      const update = () => {
        display?.();
        const available = viewport?.clientWidth || Math.max(260, document.documentElement.clientWidth - 24);
        const numeric = Math.min(52, Math.max(40, Math.floor((available - 130) / 3)));
        const label = Math.max(100, available - numeric * 3);
        const widths = new Map(visible.map((index, position) => {
          if (position === 0) return [index, label];
          if (position < 4) return [index, numeric];
          const sourceWidth = Number.parseFloat(columns[index].style.width);
          const responsive = Number.isFinite(sourceWidth)
            ? Math.min(165, Math.max(sourceWidth >= 18 ? 130 : numeric, sourceWidth * 6)) : numeric;
          return [index, responsive];
        }));
        table.style.setProperty('--finance-compact-width', String([...widths.values()].reduce((total, width) => total + width, 0)) + 'px');
        columns.forEach((column, index) => column.style.setProperty('--finance-column-width', String(widths.get(index) || numeric) + 'px'));
        for (const entry of entries) entry.cell.colSpan = mobile.matches ? Math.max(1, entry.remaining) : entry.span;
      };
      updates.push(update);
      let unlisten = () => {};
      if (typeof mobile.addEventListener === 'function' && typeof mobile.removeEventListener === 'function') {
        mobile.addEventListener('change', update);
        unlisten = () => mobile.removeEventListener('change', update);
      } else if (typeof mobile.addListener === 'function' && typeof mobile.removeListener === 'function') {
        mobile.addListener(update);
        unlisten = () => mobile.removeListener(update);
      }
      let observer;
      if (viewport && typeof ResizeObserver !== 'undefined') { observer = new ResizeObserver(update); observer.observe(viewport); }
      cleanups.push(() => { unlisten(); observer?.disconnect(); });
      update();
    }
    return {refresh() { updates.forEach(update => update()); }, cleanup() { cleanups.forEach(cleanup => cleanup()); }};
  }
  function renderFinanceModel(model) {
    financePresentation.cleanup();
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
    let sourceDetails = document.querySelector('.executive-finance-source-details');
    if (!sourceDetails) {
      sourceDetails = document.createElement('details'); sourceDetails.className = 'executive-finance-source-details';
      const summary = document.createElement('summary'); summary.textContent = 'Источник'; summary.setAttribute('aria-label', 'Источник финмодели');
      sourceDetails.append(summary, $('reportsFinanceSource'));
      $('reportsFinanceModel').querySelector('.executive-finance-actions').append(sourceDetails);
    }
    sourceDetails.hidden = !$('reportsFinanceSource').children.length;
    financePresentation = prepareFinanceTables(node);
    $('reportsFinanceDownload').hidden = model?.download_available !== true;
    $('reportsFinanceDownload').setAttribute('aria-label', 'Открыть исходный файл Excel');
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
    if (!authenticated || !authorized || !bundle || bundle.finance_model?.download_available !== true) return;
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
      const blob = await readResponseBody(response, 'blob');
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
      if (handleAccessFailure(error)) return;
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
  function containReportTables(root) {
    for (const table of root.querySelectorAll('table')) {
      if (table.parentElement.classList.contains('executive-table-scroll')) continue;
      const viewport = document.createElement('div');
      viewport.className = 'executive-table-scroll';
      viewport.tabIndex = 0;
      viewport.setAttribute('role', 'region');
      viewport.setAttribute('aria-label', table.caption?.textContent.trim() || 'Таблица отчёта, прокрутка по горизонтали');
      table.before(viewport);
      viewport.append(table);
    }
  }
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
    // Keep filters and source notes outside the table's scrolling viewport.
    containReportTables($('reportsResults'));
    // Reset only after real panels exist; clicking the old empty navigation
    // during logout makes the native helper fall back to the articles panel.
    if ($('reportBox').querySelector('[data-budget-panel="overview"]')) {
      $('reportsPanel-budget').querySelector('#budget-section-overview:not(:disabled)')?.click();
    }
    const built = typeof data.built_at === 'number' ? new Date(data.built_at < 1e12 ? data.built_at * 1000 : data.built_at) : new Date(data.built_at);
    const stored = bundle.publication;
    const cut = /^\d{4}-\d{2}-\d{2}$/.test(data.date) ? data.date.split('-').reverse().join('.') : '';
    const builtText = Number.isFinite(built.getTime()) ? 'Собрано ' + new Intl.DateTimeFormat('ru-RU', {day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Moscow'}).format(built) + ' · Москва' : 'Результаты загружены';
    $('reportsFreshness').textContent = stored
      ? 'Сохранённый отчёт на ' + cut + '. ' + builtText + '. Для новых данных нажмите «Обновить на сегодня».'
        + (stored.quality === 'partial' ? ' Часть данных не удалось подготовить. Ограничения указаны в разделах.' : '')
      : builtText;
    setProgress(100);
    $('reportsLoading').hidden = true;
    $('reportsSectionHeading').hidden = false;
    $('reportsNavigation').hidden = false;
    $('reportsResults').hidden = false;
    $('reportsCommentaryButton').hidden = false;
    $('reportsCommentaryButton').disabled = false;
    selectSection(section, {finance: financeView});
  }
  function replaceBundle(data) {
    if (!bundle) { clearResults(); renderBundle(data); return; }
    // Keep the actual old nodes and their listeners until the new view has
    // rendered successfully. Cloning HTML would discard the working controls.
    const previous = {bundle, section, financeView, financePresentation,
      commentaryResult, commentarySnapshotTicket, title: document.title,
      classes: document.documentElement.className};
    const contents = new Set([...sections.keys()].map(content).concat([
      $('reportsFinanceContent'), $('reportsFinanceSource'), $('reportsCommentaryItems'),
    ]));
    const saved = [];
    const remember = (node) => {
      saved.push({node, attributes: [...node.attributes].map(a => [a.name, a.value]), children: [...node.childNodes]});
      if (!contents.has(node)) [...node.children].forEach(remember);
    };
    remember($('reportsWorkspace'));
    remember($('reportsNavigation'));
    for (const node of contents) node.replaceChildren();
    financePresentation = {refresh() {}, cleanup() {}};
    try {
      clearResults();
      renderBundle(data);
    } catch (error) {
      try { financePresentation.cleanup(); } catch (_) { /* Restore the old view even if cleanup failed. */ }
      for (const {node, attributes, children} of saved) {
        for (const attribute of [...node.attributes]) node.removeAttribute(attribute.name);
        for (const [name, value] of attributes) node.setAttribute(name, value);
        node.replaceChildren(...children);
      }
      ({bundle, section, financeView, financePresentation, commentaryResult, commentarySnapshotTicket} = previous);
      document.title = previous.title;
      document.documentElement.className = previous.classes;
      throw error;
    }
    // The new view is committed. A retired observer cannot turn it back into
    // an apparent refresh failure or discard the newly displayed report.
    try { previous.financePresentation.cleanup(); } catch (_) { /* Retired view only. */ }
  }
  async function loadCurrent(refresh = false) {
    if (!authenticated || !authorized) return;
    const project = $('reportsProject').value;
    const date = $('reportsDate').value;
    const period = $('reportsPeriod').value;
    const keepResults = refresh && bundle?.project === project && bundle?.period === period;
    requestedContext = JSON.stringify([project, refresh ? date : 'published', period]);
    lastLoadRefresh = refresh;
    const current = invalidate();
    if (!keepResults) clearResults();
    $('reportsContextMessage').textContent = '';
    $('reportsContextMessage').classList.remove('is-notice');
    if (!project || !['week', 'month'].includes(period) || (refresh && !/^\d{4}-\d{2}-\d{2}$/.test(date))) {
      $('reportsContextMessage').textContent = refresh ? 'Выберите проект, дату обновления и период сводки.' : 'Выберите проект и период сводки.';
      return;
    }
    const controller = new AbortController();
    activeRequest = controller;
    $('reportsContext').hidden = true;
    $('reportsLoading').hidden = false;
    $('reportsLoadingTitle').textContent = refresh ? 'Обновляем отчёты проекта' : 'Открываем сохранённый отчёт';
    $('reportsCancelLoading').textContent = keepResults ? 'Остаться в сохранённом отчёте' : 'Вернуться к параметрам';
    $('reportsRefresh').disabled = true;
    setProgress(null, refresh ? 'Запрашиваем обновление' : 'Открываем сохранённый отчёт');
    const started = Date.now();
    const updateElapsed = () => {
      if (current !== epoch || controller.signal.aborted) return;
      const seconds = Math.max(0, Math.floor((Date.now() - started) / 1000));
      $('reportsLoadingElapsed').textContent = 'Прошло ' + Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
    };
    updateElapsed();
    const elapsedTimer = setInterval(updateElapsed, 1000);
    $('reportsLoadingMessage').textContent = refresh
      ? (keepResults ? 'Новая версия готовится отдельно. Сохранённый отчёт остаётся доступен.' : 'Сервер готовит новую версию отчёта на выбранную дату.')
      : 'Новая сборка не запускается. Открываем готовую версию с её датой и источниками.';
    const hardWait = refresh ? SNAPSHOT_HARD_WAIT_MS : 30000;
    const softDeadline = Date.now() + SNAPSHOT_SOFT_WAIT_MS;
    const deadline = Date.now() + hardWait;
    const timeoutMessage = refresh
      ? 'Не удалось получить обновлённый отчёт за десять минут. Сохранённую версию можно открыть отдельно.'
      : 'Не удалось открыть сохранённый отчёт. Повторите открытие; обновление автоматически не запускается.';
    let accepted = false;
    const updateWaitingMessage = (detail) => {
      if (current !== epoch || controller.signal.aborted) return;
      if (refresh && Date.now() >= softDeadline) {
        $('reportsLoadingMessage').textContent = accepted
          ? 'Новая версия ещё готовится на сервере. Сохранённый отчёт можно открыть, не дожидаясь обновления.'
          : 'Сервер пока не подтвердил обновление. Сохранённый отчёт можно открыть отдельно.';
      } else if (typeof detail === 'string' && detail) $('reportsLoadingMessage').textContent = detail;
    };
    const softTimer = refresh ? setTimeout(updateWaitingMessage, SNAPSHOT_SOFT_WAIT_MS) : undefined;
    const timer = setTimeout(() => controller.abort(), hardWait);
    let stop;
    const interrupted = new Promise((resolve, reject) => {
      stop = () => reject(new DOMException('Aborted', 'AbortError'));
      controller.signal.addEventListener('abort', stop, {once: true});
    });
    const checkDeadline = () => {
      if (Date.now() >= deadline || controller.signal.aborted) throw new Error(timeoutMessage);
    };
    try {
      await Promise.race([interrupted, (async () => {
        const body = refresh ? {project, date, period} : {project, period};
        let data = await api(refresh ? 'refresh' : 'prepared', {body, signal: controller.signal});
        if (current !== epoch) return;
        checkDeadline();
        const ticket = data.ticket;
        if (typeof ticket !== 'string' || !ticket) throw new Error('Сервер не подтвердил запрос отчёта. Повторите открытие.');
        accepted = true;
        setProgress(null, refresh ? 'Сервер готовит новую версию' : 'Открываем сохранённый отчёт');
        while (data.pending === true) {
          updateWaitingMessage(data.detail);
          await waitForResult(controller.signal);
          checkDeadline();
          data = await api('result', {body: {ticket}, signal: controller.signal});
          if (current !== epoch) return;
          checkDeadline();
          if (data.ticket !== ticket) throw new Error('Отчёт не соответствует выбранному запросу. Повторите открытие.');
        }
        const publication = data.publication;
        if (data.pending !== false || data.ticket !== ticket || data.project !== project || data.period !== period
          || !/^\d{4}-\d{2}-\d{2}$/.test(data.date) || (refresh && data.date !== date)
          || !publication || Array.isArray(publication)
          || !['date', 'built_at', 'quality', 'failures'].every((key) => Object.prototype.hasOwnProperty.call(publication, key))
          || publication.date !== data.date || !['complete', 'partial'].includes(publication.quality)
          || typeof publication.built_at !== 'number' || !Number.isFinite(publication.built_at)
          || !data.sections || !Array.from(sections.keys()).every((key) => Object.prototype.hasOwnProperty.call(data.sections, key))) {
          throw new Error('Отчёт не соответствует выбранному проекту, периоду или сохранённой дате. Повторите открытие.');
        }
        setProgress(null, 'Отображаем отчёт');
        cancelMarket();
        replaceBundle(data);
      })()]);
    } catch (error) {
      if (current !== epoch) return;
      if (handleAccessFailure(error)) return;
      const message = controller.signal.aborted ? timeoutMessage : errorMessage(error);
      if (keepResults && bundle) {
        $('reportsLoading').hidden = true;
        $('reportsContextMessage').textContent = 'Обновление не завершено. Показан сохранённый отчёт. ' + message;
      } else {
        clearResults();
        if (error.code === 'not_prepared') {
          $('reportsContextMessage').classList.add('is-notice');
          $('reportsContextMessage').textContent = 'Сохранённый отчёт ещё не подготовлен. Можно обновить его на выбранную дату.';
        } else {
          $('reportsFailureMessage').textContent = message;
          $('reportsFailure').hidden = false;
        }
      }
    } finally {
      clearTimeout(softTimer);
      clearTimeout(timer);
      clearInterval(elapsedTimer);
      controller.signal.removeEventListener('abort', stop);
      if (current === epoch) {
        activeRequest = undefined;
        $('reportsResults').removeAttribute('aria-busy');
        $('reportsRefresh').disabled = false;
      }
    }
  }
  $('reportsContext').addEventListener('submit', (event) => { event.preventDefault(); loadCurrent(false); });
  $('reportsRebuild').addEventListener('click', () => loadCurrent(true));
  $('reportsRefresh').querySelector('span').textContent = 'Обновить на сегодня';
  $('reportsRefresh').setAttribute('aria-label', 'Обновить все отчёты проекта на сегодня');
  $('reportsRefresh').addEventListener('click', () => { $('reportsDate').value = $('reportsDate').max; loadCurrent(true); });
  $('reportsRetry').addEventListener('click', () => loadCurrent(lastLoadRefresh));
  $('reportsCancelLoading').addEventListener('click', () => {
    invalidate();
    requestedContext = undefined;
    if (bundle) {
      $('reportsLoading').hidden = true;
      $('reportsContextMessage').textContent = 'Показан сохранённый отчёт. Новую версию можно открыть позднее.';
      $('reportsContextMessage').classList.add('is-notice');
      $('reportsRefresh').disabled = false;
    } else {
      clearResults();
      $('reportsProject').focus();
    }
    $('reportsResults').removeAttribute('aria-busy');
  });
  $('reportsCommentaryButton').addEventListener('click', requestCommentary);
  $('reportsCommentaryRetry').addEventListener('click', requestCommentary);
  $('reportsNavigation').addEventListener('click', (event) => {
    const link = event.target.closest('a[data-section]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    if (section !== link.dataset.section || financeView) selectSection(link.dataset.section, {history: true, scroll: true});
  });
  $('reportsHome').addEventListener('click', (event) => { if (authenticated && authorized) { event.preventDefault(); selectSection('report', {history: true, scroll: true}); } });
  $('reportsChangeProject').addEventListener('click', () => { invalidate(); requestedContext = undefined; clearResults(); selectSection('report', {history: true, scroll: true}); $('reportsProject').focus(); });
  $('reportsResults').addEventListener('click', (event) => {
    if (event.target.closest('[data-executive-market-refresh]')) {
      event.preventDefault();
      requestMarket();
      return;
    }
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
  // The frame deliberately has opaque origin, no storage and no API rights.
  // Accept only bounded height reports from the currently displayed frame.
  window.addEventListener('message', (event) => {
    const frame = $('reportsContent-market').querySelector('iframe[data-market-snapshot]');
    const message = event.data;
    if (!bundle || !frame || event.origin !== 'null' || event.source !== frame.contentWindow
      || message?.type !== 'developaid-market-height' || !Number.isInteger(message.height)) return;
    if (message.height >= 160 && message.height <= 50000) frame.style.height = message.height + 'px';
  });
  window.addEventListener('popstate', () => { const key = readSection(); selectSection(key, {finance: readFinanceView(key), scroll: true}); });
  function suspendSession() {
    backgrounded = true;
    clearTimeout(heartbeatTimer);
    clearTimeout(authPollTimer);
    cancelSessionCheck();
    // iOS can leave an in-flight fetch unresolved while another app is open.
    // Its old callbacks must not block or replace the next live session check.
    authEpoch += 1;
    authRequest?.abort();
    authRequest = undefined;
    resumeAfterAuth = false;
    $('reportsTelegramStart').disabled = false;
    $('reportsTelegramStartLabel').textContent = 'Войти через Telegram';
    $('reportsAuthClaim').disabled = false;
    if (authenticated) {
      $('reportsWorkspace').hidden = true;
      $('reportsNavigation').hidden = true;
      if (authorized) $('reportsBoot').hidden = false;
    }
  }
  function resumeSession() {
    if (document.hidden) return;
    if (backgrounded) {
      backgrounded = false;
      cancelSessionCheck();
    }
    checkSession({block: true});
  }
  window.addEventListener('pagehide', suspendSession);
  window.addEventListener('pageshow', (event) => {
    if (event.persisted || backgrounded) { clearPrivateView(); resumeSession(); }
  });
  window.addEventListener('focus', resumeSession);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) suspendSession();
    else resumeSession();
  });
  window.history.replaceState(null, '', '/reports/?section=' + section + (financeView ? '&detail=finance' : ''));
  selectSection(section, {finance: financeView});

  function connection() {
    const online = navigator.onLine;
    $('reportsConnection').classList.toggle('is-offline', !online);
    $('reportsConnection').replaceChildren(Object.assign(document.createElement('span'), {ariaHidden: 'true'}), document.createTextNode(online ? 'Есть подключение' : 'Нет подключения'));
    $('reportsOffline').hidden = online;
    if (!online) {
      clearTimeout(heartbeatTimer); clearTimeout(authPollTimer);
      if (authenticated) blockPrivateSession('Нет подключения. Для просмотра отчётов нужно проверить доступ на сервере.');
    }
  }
  window.addEventListener('online', () => { connection(); checkSession({block: true}); });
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

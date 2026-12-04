/* Present the existing renderer's cells. No financial parsing, aggregation,
   requests, persistent storage or additional access decision lives here. */
(() => {
  'use strict';
  const fieldNames = new Map([
    ['Статья бюджета', 'article'], ['Коды РСС', 'codes'], ['План месяца', 'plan'],
    ['Оплачено', 'fact'], ['Осталось', 'remaining'], ['Выполнено', 'share'],
  ]);
  const prepared = new WeakSet();
  const state = {view: null, query: '', overruns: false, section: 'overview'};
  let detail;
  let navigation;

  window.closeReportsBudgetDetail = () => {
    if (!detail) return;
    const previous = detail;
    detail = null;
    previous.close();
    previous.remove();
  };

  function showDetail(record, headers, source) {
    window.closeReportsBudgetDetail();
    const dialog = document.createElement('dialog');
    detail = dialog;
    dialog.className = 'budget-detail';
    dialog.setAttribute('aria-labelledby', 'budgetDetailTitle');
    const top = document.createElement('div');
    top.className = 'budget-detail-top';
    const caption = document.createElement('span');
    caption.textContent = record.row.classList.contains('total') ? 'ИТОГОВАЯ СТРОКА'
      : record.row.classList.contains('chapter') ? 'ГЛАВА БЮДЖЕТА' : 'СТАТЬЯ БЮДЖЕТА';
    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'budget-detail-close';
    close.textContent = '×';
    close.setAttribute('aria-label', 'Закрыть статью');
    close.addEventListener('click', () => dialog.close());
    top.append(caption, close);
    const title = document.createElement('h2');
    title.id = 'budgetDetailTitle';
    title.textContent = record.label;
    const values = document.createElement('dl');
    for (const header of headers) {
      if (header.field === 'article') continue;
      const item = document.createElement('div');
      const label = document.createElement('dt');
      label.textContent = header.label;
      const value = document.createElement('dd');
      value.textContent = record.cells.get(header.field).textContent.trim() || '—';
      item.append(label, value);
      values.append(item);
    }
    const note = document.createElement('details');
    note.className = 'budget-detail-source';
    const summary = document.createElement('summary');
    summary.textContent = 'Источники и пояснения';
    const sourceText = document.createElement('p');
    sourceText.textContent = source;
    note.append(summary, sourceText);
    const meaning = document.createElement('p');
    meaning.className = 'budget-detail-note';
    meaning.textContent = 'Остаток — план минус оплачено. Отрицательный остаток означает перерасход.';
    dialog.append(top, title, values, meaning, note);
    dialog.addEventListener('close', () => {
      if (detail === dialog) detail = null;
      dialog.remove();
    });
    dialog.addEventListener('click', (event) => {
      if (event.target !== dialog) return;
      const box = dialog.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close();
    });
    document.body.append(dialog);
    dialog.showModal();
  }

  window.setupReportsBudgetTable = (table) => {
    if (prepared.has(table)) return;
    function originalTable() {
      prepared.add(table);
      const notice = document.createElement('p');
      notice.className = 'budget-filter-status';
      notice.setAttribute('role', 'status');
      notice.textContent = 'У этой таблицы другой состав столбцов. Показан полный вид исходного отчёта.';
      table.before(notice);
    }
    const headerRow = Array.from(table.rows).find((row) => row.querySelector('th'));
    if (!headerRow) return;
    const headers = Array.from(headerRow.cells, (cell) => {
      const label = cell.textContent.trim();
      return {cell, label, field: fieldNames.get(label)};
    });
    // Unknown table formats stay intact. Match declared column names, never
    // guess a money field by its position, formatting or a neighbouring value.
    if (headers.length !== fieldNames.size || headers.some((item) => !item.field)
      || new Set(headers.map((item) => item.field)).size !== fieldNames.size) { originalTable(); return; }
    const rows = Array.from(table.rows).filter((row) => row.querySelector('td'));
    if (rows.some((row) => row.cells.length !== headers.length)) { originalTable(); return; }
    prepared.add(table);
    table.classList.add('budget-table');
    headerRow.classList.add('budget-table-head');
    for (const header of headers) header.cell.dataset.budgetField = header.field;
    const records = rows.map((row) => {
      const cells = new Map();
      for (let i = 0; i < row.cells.length; i++) {
        row.cells[i].dataset.budgetField = headers[i].field;
        row.cells[i].dataset.label = headers[i].label;
        cells.set(headers[i].field, row.cells[i]);
      }
      return {row, cells, label: cells.get('article').textContent.trim()};
    });
    const context = table.closest('[data-budget-panel="articles"]') || table.closest('.keep');
    const source = context ? Array.from(context.querySelectorAll('.sub, p.note'),
      (node) => node.textContent.trim()).filter(Boolean).join('\n\n') : '';
    for (const record of records) {
      const cell = record.cells.get('article');
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'budget-row-open';
      button.setAttribute('aria-haspopup', 'dialog');
      button.setAttribute('aria-label', record.label + ': открыть подробности');
      button.title = record.label;
      const label = document.createElement('span');
      label.append(...cell.childNodes);
      const arrow = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      arrow.setAttribute('viewBox', '0 0 16 16');
      arrow.setAttribute('aria-hidden', 'true');
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', 'm6 3 5 5-5 5');
      arrow.append(path);
      button.append(label, arrow);
      cell.append(button);
      button.addEventListener('click', () => showDetail(record, headers, source));
    }

    const tools = document.createElement('div');
    tools.className = 'budget-tools';
    const views = document.createElement('div');
    views.className = 'budget-views';
    views.setAttribute('role', 'group');
    views.setAttribute('aria-label', 'Столбцы бюджета');
    const buttons = new Map();
    for (const [view, label] of [['compare', 'План и факт'], ['remaining', 'Остатки'], ['full', 'Все столбцы']]) {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = label;
      button.addEventListener('click', () => { state.view = view; setView(view); });
      views.append(button);
      buttons.set(view, button);
    }
    const filters = document.createElement('div');
    filters.className = 'budget-filters';
    const search = document.createElement('input');
    search.type = 'search';
    search.placeholder = 'Найти статью';
    search.setAttribute('aria-label', 'Найти статью бюджета');
    search.value = state.query;
    const overruns = document.createElement('button');
    overruns.type = 'button';
    overruns.textContent = 'Перерасход';
    overruns.setAttribute('aria-pressed', String(state.overruns));
    const status = document.createElement('p');
    status.className = 'budget-filter-status';
    status.setAttribute('role', 'status');
    function filter() {
      const query = state.query.trim().toLocaleLowerCase('ru-RU');
      let found = false;
      for (const record of records) {
        const visible = (!query || record.label.toLocaleLowerCase('ru-RU').includes(query))
          && (!state.overruns || record.row.classList.contains('over'));
        record.row.hidden = !visible;
        found = found || visible;
      }
      status.textContent = !found ? 'По текущему фильтру строк нет.'
        : state.overruns || query ? 'Показаны выбранные строки. Чтобы увидеть все итоги, уберите фильтр.' : '';
    }
    search.addEventListener('input', () => { state.query = search.value; filter(); });
    overruns.addEventListener('click', () => {
      state.overruns = !state.overruns;
      overruns.setAttribute('aria-pressed', String(state.overruns));
      filter();
    });
    filters.append(search, overruns);
    const hint = document.createElement('p');
    hint.className = 'budget-table-hint';
    hint.textContent = 'Нажмите статью, чтобы увидеть коды РСС, остаток и процент выполнения.';
    tools.append(views, filters, status);
    table.before(tools);
    table.after(hint);
    function setView(view) {
      table.dataset.budgetView = view;
      for (const [key, button] of buttons) button.setAttribute('aria-pressed', String(key === view));
    }
    const mobile = matchMedia('(max-width: 640px)');
    setView(state.view || (mobile.matches ? 'compare' : 'full'));
    filter();
  };

  window.hideReportsBudgetNavigation = () => { if (navigation) navigation.root.hidden = true; };
  window.setupReportsBudgetDashboard = (box) => {
    const panels = Array.from(box.querySelectorAll('[data-budget-panel]'));
    if (!panels.length) return;
    const overview = panels.find((panel) => panel.dataset.budgetPanel === 'overview');
    const table = box.querySelector('table.budget-table');
    // The renderer explicitly marks its authoritative whole total. Never pick
    // a subtotal by row order or add visible rows in the browser.
    const totals = table?.querySelectorAll('tr[data-budget-total="true"]');
    const total = totals?.length === 1 ? totals[0] : undefined;
    if (overview && total && !overview.querySelector('.budget-overview')) {
      const read = (field) => total.querySelector(`[data-budget-field="${field}"]`)?.textContent.trim();
      if (['article', 'plan', 'fact', 'remaining', 'share'].every((field) => read(field) !== undefined)) {
        const summary = document.createElement('div');
        summary.className = 'budget-overview';
        const title = document.createElement('h2');
        title.className = 'budget-overview-title';
        title.textContent = read('article');
        const metrics = document.createElement('div');
        metrics.className = 'budget-metrics';
        for (const [field, label] of [['plan', 'План месяца'], ['fact', 'Оплачено']]) {
          const item = document.createElement('div');
          item.className = 'budget-metric budget-metric-' + field;
          const name = document.createElement('span');
          name.textContent = label;
          const value = document.createElement('strong');
          value.dataset.budgetMetric = field;
          value.textContent = read(field);
          item.append(name, value);
          metrics.append(item);
        }
        const remaining = document.createElement('div');
        remaining.className = 'budget-overview-remaining';
        for (const [field, label] of [['remaining', 'Осталось'], ['share', 'Выполнено']]) {
          const item = document.createElement('span');
          item.append(document.createTextNode(label + ' '));
          const value = document.createElement('strong');
          value.dataset.budgetMetric = field;
          value.textContent = read(field);
          item.append(value);
          remaining.append(item);
        }
        const context = table.closest('[data-budget-panel="articles"]') || table.closest('.keep');
        const source = context?.querySelector('.sub');
        const date = document.createElement('p');
        date.className = 'budget-overview-date';
        date.textContent = source?.textContent.trim() || '';
        const notes = context ? Array.from(context.querySelectorAll('p.note'), (node) => node.textContent.trim()).join('\n\n') : '';
        summary.append(title, date, metrics, remaining);
        for (const warning of context?.querySelectorAll('p.note.warn') || []) {
          const text = document.createElement('p');
          text.className = 'budget-overview-warning';
          text.setAttribute('role', 'status');
          text.textContent = warning.textContent;
          summary.append(text);
        }
        if (notes) {
          const details = document.createElement('details');
          details.className = 'budget-detail-source';
          const label = document.createElement('summary');
          label.textContent = 'Что входит в итог и откуда взят факт';
          const text = document.createElement('p');
          text.textContent = notes;
          details.append(label, text);
          summary.append(details);
        }
        overview.prepend(summary);
      }
    }
    for (const panel of panels.filter((item) => item.dataset.budgetPanel === 'months')) {
      if (panel.querySelector('svg.chart') && !panel.querySelector('.budget-history-hint')) {
        const hint = document.createElement('p');
        hint.className = 'budget-history-hint';
        hint.textContent = 'Графики можно прокручивать по горизонтали.';
        panel.prepend(hint);
      }
      for (const svg of panel.querySelectorAll('svg.chart')) {
        if (svg.parentElement.classList.contains('budget-chart-scroll')) continue;
        const scroll = document.createElement('div');
        scroll.className = 'budget-chart-scroll';
        scroll.tabIndex = 0;
        scroll.setAttribute('role', 'region');
        scroll.setAttribute('aria-label', svg.getAttribute('aria-label') || 'График бюджета по месяцам');
        svg.before(scroll);
        scroll.append(svg);
      }
    }
    if (!navigation) {
      const root = document.createElement('nav');
      root.className = 'budget-sections';
      root.setAttribute('role', 'tablist');
      root.setAttribute('aria-label', 'Представления бюджета');
      const buttons = new Map();
      for (const [key, name] of [['overview', 'Обзор'], ['articles', 'Статьи'], ['months', 'По месяцам']]) {
        const button = document.createElement('button');
        button.type = 'button';
        button.id = 'budget-section-' + key;
        button.setAttribute('role', 'tab');
        button.textContent = name;
        button.addEventListener('click', () => { state.section = key; showSection(); });
        root.append(button);
        buttons.set(key, button);
      }
      root.addEventListener('keydown', (event) => {
        if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
        const available = Array.from(buttons.values()).filter((button) => !button.disabled);
        const current = available.indexOf(document.activeElement);
        if (current < 0 || !available.length) return;
        event.preventDefault();
        const index = event.key === 'Home' ? 0 : event.key === 'End' ? available.length - 1
          : (current + (event.key === 'ArrowRight' ? 1 : -1) + available.length) % available.length;
        available[index].click();
        available[index].focus();
      });
      box.before(root);
      navigation = {root, buttons, box};
    }
    navigation.root.hidden = false;
    function showSection() {
      const currentPanels = Array.from(navigation.box.querySelectorAll('[data-budget-panel]'));
      for (const [key, button] of navigation.buttons) {
        const targets = currentPanels.filter((panel) => panel.dataset.budgetPanel === key);
        button.disabled = !targets.some((panel) => panel.children.length || panel.textContent.trim());
        targets.forEach((panel, index) => {
          panel.id = `budget-panel-${key}-${index}`;
          panel.setAttribute('role', 'tabpanel');
          panel.setAttribute('aria-labelledby', button.id);
        });
        button.setAttribute('aria-controls', targets.map((panel) => panel.id).join(' '));
      }
      if (navigation.buttons.get(state.section)?.disabled) state.section = 'articles';
      for (const [key, button] of navigation.buttons) {
        const active = key === state.section;
        button.setAttribute('aria-selected', String(active));
        button.tabIndex = active ? 0 : -1;
      }
      for (const panel of currentPanels) {
        const active = panel.dataset.budgetPanel === state.section && Boolean(panel.children.length || panel.textContent.trim());
        panel.hidden = !active;
        panel.classList.toggle('budget-active-panel', active);
      }
      navigation.box.dataset.budgetSection = state.section;
    }
    showSection();
  };
})();

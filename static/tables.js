// Size each table against its own panel, including after font, sidebar and page changes.
(() => {
  'use strict';

  // Higher priorities stay visible longer. Django names its headers "column-<field>".
  const priority = {
    kind: 1, frequency: 1, refunded: 1, event_id: 1, time: 1,
    number: 2, plan: 2, owner: 2,
    due: 4, next: 4, date: 4, client: 4, party: 4, email: 4,
    status: 5, access: 5, decision: 5, action: 5,
    amount: 6, price: 6, total: 6,
  };
  function field(header) {
    const column = [...header.classList].find(name => name.startsWith('column-'));
    return header.dataset.field || column?.slice(7);
  }

  // Keep the original cells in place for sorting, printing and wider layouts.
  function addDisclosure(row, primary, headers, hidden) {
    const cell = row.cells[primary];
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'row-fields';
    button.setAttribute('aria-label', 'Additional fields for ' + cell.textContent.trim());
    button.setAttribute('aria-expanded', 'false');
    cell.classList.add('has-fields');
    cell.prepend(button);
    let detail;
    button.addEventListener('click', () => {
      if (detail) {
        detail.remove();
        detail = null;
      } else {
        detail = document.createElement('tr');
        detail.className = 'additional-fields';
        const content = detail.insertCell();
        content.colSpan = headers.length - hidden.length;
        const list = document.createElement('dl');
        for (const i of hidden) {
          const label = document.createElement('dt');
          const value = document.createElement('dd');
          const header = headers[i].querySelector('.text') || headers[i];
          label.textContent = header.textContent.trim();
          const source = row.cells[i];
          value.textContent = source.textContent.trim() || source.querySelector('img')?.alt || '—';
          list.append(label, value);
        }
        content.append(list);
        row.after(detail);
      }
      button.setAttribute('aria-expanded', String(Boolean(detail)));
    });
  }

  function fit(table) {
    const width = table.parentElement.clientWidth;
    const firstRow = table.tHead.rows[0];
    if (!width || !firstRow?.cells.length) return;
    const headers = [...firstRow.cells];
    table.querySelectorAll('.row-fields, .additional-fields').forEach(el => el.remove());
    table.querySelectorAll('.folded, .has-fields').forEach(el => el.classList.remove('folded', 'has-fields'));
    table.classList.remove('dense', 'wrap-fields');
    if (table.offsetWidth <= width) return;
    table.classList.add('dense');
    if (table.offsetWidth <= width) return;

    const primary = headers[0].classList.contains('action-checkbox-column') ? 1 : 0;
    const rows = [...table.tBodies[0].rows].filter(row => row.cells.length === headers.length);
    // Never fold the identity, final column, ledger amount or editable fields.
    const optional = [];
    for (let i = primary + 1; i < headers.length - 1; i++) {
      if (headers[i].classList.contains('amount')) continue;
      if (rows.some(row => row.cells[i].querySelector('input:not([type="hidden"]), select, textarea'))) continue;
      optional.push(i);
    }
    const rank = i => priority[field(headers[i])] ?? 3;
    optional.sort((a, b) => rank(a) - rank(b) || b - a);
    const hidden = [];
    // Customer rows already have a View bill action. Admin rows can expand in place.
    if (!table.closest('#ledger') && optional.length) {
      rows.forEach(row => addDisclosure(row, primary, headers, hidden));
    }
    for (const i of optional) {
      headers[i].classList.add('folded');
      rows.forEach(row => row.cells[i].classList.add('folded'));
      hidden.push(i);
      if (table.offsetWidth <= width) break;
    }
    hidden.sort((a, b) => a - b);
    if (table.offsetWidth > width) table.classList.add('wrap-fields');
  }

  document.querySelectorAll('table').forEach(table => {
    if (!table.tHead || !table.tBodies.length) return;
    table.classList.add('fit-table');
    let lastWidth;
    const resize = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width === lastWidth) return;
      lastWidth = entry.contentRect.width;
      fit(table);
    });
    resize.observe(table.parentElement);
    // The ledger rebuilds its headers and body together on each search, sort or page.
    if (table.closest('#ledger')) {
      new MutationObserver(() => fit(table)).observe(table.tHead, { childList: true, subtree: true });
    }
    document.fonts.ready.then(() => fit(table));
  });
})();

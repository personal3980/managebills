'use strict';
const workspace = document.querySelector('#workspace').dataset;
const params = new URLSearchParams(location.search);
const currency = new Intl.NumberFormat(workspace.currency === 'INR' ? 'en-IN' : 'en-US', {
  style: 'currency',
  currency: workspace.currency,
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const icon = (name) => $('<i>').attr('data-lucide', name);
const post = (url, data, options = {}) =>
  $.ajax({
    url,
    data,
    method: 'POST',
    headers: { 'X-CSRFToken': $('[name=csrfmiddlewaretoken]').val() },
    ...options,
  });
const dateLabel = (value) =>
  new Date(value + 'T12:00:00').toLocaleDateString('en-GB', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });
const titles = {
  overview: ['Dashboard', 'A snapshot of your bills and balances.'],
  receivable: ['Receivables', 'Track invoices and outstanding customer balances.'],
  payable: ['Payables', 'Manage bills you owe to suppliers.'],
  due: ['Due bills', 'Unpaid bills due today or earlier.'],
  disputes: ['Disputes', 'Review open disputes and resolve outstanding issues.'],
  recurring: ['Recurring payments', 'Upcoming dates projected from recurring payables.'],
  future: ['Future bills', 'Documents dated after today. Excluded from current balances.'],
  imports: ['Imports', 'Check progress, review bills and download errors.'],
  chat: ['AI assistant', 'Ask questions about your workspace.'],
  reports: ['Reports', 'Download statements and dated entries as PDF or CSV.'],
  billing: ['Plan & billing', 'Manage your plan and review payments.'],
};
let section, sort, desc, page, pages, bills, chart, pending, debounce, toastTimeout;
function notify(message) {
  $('#toast').text(message).prop('hidden', false);
  clearTimeout(toastTimeout);
  toastTimeout = setTimeout(() => $('#toast').prop('hidden', true), 5000);
}
function failure(xhr) {
  if (xhr.status === 403) location.assign('/login/');
  else notify(xhr.responseJSON?.error || 'Something went wrong. Please try again.');
}
function navigate(name) {
  section = Object.hasOwn(titles, name) ? name : 'overview';
  const [title, subtitle] = titles[section];
  document.title = title + ' · ManageBills';
  $('.current').text(title);
  $('#subtitle').text(subtitle);
  $('nav a')
    .removeClass('active')
    .filter('[href="?section=' + section + '"]')
    .addClass('active');
  const panel = ['reports', 'billing', 'chat', 'imports'].includes(section) ? section : 'ledger';
  $('.content>section').prop('hidden', true);
  $('#' + panel).prop('hidden', false);
  if (panel !== 'ledger') return;
  page = 1;
  sort = section === 'recurring' ? 'next' : 'issued';
  desc = section !== 'recurring';
  $('#filter').val(params.get('status') || '');
  $('#table-name').text(section === 'overview' ? 'Recent bills' : title);
  $('#chart-title').text(section === 'overview' ? 'Bill activity' : title + ' by issue month');
  loadLedger();
}
function loadLedger() {
  if (pending) pending.abort();
  pending = $.getJSON('/api/ledger/', {
    section,
    page,
    sort,
    desc,
    q: $('#search').val(),
    months: $('#months').val(),
    status: $('#filter').val() || '',
  })
    .done((data) => {
      page = data.page;
      pages = data.pages;
      bills = data.rows;
      data.metrics.forEach(({ value, count }, i) => {
        const tile = $('.cards a').eq(i);
        tile.find('strong').text(currency.format(value));
        tile
          .find('small')
          .text(
            count +
              ' ' +
              ['open', 'open', 'overdue', 'disputed'][i] +
              ' bill' +
              (count === 1 ? '' : 's'),
          );
      });
      $('#chart-title').text(data.measure + ' · filtered');
      $('#months option').each(function () {
        this.textContent =
          (['future', 'recurring'].includes(section) ? 'Next ' : 'Last ') + this.value + ' months';
      });
      renderChart(data.chart);
      renderTable(data.total);
    })
    .fail((xhr) => {
      if (xhr.statusText !== 'abort') failure(xhr);
    });
}
function renderChart(series) {
  const ctx = document.querySelector('#plot').getContext('2d');
  if (chart) chart.destroy();
  const labels = Object.keys(series).map((date) =>
    new Date(date + '-01T12:00:00').toLocaleString('en', { month: 'short' }),
  );
  const datasets = [];
  $('.legend').empty();
  for (const [key, label, color] of [
    ['receivable', 'Receivables', '#5949e8'],
    ['payable', 'Payables', '#16b698'],
  ]) {
    if (
      (['payable', 'recurring'].includes(section) && key === 'receivable') ||
      (section === 'receivable' && key === 'payable')
    )
      continue;
    const fill = ctx.createLinearGradient(0, 0, 0, 200);
    fill.addColorStop(0, color + '31');
    fill.addColorStop(1, color + '00');
    datasets.push({
      label,
      data: Object.values(series).map((month) => month[key]),
      fill: true,
      tension: 0.36,
      borderColor: color,
      borderWidth: 2.6,
      backgroundColor: fill,
      pointRadius: 3,
      pointHoverRadius: 5,
      pointBackgroundColor: color,
      pointBorderColor: 'white',
      pointBorderWidth: 1.5,
    });
    $('.legend').append($('<span>').text(label).css('--color', color));
  }
  const ticks = { color: '#8890a4', font: { family: 'Inter', size: 11 }, padding: 7 };
  chart = new Chart(ctx, {
    type: 'line',
    data: { labels, datasets },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: { label: (point) => point.dataset.label + ' ' + currency.format(point.raw) },
        },
      },
      scales: {
        x: { grid: { display: false }, ticks, border: { display: false } },
        y: {
          beginAtZero: true,
          ticks: { ...ticks, maxTicksLimit: 5, callback: (v) => (v >= 1000 ? v / 1000 + 'k' : v) },
          border: { display: false, dash: [4, 4] },
          grid: { color: '#e9ecf4', drawTicks: false },
        },
      },
    },
  });
}
function renderTable(total) {
  const recurring = section === 'recurring',
    disputes = section === 'disputes';
  const columns = [
    ['party', 'Party'],
    ['number', 'Bill no.'],
    recurring ? ['', 'Frequency'] : ['kind', 'Type'],
    recurring ? ['next', 'Next date'] : ['due', 'Due date'],
    ['', 'Status'],
    disputes
      ? ['disputed', 'Disputed']
      : recurring
        ? ['projected', 'Scheduled']
        : ['balance', 'Balance'],
    ['', ''],
  ];
  const head = $('thead tr').empty(),
    body = $('tbody').empty();
  columns.forEach(([key, label], i) => {
    const cell = $('<th>')
      .toggleClass('amount', i === 5)
      .appendTo(head);
    if (!key) return cell.text(label);
    $('<button>')
      .text(label)
      .append(icon(sort === key ? (desc ? 'arrow-down' : 'arrow-up') : 'arrow-up-down'))
      .on('click', () => {
        desc = sort === key ? !desc : false;
        sort = key;
        page = 1;
        loadLedger();
      })
      .appendTo(cell);
  });
  const colors = [
    ['#e9f2ff', '#3066bf'],
    ['#ffeddd', '#c16620'],
    ['#eeeaff', '#664fcd'],
    ['#e0f7f1', '#147e69'],
    ['#fdeaf2', '#be4671'],
  ];
  bills.forEach((b) => {
    const tr = $('<tr>').attr('data-id', b.id).appendTo(body);
    const cell = () => $('<td>').appendTo(tr);
    const [bg, fg] = colors[b.id % colors.length];
    const initials = b.party
      .split(/\s+/)
      .slice(0, 2)
      .map((s) => s[0])
      .join('')
      .toUpperCase();
    cell().append(
      $('<span class="initial">').css({ background: bg, color: fg }).text(initials),
      document.createTextNode(b.party),
    );
    cell().text(b.number);
    const out = b.kind === 'payable';
    if (recurring) cell().text(b.recurring);
    else
      cell().append(
        $('<span class="type">')
          .toggleClass('out', out)
          .text(out ? 'Payable' : 'Receivable')
          .prepend(icon(out ? 'arrow-up-right' : 'arrow-down-left')),
      );
    cell().text(dateLabel(recurring ? b.next : b.due));
    cell().append($('<span class="status">').addClass(b.status.toLowerCase()).text(b.status));
    cell()
      .addClass('amount')
      .text(currency.format(disputes ? b.disputed : recurring ? b.projected : b.balance));
    cell().append(
      $('<button class="icon">')
        .attr('aria-label', 'View ' + b.number)
        .append(icon('ellipsis')),
    );
    tr.on('click', () => details(b));
  });
  $('.empty').prop('hidden', Boolean(total));
  $('#summary').text(
    total ? (page - 1) * 8 + 1 + '–' + Math.min(page * 8, total) + ' of ' + total + ' bills' : '0 bills',
  );
  $('#page').text(page + ' / ' + pages);
  $('#prev').prop('disabled', page <= 1);
  $('#next').prop('disabled', page >= pages);
  lucide.createIcons();
}
$('#search').on('input', () => {
  clearTimeout(debounce);
  debounce = setTimeout(() => {
    page = 1;
    loadLedger();
  }, 240);
});
$('#months,#filter').on('change', () => {
  page = 1;
  loadLedger();
});
$('#prev,#next').on('click', (e) => {
  page += e.currentTarget.id === 'next' ? 1 : -1;
  loadLedger();
});
$('#menu,.shade').on('click', () => $('body').toggleClass('collapsed'));
$('.close').on('click', function () {
  this.closest('dialog').close();
});
$('[data-open]').on('click', () => {
  $('body').removeClass('collapsed');
  $('#upload .error').empty();
  $('#upload')[0].showModal();
});
$('.pick').on('click', async function () {
  const link = this.previousElementSibling;
  const error = $('#upload .error').empty();
  const buttons = $('.pick, #file-form button').prop('disabled', true);
  try {
    const response = await fetch(link.href);
    if (!response.ok || response.redirected) throw new Error();
    const transfer = new DataTransfer();
    transfer.items.add(new File([await response.blob()], link.download));
    $('#file')[0].files = transfer.files;
    $('#file').trigger('change');
    $('#file-form')[0].scrollIntoView({ block: 'nearest' });
  } catch {
    error.text('Could not select the file. Download it and choose it from your device.');
  } finally {
    buttons.prop('disabled', false);
  }
});
$('#file').on('change', function () {
  $('#upload .error').empty();
  $('#file-name').text(this.files[0]?.name || 'Choose a file or drop it here');
});
let detailRequest;
function details(row) {
  if (detailRequest) detailRequest.abort();
  detailRequest = $.getJSON('/bills/' + row.id + '/')
    .done((data) => displayDetails(data.bill, data))
    .fail((xhr) => {
      if (xhr.statusText !== 'abort') failure(xhr);
    });
}
function displayDetails(b, data) {
  $('#details .error').empty();
  const paper = $('.bill-paper').toggleClass('purchase', b.kind === 'payable');
  const sale = b.kind === 'receivable';
  const amount = new Intl.NumberFormat(workspace.currency === 'INR' ? 'en-IN' : 'en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  paper.find('.business-role').text(sale ? 'Issued by' : 'Billed to');
  paper
    .find('.paper-type')
    .text(
      b.source_type.includes('voucher')
        ? b.source_type.replace('_', ' ')
        : sale
          ? 'Invoice'
          : 'Purchase bill',
    );
  paper.find('.paper-ref').text(b.number);
  paper.find('.party-role').text(sale ? 'Bill to' : 'Supplier');
  paper.find('.party-name').text(b.party);
  paper
    .find('.status')
    .attr('class', 'status ' + b.status.toLowerCase())
    .text(b.status);
  paper.find('.issued-date').text(dateLabel(b.issued));
  paper.find('.due-date').text(dateLabel(b.due));
  paper.find('.charge-description').text(b.description || b.category);
  const tags = [b.description && b.category, b.recurring !== 'none' && b.recurring].filter(Boolean);
  paper.find('.charge-category').text(tags.join(' · '));
  paper.find('.charge-total').text(amount.format(b.total));
  paper.find('.paid-label').text(sale ? 'Payment received' : 'Amount paid');
  paper.find('.charge-paid').text(amount.format(b.paid));
  paper.find('.charge-balance').text(workspace.currency + ' ' + amount.format(b.balance));
  paper
    .find('.dispute-note')
    .text(Number(b.disputed) ? currency.format(b.disputed) + ' of this balance is under dispute.' : '');
  $('#bill-link').attr('href', '/bills/' + b.id + '/pdf/');
  $('#bill-link').prop('hidden', b.status === 'Future');
  $('#change').data('id', b.id).prop('hidden', true);
  $('#activity').empty();
  $('#details')[0].showModal();
  const add = (text) => $('<p>').text(text).appendTo('#activity');
  if (b.reference) add('Reference · ' + b.reference);
  data.lines.forEach((line) =>
    add(
      line.description +
        ' · ' +
        line.quantity +
        ' × ' +
        line.rate +
        ' = ' +
        currency.format(line.amount),
    ),
  );
  if (Number(data.tax) || Number(data.discount))
    add('Tax ' + currency.format(data.tax) + ' · Discount ' + currency.format(data.discount));
  const cases = data.disputes.filter((c) => !c.resolved),
    payments = data.payments.filter((p) => !p.reversed_on);
  data.disputes.forEach((c) =>
    add(
      'Dispute #' +
        c.id +
        ' · ' +
        c.opened +
        ' · ' +
        currency.format(c.amount) +
        ' · ' +
        (c.reason || 'Reason unspecified') +
        (c.resolved ? ' · Resolved ' + c.resolved : ' · Open'),
    ),
  );
  data.payments.forEach((p) =>
    add(
      'Payment #' +
        p.id +
        ' · ' +
        p.date +
        ' · ' +
        currency.format(p.amount) +
        (p.reversed_on ? ' · Reversed ' + p.reversed_on : ''),
    ),
  );
  data.operations.forEach((op) =>
    add(
      new Date(op.created).toLocaleString() + ' · ' + op.actor + ' · ' + op.action + ' · ' + op.detail,
    ),
  );
  if (b.status === 'Future') return;
  const cents = (v) => {
    const [whole, fraction = ''] = v.split('.');
    return BigInt(whole) * 100n + BigInt(fraction.padEnd(2, '0'));
  };
  const remaining = cents(b.balance) - cents(b.disputed);
  const form = $('#change').data({ cases, payments }).prop('hidden', false);
  form.find('[name=request_id]').val(crypto.randomUUID());
  form.find('[name=confirm],[name=reason]').val('');
  form
    .find('[name=amount]')
    .val(String(remaining / 100n) + '.' + String(remaining % 100n).padStart(2, '0'));
  form.find('option[value=pay],option[value=dispute]').prop('disabled', remaining <= 0n);
  form.find('option[value=resolve]').prop('disabled', !cases.length);
  form.find('option[value=reverse]').prop('disabled', !payments.length);
  form.find('option[value=void]').prop('disabled', Boolean(cases.length + payments.length));
  form
    .find('[name=action]')
    .val(remaining > 0n ? 'pay' : '')
    .trigger('change');
}
$('#change [name=action]').on('change', function () {
  const action = this.value,
    pick = ['resolve', 'reverse'].includes(action),
    numeric = ['pay', 'dispute'].includes(action);
  const form = $('#change'),
    target = form
      .find('[name=target]')
      .empty()
      .prop('disabled', !pick)
      .prop('hidden', !pick)
      .prop('required', pick);
  form
    .find('[name=reason]')
    .prop('hidden', action === 'pay' || action === 'resolve' || !action)
    .prop('required', ['reverse', 'void'].includes(action));
  form
    .find('[name=amount]')
    .prop('disabled', !numeric)
    .prop('hidden', !numeric)
    .prop('required', numeric);
  if (pick) {
    target.append(new Option('Choose entry', ''));
    const entries = form.data(action === 'resolve' ? 'cases' : 'payments');
    entries.forEach((entry) =>
      target.append(
        new Option(
          '#' + entry.id + ' · ' + (entry.opened || entry.date) + ' · ' + currency.format(entry.amount),
          entry.id,
        ),
      ),
    );
    if (action === 'resolve' && entries.length > 1)
      target.append(new Option('Resolve all open disputes', 'all'));
  }
});
$('#change').on('submit', function (e) {
  e.preventDefault();
  const action = this.elements.action.value;
  if (!action) return $('#details .error').text('Choose an action.');
  const all = action === 'resolve' && this.elements.target.value === 'all';
  if (all || ['void', 'reverse'].includes(action)) {
    if (
      !confirm(
        all
          ? 'Resolve all open disputes?'
          : 'Post this reversal today? The audit history will be retained.',
      )
    )
      return;
    this.elements.confirm.value = 'yes';
  }
  const save = $('#change button').prop('disabled', true);
  post('/bills/' + $(this).data('id') + '/update/', $(this).serialize())
    .done(() => {
      $('#details')[0].close();
      notify('Bill updated.');
      loadLedger();
    })
    .fail((xhr) => $('#details .error').text(xhr.responseJSON?.error || 'Could not update the bill.'))
    .always(() => save.prop('disabled', false));
});
let previous = '',
  asking = false;
function message(text, mine = false) {
  const bubble = $('<div>').text(text);
  $('#messages')
    .append($('<div class="message">').toggleClass('me', mine).append(bubble))
    .scrollTop(1e8);
  return bubble;
}
function ask(question) {
  if (!question.trim() || asking) return;
  if (section !== 'chat') {
    history.pushState({}, '', '?section=chat');
    navigate('chat');
    window.scrollTo(0, 0);
  }
  asking = true;
  $('.chat-welcome').hide();
  $('.ask button').prop('disabled', true);
  message(question, true);
  const waiting = message('Checking your records…');
  post('/chat/', { question, previous })
    .done((result) => {
      previous = question;
      waiting.text(result.answer);
      if (result.evidence.length)
        $('<small class="sources">').text('Supporting bills').appendTo(waiting);
      result.evidence.forEach((b) => {
        $('<a>')
          .text(b.number + ' · ' + b.party + ' · PDF ↗')
          .attr('href', '/bills/' + b.id + '/pdf/?as_of=' + b.as_of)
          .appendTo(waiting);
      });
      $('#messages').scrollTop(1e8);
    })
    .fail((xhr) => waiting.text(xhr.responseJSON?.error || 'Could not get an answer.'))
    .always(() => {
      asking = false;
      $('.ask button').prop('disabled', false);
      $('#chat input').focus();
    });
}
$('.suggest').on('click', function () {
  ask($(this).text());
});
$('.ask').on('submit', function (e) {
  e.preventDefault();
  const field = $(this).find('input');
  if (!asking) {
    ask(field.val());
    field.val('');
  }
});
$(window).on('popstate', () => location.reload());
function yearLabels() {
  $('#year option').each(function () {
    const month = Number(workspace.fiscal),
      year = Number(this.value);
    const fmt = (y, m) => new Date(y, m, 1).toLocaleString('en', { month: 'short', year: 'numeric' });
    this.textContent = fmt(year, month - 1) + ' – ' + fmt(year + 1, month - 2);
  });
}
yearLabels();
$('#year')
  .on('change', function () {
    $('[data-report]').each((_, a) => {
      const suffix = a.dataset.format === 'csv' ? 'csv/' : '';
      a.href = '/reports/' + this.value + '/' + a.dataset.report + '/' + suffix;
    });
  })
  .trigger('change');
$('[data-plan]').on('click', function () {
  $(this).prop('disabled', true);
  post('/checkout/' + this.dataset.plan + '/', {})
    .done((r) => location.assign(r.url))
    .fail((xhr) => {
      failure(xhr);
      $(this).prop('disabled', false);
    });
});
if (workspace.expires) {
  const tick = () => {
    const seconds = Math.max(0, Math.ceil(Number(workspace.expires) - Date.now() / 1000));
    $('#time').text(Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0'));
    if (!seconds) location.replace('/login/');
  };
  tick();
  setInterval(tick, 1000);
}
for (const entry of JSON.parse($('#thread').text())) {
  $('.chat-welcome').hide();
  message(entry.question, true);
  const bubble = message(entry.answer);
  entry.evidence.forEach((b) =>
    $('<a>')
      .text(b.number + ' · ' + b.party + ' · PDF ↗')
      .attr('href', '/bills/' + b.id + '/pdf/?as_of=' + b.as_of)
      .appendTo(bubble),
  );
  previous = entry.context;
}
navigate(params.get('section'));
if (section === 'billing' && params.has('checkout')) {
  const text = $('#checkout-state'),
    id = params.get('purchase');
  if (params.get('checkout') === 'cancel') text.text('Checkout cancelled. Your plan has not changed.');
  else {
    text.text('Awaiting payment confirmation.');
    let polls = 0;
    function status() {
      $.getJSON('/billing/' + id + '/')
        .done((data) => {
          if (data.status === 'pending' && ++polls < 20) setTimeout(status, 3000);
          else if (data.status === 'paid' && polls) location.reload();
          else text.text(data.status === 'paid' ? 'Payment confirmed.' : 'Payment ' + data.status + '.');
        })
        .fail(failure);
    }
    if (/^\d+$/.test(id)) status();
  }
}

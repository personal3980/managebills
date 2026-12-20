'use strict';
let activeJob, reviewPage, edits;
const perPage = 5;
const countLabel = (n, noun) => n + ' ' + noun + (n === 1 ? '' : 's');
function importHistory() {
  if (section !== 'imports') return;
  $.getJSON('/imports/')
    .done(({ jobs, corrections }) => {
      const list = $('#jobs').empty();
      if (!jobs.length) list.text('No uploads yet.');
      for (const job of jobs) {
        const row = $('<article>').appendTo(list);
        $('<strong>').text(job.name).appendTo(row);
        $('<span>')
          .text(
            new Date(job.created).toLocaleString() +
              ' · ' +
              job.status +
              (job.status === 'processing' ? ' ' + job.progress + '%' : ''),
          )
          .appendTo(row);
        if (job.error)
          $('<a>')
            .attr('href', '/imports/' + job.id + '/?errors=1')
            .text('Download error')
            .appendTo(row);
        if (['review', 'processing'].includes(job.status))
          $('<button class="secondary">')
            .text('Open')
            .on('click', () => review(job))
            .appendTo(row);
      }
      if (corrections.length) {
        $('<h2>').text('Correction history').appendTo(list);
        corrections.forEach((c) =>
          $('<article>')
            .text(
              new Date(c.created).toLocaleString() +
                ' · ' +
                c.bill__number +
                ' · ' +
                c.actor +
                ' · ' +
                c.action +
                ' · ' +
                c.detail,
            )
            .appendTo(list),
        );
      }
      if (jobs.some((job) => job.status === 'processing')) setTimeout(importHistory, 2500);
    })
    .fail(failure);
}
function review(job) {
  const modal = $('#review')[0];
  activeJob = job.id;
  reviewPage = 0;
  edits = {};
  $('#confirmed').prop('checked', false);
  $('#review-form').prop('hidden', true);
  $('#review .error').empty();
  $('#review-summary').text('Reading ' + job.name + '…');
  $('#review progress').val(job.progress).prop('hidden', false);
  modal.showModal();
  function refresh() {
    if (!modal.open || activeJob !== job.id) return;
    $.getJSON('/imports/' + job.id + '/')
      .done((result) => {
        if (activeJob !== job.id || !modal.open) return;
        $('#review progress').val(result.progress);
        if (result.status === 'processing') return setTimeout(refresh, 700);
        $('#review progress').prop('hidden', true);
        $('#review-summary').text(job.name + ' · ' + result.status);
        $('#review .error').text(result.error);
        if (result.status !== 'review') return;
        const confidence =
          result.confidence === 'low'
            ? 'Low confidence · check highlighted issues'
            : result.ai_read
              ? 'AI extraction · verify against the source'
              : 'Exact field mapping';
        $('#review-summary').text(
          [
            job.name,
            countLabel(result.records.length, 'bill'),
            countLabel(result.notes.length, 'note'),
            confidence,
          ].join(' · '),
        );
        $('#review-form').prop('hidden', false);
        renderReview(result);
      })
      .fail(failure);
  }
  refresh();
}
function renderReview(result) {
  const rows = $('#review-rows').empty();
  const start = perPage * reviewPage,
    items = [...result.records, ...result.notes];
  items.slice(start, start + perPage).forEach((item, i) => {
    const index = start + i;
    const box = $('<fieldset>').appendTo(rows);
    if (typeof item === 'string') return $('<p class="note-preview">').text(item).appendTo(box);
    const record = { ...item, ...edits[index] };
    $('<legend>')
      .text(
        'Bill ' + (index + 1) + ' · ' + record.currency + ' · ' + record.source_type.replace('_', ' '),
      )
      .appendTo(box);
    if (item.issuer || item.buyer || result.ai_read)
      $('<p>')
        .text(
          'Issuer · ' + (item.issuer || 'Unspecified') + ' / Buyer · ' + (item.buyer || 'Unspecified'),
        )
        .appendTo(box);
    result.warnings
      .filter((w) => w.startsWith(item.number + ' ·'))
      .forEach((w) => $('<strong class="error">').text(w).appendTo(box));
    const controls = $('<div class="review-fields">').appendTo(box);
    for (const [key, label, choices] of [
      ['number', 'Bill number'],
      ['party', 'Other party'],
      ['kind', 'Direction', ['receivable', 'payable']],
      ['category', 'Account', ['sales', 'income', 'expense', 'purchases', 'asset']],
      ['issued', 'Issued'],
      ['due', 'Due'],
      ['total', 'Total'],
      ['paid', 'Paid'],
      ['paid_on', 'Paid on'],
    ]) {
      const field = choices ? $('<select>') : $('<input>');
      if (choices) choices.forEach((v) => field.append(new Option(v, v)));
      if (['issued', 'due', 'paid_on'].includes(key)) field.attr('type', 'date');
      field.val(record[key]).on('input change', function () {
        edits[index] ??= {};
        edits[index][key] = this.value || (key === 'paid_on' ? null : '');
        $('#confirmed').prop('checked', false);
      });
      $('<label>').text(label).append(field).appendTo(controls);
    }
    $('<p>')
      .text(
        [
          record.description,
          record.reference,
          record.issued_time,
          record.paid_time,
          'Disputed ' + currency.format(record.disputed),
          record.disputed_on,
          record.reason,
          record.recurring !== 'none' && record.recurring,
        ]
          .filter(Boolean)
          .join(' · '),
      )
      .appendTo(box);
    for (const line of record.items)
      $('<p>')
        .text(
          line.description +
            ' · ' +
            line.quantity +
            ' × ' +
            line.rate +
            ' = ' +
            currency.format(line.amount),
        )
        .appendTo(box);
    if (Number(record.tax) || Number(record.discount))
      $('<p>')
        .text('Tax ' + currency.format(record.tax) + ' · Discount ' + currency.format(record.discount))
        .appendTo(box);
  });
  $('#review-pages')
    .prop('hidden', items.length <= perPage)
    .find('span')
    .text('Page ' + (reviewPage + 1) + ' of ' + Math.ceil(items.length / perPage));
  $('#review-pages button').each(function (i) {
    $(this)
      .prop('disabled', i ? start + perPage >= items.length : !start)
      .off('click')
      .on('click', () => {
        reviewPage += i ? 1 : -1;
        renderReview(result);
        $('#review').scrollTop(0);
      });
  });
}
$('#file-form').on('submit', function (e) {
  e.preventDefault();
  const file = $('#file')[0].files[0],
    error = $('#upload .error').empty();
  if (!file?.size || file.size > 5 * 1024 ** 2)
    return error.text('Select a non-empty file of up to 5 MB.');
  const data = new FormData();
  data.append('file', file);
  data.append('review', '1');
  const buttons = $('.pick,#file-form button').prop('disabled', true);
  post('/upload/', data, { processData: false, contentType: false })
    .done((job) => {
      this.reset();
      $('#file').trigger('change');
      $('#upload')[0].close();
      review(job);
      importHistory();
    })
    .fail((xhr) => error.text(xhr.responseJSON?.error || 'Could not upload the file.'))
    .always(() => buttons.prop('disabled', false));
});
$('#review-form').on('submit', (e) => {
  e.preventDefault();
  finishImport(false);
});
$('#discard').on('click', () => finishImport(true));
function finishImport(cancel) {
  const buttons = $('#review button').prop('disabled', true);
  post('/imports/' + activeJob + '/', {
    action: cancel ? 'cancel' : 'post',
    confirm: $('#confirmed').is(':checked') ? 'yes' : '',
    changes: JSON.stringify(edits),
  })
    .done((result) => {
      $('#review')[0].close();
      importHistory();
      if (cancel) return notify('Import discarded.');
      notify(
        'Imported ' +
          countLabel(result.bills, 'bill') +
          ' and ' +
          countLabel(result.notes, 'note') +
          '.' +
          (result.indexed ? '' : ' Search indexing pending.'),
      );
      const year = $('#year').val();
      $('#year')
        .empty()
        .append(result.years.map((y) => new Option(y, y)))
        .val(year);
      yearLabels();
      $('#year').trigger('change');
      if (!$('#ledger').prop('hidden')) {
        page = 1;
        $('#search,#filter').val('');
        loadLedger();
      }
    })
    .fail((xhr) => $('#review .error').text(xhr.responseJSON?.error || 'Could not post this import.'))
    .always(() => buttons.prop('disabled', false));
}
importHistory();

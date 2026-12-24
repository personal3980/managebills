'use strict';

const messages = $('#messages');
const chatField = $('#chat .ask input');
let asking = false;

function message(text, mine = false) {
  const bubble = $('<div>').text(text);
  messages.append($('<div class="message">').toggleClass('me', mine).append(bubble)).scrollTop(1e8);
  return bubble;
}

function showAnswer(bubble, result) {
  bubble.text(result.answer);
  if (result.evidence.length)
    $('<small class="sources">')
      .text(result.saved ? 'Saved voucher' : 'Supporting bills')
      .appendTo(bubble);
  result.evidence.forEach((bill) => {
    $('<a>')
      .text(bill.number + ' · ' + bill.party + ' · PDF ↗')
      .attr('href', '/bills/' + bill.id + '/pdf/?as_of=' + bill.as_of)
      .appendTo(bubble);
  });
  if (result.indexed === false)
    $('<small>').text('Saved. Search indexing will retry shortly.').appendTo(bubble);
}

function chatBusy(value) {
  asking = value;
  $('.ask button, .entry-card button, .entry-card input, .entry-card select').prop('disabled', value);
  if (!value) chatField.trigger('focus');
}

function reviewEntry(draft) {
  if ($('.entry-card').length) notify('This draft replaces the previous unsaved entry.');
  $('.entry-card').remove();
  const form = $($('#entry-review')[0].content.firstElementChild.cloneNode(true));
  form.find('[name]').each(function () {
    this.value = draft[this.name];
  });
  form.on('submit', (event) => {
    event.preventDefault();
    finish('save');
  });
  form.find('[data-cancel]').on('click', () => finish('cancel'));
  function finish(action) {
    if (asking) return;
    const data = Object.fromEntries(new FormData(form[0]));
    chatBusy(true);
    form.find('.entry-error').text('');
    form.find('[type=submit]').text(action === 'save' ? 'Saving…' : 'Save entry');
    post('/chat/', { ...data, action, draft_id: draft.id })
      .done((result) => {
        form.remove();
        showAnswer(message(''), result);
        messages.scrollTop(1e8);
      })
      .fail((xhr) => {
        const error = xhr.responseJSON?.error || 'Could not confirm the entry. Please retry.';
        if (xhr.status === 409) {
          form.remove();
          message(error);
          return;
        }
        form.find('.entry-error').text(error);
        form.find('[type=submit]').text('Save entry');
        messages.scrollTop(1e8);
      })
      .always(() => chatBusy(false));
  }
  messages.append(form).scrollTop(1e8);
}

function ask(text) {
  const question = text.trim();
  if (!question || asking) return;
  if (section !== 'chat') {
    history.pushState({}, '', '?section=chat');
    navigate('chat');
    window.scrollTo(0, 0);
  }
  const form = $('.entry-card')[0];
  const command = question
    .toLowerCase()
    .replace(/[.!]$/, '')
    .replace(/ (this|the) entry$/, ' entry');
  if (form && ['save entry', 'confirm entry'].includes(command)) return form.requestSubmit();
  if (form && ['cancel', 'cancel entry', 'discard', 'discard entry'].includes(command))
    return form.querySelector('[data-cancel]').click();
  chatBusy(true);
  $('.chat-welcome').hide();
  message(question, true);
  const waiting = message('Checking your records…');
  post('/chat/', { question })
    .done((result) => {
      if (result.draft) {
        waiting.parent().remove();
        reviewEntry(result.draft);
      } else {
        showAnswer(waiting, result);
      }
      messages.scrollTop(1e8);
    })
    .fail((xhr) => waiting.text(xhr.responseJSON?.error || 'Could not process your message.'))
    .always(() => chatBusy(false));
}

$('.suggest').on('click', function () {
  ask($(this).text());
});
$('[data-example]').on('click', function () {
  chatField.val(this.dataset.example).trigger('focus');
});
$('.ask').on('submit', function (event) {
  event.preventDefault();
  const field = $(this).find('input');
  if (!asking && field.val().trim()) {
    ask(field.val());
    field.val('');
  }
});
for (const item of JSON.parse($('#thread').text())) {
  $('.chat-welcome').hide();
  message(item.question, true);
  showAnswer(message(''), item);
}
const pendingEntry = JSON.parse($('#pending-entry').text());
if (pendingEntry) {
  $('.chat-welcome').hide();
  message(pendingEntry.question, true);
  reviewEntry(pendingEntry);
}
messages.scrollTop(1e8);

(() => {
  const check = document.querySelector('.mb-check');
  const form = check.closest('form');
  const audio = check.querySelector('audio');
  const status = check.querySelector('#captcha-status');
  const refresh = check.querySelector('[data-refresh]');
  const ticket = check.querySelector('[name=captcha_ticket]');
  const code = check.querySelector('#captcha-code');

  check.querySelector('[data-listen]').addEventListener('click', async () => {
    status.textContent = '';
    try {
      audio.currentTime = 0;
      await audio.play();
    } catch {
      status.textContent = 'Audio unavailable. Request a new code or try again later.';
    }
  });
  refresh.addEventListener('click', async () => {
    refresh.disabled = true;
    audio.pause();
    try {
      const response = await fetch(refresh.dataset.refresh, {
        method: 'POST',
        headers: { 'X-CSRFToken': form.elements.csrfmiddlewaretoken.value },
        body: new URLSearchParams({ captcha_ticket: ticket.value }),
      });
      if (!response.ok) throw new Error();
      const next = await response.json();
      ticket.value = next.ticket;
      check.querySelector('img').src = 'data:image/png;base64,' + next.image;
      audio.src = next.audio;
      code.value = '';
      status.textContent = 'New code ready.';
      code.focus();
    } catch {
      status.textContent = 'Could not refresh the code. Try again shortly.';
    } finally {
      refresh.disabled = false;
    }
  });
})();

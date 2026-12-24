'use strict';

// One explicit recording at a time. The browser never receives an API secret.
(() => {
  let session;
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const server = workspace.transcribe === 'server';
  const maxSize = 5 * 1024 * 1024;
  const device = server && document.querySelector('.voice-device select');

  // Show named inputs only after the browser has granted access. Keep the choice in this tab.
  async function listMicrophones() {
    if (!device || !navigator.mediaDevices?.enumerateDevices) return;
    const devices = await navigator.mediaDevices.enumerateDevices().catch(() => []);
    const inputs = devices.filter((d) => d.kind === 'audioinput' && d.label && d.deviceId !== 'default');
    const selected = device.value;
    device.replaceChildren(new Option('System default', ''));
    for (const input of inputs) device.add(new Option(input.label, input.deviceId));
    if (inputs.some((d) => d.deviceId === selected)) device.value = selected;
    device.closest('label').hidden = inputs.length < 2;
  }

  if (device) {
    listMicrophones();
    navigator.mediaDevices?.addEventListener?.('devicechange', listMicrophones);
  }

  function monitor(s) {
    if (!window.AudioContext) return;
    // Only meter the input. Never connect the recording to the speakers.
    try {
      const context = (s.context = new window.AudioContext());
      const analyser = context.createAnalyser();
      context.createMediaStreamSource(s.stream).connect(analyser);
      const samples = new Float32Array(analyser.fftSize);
      const meter = s.form.find('.voice-level').prop('hidden', false);
      s.level = setInterval(() => {
        if (context.state !== 'running') return;
        analyser.getFloatTimeDomainData(samples);
        let peak = 0;
        for (const value of samples) peak = Math.max(peak, Math.abs(value));
        s.peak = Math.max(s.peak || 0, peak);
        meter.val(Math.min(1, Math.sqrt(peak * 3)));
      }, 60);
    } catch {
      // Recording still works in browsers without a usable analyser.
    }
  }

  function release(s) {
    clearTimeout(s.timer);
    if (s.context) {
      clearInterval(s.level);
      s.context.close().catch(() => {});
      s.context = null;
      s.form.find('.voice-level').prop('hidden', true).val(0);
    }
    s.stream?.getTracks().forEach((track) => track.stop());
  }

  function reset(s) {
    release(s);
    if (session !== s) return;
    session = null;
    if (device) device.disabled = false;
    s.form.removeClass('listening');
    s.form.find('.voice-status, .discard-voice').prop('hidden', true);
    s.form.find('input, [type=submit]').prop('hidden', false);
    s.button.attr({ 'aria-label': 'Start voice input', title: s.title });
    $('.ask button, .entry-card button, .suggest, [data-example]').prop('disabled', false);
  }

  function finish(s, text, error) {
    if (session !== s) return;
    reset(s);
    if (error) return notify(error);
    const field = s.form.find('input');
    const value = [field.val().trim(), text.trim()].filter(Boolean).join(' ');
    if (!text.trim()) return notify('No speech detected. Please try again.');
    if (value.length > 600) return notify('Please record a shorter message.');
    field.val('');
    ask(value);
  }

  function discard() {
    const s = session;
    if (!s) return;
    reset(s);
    s.recognition?.abort();
    if (s.recorder?.state === 'recording') s.recorder.stop();
    s.upload?.abort();
  }

  function stop(s) {
    if (session !== s) return;
    s.button.prop('disabled', true);
    s.form.find('.voice-status').text('Transcribing…');
    if (s.recorder?.state === 'recording') s.recorder.stop();
    s.recognition?.stop();
    release(s);
  }

  function listening(s) {
    const name = s.stream?.getAudioTracks?.()[0]?.label;
    s.form.find('.voice-status').text(name ? 'Listening… · ' + name : 'Listening…');
    s.button.prop('disabled', false).attr({ 'aria-label': 'Stop and send', title: 'Stop and send' });
    s.timer = setTimeout(() => stop(s), 45000);
  }

  async function record(s) {
    const audio = device?.value ? { deviceId: { exact: device.value } } : true;
    s.stream = await navigator.mediaDevices.getUserMedia({ audio });
    if (session !== s) return release(s);
    listMicrophones();
    const mimeType = ['audio/webm', 'audio/mp4', 'audio/ogg'].find((type) =>
      MediaRecorder.isTypeSupported(type),
    );
    if (!mimeType) return finish(s, '', 'This browser cannot record supported audio. Please type instead.');
    const recorder = (s.recorder = new MediaRecorder(s.stream, { mimeType }));
    const chunks = [];
    let bytes = 0;
    recorder.ondataavailable = (event) => {
      if (session !== s) return;
      bytes += event.data.size;
      if (bytes > maxSize) {
        discard();
        notify('Recording exceeded 5 MB. Please try a shorter message.');
      } else chunks.push(event.data);
    };
    recorder.onerror = () => finish(s, '', 'Recording failed. Please try again.');
    recorder.onstop = () => {
      release(s);
      if (session !== s) return;
      if (s.peak === 0)
        return finish(
          s,
          '',
          'No microphone signal. Check mute or choose another microphone in AI assistant.',
        );
      if (!bytes) return finish(s, '');
      const form = new FormData();
      form.append('audio', new Blob(chunks, { type: mimeType }), 'message.' + mimeType.split('/')[1]);
      s.upload = post('/chat/voice/', form, { contentType: false, processData: false })
        .done((result) => finish(s, result.text))
        .fail((xhr) => finish(s, '', xhr.responseJSON?.error || 'Could not transcribe the recording.'));
    };
    recorder.start(1000);
    monitor(s);
    listening(s);
  }

  function recognize(s) {
    const recognition = (s.recognition = new Recognition());
    recognition.lang = navigator.language || 'en-IN';
    recognition.onstart = () => {
      if (session === s) listening(s);
    };
    recognition.onresult = (event) => {
      s.text = event.results[0][0].transcript;
    };
    recognition.onend = () => finish(s, s.text || '');
    recognition.onerror = (event) =>
      finish(
        s,
        '',
        event.error === 'not-allowed'
          ? 'Allow microphone access in your browser to use voice input.'
          : 'No speech recognized. Try again or type your message.',
      );
    recognition.start();
  }

  $('.microphone').on('click', async function () {
    if (session) return stop(session);
    if (asking) return;
    if (!window.isSecureContext) return notify('Voice input requires HTTPS or localhost.');
    if (server ? !navigator.mediaDevices?.getUserMedia || !window.MediaRecorder : !Recognition)
      return notify('Voice input is unavailable in this browser. You can still type.');
    const s = (session = { button: $(this), form: $(this.form), title: this.title });
    if (device) device.disabled = true;
    $('.ask button, .entry-card button, .suggest, [data-example]').prop('disabled', true);
    s.form.addClass('listening').find('input, [type=submit]').prop('hidden', true);
    s.form.find('.discard-voice').prop('hidden', false).prop('disabled', false);
    s.form.find('.voice-status').prop('hidden', false).text('Waiting for microphone…');
    try {
      if (server) await record(s);
      else recognize(s);
    } catch (error) {
      if (error.name === 'OverconstrainedError') {
        listMicrophones();
        return finish(s, '', 'That microphone is unavailable. Select another input and try again.');
      }
      finish(
        s,
        '',
        error.name === 'NotAllowedError'
          ? 'Allow microphone access in your browser to use voice input.'
          : 'Microphone unavailable. Check your device or type your message.',
      );
    }
  });
  $('.discard-voice').on('click', discard);
  $(window).on('pagehide', discard);
  $(document).on('visibilitychange', () => {
    if (document.hidden) discard();
  });
})();

// Exercise the actual recording handlers with a fake microphone and transcription endpoint.
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../static/voice.js'), 'utf8');

function controls(mode = 'server', devices = []) {
  const events = {};
  const state = { sent: [], notices: [], uploads: [], active: false, input: '' };
  const $ = (selector) => ({
    on(event, fn) {
      events[selector + event] = fn;
    },
    find: $,
    attr() {
      return this;
    },
    prop() {
      return this;
    },
    addClass() {
      return this;
    },
    removeClass() {
      return this;
    },
    text() {
      return this;
    },
    val(value) {
      if (selector === '.voice-level') {
        state.level = value;
        return this;
      }
      if (value === undefined) return state.input;
      state.input = value;
      return this;
    },
  });
  class MediaRecorder {
    static isTypeSupported(type) {
      return type === 'audio/webm';
    }
    start() {
      this.state = 'recording';
      state.recorder = this;
    }
    stop() {
      this.state = 'inactive';
      this.ondataavailable({ data: new Blob(['fixture']) });
      this.onstop();
    }
  }
  class SpeechRecognition {
    start() {
      state.recognition = this;
      this.onstart();
    }
    stop() {
      this.onend();
    }
  }
  const mediaDevices = {
    async enumerateDevices() {
      return devices.map((name) => ({ kind: 'audioinput', label: name, deviceId: name }));
    },
    async getUserMedia(constraints) {
      state.constraints = constraints;
      state.active = true;
      return {
        getTracks: () => [
          {
            stop() {
              state.active = false;
            },
          },
        ],
      };
    },
  };
  state.device = {
    value: '',
    replaceChildren() {
      this.value = '';
    },
    add() {},
    closest() {
      return state;
    },
  };
  const document = { hidden: false, querySelector: () => state.device };
  const window = { isSecureContext: true, MediaRecorder, SpeechRecognition };
  if (devices.length)
    window.AudioContext = class {
      state = 'running';
      createAnalyser() {
        return {
          fftSize: 10,
          getFloatTimeDomainData(samples) {
            samples[0] = state.signal || 0;
          },
        };
      }
      createMediaStreamSource() {
        return { connect() {} };
      }
      async close() {
        state.closed = true;
      }
    };
  vm.runInNewContext(source, {
    $,
    document,
    window,
    Option: class {},
    setInterval(fn) {
      state.measure = fn;
      return 1;
    },
    clearInterval() {
      state.measure = null;
    },
    navigator: { mediaDevices },
    MediaRecorder,
    Blob,
    FormData,
    workspace: { transcribe: mode },
    asking: false,
    setTimeout(fn, ms) {
      state.timeout = fn;
      state.delay = ms;
    },
    clearTimeout() {
      state.timeout = null;
    },
    ask(text) {
      state.sent.push(text);
    },
    notify(message) {
      state.notices.push(message);
    },
    post(url, form) {
      state.uploads.push([url, form.get('audio').type]);
      return {
        done(fn) {
          state.reply = fn;
          return this;
        },
        fail(fn) {
          state.fail = fn;
          return this;
        },
        abort() {
          state.aborted = true;
        },
      };
    },
  });
  state.press = () => events['.microphoneclick'].call({ form: 'form' });
  state.discard = events['.discard-voiceclick'];
  state.hide = () => {
    document.hidden = true;
    events[document + 'visibilitychange']();
  };
  state.media = mediaDevices;
  return state;
}

test('record, stop, transcribe, send to the same chat handler once', async () => {
  const s = controls();
  await s.press();
  assert.equal(s.active, true);
  assert.equal(s.uploads.length, 0);
  await s.press();
  assert.equal(s.active, false);
  assert.deepEqual(s.uploads, [['/chat/voice/', 'audio/webm']]);
  s.reply({ text: 'I spent 250 on lunch' });
  s.reply({ text: 'duplicate' });
  assert.deepEqual(s.sent, ['I spent 250 on lunch']);
});

test('uses the selected physical device and releases the meter after a signal', async () => {
  const s = controls('server', ['headset', 'built-in']);
  s.device.value = 'built-in';
  await s.press();
  assert.equal(s.constraints.audio.deviceId.exact, 'built-in');
  assert.equal(s.device.disabled, true);
  s.signal = 0.06;
  s.measure();
  assert.ok(s.level > 0);
  s.signal = 0;
  s.measure();
  await s.press();
  assert.equal(s.measure, null);
  assert.equal(s.closed, true);
  assert.equal(s.uploads.length, 1);
  s.reply({ text: 'I spent 250 on lunch' });
  assert.equal(s.device.disabled, false);
});

test('a silent microphone gives guidance without submitting audio or a transaction', async () => {
  const s = controls('server', ['headset', 'built-in']);
  await s.press();
  s.measure();
  await s.press();
  assert.equal(s.active, false);
  assert.equal(s.uploads.length, 0);
  assert.equal(s.sent.length, 0);
  assert.match(s.notices[0], /No microphone signal/);
});

test('discard, background and overflow stop recording without uploading', async () => {
  for (const action of ['discard', 'hide', 'overflow']) {
    const s = controls();
    await s.press();
    if (action === 'overflow') s.recorder.ondataavailable({ data: { size: 5242881 } });
    else s[action]();
    assert.equal(s.active, false);
    assert.equal(s.uploads.length, 0);
    assert.equal(s.timeout, null);
    assert.equal(s.sent.length, 0);
  }
});

test('auto-stop at 45 seconds and ignore a late transcript after cancel', async () => {
  const s = controls();
  await s.press();
  assert.equal(s.delay, 45000);
  s.timeout();
  assert.equal(s.active, false);
  s.discard();
  assert.ok(s.aborted);
  s.reply({ text: 'Save entry' });
  assert.equal(s.sent.length, 0);
});

test('permission and provider errors preserve existing typed text', async () => {
  const s = controls();
  s.input = 'I spent';
  await s.press();
  await s.press();
  s.fail({ responseJSON: { error: 'Try again.' } });
  s.media.getUserMedia = async () => {
    throw new DOMException('Denied', 'NotAllowedError');
  };
  await s.press();
  assert.equal(s.notices[0], 'Try again.');
  assert.match(s.notices[1], /Allow microphone/);
  assert.equal(s.input, 'I spent');
  assert.equal(s.sent.length, 0);
});

test('browser recognition can ask a question without uploading audio to ManageBills', async () => {
  const s = controls('browser');
  await s.press();
  s.recognition.onresult({ results: [[{ transcript: 'What did I earn today?' }]] });
  s.recognition.onend();
  assert.deepEqual(s.sent, ['What did I earn today?']);
  assert.equal(s.uploads.length, 0);
});

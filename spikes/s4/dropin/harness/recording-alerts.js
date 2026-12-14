// S4 / D-09: tab visibility is a warning, not proof of missing video frames.
const copy = {
  fr: {
    active: 'Enregistrement en cours',
    keep: 'Gardez cet onglet ouvert au premier plan.',
    warning: time => `L’enregistrement a peut-être été interrompu pendant ${time}. Vérifiez la prise avec la régie.`,
    dismiss: 'Fermer',
    timeline: 'Régie · passages à vérifier',
    empty: 'Aucune interruption détectée.',
    duration: 'Durée :',
    raw: 'Caméra',
    matted: 'Image détourée',
  },
  en: {
    active: 'Recording',
    keep: 'Keep this tab open and in the foreground.',
    warning: time => `The recording may have been interrupted for ${time}. Check the take with the producer.`,
    dismiss: 'Dismiss',
    timeline: 'Control room · sections to review',
    empty: 'No interruptions detected.',
    duration: 'Duration:',
    raw: 'Camera',
    matted: 'Background removed',
  },
};

function element(tag, text = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function language(locale) {
  const lang = /^fr\b/i.test(locale) ? 'fr' : 'en';
  const format = new Intl.NumberFormat(lang, { maximumFractionDigits: 3 });
  return { ...copy[lang], lang, seconds: ms => `${format.format(ms / 1000)} s` };
}

function timestamp(ms) {
  const pad = (n, width = 2) => String(n).padStart(width, '0');
  return `${pad(Math.floor(ms / 60000))}:${pad(Math.floor(ms / 1000) % 60)}.${pad(ms % 1000, 3)}`;
}

// Create one monitor per take, not per stream. Never request notification permission.
export function guestNotice(root, { locale = document.documentElement.lang, now = () => performance.now() } = {}) {
  const l = language(locale);
  const indicator = element('div');
  indicator.setAttribute('role', 'status');
  indicator.append(element('strong', l.active), element('span', l.keep));
  const alert = element('p');
  alert.setAttribute('role', 'alert');
  const dismiss = element('button', l.dismiss);
  dismiss.type = 'button';
  const message = element('div');
  message.append(alert, dismiss);
  root.lang = l.lang;
  root.replaceChildren(indicator, message);
  indicator.hidden = message.hidden = true;
  dismiss.onclick = () => { message.hidden = true; };
  let hiddenAt = null;
  let active = false;

  function report() {
    if (hiddenAt === null) return;
    const duration = Math.max(1, Math.round(now() - hiddenAt));
    hiddenAt = null;
    message.hidden = false;
    alert.textContent = l.warning(l.seconds(duration));
    try {
      if (window.Notification?.permission === 'granted') {
        new window.Notification(l.active, { body: alert.textContent });
      }
    } catch { /* The in-page alert is always available. */ }
  }

  function visibility() {
    if (document.visibilityState === 'hidden') hiddenAt ??= now();
    else if (document.visibilityState === 'visible') report();
  }

  return {
    start() {
      if (active) return;
      active = true;
      alert.textContent = '';
      message.hidden = true;
      indicator.hidden = false;
      document.addEventListener('visibilitychange', visibility);
      visibility();
    },
    stop() {
      if (!active) return;
      active = false;
      document.removeEventListener('visibilitychange', visibility);
      indicator.hidden = true;
      // Do not count time beyond the end of a take if the tab is still hidden.
      report();
    },
  };
}

// A timeline belongs to a single participant/take. The host binds that identity
// to the transport. Only the two tracked lanes and integer timings enter the UI.
export function controlTimeline(root, { takeId, durationMs, locale = document.documentElement.lang }) {
  if (!takeId || !Number.isFinite(durationMs) || durationMs < 0) throw new RangeError('Invalid timeline');
  const l = language(locale);
  const list = element('ol');
  const empty = element('p', l.empty);
  const axis = element('div');
  axis.className = 's4-axis';
  axis.setAttribute('aria-hidden', 'true');
  list.setAttribute('aria-live', 'polite');
  root.lang = l.lang;
  root.replaceChildren(element('h2', l.timeline), axis, empty, list);
  let length = Math.max(1, durationMs);
  const seen = new Set();

  function receive(event) {
    if (event?.takeId !== takeId) return false;
    const { label, startMs, durationMs: span } = event;
    if (!['raw', 'matted'].includes(label) ||
        !Number.isSafeInteger(startMs) || startMs < 0 ||
        !Number.isSafeInteger(span) || span <= 0 || !Number.isSafeInteger(startMs + span)) return false;
    const key = `${label}:${startMs}:${span}`;
    if (seen.has(key)) return false;
    seen.add(key);
    empty.hidden = true;
    const marker = element('span');
    marker.style.setProperty('--start', String(startMs));
    marker.style.setProperty('--span', String(span));
    axis.append(marker);
    length = Math.max(length, startMs + span);
    axis.style.setProperty('--length', String(length));
    const row = element('li');
    row.dataset.start = String(startMs);
    row.append(element('strong', timestamp(startMs)), element('span', l[label]),
      element('span', `${l.duration} ${l.seconds(span)}`));
    const next = Array.from(list.children).find(item => Number(item.dataset.start) > startMs);
    list.insertBefore(row, next ?? null);
    return true;
  }
  return { receive };
}

export function relayGap(takeId, send) {
  return ({ label, startMs, durationMs }) => send({ takeId, label, startMs, durationMs });
}

// The desktop lab pairs two views of the same origin. On join, replay the
// existing markers for this take only. No labels from outside S4 or media bytes.
export function pairLabViews({ link, takeId, durationMs, locale, receive, history }) {
  const sink = relayGap(takeId, receive);
  let channel;
  try { channel = new BroadcastChannel('s4-review:' + takeId); }
  catch { return { onGap: sink, close() {} }; }
  let closed = false;
  const remote = relayGap(takeId, event => channel.postMessage(event));
  channel.onmessage = ({ data }) => {
    if (data === 'join') {
      channel.postMessage({ takeId, state: 'live' });
      history.forEach(remote);
    }
  };
  const lang = language(locale).lang;
  link.href = './regie.html#' + new URLSearchParams({ takeId, durationMs, lang });
  link.textContent = lang === 'fr' ? 'Ouvrir la régie' : 'Open control room';
  link.hidden = false;
  function close() {
    if (closed) return;
    closed = true;
    window.removeEventListener('pagehide', close);
    link.hidden = true;
    channel.postMessage({ takeId, state: 'ended' });
    channel.close();
  }
  window.addEventListener('pagehide', close, { once: true });
  return {
    onGap(gap) {
      if (!closed && sink(gap)) remote(gap);
    },
    close,
  };
}

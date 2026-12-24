const $ = (id) => document.getElementById(id);
const DEFAULT_PREFS = { diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 };
const state = {
  token: localStorage.getItem('twiggy_token') || '',
  sessionId: localStorage.getItem('twiggy_session') || ('s_' + Math.random().toString(36).slice(2)),
  prefs: JSON.parse(localStorage.getItem('twiggy_prefs') || 'null') || DEFAULT_PREFS,
  messages: [],
  cart: null,
  orderSource: null,
  speak: false,
  streamRetries: 0,
};

localStorage.setItem('twiggy_session', state.sessionId);
$('tokenInput').value = state.token;

function setToken(token, prefs) {
  state.token = token;
  state.streamRetries = 0;
  localStorage.setItem('twiggy_token', token);
  $('tokenInput').value = token;
  if (prefs) {
    state.prefs = prefs;
    localStorage.setItem('twiggy_prefs', JSON.stringify(prefs));
  }
  if (token) { loadProfile(); startOrderStream(); }
}

// The free hosted instance uses ephemeral SQLite, so a saved token can become
// invalid after a recycle. Mint a fresh eval user with the same preferences.
async function mintEvalToken() {
  const { token } = await fetch('/api/eval/token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(state.prefs),
  }).then(r => {
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  });
  setToken(token);
  return token;
}

async function api(path, options = {}, retry = true) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  if (state.token) headers.Authorization = `Bearer ${state.token}`;
  const res = await fetch(path, { ...options, headers });
  if (res.status === 401 && retry) {
    await mintEvalToken();
    return api(path, options, false);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  return data;
}

async function loadProfile() {
  if (!state.token) { $('profile').textContent = 'Set a token to load your profile.'; return; }
  try {
    const { profile } = await api('/api/profile');
    state.prefs = { diet: profile.diet, allergens: profile.allergens || [], city: profile.city, budget: profile.budget };
    localStorage.setItem('twiggy_prefs', JSON.stringify(state.prefs));
    $('profile').innerHTML = `<b>${escapeHtml(profile.name || 'User')}</b><br>${escapeHtml(profile.city)} · ${escapeHtml(profile.diet)}<br>Allergens: ${escapeHtml((profile.allergens || []).join(', ') || 'none')}<br>Budget: ₹${profile.budget}`;
  } catch (e) { $('profile').textContent = e.message; }
}

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function addMessage(role, text) {
  const div = document.createElement('div');
  div.className = `bubble ${role}`;
  div.textContent = text;
  $('messages').appendChild(div);
  $('messages').scrollTop = $('messages').scrollHeight;
  return div;
}

function addTrace(name, args) {
  const div = document.createElement('div');
  div.className = 'trace-item';
  div.innerHTML = `<span class="name">${escapeHtml(name)}</span><span class="args">${escapeHtml(JSON.stringify(args))}</span>`;
  $('trace').appendChild(div);
  return div;
}

function renderCart(cart) {
  state.cart = cart;
  const items = cart?.items || [];
  $('cartCount').textContent = items.reduce((n, i) => n + i.quantity, 0);
  if (!items.length) { $('cart').innerHTML = '<p class="muted">Your cart is empty.</p>'; return; }
  const rows = items.map(i => `<div class="cart-item"><span>${i.quantity}× ${escapeHtml(i.name)}</span><b>₹${i.line_total}</b></div>`).join('');
  $('cart').innerHTML = rows + `<div class="cart-total"><span>Total</span><span>₹${cart.total}</span></div>`;
}

function renderOrder(order) {
  if (!order) return;
  const steps = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'];
  const idx = steps.indexOf(order.status);
  $('order').innerHTML = `<div style="font-size:12px;color:var(--muted);margin-bottom:6px">${escapeHtml(order.id)} · ₹${order.total}</div>` +
    steps.map((s, n) => `<div class="order-step ${n <= idx || order.status === 'CANCELLED' ? 'done' : ''}">${n <= idx ? '●' : '○'} ${s.replaceAll('_', ' ')}</div>`).join('');
}

async function sendMessage(text) {
  addMessage('user', text);
  const assistant = addMessage('assistant', '');
  $('messageInput').disabled = true;
  try {
    if (!state.token) await mintEvalToken();
    const chatRequest = () => fetch('/api/genie/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.token}` },
      body: JSON.stringify({ session_id: state.sessionId, message: text, history: state.messages.slice(-8) }),
    });
    let res = await chatRequest();
    if (res.status === 401) {
      // Stale token after a server recycle: recover automatically and retry.
      await mintEvalToken();
      res = await chatRequest();
      assistant.textContent = 'Session expired — got a fresh token and retried.\n';
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let done = null;
    while (true) {
      const { value, done: finished } = await reader.read();
      if (finished) break;
      buffer += decoder.decode(value, { stream: true });
      let pos;
      while ((pos = buffer.indexOf('\n\n')) !== -1) {
        const chunk = buffer.slice(0, pos).trim();
        buffer = buffer.slice(pos + 2);
        if (!chunk.startsWith('data:')) continue;
        const event = JSON.parse(chunk.slice(5).trim());
        if (event.type === 'token') assistant.textContent += event.text;
        else if (event.type === 'tool_call') { const el = addTrace(event.name, event.arguments); el.dataset.tool = event.name; }
        else if (event.type === 'tool_result') {
          const el = [...document.querySelectorAll('.trace-item')].reverse().find(x => x.dataset.tool === event.name && !x.classList.contains('ok') && !x.classList.contains('err'));
          if (el) { el.classList.add(event.ok ? 'ok' : 'err'); el.title = event.summary || ''; el.innerHTML += `<span> → ${escapeHtml(event.summary || '')}</span>`; }
        } else if (event.type === 'cart') renderCart(event.cart);
        else if (event.type === 'order') { renderOrder(event.order); startOrderStream(); }
        else if (event.type === 'done') {
          done = event;
          if (state.speak) speakText(event.answer);
        }
      }
    }
    if (!assistant.textContent) assistant.textContent = done?.answer || 'Done.';
    if (done) state.messages.push({ role: 'user', content: text }, { role: 'assistant', content: done.answer });
  } catch (e) {
    assistant.textContent = `Error: ${e.message}`;
  } finally {
    $('messageInput').disabled = false;
    $('messageInput').focus();
  }
}

function startOrderStream() {
  if (!state.token) return;
  if (state.orderSource) state.orderSource.close();
  $('liveDot').classList.add('live');
  const token = state.token;
  state.orderSource = new EventSource(`/api/orders/stream?token=${encodeURIComponent(token)}`);
  state.orderSource.onmessage = (e) => {
    state.streamRetries = 0;
    const event = JSON.parse(e.data);
    if (event.type === 'order') renderOrder(event.order);
  };
  state.orderSource.onerror = async () => {
    $('liveDot').classList.remove('live');
    if (state.orderSource) state.orderSource.close();
    // EventSource does not expose 401 status; if our token was replaced or
    // recycled, mint once and reopen the stream.
    if (state.streamRetries < 1 && state.token === token) {
      state.streamRetries += 1;
      try { await mintEvalToken(); } catch (_) { /* offline */ }
    }
  };
}

$('chatForm').addEventListener('submit', e => {
  e.preventDefault();
  const text = $('messageInput').value.trim();
  if (!text) return;
  $('messageInput').value = '';
  sendMessage(text);
});
document.querySelectorAll('.chip').forEach(chip => chip.addEventListener('click', () => sendMessage(chip.textContent)));

// Bonus: voice input (Web Speech API) and spoken replies.
function preferredVoice() {
  if (!('speechSynthesis' in window)) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  return voices.find(v => /^en-IN/i.test(v.lang))
    || voices.find(v => /^en/i.test(v.lang))
    || voices[0] || null;
}

function speakText(text) {
  if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) return false;
  const clean = String(text || '').replace(/[*_`🛒✅]/g, ' ').replace(/\s+/g, ' ').trim();
  if (!clean) return false;
  const synth = window.speechSynthesis;
  const utterance = new SpeechSynthesisUtterance(clean);
  const voice = preferredVoice();
  if (voice) utterance.voice = voice;
  utterance.lang = voice ? voice.lang : 'en-IN';
  // Chrome/Edge occasionally leave synthesis paused after cancel(); resume it.
  synth.cancel();
  if (synth.paused) synth.resume();
  synth.speak(utterance);
  return true;
}

const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognition = null;
if (SpeechRecognition) {
  recognition = new SpeechRecognition();
  recognition.lang = 'en-IN';
  recognition.interimResults = false;
  recognition.continuous = false;
  recognition.onresult = (e) => {
    const text = e.results[0][0].transcript;
    $('messageInput').value = text;
    sendMessage(text);
  };
  recognition.onerror = (e) => addMessage('assistant', `Mic error: ${e.error}`);
}
$('micBtn').addEventListener('click', () => {
  if (!recognition) { addMessage('assistant', 'Voice input needs Chrome or Edge.'); return; }
  recognition.start();
});
$('speakBtn').setAttribute('aria-pressed', 'false');
$('speakBtn').addEventListener('click', () => {
  if (!('speechSynthesis' in window) || !('SpeechSynthesisUtterance' in window)) {
    addMessage('assistant', 'Voice output needs a browser with Speech Synthesis (Chrome or Edge).');
    return;
  }
  state.speak = !state.speak;
  const btn = $('speakBtn');
  btn.classList.toggle('live', state.speak);
  btn.setAttribute('aria-pressed', String(state.speak));
  btn.title = state.speak ? 'Read replies aloud: ON (click to mute)' : 'Read replies aloud';
  if (state.speak) {
    // Speaking inside the click gesture also unlocks TTS in stricter browsers.
    speakText('Voice replies on');
  } else {
    window.speechSynthesis.cancel();
  }
});
$('newChatBtn').addEventListener('click', () => {
  state.sessionId = 's_' + Math.random().toString(36).slice(2);
  localStorage.setItem('twiggy_session', state.sessionId);
  state.messages = [];
  $('messages').innerHTML = '';
  $('trace').innerHTML = '';
});
$('tokenInput').addEventListener('change', e => setToken(e.target.value.trim()));
$('testTokenBtn').addEventListener('click', async () => {
  try {
    const diet = prompt('Diet (veg / jain / eggetarian / nonveg):', 'veg') || 'veg';
    const allergens = (prompt('Allergens (comma separated):', 'peanut') || '').split(',').map(s => s.trim()).filter(Boolean);
    const city = prompt('City:', 'Bengaluru') || 'Bengaluru';
    const prefs = { diet, allergens, city, budget: 500 };
    const { token } = await api('/api/eval/token', { method: 'POST', body: JSON.stringify(prefs) });
    setToken(token, prefs);
  } catch (e) { alert(e.message); }
});

$('authBtn').addEventListener('click', () => $('authDialog').showModal());
async function auth(path) {
  const allergens = $('authAllergens').value.split(',').map(s => s.trim()).filter(Boolean);
  const body = {
    email: $('authEmail').value, password: $('authPassword').value,
    name: $('authName').value || undefined, diet: $('authDiet').value,
    city: $('authCity').value, allergens,
  };
  try {
    const data = await api(path, { method: 'POST', body: JSON.stringify(body) });
    setToken(data.token);
    $('authMessage').textContent = 'Done — token loaded.';
    setTimeout(() => $('authDialog').close(), 500);
  } catch (e) { $('authMessage').textContent = e.message; }
}
$('loginSubmit').addEventListener('click', () => auth('/api/auth/login'));
$('signupSubmit').addEventListener('click', () => auth('/api/auth/signup'));

if (state.token) { loadProfile(); startOrderStream(); }
else { mintEvalToken().catch(() => { $('profile').textContent = 'Offline — reload to connect.'; }); }

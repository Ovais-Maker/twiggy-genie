const $ = (id) => document.getElementById(id);
const DEFAULT_PREFS = { diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 };
const state = {
  token: localStorage.getItem('twiggy_token') || '',
  sessionId: localStorage.getItem('twiggy_session') || ('s_' + Math.random().toString(36).slice(2)),
  prefs: JSON.parse(localStorage.getItem('twiggy_prefs') || 'null') || DEFAULT_PREFS,
  messages: [],
  cart: null,
  cartSignature: '',
  confirmationId: null,
  restaurants: [],
  selectedRestaurant: null,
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
  if (token) {
    loadProfile();
    startOrderStream();
    if (!$('menuView').hidden) loadRestaurants();
  }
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

function cartSignature(cart) {
  return JSON.stringify((cart?.items || []).map(i => [i.dish_id, i.quantity]));
}

function renderCartActions(status = '', isError = false) {
  const items = state.cart?.items || [];
  const box = $('cartActions');
  if (!items.length) { box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  const confirmed = state.confirmationId;
  box.innerHTML = `
    ${confirmed
      ? `<button class="btn primary" id="placeDirectBtn">Place order · ₹${state.cart.total}</button>
         <button class="btn ghost" id="clearPreviewBtn">Cancel preview</button>`
      : `<button class="btn primary" id="previewDirectBtn">Preview order</button>`}
    ${status ? `<div class="status ${isError ? 'err' : ''}">${escapeHtml(status)}</div>` : ''}`;
  const previewBtn = $('previewDirectBtn');
  if (previewBtn) previewBtn.addEventListener('click', previewDirectOrder);
  const placeBtn = $('placeDirectBtn');
  if (placeBtn) placeBtn.addEventListener('click', placeDirectOrder);
  const clearBtn = $('clearPreviewBtn');
  if (clearBtn) clearBtn.addEventListener('click', () => {
    state.confirmationId = null;
    renderCartActions('Preview cancelled.');
  });
}

function renderCart(cart) {
  const sig = cartSignature(cart);
  if (state.confirmationId && sig !== state.cartSignature) state.confirmationId = null;
  state.cartSignature = sig;
  state.cart = cart;
  const items = cart?.items || [];
  $('cartCount').textContent = items.reduce((n, i) => n + i.quantity, 0);
  if (!items.length) {
    $('cart').innerHTML = '<p class="muted">Your cart is empty.</p>';
    renderCartActions();
    return;
  }
  const rows = items.map(i =>
    `<div class="cart-item"><span>${i.quantity}× ${escapeHtml(i.name)}` +
    `<button class="remove" data-dish="${escapeHtml(i.dish_id)}" title="Remove item">✕</button></span>` +
    `<b>₹${i.line_total}</b></div>`).join('');
  $('cart').innerHTML = rows + `<div class="cart-total"><span>Total</span><span>₹${cart.total}</span></div>`;
  $('cart').querySelectorAll('.remove').forEach(btn => btn.addEventListener('click', async () => {
    try { renderCart(await api('/api/cart/items/' + encodeURIComponent(btn.dataset.dish), { method: 'DELETE' })); }
    catch (e) { renderCartActions(e.message, true); }
  }));
  renderCartActions();
}

async function previewDirectOrder() {
  try {
    const preview = await api('/api/orders/preview', { method: 'POST' });
    if (preview.ok === false) { renderCartActions(preview.message || preview.code, true); return; }
    state.confirmationId = preview.confirmation_id;
    renderCartActions(`Preview ${preview.confirmation_id} · ETA ~${preview.estimated_delivery_minutes} min · reply by placing the order.`);
  } catch (e) { renderCartActions(e.message, true); }
}

async function placeDirectOrder() {
  if (!state.confirmationId) return;
  try {
    const placed = await api('/api/orders', {
      method: 'POST', body: JSON.stringify({ confirmation_id: state.confirmationId }),
    });
    if (placed.ok === false) { renderCartActions(placed.message || placed.code, true); return; }
    state.confirmationId = null;
    renderOrder(placed.order);
    startOrderStream();
    renderCart(await api('/api/cart'));
    renderCartActions(`Order ${placed.order.id} placed (${placed.order.status}).`);
  } catch (e) { renderCartActions(e.message, true); }
}

function switchView(view) {
  $('chatView').hidden = view !== 'chat';
  $('menuView').hidden = view !== 'menu';
  $('menuBtn').textContent = view === 'menu' ? 'Chat with Genie' : 'Browse menu';
  if (view === 'menu' && !state.restaurants.length) loadRestaurants();
}

async function loadRestaurants() {
  try {
    const data = await api('/api/restaurants?limit=30');
    state.restaurants = data.restaurants || [];
    renderRestaurants();
    if (state.restaurants.length) await loadMenu(state.restaurants[0].id);
    else $('menuNotice').textContent = 'No open restaurants match your profile right now.';
  } catch (e) { $('menuNotice').textContent = e.message; }
}

function renderRestaurants() {
  $('restaurantList').innerHTML = state.restaurants.map(r =>
    `<button class="restaurant-card ${state.selectedRestaurant === r.id ? 'active' : ''}" data-id="${escapeHtml(r.id)}">` +
    `<b>${escapeHtml(r.name)}</b>` +
    `<div class="meta">${escapeHtml(r.cuisine)} · ★${r.rating} · ~${r.eta_minutes ?? '?'} min</div>` +
    `<div class="meta">${r.safe_dish_count} safe dishes · from ₹${r.min_price ?? '?'}</div></button>`).join('');
  $('restaurantList').querySelectorAll('.restaurant-card').forEach(btn => btn.addEventListener('click', () => loadMenu(btn.dataset.id)));
}

async function loadMenu(restaurantId) {
  state.selectedRestaurant = restaurantId;
  renderRestaurants();
  $('menuNotice').textContent = 'Loading menu…';
  $('menuList').innerHTML = '';
  try {
    const data = await api('/api/restaurants/' + encodeURIComponent(restaurantId) + '/menu');
    $('menuNotice').textContent = `${data.restaurant.name} · ${data.count} dishes · travel ~${data.travel_minutes} min`;
    $('menuList').innerHTML = (data.dishes || []).map(d => {
      const badge = d.veg_type === 'veg' ? '<span class="badge">VEG</span>'
        : d.veg_type === 'egg' ? '<span class="badge egg">EGG</span>'
        : '<span class="badge nonveg">NONVEG</span>';
      const meta = [`spice ${d.spice_level}/5`, `prep ${d.prep_minutes} min`, `ETA ~${d.eta_minutes} min`,
        d.allergens?.length ? `allergens: ${d.allergens.join(', ')}` : 'no listed allergens'].join(' · ');
      return `<div class="dish-row"><div class="dish-name">${badge}${escapeHtml(d.name)}` +
        `<span class="dish-meta">${escapeHtml(meta)}</span></div>` +
        `<span class="price">₹${d.price}</span>` +
        `<button class="btn small" data-dish="${escapeHtml(d.id)}" ${d.safe_for_profile ? '' : 'disabled title="Blocked by your diet or allergen profile"'}>Add</button></div>`;
    }).join('') || '<p class="muted">No safe dishes at this restaurant for your profile.</p>';
    $('menuList').querySelectorAll('button[data-dish]').forEach(btn => btn.addEventListener('click', () => addDish(btn.dataset.dish)));
  } catch (e) { $('menuNotice').textContent = e.message; }
}

async function addDish(dishId) {
  try {
    const cart = await api('/api/cart/items', { method: 'POST', body: JSON.stringify({ dish_id: dishId }) });
    if (cart.ok === false) { $('menuNotice').textContent = cart.message || cart.code; return; }
    renderCart(cart);
    $('menuNotice').textContent = 'Added to cart — review it on the right, then preview and place your order.';
  } catch (e) { $('menuNotice').textContent = e.message; }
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
$('menuBtn').addEventListener('click', () => switchView($('menuView').hidden ? 'menu' : 'chat'));
$('backToChatBtn').addEventListener('click', () => switchView('chat'));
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

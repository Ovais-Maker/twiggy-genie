const $ = (id) => document.getElementById(id);
const DEFAULT_PREFS = { diet: 'veg', allergens: ['peanut'], city: 'Bengaluru', budget: 500 };
const state = {
  token: localStorage.getItem('twiggy_token') || '',
  userName: localStorage.getItem('twiggy_user') || '',
  sessionId: localStorage.getItem('twiggy_session') || ('s_' + Math.random().toString(36).slice(2)),
  prefs: JSON.parse(localStorage.getItem('twiggy_prefs') || 'null') || DEFAULT_PREFS,
  messages: [],
  cart: null,
  cartSignature: '',
  confirmationId: null,
  restaurants: [],
  selectedRestaurant: null,
  historyOrders: [],
  speak: false,
  authMode: 'signup',
  pendingReferralCode: '',
  referData: null,
  settingsSection: '',
};

let supportMessages = [];
localStorage.setItem('twiggy_session', state.sessionId);

function updateAuthUI() {
  const loggedIn = !!state.token;
  $('authGate').hidden = loggedIn;
  $('appBody').hidden = !loggedIn;
  $('loginBtn').hidden = loggedIn;
  $('signupBtn').hidden = loggedIn;
  $('logoutBtn').hidden = !loggedIn;
  $('referBtn').hidden = !loggedIn;
  $('referTeaser').hidden = !loggedIn;
  $('authUser').hidden = !loggedIn;
  $('authUser').textContent = state.userName;
}

function clearSession() {
  state.token = '';
  state.userName = '';
  state.sessionId = 's_' + Math.random().toString(36).slice(2);
  state.messages = [];
  state.cart = null;
  state.cartSignature = '';
  state.confirmationId = null;
  state.restaurants = [];
  state.selectedRestaurant = null;
  state.historyOrders = [];
  state.activeOrderId = null;
  historySeq += 1;
  localStorage.removeItem('twiggy_token');
  localStorage.removeItem('twiggy_user');
  localStorage.removeItem('twiggy_prefs');
  localStorage.setItem('twiggy_session', state.sessionId);
  if (state.orderSource) { state.orderSource.close(); state.orderSource = null; }
  $('liveDot').classList.remove('live');
  $('messages').innerHTML = '<div class="bubble assistant welcome">Hi! I\'m Genie. Log in or sign up to start ordering — I\'ll check the menu, respect your diet and allergies, show you a cart preview, and only order after you say yes.</div>';
  $('trace').innerHTML = '';
  $('order').innerHTML = '<p class="muted">No active order yet.</p>';
  $('cart').innerHTML = '<p class="muted">Your cart is empty.</p>';
  $('cartCount').textContent = '0';
  $('cartActions').hidden = true;
  $('cartActions').innerHTML = '';
  $('menuList').innerHTML = '';
  $('profile').textContent = 'Log in to load your diet, allergies and budget.';
  $('history').innerHTML = '<p class="muted">Log in to see your past carts and orders.</p>';
  $('historyMessage').textContent = '';
  $('historyMessage').classList.remove('err');
  state.referData = null;
  $('referCode').textContent = '…';
  $('referShare').textContent = '';
  $('referProgress').textContent = '';
  $('referRewards').innerHTML = '<p class="muted">Log in to view your vouchers.</p>';
  $('referHistory').innerHTML = '<p class="muted">Log in to view your referral history.</p>';
  $('applyReferMsg').textContent = '';
  $('applyReferMsg').classList.remove('err');
  state.settingsSection = '';
  supportMessages = [];
  $('settingsDialog').close();
  $('settingsBody').innerHTML = '';
  document.querySelectorAll('.settings-item').forEach(b => b.classList.remove('active'));
  switchView('chat');
  updateAuthUI();
}

function requireAuth(message = 'Please sign up or log in to start ordering.') {
  if (state.token) return true;
  $('gateMessage').textContent = message;
  openAuth('signup');
  return false;
}

function setToken(token, profile) {
  state.token = token;
  if (profile) {
    state.userName = profile.name || profile.email || 'Account';
    state.prefs = { diet: profile.diet, allergens: profile.allergens || [], city: profile.city, budget: profile.budget };
    localStorage.setItem('twiggy_user', state.userName);
    localStorage.setItem('twiggy_prefs', JSON.stringify(state.prefs));
  }
  localStorage.setItem('twiggy_token', token);
  state.sessionId = 's_' + Math.random().toString(36).slice(2);
  localStorage.setItem('twiggy_session', state.sessionId);
  state.messages = [];
  state.restaurants = [];
  $('messages').innerHTML = '<div class="bubble assistant welcome">Hi! I\'m Genie. Tell me what you\'d like to eat — I\'ll check the menu, respect your diet and allergies, show you a cart preview, and only order after you say yes.</div>';
  $('trace').innerHTML = '';
  $('gateMessage').textContent = '';
  updateAuthUI();
  loadProfile();
  loadHistory();
  loadReferrals();
  startOrderStream();
  if (!$('menuView').hidden) loadRestaurants();
}

async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  if (state.token && !['/api/auth/login', '/api/auth/signup'].includes(path)) {
    headers.Authorization = `Bearer ${state.token}`;
  }
  const res = await fetch(path, { ...options, headers });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && headers.Authorization) {
    clearSession();
    $('gateMessage').textContent = 'Your session expired — please log in again.';
    throw new Error('Session expired — please log in again.');
  }
  if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
  return data;
}

function renderProfile(profile) {
  state.userName = profile.name || profile.email || 'Account';
  localStorage.setItem('twiggy_user', state.userName);
  state.prefs = {
    diet: profile.diet, allergens: profile.allergens || [],
    city: profile.city, budget: profile.budget,
  };
  localStorage.setItem('twiggy_prefs', JSON.stringify(state.prefs));
  $('authUser').textContent = state.userName;
  $('profile').innerHTML = `<b>${escapeHtml(profile.name || 'User')}</b><br>` +
    `${escapeHtml(profile.city)} · ${escapeHtml(profile.diet)}<br>` +
    `Allergens: ${escapeHtml((profile.allergens || []).join(', ') || 'none')}<br>` +
    `Budget: ₹${profile.budget}<br>` +
    `<span class="muted">${escapeHtml(profile.address || '')}</span>`;
}

async function loadProfile() {
  if (!state.token) return;
  try {
    const { profile } = await api('/api/profile');
    renderProfile(profile);
  } catch (e) { $('profile').textContent = e.message; }
}

function formatStamp(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? String(iso || '') : d.toLocaleString();
}

function setHistoryMessage(text = '', isError = false) {
  $('historyMessage').textContent = text;
  $('historyMessage').classList.toggle('err', isError);
}

function renderHistory(orders) {
  state.historyOrders = orders || [];
  if (!state.historyOrders.length) {
    $('history').innerHTML = '<p class="muted">No past carts yet. Place an order to see it here.</p>';
    return;
  }
  $('history').innerHTML = state.historyOrders.map(o => {
    const lines = (o.items || []).map(i =>
      `${i.quantity}× ${escapeHtml(i.name)} — ₹${i.line_total}`).join('<br>');
    const trail = (o.events || []).map(e => e.status.replaceAll('_', ' ')).join(' → ') || o.status;
    return `<div class="history-item" data-order="${escapeHtml(o.id)}">` +
      `<div class="history-head"><b>${escapeHtml(o.id)}</b>` +
      `<span class="pill">${escapeHtml(o.status.replaceAll('_', ' '))}</span><b>₹${o.total}</b></div>` +
      `<div class="muted">${escapeHtml(formatStamp(o.created_at))} · ${(o.items || []).length} item(s)</div>` +
      `<div class="history-lines">${lines}</div>` +
      `<div class="history-trail">${escapeHtml(trail)}</div>` +
      `<button type="button" class="btn ghost small reorder-btn" data-order="${escapeHtml(o.id)}">Reorder</button>` +
      `</div>`;
  }).join('');
  $('history').querySelectorAll('.history-item').forEach(el => {
    const order = state.historyOrders.find(o => o.id === el.dataset.order);
    if (order && order.status === 'DELIVERED') {
      el.insertAdjacentHTML('beforeend', ratingFormHtml(order));
      bindRatingForm(el, order);
    }
  });
  $('history').querySelectorAll('.reorder-btn').forEach(btn =>
    btn.addEventListener('click', () => reorderOrder(btn.dataset.order)));
}

function ratingFormHtml(order) {
  const fb = order.feedback;
  const rating = fb?.rating || 5;
  const stars = [1, 2, 3, 4, 5].map(n =>
    `<button type="button" class="star-btn ${n <= rating ? 'active' : ''}" data-rating="${n}" ` +
    `aria-label="${n} star${n > 1 ? 's' : ''}" aria-pressed="${n === rating}">★</button>`).join('');
  const label = fb
    ? `Your rating: ${'★'.repeat(fb.rating)}${'☆'.repeat(5 - fb.rating)} · Rate us again or edit feedback`
    : 'Rate us & share feedback';
  return `<div class="rate-box">` +
    `<div class="rate-label">${escapeHtml(label)}</div>` +
    `<div class="stars" role="group" aria-label="Rate order ${escapeHtml(order.id)}">${stars}</div>` +
    `<input class="feedback-input" maxlength="1000" placeholder="Your feedback (optional)" value="${escapeHtml(fb?.feedback || '')}" />` +
    `<button type="button" class="btn primary small rate-submit">${fb ? 'Update feedback' : 'Submit rating & feedback'}</button>` +
    `<div class="rate-msg muted"></div></div>`;
}

function bindRatingForm(root, order) {
  const box = root.querySelector('.rate-box');
  if (!box) return;
  box.dataset.rating = String(order.feedback?.rating || 5);
  box.querySelectorAll('.star-btn').forEach(btn => btn.addEventListener('click', () => {
    const chosen = Number(btn.dataset.rating);
    box.dataset.rating = String(chosen);
    box.querySelectorAll('.star-btn').forEach(b => {
      const n = Number(b.dataset.rating);
      b.classList.toggle('active', n <= chosen);
      b.setAttribute('aria-pressed', String(n === chosen));
    });
  }));
  box.querySelector('.rate-submit').addEventListener('click', () => submitRating(order.id, box));
}

async function submitRating(orderId, box) {
  const rating = Number(box.dataset.rating || 5);
  const feedback = box.querySelector('.feedback-input').value.trim();
  const msg = box.querySelector('.rate-msg');
  try {
    const res = await api('/api/orders/' + encodeURIComponent(orderId) + '/feedback', {
      method: 'POST', body: JSON.stringify({ rating, feedback }),
    });
    if (res.ok === false) { msg.textContent = res.message || res.code; msg.classList.add('err'); return; }
    const thanks = `Thanks! Saved ${rating}★${feedback ? ' and your feedback' : ''}.`;
    msg.textContent = thanks;
    msg.classList.remove('err');
    if (orderId === state.activeOrderId) renderOrder(res.order);
    await loadHistory();
    refreshOpenSettings();
    const boxes = [
      ...(orderId === state.activeOrderId ? [$('order')] : []),
      ...$('history').querySelectorAll(`.history-item[data-order="${orderId}"]`),
    ];
    boxes.forEach(root => {
      const savedMsg = root.querySelector('.rate-msg');
      if (savedMsg) { savedMsg.textContent = thanks; savedMsg.classList.remove('err'); }
    });
  } catch (e) { msg.textContent = e.message; msg.classList.add('err'); }
}

let historySeq = 0;

async function loadHistory() {
  if (!state.token) return;
  const seq = ++historySeq;
  try {
    const data = await api('/api/cart/history');
    if (seq !== historySeq || !state.token) return;
    renderHistory(data.orders || []);
    renderCart(data.current_cart);
    refreshOpenSettings();
  } catch (e) { if (seq === historySeq) setHistoryMessage(e.message, true); }
}

async function reorderOrder(orderId) {
  if (!requireAuth()) return;
  const order = state.historyOrders.find(o => o.id === orderId);
  if (!order) return;
  setHistoryMessage('');
  try {
    let cart = null;
    for (const item of order.items || []) {
      cart = await api('/api/cart/items', {
        method: 'POST', body: JSON.stringify({ dish_id: item.dish_id, quantity: item.quantity }),
      });
      if (cart.ok === false) { setHistoryMessage(cart.message || cart.code, true); return; }
    }
    if (cart) renderCart(cart);
    setHistoryMessage(`Added ${order.id} to your live cart.`);
  } catch (e) { setHistoryMessage(e.message, true); }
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
  if (!requireAuth()) return;
  try {
    const preview = await api('/api/orders/preview', { method: 'POST' });
    if (preview.ok === false) { renderCartActions(preview.message || preview.code, true); return; }
    state.confirmationId = preview.confirmation_id;
    const discount = preview.discount ? ` · 🎁 20% referral discount −₹${preview.discount} (total ₹${preview.total})` : '';
    renderCartActions(`Preview ${preview.confirmation_id} · ETA ~${preview.estimated_delivery_minutes} min · total ₹${preview.total}${discount} · reply by placing the order.`);
  } catch (e) { renderCartActions(e.message, true); }
}

async function placeDirectOrder() {
  if (!requireAuth() || !state.confirmationId) return;
  try {
    const placed = await api('/api/orders', {
      method: 'POST', body: JSON.stringify({ confirmation_id: state.confirmationId }),
    });
    if (placed.ok === false) { renderCartActions(placed.message || placed.code, true); return; }
    state.confirmationId = null;
    renderOrder(placed.order);
    startOrderStream();
    await loadHistory();
    loadReferrals();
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
  if (!requireAuth()) return;
  try {
    const cart = await api('/api/cart/items', { method: 'POST', body: JSON.stringify({ dish_id: dishId }) });
    if (cart.ok === false) { $('menuNotice').textContent = cart.message || cart.code; return; }
    renderCart(cart);
    $('menuNotice').textContent = 'Added to cart — review it on the right, then preview and place your order.';
  } catch (e) { $('menuNotice').textContent = e.message; }
}

function renderOrder(order) {
  if (!order) return;
  state.activeOrderId = order.id;
  const steps = ['PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED'];
  const idx = steps.indexOf(order.status);
  $('order').innerHTML = `<div style="font-size:12px;color:var(--muted);margin-bottom:6px">${escapeHtml(order.id)} · ₹${order.total}</div>` +
    steps.map((s, n) => `<div class="order-step ${n <= idx || order.status === 'CANCELLED' ? 'done' : ''}">${n <= idx ? '●' : '○'} ${s.replaceAll('_', ' ')}</div>`).join('') +
    (order.status === 'DELIVERED' ? '' : '<p class="muted">Rate us &amp; feedback unlock when your order is delivered.</p>');
  if (order.status === 'DELIVERED') {
    $('order').insertAdjacentHTML('beforeend', ratingFormHtml(order));
    bindRatingForm($('order'), order);
  }
}

async function sendMessage(text) {
  if (!requireAuth()) return;
  addMessage('user', text);
  const assistant = addMessage('assistant', '');
  $('messageInput').disabled = true;
  try {
    const res = await fetch('/api/genie/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${state.token}` },
      body: JSON.stringify({ session_id: state.sessionId, message: text, history: state.messages.slice(-8) }),
    });
    if (res.status === 401) {
      clearSession();
      $('gateMessage').textContent = 'Your session expired — please log in again.';
      throw new Error('Session expired — please log in again.');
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
        else if (event.type === 'order') { renderOrder(event.order); loadHistory(); loadReferrals(); startOrderStream(); }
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
  const es = new EventSource(`/api/orders/stream?token=${encodeURIComponent(token)}`);
  state.orderSource = es;
  es.onopen = () => $('liveDot').classList.add('live');
  es.onmessage = (e) => {
    const event = JSON.parse(e.data);
    if (event.type === 'order') { renderOrder(event.order); loadHistory(); loadReferrals(); }
  };
  es.onerror = async () => {
    $('liveDot').classList.remove('live');
    if (state.orderSource !== es || state.token !== token) return;
    // Normal stream timeout reconnects automatically; verify the token on error
    // so a recycled server session logs the user out instead of spinning on 401.
    try { await api('/api/profile'); } catch (_) { /* 401 handled by api() */ }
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
$('historyRefreshBtn').addEventListener('click', () => { if (requireAuth()) loadHistory(); });
$('backToChatBtn').addEventListener('click', () => switchView('chat'));
$('newChatBtn').addEventListener('click', () => {
  state.sessionId = 's_' + Math.random().toString(36).slice(2);
  localStorage.setItem('twiggy_session', state.sessionId);
  state.messages = [];
  $('messages').innerHTML = '';
  $('trace').innerHTML = '';
});
function openAuth(mode) {
  state.authMode = mode;
  $('authTitle').textContent = mode === 'signup' ? 'Create your account' : 'Welcome back — log in';
  $('signupFields').hidden = mode !== 'signup';
  $('authReferral').value = state.pendingReferralCode;
  $('authMessage').textContent = state.pendingReferralCode ? `Invited with code ${state.pendingReferralCode}.` : '';
  $('authDialog').showModal();
  $('authEmail').focus();
}

async function auth() {
  const email = $('authEmail').value.trim();
  const password = $('authPassword').value;
  const body = state.authMode === 'signup'
    ? {
        email, password,
        name: $('authName').value.trim() || undefined,
        diet: $('authDiet').value,
        city: $('authCity').value.trim() || 'Bengaluru',
        allergens: $('authAllergens').value.split(',').map(s => s.trim()).filter(Boolean),
        referral_code: $('authReferral').value.trim().toUpperCase() || state.pendingReferralCode || undefined,
      }
    : { email, password };
  try {
    const path = state.authMode === 'signup' ? '/api/auth/signup' : '/api/auth/login';
    const data = await api(path, { method: 'POST', body: JSON.stringify(body) });
    $('authPassword').value = '';
    state.pendingReferralCode = '';
    setToken(data.token, data.profile);
    $('authDialog').close();
  } catch (e) { $('authMessage').textContent = e.message; }
}

async function logout() {
  try { if (state.token) await api('/api/auth/logout', { method: 'POST' }); }
  catch (_) { /* revoke locally even if offline */ }
  $('authPassword').value = '';
  clearSession();
  $('gateMessage').textContent = 'You are logged out. Log in or sign up to order again.';
}

function closeAuth() {
  $('authDialog').close();
  $('authMessage').textContent = '';
}
$('authCloseBtn').addEventListener('click', closeAuth);
$('authCancelBtn').addEventListener('click', closeAuth);
$('authDialog').addEventListener('click', e => { if (e.target === $('authDialog')) closeAuth(); });
$('loginBtn').addEventListener('click', () => openAuth('login'));
$('signupBtn').addEventListener('click', () => openAuth('signup'));
$('gateLoginBtn').addEventListener('click', () => openAuth('login'));
$('gateSignupBtn').addEventListener('click', () => openAuth('signup'));
$('logoutBtn').addEventListener('click', logout);
$('authForm').addEventListener('submit', e => { e.preventDefault(); auth(); });
$('loginSubmit').addEventListener('click', () => { state.authMode = 'login'; auth(); });
$('signupSubmit').addEventListener('click', () => { state.authMode = 'signup'; auth(); });

// Profile editor: calls PATCH /api/profile; guardrails re-read the saved row.
function closeProfileEditor() {
  $('profileDialog').close();
  $('profileMessage').textContent = '';
}

async function openProfileEditor() {
  if (!requireAuth('Please log in to edit your profile.')) return;
  $('profileMessage').textContent = '';
  try {
    const { profile } = await api('/api/profile');
    $('profName').value = profile.name || '';
    $('profDiet').value = profile.diet;
    $('profCity').value = profile.city || '';
    $('profAddress').value = profile.address || '';
    $('profAllergens').value = (profile.allergens || []).join(', ');
    $('profBudget').value = profile.budget;
    $('profileDialog').showModal();
  } catch (e) { $('profileMessage').textContent = e.message; }
}

async function saveProfile() {
  const body = {
    name: $('profName').value.trim() || undefined,
    diet: $('profDiet').value,
    city: $('profCity').value.trim() || 'Bengaluru',
    address: $('profAddress').value.trim() || undefined,
    allergens: $('profAllergens').value.split(',').map(s => s.trim().toLowerCase()).filter(Boolean),
    budget: Number($('profBudget').value),
  };
  try {
    const { profile } = await api('/api/profile', { method: 'PATCH', body: JSON.stringify(body) });
    renderProfile(profile);
    state.confirmationId = null;
    renderCartActions('Profile updated — any previous preview was cancelled.');
    if (!$('menuView').hidden) await loadRestaurants();
    $('profileDialog').close();
  } catch (e) { $('profileMessage').textContent = e.message; }
}

$('editProfileBtn').addEventListener('click', openProfileEditor);
$('profileCloseBtn').addEventListener('click', closeProfileEditor);
$('profileCancelBtn').addEventListener('click', closeProfileEditor);
$('profileSaveBtn').addEventListener('click', saveProfile);
$('profileDialog').addEventListener('click', e => { if (e.target === $('profileDialog')) closeProfileEditor(); });
$('profileForm').addEventListener('submit', e => { e.preventDefault(); saveProfile(); });

// Refer & earn: 2 completed referrals = one 20% discount voucher.
async function loadReferrals() {
  if (!state.token) return;
  try {
    const data = await api('/api/referrals');
    state.referData = data;
    renderReferrals(data);
    refreshOpenSettings();
  } catch (e) { $('referProgress').textContent = e.message; }
}

function renderReferrals(data) {
  $('referCode').textContent = data.referral_code || '…';
  $('referShare').textContent = `Share link: ${location.origin}${data.share_link || ''}`;
  if (data.available_discounts > 0) {
    $('referProgress').innerHTML =
      `<b>${data.available_discounts} × 20% discount ready!</b> Applied automatically on your next order. ` +
      `${data.successful_referrals} completed referrals · ${data.next_reward_in} more for the next voucher.`;
  } else {
    $('referProgress').innerHTML =
      `${data.successful_referrals} completed referral${data.successful_referrals === 1 ? '' : 's'} · ` +
      `<b>${data.next_reward_in} more</b> to unlock your next 20% discount.`;
  }
  $('referRewards').innerHTML = data.rewards.length
    ? data.rewards.map(r => `<div class="refer-entry"><span>${r.percent}% off · earned after ${r.milestone} friends` +
        `${r.used_order_id ? ` · used on ${escapeHtml(r.used_order_id)}` : ''}</span>` +
        `<span class="pill">${escapeHtml(r.status.toLowerCase())}</span></div>`).join('')
    : '<p class="muted">No vouchers yet — complete 2 referrals to earn 20% off.</p>';
  $('referHistory').innerHTML = data.history.length
    ? data.history.map(h => {
        const done = !!h.completed_at;
        return `<div class="refer-entry"><span><b>${escapeHtml(h.friend_name || 'Friend')}</b> · ${escapeHtml(h.code)}` +
          `<br><span class="muted">${escapeHtml(formatStamp(h.created_at))}${done ? ` · first order ${escapeHtml(h.first_order_id || '')}` : ''}</span></span>` +
          `<span class="pill">${done ? 'Completed ✓' : 'Awaiting first order'}</span></div>`;
      }).join('')
    : '<p class="muted">No referrals yet. Share your code above!</p>';
}

function openReferDialog() {
  if (!requireAuth('Please log in to use Refer & earn.')) return;
  $('applyReferMsg').textContent = '';
  $('applyReferMsg').classList.remove('err');
  if (state.referData) renderReferrals(state.referData);
  $('referDialog').showModal();
  loadReferrals();
}

function closeReferDialog() {
  $('referDialog').close();
  $('applyReferMsg').textContent = '';
}

async function copyReferCode() {
  const code = $('referCode').textContent.trim();
  if (!code || code === '…') return;
  try { await navigator.clipboard.writeText(code); $('applyReferMsg').textContent = `Copied ${code}!`; }
  catch (_) { $('applyReferMsg').textContent = `Your code: ${code}`; }
  $('applyReferMsg').classList.remove('err');
}

async function applyReferral() {
  const code = $('applyReferCode').value.trim();
  const msg = $('applyReferMsg');
  try {
    const res = await api('/api/referrals/apply', { method: 'POST', body: JSON.stringify({ code }) });
    msg.textContent = res.ok === false ? (res.message || res.code) : res.message;
    msg.classList.toggle('err', res.ok === false);
    if (res.ok !== false) { $('applyReferCode').value = ''; state.pendingReferralCode = ''; await loadReferrals(); }
  } catch (e) { msg.textContent = e.message; msg.classList.add('err'); }
}

$('referBtn').addEventListener('click', openReferDialog);
$('referTeaser').addEventListener('click', openReferDialog);
$('referCloseBtn').addEventListener('click', closeReferDialog);
$('referCancelBtn').addEventListener('click', closeReferDialog);
$('referDialog').addEventListener('click', e => { if (e.target === $('referDialog')) closeReferDialog(); });
$('copyReferBtn').addEventListener('click', copyReferCode);
$('applyReferBtn').addEventListener('click', applyReferral);

const refParam = new URLSearchParams(location.search).get('ref');
if (refParam) {
  state.pendingReferralCode = refParam.trim().toUpperCase();
  history.replaceState(null, '', location.pathname);
  $('authReferral').value = state.pendingReferralCode;
}

// Right-side settings menu: dashboard, about us, profile, order history, rate & feedback, chat support.
const SETTINGS_TITLES = {
  dashboard: '📊 Dashboard', about: 'ℹ️ About us', profile: '👤 Profile',
  history: '🧾 Order history', feedback: '⭐ Rate us & feedback', support: '💬 Chat support',
};

function closeSettings() {
  $('settingsDialog').close();
  state.settingsSection = '';
  document.querySelectorAll('.settings-item').forEach(b => b.classList.remove('active'));
}

function refreshOpenSettings() {
  if (state.settingsSection && $('settingsDialog').open) renderSettings();
}

async function openSettings(section) {
  if (section !== 'about' && !requireAuth('Please sign up or log in to open Settings.')) return;
  state.settingsSection = section;
  document.querySelectorAll('.settings-item').forEach(b => b.classList.toggle('active', b.dataset.settings === section));
  if (section === 'profile') {
    $('settingsDialog').close();
    document.querySelectorAll('.settings-item').forEach(b => b.classList.remove('active'));
    state.settingsSection = '';
    openProfileEditor();
    return;
  }
  $('settingsTitle').textContent = SETTINGS_TITLES[section] || 'Settings';
  $('settingsBody').innerHTML = '<p class="muted">Loading…</p>';
  $('settingsDialog').showModal();
  if (section === 'dashboard') await Promise.all([loadHistory(), loadReferrals()]);
  else if (section === 'history' || section === 'feedback') await loadHistory();
  renderSettings();
}

function renderSettings() {
  const s = state.settingsSection;
  if (s === 'dashboard') renderDashboard();
  else if (s === 'about') renderAbout();
  else if (s === 'history') renderSettingsHistory();
  else if (s === 'feedback') renderSettingsFeedback();
  else if (s === 'support') renderSupport();
}

function orderCardsHtml(orders, withRating) {
  if (!orders.length) return '<p class="muted">No orders yet. Place an order to see it here.</p>';
  return `<div class="settings-list">${orders.map(o => {
    const lines = (o.items || []).map(i => `${i.quantity}× ${escapeHtml(i.name)} — ₹${i.line_total}`).join('<br>');
    const trail = (o.events || []).map(e => e.status.replaceAll('_', ' ')).join(' → ');
    const saved = o.discount ? ` · <span style="color:var(--accent2)">saved ₹${o.discount}</span>` : '';
    return `<div class="history-item" data-order="${escapeHtml(o.id)}">` +
      `<div class="history-head"><b>${escapeHtml(o.id)}</b>` +
      `<span class="pill">${escapeHtml(o.status.replaceAll('_', ' '))}</span><b>₹${o.total}${saved}</b></div>` +
      `<div class="muted">${escapeHtml(formatStamp(o.created_at))} · ${(o.items || []).length} item(s)</div>` +
      `<div class="history-lines">${lines}</div><div class="history-trail">${escapeHtml(trail)}</div>` +
      (o.feedback ? `<div class="muted">Your rating: ${'★'.repeat(o.feedback.rating)}${'☆'.repeat(5 - o.feedback.rating)}${o.feedback.feedback ? ` — ${escapeHtml(o.feedback.feedback)}` : ''}</div>` : '') +
      `<button type="button" class="btn ghost small reorder-btn" data-order="${escapeHtml(o.id)}">Reorder</button>` +
      (withRating && o.status === 'DELIVERED' ? ratingFormHtml(o) : '') +
      `</div>`;
  }).join('')}</div>`;
}

function bindOrderCards(root) {
  root.querySelectorAll('.history-item').forEach(el => {
    const order = state.historyOrders.find(o => o.id === el.dataset.order);
    if (order && order.status === 'DELIVERED') bindRatingForm(el, order);
  });
  root.querySelectorAll('.reorder-btn').forEach(btn =>
    btn.addEventListener('click', () => { closeSettings(); reorderOrder(btn.dataset.order); }));
}

function renderSettingsHistory() {
  $('settingsBody').innerHTML = '<div class="settings-body">' + orderCardsHtml(state.historyOrders, false) + '</div>';
  bindOrderCards($('settingsBody'));
}

function renderSettingsFeedback() {
  const delivered = state.historyOrders.filter(o => o.status === 'DELIVERED');
  $('settingsBody').innerHTML = '<div class="settings-body">' +
    '<p class="muted">Rate your completed orders (1–5 stars + optional feedback). You can update a rating anytime.</p>' +
    orderCardsHtml(delivered, true) + '</div>';
  bindOrderCards($('settingsBody'));
}

function renderDashboard() {
  const orders = state.historyOrders;
  const ref = state.referData || {};
  const cart = state.cart || {};
  const spent = orders.reduce((s, o) => s + (o.total || 0), 0);
  const saved = orders.reduce((s, o) => s + (o.discount || 0), 0);
  const delivered = orders.filter(o => o.status === 'DELIVERED');
  const rated = delivered.filter(o => o.feedback);
  const avg = rated.length ? (rated.reduce((s, o) => s + o.feedback.rating, 0) / rated.length).toFixed(1) : '—';
  const active = orders.find(o => o.id === state.activeOrderId);
  $('settingsBody').innerHTML = `<div class="settings-body">
    <div class="dashboard-grid">
      <div class="dashboard-card"><b>${orders.length}</b><span>Orders placed</span></div>
      <div class="dashboard-card"><b>₹${spent}</b><span>Total spent</span></div>
      <div class="dashboard-card"><b>${delivered.length}</b><span>Delivered</span></div>
      <div class="dashboard-card"><b>₹${saved}</b><span>Referral discounts saved</span></div>
      <div class="dashboard-card"><b>${ref.available_discounts ?? 0}</b><span>20% vouchers ready</span></div>
      <div class="dashboard-card"><b>${avg}${avg !== '—' ? '★' : ''}</b><span>Your average rating</span></div>
    </div>
    <p class="muted">Cart: ${cart.item_count || 0} item(s)${cart.total ? ` · ₹${cart.total}` : ''} · ` +
      `Active order: ${active ? `${escapeHtml(active.id)} (${escapeHtml(active.status.replaceAll('_', ' '))})` : 'none'}</p>
    <p class="muted">Account: ${escapeHtml(state.userName || 'Twiggy User')} · ${escapeHtml(state.prefs.city)} · ` +
      `${escapeHtml(state.prefs.diet)} · allergens: ${escapeHtml((state.prefs.allergens || []).join(', ') || 'none')} · budget ₹${state.prefs.budget}</p>
    <p class="muted">Referral code: <code>${escapeHtml(ref.referral_code || '…')}</code> · ` +
      `${ref.successful_referrals ?? 0} completed referrals · ${ref.next_reward_in ?? 2} more to the next 20% voucher</p>
    <div class="dialog-actions">
      <button type="button" class="btn ghost small" id="dashHistoryBtn">View order history</button>
      <button type="button" class="btn ghost small" id="dashReferBtn">🎁 Refer &amp; earn</button>
      <button type="button" class="btn ghost small" id="dashSupportBtn">Chat support</button>
    </div>
  </div>`;
  $('dashHistoryBtn').addEventListener('click', () => openSettings('history'));
  $('dashReferBtn').addEventListener('click', () => { closeSettings(); openReferDialog(); });
  $('dashSupportBtn').addEventListener('click', () => openSettings('support'));
}

function renderAbout() {
  $('settingsBody').innerHTML = `<div class="settings-body">
    <p><b>Twiggy Genie</b> — order food by talking, with safety guardrails built into every step.</p>
    <ul class="about-list">
      <li>Catalogue: 120 restaurants and 3,000 dishes from the supplied dataset, with all official prices untouched.</li>
      <li>One business layer (FastAPI + SQLite WAL) exposed both as REST and as a bearer-authenticated Streamable HTTP MCP server at <code>/mcp</code>.</li>
      <li>Code-level guardrails: diet, allergen, closed-restaurant, default-budget and ₹2,000 high-value confirmation checks; injected menu text is stripped at seed time.</li>
      <li>Orders require a single-use, expiring <code>CF_…</code> preview confirmation after you say yes; live status streams via SSE.</li>
      <li>Extras: cart history + guarded Reorder, per-order Rate us &amp; feedback, Refer &amp; earn (2 completed referrals = 20% off), Hinglish, voice and group-size ordering.</li>
    </ul>
    <p class="muted">Endpoints: <code>/</code> web UI · <code>/mcp</code> MCP · <code>/healthz</code> health · <code>/docs</code> OpenAPI.</p>
  </div>`;
}

function supportReply(text) {
  const q = String(text || '').toLowerCase();
  const orders = state.historyOrders;
  const ref = state.referData || {};
  if (/^(hi|hello|hey|namaste)\b/.test(q)) return 'Namaste! I am the Twiggy Genie helpdesk. Ask me about order status, ETAs, diet & allergens, ratings, referrals or order history — or tap a quick topic below.';
  if (/cancel|refund|payment|charge/.test(q)) return 'Orders can be cancelled while PLACED or ACCEPTED; once preparing or out for delivery they cannot be cancelled. This is a demo catalogue with dataset prices — no real payment is charged.';
  if (/refer|discount|voucher|20%|code/.test(q)) return `Your referral code is ${ref.referral_code || '…'} (share link ${location.origin}${ref.share_link || ''}). Every 2 friends who complete their first delivered order earn you a 20% discount, applied automatically at checkout. You currently have ${ref.available_discounts ?? 0} voucher(s) ready and ${ref.successful_referrals ?? 0} completed referrals.`;
  if (/allerg|diet|veg|jain|egg/.test(q)) return `Your saved diet is ${state.prefs.diet} with allergens: ${(state.prefs.allergens || []).join(', ') || 'none'}. Every search, menu add, cart check and order placement rejects dishes that conflict with these, and cuisine filters fall back safely. Update them any time from Profile in Settings.`;
  if (/rate|feedback|review|star/.test(q)) return 'Open "Rate us & feedback" in Settings to leave 1–5 stars and a comment on any delivered order. Ratings unlock after delivery and can be updated later.';
  if (/history|past|previous|reorder/.test(q)) return `You have ${orders.length} past order(s). "Order history" in Settings shows items, totals, status timelines and a guarded Reorder button that re-checks your diet, allergens and budget.`;
  if (/order|track|deliver|status|where/.test(q)) {
    const o = orders.find(x => x.id === state.activeOrderId) || orders[0];
    return o ? `Latest order ${o.id} is ${o.status.replaceAll('_', ' ')} (₹${o.total}). Status advances automatically: PLACED → ACCEPTED → PREPARING → OUT FOR DELIVERY → DELIVERED, streamed live in Order tracking.` : 'You have no orders yet. Use the main Genie chat to place one — it shows a preview first and only orders after you say yes.';
  }
  if (/eta|time|minute|late/.test(q)) return 'ETA = dish prep time + travel time calculated by distance from the restaurant to your saved address. You can filter by max ETA in chat ("arrives in 30 minutes") or on the menu.';
  if (/budget|price|cost|expensive/.test(q)) return `Your default budget is ₹${state.prefs.budget}. Any cart above ₹2,000 explicitly requires confirmation, and catalogue prices are never altered.`;
  return 'I can help with order status, delivery ETAs, diet & allergen safety, referrals & discounts, ratings, cancellations and order history. Pick a quick topic below, or use the main Genie chat to place a new order.';
}

function renderSupport() {
  if (!supportMessages.length) {
    supportMessages.push({ role: 'assistant', text: 'Hi! I am the Twiggy Genie helpdesk — automated help for your account, orders, safety rules and referrals. For placing a new order, use the main Genie chat.' });
  }
  $('settingsBody').innerHTML = `<div class="settings-body">
    <div id="supportChat" class="support-chat">${supportMessages.map(m =>
      `<div class="bubble ${m.role}">${escapeHtml(m.text)}</div>`).join('')}</div>
    <form id="supportForm" class="support-form">
      <input id="supportInput" autocomplete="off" placeholder="Ask about orders, refunds, diet, referrals…" />
      <button class="btn primary small" type="submit">Send</button>
    </form>
    <div class="support-quick">
      <button type="button" class="chip" data-support="Where is my order?">Order status</button>
      <button type="button" class="chip" data-support="How do referrals and 20% discount work?">Referrals</button>
      <button type="button" class="chip" data-support="How are allergies and diet handled?">Diet &amp; allergens</button>
      <button type="button" class="chip" data-support="How do I rate my order?">Rate us</button>
      <button type="button" class="chip" data-support="Can I cancel my order?">Cancellation</button>
    </div>
  </div>`;
  $('supportForm').addEventListener('submit', e => {
    e.preventDefault();
    const text = $('supportInput').value.trim();
    if (!text) return;
    $('supportInput').value = '';
    sendSupport(text);
  });
  $('settingsBody').querySelectorAll('[data-support]').forEach(btn =>
    btn.addEventListener('click', () => sendSupport(btn.dataset.support)));
  const chat = $('supportChat');
  chat.scrollTop = chat.scrollHeight;
}

function sendSupport(text) {
  supportMessages.push({ role: 'user', text });
  supportMessages.push({ role: 'assistant', text: supportReply(text) });
  renderSupport();
}

$('settingsMenu').addEventListener('click', e => {
  const btn = e.target.closest('.settings-item');
  if (btn) openSettings(btn.dataset.settings);
});
$('settingsCloseBtn').addEventListener('click', closeSettings);
$('settingsDialog').addEventListener('click', e => { if (e.target === $('settingsDialog')) closeSettings(); });

updateAuthUI();
if (state.token) { loadProfile(); loadHistory(); loadReferrals(); startOrderStream(); }

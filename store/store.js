'use strict';
const $ = (s) => document.querySelector(s);
const app = $('#app'),
  modal = $('#modal'),
  sheet = $('#sheet');
const esc = (s) =>
  String(s ?? '').replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c],
  );
const money = (v, c = 'usd') =>
  (c === 'usd' ? '$' : '₹') +
  Number(v).toLocaleString('en-IN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: c === 'usd' ? 6 : 2,
  });
const date = (v) => new Date(v).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
const status = (v) => `<span class="status">${esc(v.replaceAll('_', ' '))}</span>`;
const paths = {
  store: 'M3 9l2-6h14l2 6M3 9a3 3 0 006 0 3 3 0 006 0 3 3 0 006 0M5 13v8h14v-8M10 21v-6h4v6',
  orders: 'M5 6h14l2 15H3L5 6zm4 3V5a3 3 0 016 0v4',
  wallet: 'M20 8V5H5a3 3 0 000 6h16v10H5a3 3 0 01-3-3V8M21 14h-5v3h5',
  support: 'M3 13v-2a9 9 0 0118 0v6a4 4 0 01-4 4h-5M3 12h4v6H5a2 2 0 01-2-2zm18 0h-4v6h2a2 2 0 002-2z',
  search: 'M19 10a8 8 0 11-16 0 8 8 0 0116 0zm-2 6 5 6',
  close: 'M6 6l12 12M6 18L18 6',
  bolt: 'M13 2L4 14h7l-1 8 10-12h-8z',
  copy: 'M9 9h12v12H9zM5 15H3V3h12v2',
  check: 'M3 12l6 6L21 6',
  person: 'M16 7a4 4 0 11-8 0 4 4 0 018 0zM4 21v-2a6 6 0 016-6h4a6 6 0 016 6v2',
  grid: 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z',
  light: 'M17 12a5 5 0 11-10 0 5 5 0 0110 0zM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4m11.2 11.2L19 19M5 19l1.4-1.4M17.6 6.4L19 5',
  dark: 'M21 14A9.2 9.2 0 0110 3a9.2 9.2 0 1011 11z',
  marketplace: 'M10 3Q11 12 19 13Q11 14 10 22Q9 14 1 13Q9 12 10 3zM19 2v6m-3-3h6',
};
const icon = (k) =>
  k === 'telegram'
    ? '<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M21.7 3.1c.9-.3 1.4.3 1.2 1.5l-3.6 16.1c-.2 1-1 1.3-1.9.7l-5.6-4.2-2.8 2.7c-.3.3-.5.5-1 .5l.4-5.7L18.8 5.5c.5-.4-.1-.6-.7-.2L5.3 13.4l-5-1.6c-1.1-.3-1.1-1 .2-1.5z"/></svg>'
    : `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
function initThemes() {
  const picker = $('#themes');
  const trigger = picker.querySelector('summary');
  const choices = picker.querySelectorAll('button');
  function update() {
    for (const choice of choices) {
      const selected = choice.dataset.theme === document.documentElement.dataset.theme;
      choice.setAttribute('aria-pressed', String(selected));
      if (selected) {
        $('#current-theme').innerHTML = choice.innerHTML;
        trigger.setAttribute('aria-label', 'Choose theme, current theme ' + choice.textContent);
      }
    }
  }
  function close() {
    picker.open = false;
    trigger.focus();
  }
  for (const choice of choices) {
    const theme = choice.dataset.theme;
    choice.innerHTML = icon(theme) + '<span>' + choice.textContent + '</span>';
    choice.onclick = () => {
      applyTheme(theme);
      savePreference('theme', theme);
      update();
      close();
    };
  }
  picker.addEventListener('keydown', (event) => {
    if (picker.open && event.key === 'Escape') close();
  });
  for (const event of ['click', 'focusin']) {
    document.addEventListener(event, (e) => {
      if (picker.open && !picker.contains(e.target)) picker.open = false;
    });
  }
  window.addEventListener('storage', (event) => {
    if (event.key === 'theme' || event.key === null) {
      applyTheme(event.newValue);
      update();
    }
  });
  update();
}
initThemes();

let shop,
  account,
  admin,
  tab = ['customers', 'suppliers'].includes(location.hash.slice(1))
    ? location.hash.slice(1)
    : 'products',
  currency = readPreference('currency') === 'inr' ? 'inr' : 'usd';
let category = 0,
  query = '',
  sort = 'default',
  cart = null,
  payment = null,
  afterLogin,
  toastTimer;
const path = location.pathname;
const button = (action, label, cls = 'outline', id = '') =>
  `<button type="button" class="${cls}" data-action="${action}" data-id="${esc(id)}">${label}</button>`;
const submit = (label) => `<button class="primary" type="submit">${label}</button>`;
const input = (label, name, value = '', attrs = 'required') =>
  `<label>${label}<input name="${name}" value="${esc(value)}" ${attrs}></label>`;
const area = (label, name, value = '', attrs = '') =>
  `<label>${label}<textarea name="${name}" ${attrs}>${esc(value)}</textarea></label>`;
const option = (key, label, sel) =>
  `<option value="${esc(key)}" ${String(key) === String(sel) ? 'selected' : ''}>${esc(label)}</option>`;
const copy = (s) => button('copy', icon('copy') + ' Copy', 'copy', s);
const text = (s) =>
  esc(
    (s || '')
      .replace(/\[([^\]]+)\]\(emoji\/\d+\)/g, '$1')
      .replaceAll('**', '')
      .replaceAll('__', ''),
  );
const descriptionInline = (line) =>
  esc(line.replace(/\[([^\]]+)\]\(emoji\/\d+\)/g, '$1'))
    .replace(/\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`/g, (_, bold, italic, code) => {
      if (bold) return `<strong>${bold.trim()}</strong>`;
      if (italic) return `<em>${italic.trim()}</em>`;
      return `<code>${code}</code>`;
    });

function productDescription(p) {
  const lines = (p.description || '')
    .split(/\r?\n/)
    .map((line) => line.replace(/^\s*(?:>\s*)+/, '').trim())
    .filter((line) => !/^(\p{Extended_Pictographic}\uFE0F?)(?:\s*\1){3,}$/u.test(line));
  const intro = lines.findIndex(Boolean);
  if (intro < 0) return '';
  const title = lines[intro].replace(/^[\p{Extended_Pictographic}\uFE0F\s]+/u, '').replace(/\*\*|__/g, '').trim();
  if (title.toLowerCase() === p.name.trim().toLowerCase()) lines.splice(intro, 1);

  const sections = [];
  let paragraph = [];
  let list = null;
  const flushParagraph = () => {
    if (paragraph.length) sections.push(`<p>${paragraph.map(descriptionInline).join('<br>')}</p>`);
    paragraph = [];
  };
  const flushList = () => {
    if (!list) return;
    sections.push(`<${list.tag}${list.tag === 'ol' && list.start !== 1 ? ` start="${list.start}"` : ''}>${list.items
      .map((item) => `<li>${item.map(descriptionInline).join('<br>')}</li>`)
      .join('')}</${list.tag}>`);
    list = null;
  };

  for (const [index, line] of lines.entries()) {
    if (!line) {
      flushParagraph();
      if (!/^\d+[.)]\s|^[-*•]\s/.test(lines.slice(index + 1).find(Boolean) || '')) flushList();
      continue;
    }
    if (/^(?:[❞❝]\s*)?(?:\*\*|__)?description\s*:(?:\*\*|__)?$/i.test(line)) continue;
    const item = line.match(/^(?:(\d{1,4})[.)]|[-*•])\s+(.*)$/);
    if (item) {
      flushParagraph();
      const tag = item[1] ? 'ol' : 'ul';
      if (list?.tag !== tag) flushList();
      list ||= { tag, start: Number(item[1]), items: [] };
      list.items.push([item[2]]);
    } else if (list && lines[index - 1]) {
      list.items.at(-1).push(line);
    } else {
      flushList();
      paragraph.push(line);
    }
  }
  flushParagraph();
  flushList();
  return sections.length ? `<div class="description">${sections.join('')}</div>` : '';
}
function toast(msg) {
  const el = $('#notice');
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), 4800);
}
function fail(e) {
  const el = $('#sheet .error');
  if (modal.open && el) {
    el.textContent = e.message;
    el.scrollIntoView({ block: 'nearest' });
  } else toast(e.message);
}
function dialog(title, body) {
  sheet.innerHTML = `<div class="spread"><h2 id="dialog-title">${esc(title)}</h2><button aria-label="Close" class="close" data-action="close">${icon('close')}</button></div>${body}<div class="error" role="alert"></div>`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
async function api(action, data) {
  const opts = data
    ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }
    : {};
  const res = await fetch('/api/' + action, opts);
  const result = await res.json();
  if (!res.ok) throw new Error(result.error || 'Could not complete the request.');
  return result;
}
function header() {
  const nav = [
    ['/', 'store', 'Store'],
    ['/orders', 'orders', 'My orders'],
    ['/wallet', 'wallet', 'Wallet'],
  ];
  if (shop.user?.admin) nav.push(['/admin', 'grid', 'Admin']);
  $('#nav').innerHTML =
    nav
      .map(
        ([url, k, s]) =>
          `<a href="${url}" class="${path === url || (url === '/' && path.startsWith('/p/')) ? 'active' : ''}">${icon(k)}${s}</a>`,
      )
      .join('') +
    `<a href="${esc(shop.support)}" target="_blank" rel="noopener">${icon('support')}Support</a>`;
  $('#support').href = shop.support;
  $('#auth').innerHTML = shop.user
    ? button('profile', icon('person') + money(shop.user[currency], currency), 'account')
    : button('login', icon('telegram') + ' Telegram login', 'telegram');
}
async function load() {
  shop = await api('shop');
  header();
}
async function login(next) {
  afterLogin = next;
  const { url } = await api('login', {});
  dialog(
    'Sign in with Telegram',
    `<p>Open the bot and tap <b>Start</b>. Enter the six-digit code here within five minutes.</p>
 <a class="btn telegram" href="${esc(url)}" target="_blank" rel="noopener">${icon('telegram')}Open Telegram</a>
 <form data-form="verify">${input('One-time code', 'code', '', 'inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" class="otp" required placeholder="000000"')}${submit('Sign in')}</form>
 ${button('resend', 'Request a new code', 'link')}`,
  );
}
function profile() {
  dialog(
    'Your account',
    `<p class="muted">Telegram ID ${shop.user.id}</p>${balances()}
 <a class="btn primary" href="/orders">My orders</a><a class="btn outline" href="/wallet">Manage wallet</a>
 ${shop.user.admin ? '<a class="btn outline" href="/admin">Admin panel</a>' : ''}${button('logout', 'Sign out', 'link')}`,
  );
}
const art = (p) =>
  p.image
    ? `<img class="art" loading="lazy" src="${esc(p.image)}" alt="">`
    : `<div class="art alt t${p.id % 5}" aria-hidden="true"><strong>${esc(
        p.name
          .split(/\s+/)
          .map((s) => s[0])
          .join('')
          .slice(0, 2)
          .toUpperCase(),
      )}</strong></div>`;
const available = (p) => p.on_demand || p.stock > 0;
const delivery = (p) =>
  !available(p)
    ? 'Sold out'
    : p.fulfillment === 'manual'
      ? 'Email invite'
      : p.supplier
        ? 'Supplier delivery'
        : 'Instant delivery';
const stockLabel = (p) => p.on_demand ? 'On demand' : p.stock > 0 ? p.stock + ' in stock' : 'Sold out';
const priceCurrency = (p) => (p['price_' + currency] ? currency : currency === 'inr' ? 'usd' : 'inr');
const segment = (action, current, keys) =>
  `<div class="seg">${keys.map((k) => button(action, k.toUpperCase(), k === current ? 'chosen' : '', k)).join('')}</div>`;
function store() {
  app.innerHTML = `<section class="hero"><img class="bag" src="/hero.svg" alt=""><img class="wordmark" src="/market.svg" alt="Hidden Marketplace"><h1>Digital essentials<span>.</span></h1>
 <p>Find your next app, subscription or creative tool.</p>
 <div class="search">${icon('search')}<input type="search" id="search" aria-label="Search products" placeholder="Search products" value="${esc(query)}"></div></section>
 <div class="head"><h2>Explore products</h2><div class="row">${segment('currency', currency, ['usd', 'inr'])}
 <select id="sort" aria-label="Sort products">${[
   ['default', 'Sort by'],
   ['low', 'Price low to high'],
   ['high', 'Price high to low'],
   ['new', 'Newest first'],
 ]
   .map(([k, l]) => option(k, l, sort))
   .join('')}</select></div></div>
 <div id="filters" class="tabs"></div><div class="grid" id="products"></div>`;
  $('#search').oninput = (e) => {
    query = e.target.value;
    grid();
  };
  $('#sort').onchange = (e) => {
    sort = e.target.value;
    grid();
  };
  filters();
  grid();
}
function filters() {
  const categories = shop.categories.filter((c) => shop.products.some((p) => p.category_id === c.id));
  if (shop.products.some((p) => !p.category_id) && categories.length)
    categories.push({ id: -1, name: 'Other' });
  $('#filters').innerHTML = categories.length
    ? [{ id: 0, name: 'All products' }, ...categories]
        .map((c) =>
          button(
            'category',
            (c.id ? '' : icon('grid')) + esc(c.name),
            category === c.id ? 'chosen' : '',
            c.id,
          ),
        )
        .join('')
    : '';
}
function grid() {
  const list = shop.products.filter(
    (p) =>
      (!category || (p.category_id || -1) === category) &&
      [p.name, p.description].join(' ').toLowerCase().includes(query.trim().toLowerCase()),
  );
  list.sort((a, b) => {
    if (available(a) !== available(b)) return available(b) ? 1 : -1;
    if (sort === 'new') return b.id - a.id;
    if (sort === 'default') return 0;
    if (priceCurrency(a) !== priceCurrency(b)) return priceCurrency(a) === currency ? -1 : 1;
    return (a['price_' + priceCurrency(a)] - b['price_' + priceCurrency(b)]) * (sort === 'low' ? 1 : -1);
  });
  $('#products').innerHTML =
    list
      .map(
        (
          p,
        ) => `<article class="card" data-action="product" data-id="${p.id}">${art(p)}<div class="cardbody">
 <h3>${esc(p.name)}</h3><div class="badge ${available(p) ? '' : 'off'}">${available(p) ? icon(p.fulfillment === 'instant' && !p.supplier ? 'bolt' : 'orders') : ''}${p.supplier ? stockLabel(p) : delivery(p)}</div>
 <div class="price-row"><span class="price">${money(p['price_' + priceCurrency(p)], priceCurrency(p))}</span>
 ${button('product', available(p) ? 'Buy now' : 'View details', available(p) ? 'primary' : 'outline', p.id)}</div></div></article>`,
      )
      .join('') ||
    `<div class="empty">${shop.products.length ? 'No matching products.' + button('reset', 'Clear filters') : 'No products are listed yet.' + (shop.user?.admin ? '<p><a class="btn" href="/admin">Add products</a></p>' : '')}</div>`;
}
function product(id) {
  const p = shop.products.find((x) => x.id === Number(id));
  if (!p) return dialog('Product unavailable', '<a class="btn primary" href="/">Browse products</a>');
  cart = { p, qty: 1, c: priceCurrency(p), receipt: crypto.randomUUID(), email: '' };
  checkout();
}
const total = () => Number((cart.p['price_' + cart.c] * cart.qty).toFixed(cart.c === 'inr' ? 2 : 6));
const missing = () => Math.max(0, Number((total() - (shop.user?.[cart.c] || 0)).toFixed(6)));
const maxQty = () => (cart.p.fulfillment === 'manual' ? 1 : Math.min(cart.p.stock, 99));
function checkout() {
  const { p, c, qty } = cart;
  const canBuy = available(p) && !shop.maintenance;
  dialog(
    p.name,
    `${art(p)}${productDescription(p)}<div class="row"><span class="badge">${delivery(p)}</span>
 ${available(p) ? `<span class="muted">${stockLabel(p)}</span>` : ''}
 ${p.warranty_days ? `<span class="muted">${p.warranty_days}-day warranty</span>` : ''}</div>
 ${p.learn_more ? `<details><summary>Learn more</summary><p class="text">${text(p.learn_more)}</p></details>` : ''}
 ${
   canBuy
     ? `<form data-form="buy">
 <div class="spread"><strong>${money(p['price_' + c], c)} each</strong>${segment(
   'paycurrency',
   c,
   ['usd', 'inr'].filter((k) => p['price_' + k]),
 )}</div>
 ${maxQty() > 1 ? `<div class="spread"><span>Quantity</span><div class="qty">${button('less', '−', '')}<input aria-label="Quantity" name="qty" type="number" min="1" max="${maxQty()}" value="${qty}" required>${button('more', '+', '')}</div></div>` : ''}
 ${p.fulfillment === 'manual' ? input('Delivery email', 'email', cart.email, 'type="email" required maxlength="254"') : ''}
 <div class="summary" id="summary"></div>${submit('Continue')}</form>`
     : `<div class="hint">${shop.maintenance ? 'The store is under maintenance.' : 'This product is sold out.'}</div><a class="btn primary" href="/">Browse products</a>`
 }`,
  );
  if (canBuy) updateTotal();
}
function updateTotal() {
  const c = cart.c;
  $('#summary').innerHTML =
    `<div class="spread"><b>Total</b><b>${money(total(), c)}</b></div>${shop.user ? `<div class="spread muted"><span>Wallet balance</span>${money(shop.user[c], c)}</div>` : ''}`;
  $('#sheet [type=submit]').textContent = !shop.user
    ? 'Sign in to buy'
    : missing()
      ? 'Choose payment method'
      : 'Pay ' + money(total(), c) + ' from wallet';
}
function balances() {
  return `<div class="split">${['usd', 'inr'].map((c) => `<div class="summary"><span class="muted">${c.toUpperCase()} balance</span><strong class="price">${money(shop.user[c], c)}</strong></div>`).join('')}</div>`;
}
function methods(c, usdt = false) {
  const list = Object.entries(shop.methods).filter(([k, m]) => m.currency === c);
  const network = ([k, m]) => m.symbol === 'USDT' && k !== 'binance';
  const options = list.filter((x) => network(x) === usdt);
  if (!usdt && list.some(network)) options.unshift(['usdt', { label: 'USDT', note: 'Choose network' }]);
  dialog(
    usdt ? 'Choose USDT network' : 'Payment method',
    `${cart ? `<div class="summary"><b>${esc(cart.p.name)} × ${cart.qty}</b><div class="spread">Remaining amount <b>${money(missing(), c)}</b></div></div>` : ''}
 ${options.map(([k, m]) => button('method', `<span>${esc(m.label)}</span><small>${m.note || (m.manual ? 'Manual review' : 'Auto-verified')}</small>`, 'method', k)).join('') || '<p>No payment methods available for this currency.</p>'}
 ${cart || usdt ? button('backmethods', 'Back', 'link', usdt ? c : '') : ''}`,
  );
}
function fund(key) {
  if (key === 'usdt') return methods('usd', true);
  const m = shop.methods[key],
    c = m.currency,
    due = cart ? missing() : 0;
  const start = Math.max(m.minimum || 0, due);
  const choices = m.cards ? Object.keys(m.cards).map(Number) : [];
  dialog(
    m.label,
    `<form data-form="start" data-key="${esc(key)}">
 ${
   m.cards
     ? `<label>Binance gift card value<select name="amount">${choices.map((k) => option(k, money(k), choices.find((v) => v >= due) || choices.at(-1))).join('')}</select></label>`
     : input(
         'Amount in ' + c.toUpperCase(),
         'amount',
         due ? start : '',
         `type="number" step="${c === 'inr' ? '.01' : '.000001'}" min="${m.minimum}" max="${m.maximum || 10000000}" required placeholder="Minimum ${money(m.minimum, c)}"`,
       )
 }
 <p class="muted">${m.manual ? 'An admin will review your payment before crediting your wallet.' : 'A new payment replaces any active crypto or Binance Pay request. Finish an existing transfer first.'} ${cart ? 'Any excess stays in your wallet.' : ''}</p>
 ${submit('View payment details')}${button('backmethods', 'Change method', 'link', c)}</form>`,
  );
}
function payScreen() {
  const p = payment,
    m = shop.methods[p.method] || p;
  const native = ['btc', 'ltc', 'ton'].includes(p.kind);
  const manual = m.manual;
  const label =
    { upi: '12-digit UTR', card: 'Binance gift card code', binance: 'Binance Order ID' }[p.method] ||
    (manual ? 'Payment reference' : 'Transaction ID');
  const amountText = p.symbol ? p.amount + ' ' + p.symbol : money(p.amount, m.currency);
  dialog(
    m.label,
    `<div class="summary"><div class="spread">${p.link ? 'Gift card value' : 'Send exactly'}<b>${esc(amountText)}</b></div>
 ${p.expires ? `<small>Expires ${date(p.expires)}</small>` : ''}</div>
 ${p.image ? `<img class="qr" src="${p.image}" alt="Payment QR code">` : ''}
 ${
   p.address
     ? `<div><small>${p.method === 'binance' ? 'Binance UID' : p.method === 'upi' ? 'UPI ID' : 'Receiving address'}</small>
 <div class="spread"><div class="code">${esc(p.address)}</div>${copy(p.address)}</div></div>`
     : ''
 }
 ${p.instructions ? `<p class="text">${esc(p.instructions)}</p>` : ''}
 ${p.link ? `<a class="btn outline" href="${esc(p.link)}" target="_blank" rel="noopener">Get a Binance gift card on G2A</a>` : ''}
 <p class="muted">${manual ? 'Submit once for admin review. Check your wallet for updates.' : native ? 'Your USD credit uses the exchange rate at verification.' : 'Use the specified network and exact amount. Wait for confirmation before verifying.'}</p>
 <form data-form="payment">${native ? '' : input(label, 'reference', '', 'required maxlength="500" autocomplete="off"')}
 ${submit(manual ? 'Submit for review' : 'Verify payment')}</form>`,
  );
}

async function accountPage() {
  account = await api('account');
  const wallet = path === '/wallet';
  app.innerHTML = `<section class="slim stack"><div class="head"><h2>${wallet ? 'My wallet' : 'My orders'}</h2>${button('refresh', 'Refresh')}</div>
 ${
   wallet
     ? `${balances()}<div class="row">${button('fund', 'Add USD', 'primary', 'usd')}${button('fund', 'Add INR', 'outline', 'inr')}</div>
 ${account.current ? button('resume', 'Resume ' + esc(account.current.label) + ' payment') : ''}
 <h3>Payment activity</h3><div class="list">${
   [...account.reviews, ...account.deposits]
     .sort((a, b) => b.created_at.localeCompare(a.created_at))
     .map(
       (r) =>
         `<div class="item spread"><div><b>${esc(r.label || r.token)}</b><p class="muted">${date(r.created_at)}</p></div>${status(r.status || 'credited')}<b>${money(r.usd_value ?? r.amount, r.currency)}</b></div>`,
     )
     .join('') || '<p class="muted">No payments yet.</p>'
 }</div>`
     : account.orders
         .map(
           (
             o,
           ) => `<article class="item stack"><div class="spread"><h3>${esc(o.name)} ${o.quantity > 1 ? '× ' + o.quantity : ''}</h3><b>${money(o.amount, o.currency)}</b></div>
 <div class="spread"><small>Order #${o.id} · ${date(o.created_at)}</small>${status(o.status)}</div>
 ${o.content ? `<details><summary>View delivery</summary><div class="code">${esc(o.content)}</div>${copy(o.content)}</details>` : ''}
 ${o.howto && o.status === 'completed' ? `<details><summary>How to use</summary><p class="text">${text(o.howto)}</p></details>` : ''}
 ${o.email ? `<p>Delivery email · ${esc(o.email)}</p>` : ''}
 ${['awaiting_email', 'supplier_activation', 'delivered'].includes(o.status) ? `<form data-form="order" data-key="${o.id}">${o.status === 'delivered' ? '' : input(o.status === 'awaiting_email' ? 'Delivery email' : 'Activation identifier', 'value')}${submit(o.status === 'delivered' ? 'Confirm receipt' : 'Submit details')}</form>` : ''}</article>`,
         )
         .join('') || '<p class="empty">No orders yet. <a class="link" href="/">Browse products</a></p>'
 }</section>`;
}
const tick = (label, checked) =>
  `<label class="tick"><input name="enabled" type="checkbox" ${checked ? 'checked' : ''}>${label}</label>`;
function methodEditor(key) {
  const m = admin.methods[key] || { manual: true, currency: 'usd', minimum: 1, enabled: true };
  const custom = key === 'new' || key.startsWith('manual_');
  dialog(
    custom ? 'Manual payment method' : 'Payment settings',
    `<form data-form="method" data-key="${esc(key)}">
 ${input('Display name', 'label', m.label || '', 'required maxlength="70"')}
 ${
   custom
     ? `<label>Currency<select name="currency">${option('usd', 'USD', m.currency)}${option('inr', 'INR', m.currency)}</select></label>
 ${area('Payment instructions', 'instructions', m.instructions, 'required maxlength="1500"')}<small>Buyers submit a reference for you to verify.</small>`
     : key === 'card'
       ? '<p>Binance gift cards require manual review.</p>'
       : input(
           { binance: 'Binance UID', upi: 'UPI ID' }[key] || 'Receiving address',
           'address',
           m.address,
           'maxlength="150"',
         )
 }
 ${key === 'card' ? '' : input('Minimum (' + m.currency.toUpperCase() + ')', 'minimum', m.minimum, 'type="number" min=".000001" step="any" required')}
 ${key === 'binance' ? input('Maximum (USD)', 'maximum', m.maximum, 'type="number" min=".000001" step="any" required') : ''}
 ${tick('Available at checkout', m.enabled)}${submit('Save method')}</form>`,
  );
}
function editor(id) {
  const p = admin.products.find((x) => x.id === +id) || { id: 0, active: true, fulfillment: 'instant' };
  dialog(
    p.id ? 'Edit product' : 'New product',
    `<form data-form="product" data-key="${p.id}">
 ${input('Name', 'name', p.name)}${area('Description', 'description', p.description)}
 <div class="split">${input('USD price', 'usd', p.price_usd || 0, 'type="number" step="0.000001" min="0" required')}${input('INR price', 'inr', p.price_inr || 0, 'type="number" step=".01" min="0" required')}</div>
 <small>Set a price to zero to disable that currency.</small>
 <label>Category<select name="category">${option(0, 'Other', p.category_id)}${shop.categories.map((c) => option(c.id, c.name, p.category_id)).join('')}</select></label>
 ${p.id ? `<input type="hidden" name="fulfillment" value="${esc(p.fulfillment)}">` : '<label>Delivery<select name="fulfillment"><option value="instant">Instant stock</option><option value="manual">Email invite</option></select></label>'}
 ${input('Warranty in days', 'warranty', p.warranty_days || 0, 'type="number" min="0" max="36500" required')}
 ${tick('Published', p.active)}${submit('Save product')}</form>
 ${p.id ? `<form data-form="product-photo" data-key="${p.id}">
 ${p.image ? art(p) : ''}
 <label>Product photo<input name="photo" type="file" accept="image/jpeg,image/png,image/webp" required></label>
 ${submit(p.image ? 'Replace photo' : 'Upload photo')}</form>` : ''}`,
  );
}

async function encodeProductPhoto(file) {
  if (!file?.size || file.size > 12 * 1024 * 1024) {
    throw new Error('Choose an image up to 12 MB.');
  }
  let image;
  try {
    image = await createImageBitmap(file);
  } catch {
    throw new Error('Choose a valid JPG, PNG or WebP image.');
  }
  try {
    const canvas = document.createElement('canvas');
    const scale = Math.min(1, 1100 / image.width, 700 / image.height);
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const context = canvas.getContext('2d', { alpha: false });
    context.fillStyle = '#ffffff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    for (const quality of [0.86, 0.72, 0.55, 0.4, 0.25]) {
      const encoded = canvas.toDataURL('image/jpeg', quality).split(',')[1];
      if (encoded && encoded.length <= 120000) return encoded;
    }
    throw new Error('The photo is too large. Try a smaller image.');
  } finally {
    image.close();
  }
}
async function adminPage() {
  admin = await api('admin');
  if (tab === 'suppliers') admin.wholesale = await api('admin-suppliers');
  renderAdmin();
}
function renderAdmin() {
  let body = '';
  if (tab === 'products') {
    body =
      `<div class="row">${button('edit', 'Add product', 'primary')}${button('addcat', 'Add category')}
       ${admin.products.length ? button('delete-all', 'Delete all products', 'outline danger') : ''}</div>` +
      admin.products
        .map(
          (p) => `<div class="item spread">
   <div><h3>${esc(p.name)}</h3><small>${p.active ? 'Published' : 'Hidden'} · ${p.on_demand ? 'On demand' : p.stock + ' in stock'} · ${money(p.price_usd)} / ${money(p.price_inr, 'inr')}</small></div>
   <div class="row">${!p.supplier && p.fulfillment === 'instant' ? button('stock', 'Add stock', 'outline', p.id) : ''}${button('edit', 'Edit', 'outline', p.id)}
   ${button('delete-product', 'Delete product', 'outline danger', p.id)}</div></div>`,
        )
        .join('');
  } else if (tab === 'orders') {
    body = admin.orders
      .map(
        (
          o,
        ) => `<div class="item stack"><div class="spread"><h3>#${o.id} · ${esc(o.product_name)}</h3><b>${money(o.amount, o.currency)}</b></div>
   <small>User ${o.user_id} · ${date(o.created_at)} ${esc(o.email)}</small>
   <div class="spread">${status(o.status)}<div class="row">
   ${o.status === 'processing' ? button('deliver', 'Mark invite sent', 'primary', o.id) : ''}
   ${o.status !== 'refunded' && o.fulfillment !== 'supplier' ? button('refund', 'Refund to wallet', 'outline danger', o.id) : ''}</div></div></div>`,
      )
      .join('');
  } else if (tab === 'methods') {
    body =
      button('methodedit', 'Add manual method', 'primary', 'new') +
      Object.entries(admin.methods)
        .map(
          ([k, m]) =>
            `<div class="item spread"><div><h3>${esc(m.label)}</h3><small>${esc(k.startsWith('manual_') ? 'Manual' : k.toUpperCase())} · ${m.enabled ? 'Enabled' : 'Disabled'} · ${m.currency.toUpperCase()}</small></div>${button('methodedit', 'Configure', 'outline', k)}</div>`,
        )
        .join('');
  } else if (tab === 'customers') {
    body =
      '<form class="panel" data-form="customer">' +
      input('Telegram user ID', 'user', '', 'type="number" min="1" required') +
      submit('Find customer') +
      '</form>';
  } else if (tab === 'suppliers') {
    const { suppliers, payments } = admin.wholesale;
    body =
      suppliers
        .map(
          (x) =>
            `<div class="item spread"><div><h3>${esc(x.name)}</h3><small>${x.wallet_balance == null ? 'Balance unavailable' : money(x.wallet_balance)} · ${x.listing_count} imported</small></div>
             <div class="row">${button('networks', 'Networks', 'outline', x.id)}${button('supplier', 'Fund wallet', 'primary', x.id)}
             ${button('remove-supplier', 'Remove supplier', 'outline danger', x.id)}</div></div>`,
        )
        .join('') || '<p class="muted">Connect a wholesale supplier from the Telegram admin panel.</p>';
    body += payments
      .map(
        ({
          id,
          name,
          amount,
          payment: p,
          connected,
        }) => `<div class="item stack"><div class="spread"><h3>#${id} · ${esc(name)} · ${money(amount)}</h3>${connected ? button('supplierrefresh', 'Refresh', 'outline', id) : ''}</div><span>${esc(p.status || 'Awaiting supplier')}</span>
   ${p.address ? `<div class="hint">Send exactly ${esc(p.pay_amount)} ${esc(p.pay_currency)} over ${esc(p.network)}<div class="code">${esc(p.address)}</div>Memo · ${esc(p.memo || 'None')}<br>Expires · ${esc(p.expires_at || 'Check supplier')}<br>Received · ${esc(p.actually_paid || 0)}<br>Fees · ${esc(JSON.stringify(p.fees || {}))}</div>` : ''}</div>`,
      )
      .join('');
  } else if (tab === 'reviews') {
    body = admin.reviews
      .map(
        (
          r,
          i,
        ) => `<div class="item stack"><div class="spread"><h3>${esc(r.label)}</h3><b>${money(r.amount, r.currency)}</b></div>
   <small>#${r.id} · User ${r.user_id} · ${date(r.created_at)}</small>
   <div class="code">${esc(r.reference)}</div><div class="row">${button('approved', 'Approve', 'primary', i)}${button('rejected', 'Reject', 'outline danger', i)}</div></div>`,
      )
      .join('');
  } else {
    body = admin.deposits
      .map(
        (r) =>
          `<div class="item spread"><div><h3>${esc(r.token)} · ${r.amount}</h3><small>User ${r.user_id} · ${date(r.created_at)}</small></div><b>${money(r.usd_value)}</b></div>`,
      )
      .join('');
  }
  app.innerHTML = `<section class="slim"><div class="head"><h2>Store admin</h2>${button('refresh', 'Refresh')}</div>
 <div class="tabs">${Object.entries({
   products: 'Products',
   orders: 'Orders',
   reviews: 'Review (' + admin.reviews.length + ')',
   methods: 'Payment methods',
   deposits: 'Deposits',
   customers: 'Customers',
   suppliers: 'Suppliers',
 })
   .map(([k, v]) => button('tab', v, tab === k ? 'chosen' : '', k))
   .join('')}</div>
 <div class="list">${body || '<p class="empty">Nothing to show here yet.</p>'}</div></section>`;
}
function confirmAction(action, id) {
  const review = ['approved', 'rejected'].includes(action) ? admin.reviews[+id] : null;
  const desc = review
    ? `${money(review.amount, review.currency)} · User ${review.user_id} · ${esc(review.label)}`
    : 'Order #' + Number(id);
  const title = {
    approved: 'Approve payment',
    rejected: 'Reject payment',
    deliver: 'Confirm invite sent',
    refund: 'Refund to wallet',
  }[action];
  dialog(
    title,
    `<p>${desc}</p>${action === 'approved' ? '<div class="hint">Verify the payment in your receiving account before crediting this wallet.</div>' : ''}
 <form data-form="decision" data-key="${id}" data-kind="${action}">${submit(title)}</form>`,
  );
}
async function page() {
  await load();
  if (path === '/' || path.startsWith('/p/')) {
    store();
    if (path.startsWith('/p/')) product(path.split('/')[2]);
  } else if (!shop.user) {
    app.innerHTML = `<div class="empty">Sign in to access your account.${button('login', 'Sign in with Telegram', 'primary')}</div>`;
    await login(page);
  } else if (path === '/admin') {
    if (shop.user.admin) await adminPage();
    else app.innerHTML = '<p class="empty">Administrator access required.</p>';
  } else await accountPage();
}
function confirmRemoval(action, id) {
  const all = action === 'delete-all';
  const supplier = action === 'remove-supplier';
  const item = supplier
    ? admin.wholesale.suppliers.find((s) => s.id === +id)
    : admin.products.find((p) => p.id === +id);
  const label = all ? 'Delete all products' : supplier ? 'Remove supplier' : 'Delete product';
  const message = all
    ? `Delete all <b>${admin.products.length}</b> published, hidden and imported products and their unsold stock? Categories, suppliers and customer balances will be kept.`
    : supplier
      ? `Remove <b>${esc(item.name)}</b>, its saved API key, cached catalog and ${item.listing_count} imported listings with their unsold stock? The supplier account and wallet will be unaffected.`
      : `Delete <b>${esc(item.name)}</b> and its unsold stock?`;
  dialog(label, `<p>${message}</p><p>Past orders and delivered items will be kept. This cannot be undone.</p>
    <form data-form="remove" data-kind="${action}" data-key="${id}">
    ${all ? input('Type DELETE to confirm', 'confirmation', '', 'required pattern="DELETE" autocomplete="off"') : ''}
    <div class="row">${button('close', 'Cancel')}<button type="submit" class="destructive">${label}</button></div></form>`);
}
async function adminSave(action, data) {
  await api('admin-' + action, data);
  modal.close();
  await load();
  await adminPage();
  toast('Changes saved.');
}
async function click(action, id) {
  switch (action) {
    case 'login':
      return login(path === '/' ? store : page);
    case 'resend':
      return login(afterLogin);
    case 'profile':
      return profile();
    case 'logout':
      await api('logout', {});
      location.replace('/');
      return;
    case 'close':
      modal.close();
      return;
    case 'refresh':
      return page();
    case 'currency':
      currency = id;
      savePreference('currency', id);
      header();
      store();
      return;
    case 'reset':
      query = '';
      category = 0;
      store();
      return;
    case 'category':
      category = +id;
      filters();
      grid();
      return;
    case 'product':
      return product(id);
    case 'paycurrency':
      cart.c = id;
      checkout();
      return;
    case 'less':
    case 'more':
      cart.qty = Math.min(maxQty(), Math.max(1, cart.qty + (action === 'more' ? 1 : -1)));
      $('#sheet [name=qty]').value = cart.qty;
      updateTotal();
      return;
    case 'fund':
      cart = null;
      return methods(id);
    case 'resume':
      cart = null;
      payment = account.current;
      return payScreen();
    case 'method':
      return fund(id);
    case 'backmethods':
      return id ? methods(id) : checkout();
    case 'copy':
      await navigator.clipboard.writeText(id);
      return;
    case 'tab':
      tab = id;
      if (tab === 'suppliers') return adminPage();
      return renderAdmin();
    case 'networks': {
      const result = await api('admin-networks', { id: +id });
      return dialog(
        'Supplier deposit methods',
        `<div class="code">${esc(JSON.stringify(result.networks, null, 2))}</div>`,
      );
    }
    case 'supplier':
      return dialog(
        'Fund supplier wallet',
        `<form data-form="supplier" data-key="${id}">${input('USD amount', 'amount', '', 'type="number" required min=".01" max="10000" step=".01"')}<small>Request BEP20 instructions for your supplier account. No funds are sent automatically.</small>${submit('Request instructions')}</form>`,
      );
    case 'supplierrefresh':
      return adminSave('supplier-refresh', { id: +id });
    case 'delete-all':
    case 'delete-product':
    case 'remove-supplier':
      return confirmRemoval(action, id);
    case 'edit':
      return editor(id);
    case 'methodedit':
      return methodEditor(id);
    case 'addcat':
      return dialog(
        'Add category',
        `<form data-form="category">${input('Name', 'name')}${submit('Add category')}</form>`,
      );
    case 'stock':
      return dialog(
        'Add stock',
        `<form data-form="stock" data-key="${id}">${area('One delivery item per line', 'items', '', 'required')}${submit('Add stock')}</form>`,
      );
    case 'refund':
    case 'approved':
    case 'rejected':
    case 'deliver':
      return confirmAction(action, id);
  }
}
async function formAction(form, d) {
  const { form: action, key, kind } = form.dataset;
  switch (action) {
    case 'verify':
      await api('verify', d);
      modal.close();
      await load();
      return afterLogin?.();
    case 'buy':
      if (!shop.user)
        return login(() => {
          store();
          checkout();
        });
      if (missing()) return methods(cart.c);
      await api('buy', {
        id: cart.p.id,
        qty: cart.qty,
        currency: cart.c,
        total: total(),
        email: cart.email,
        receipt: cart.receipt,
      });
      location.assign('/orders');
      return;
    case 'start':
      payment = await api('start', { method: key, amount: d.amount });
      return payScreen();
    case 'payment': {
      const manual = shop.methods[payment.method]?.manual;
      await api(manual ? 'submit' : 'check', {
        method: payment.method,
        id: payment.id,
        amount: payment.amount,
        reference: d.reference || '',
      });
      await load();
      if (manual) {
        dialog(
          'Payment submitted',
          `<p>We’ll notify you on Telegram after review. Once credited, use your wallet to complete your purchase.</p>
     ${cart ? `<a class="btn primary" href="/p/${cart.p.id}">Return to product</a>` : ''}<a class="btn outline" href="/wallet">View wallet</a>`,
        );
      } else if (cart) {
        checkout();
        $('#summary').insertAdjacentHTML(
          'beforebegin',
          '<p class="badge">Payment credited. Confirm your purchase below.</p>',
        );
      } else {
        modal.close();
        await accountPage();
        toast('Payment verified. Your wallet has been credited.');
      }
      return;
    }
    case 'order':
      await api('order', { id: +key, ...d });
      return page();
    case 'supplier':
      return adminSave('fund', { id: +key, amount: d.amount });
    case 'remove': {
      const data = { confirmed: true, id: +key };
      if (kind === 'delete-all') {
        data.confirmation = d.confirmation;
        data.count = admin.products.length;
        data.last_id = admin.products.at(-1).id;
      } else if (kind === 'remove-supplier') {
        const s = admin.wholesale.suppliers.find((s) => s.id === +key);
        data.count = s.listing_count;
        data.last_id = s.last_id;
      }
      return adminSave(kind, data);
    }
    case 'customer': {
      const u = await api('admin-customer', { user: +d.user });
      return dialog(
        'Customer ' + u.user_id,
        `<p>${money(u.balance_usd)} · ${money(u.balance_inr, 'inr')} · ${u.banned ? 'Suspended' : 'Active'}</p><form data-form="adjust" data-key="${u.user_id}"><label>Currency<select name="currency"><option value="usd">USD</option><option value="inr">INR</option></select></label>
   ${input('Adjustment (positive or negative)', 'delta', '', 'type="number" step="any" required')}${input('Reason', 'reason')}${submit('Review adjustment')}</form>`,
      );
    }
    case 'adjust':
      return dialog(
        'Confirm adjustment',
        `<p>Adjust user ${key} by ${money(d.delta, d.currency)}?</p><form data-form="balance" data-key="${key}">${Object.entries(
          d,
        )
          .map(([k, v]) => `<input type="hidden" name="${esc(k)}" value="${esc(v)}">`)
          .join('')}${submit('Confirm adjustment')}</form>`,
      );
    case 'balance':
      return adminSave('balance', { ...d, user: +key });
    case 'product':
      return adminSave(action, {
        ...d,
        id: +key,
        active: !!d.enabled,
        category: +d.category,
        warranty: +d.warranty,
      });
    case 'product-photo':
      return adminSave(action, { id: +key, photo: await encodeProductPhoto(d.photo) });
    case 'category':
      return adminSave(action, d);
    case 'stock':
      return adminSave(action, { ...d, id: +key });
    case 'method':
      return adminSave(action, { ...d, method: key, enabled: !!d.enabled });
    case 'decision':
      if (kind === 'refund' || kind === 'deliver') return adminSave(kind, { id: +key });
      return adminSave('review', {
        kind: admin.reviews[key].kind,
        id: admin.reviews[key].id,
        decision: kind,
      });
  }
}
document.addEventListener('click', async (e) => {
  if (e.target === modal) {
    const b = modal.getBoundingClientRect();
    if (e.clientX < b.left || e.clientX > b.right || e.clientY < b.top || e.clientY > b.bottom)
      modal.close();
    return;
  }
  const el = e.target.closest('[data-action]');
  if (!el || el.disabled) return;
  try {
    const { action, id } = el.dataset;
    if (el.tagName === 'BUTTON') el.disabled = true;
    await click(action, id);
    if (action === 'copy') {
      el.textContent = 'Copied';
      setTimeout(() => (el.textContent = 'Copy'), 1800);
    }
  } catch (err) {
    fail(err);
  } finally {
    el.disabled = false;
  }
});
sheet.addEventListener('input', (e) => {
  if (e.target.name === 'qty' && e.target.validity.valid) {
    cart.qty = +e.target.value;
    updateTotal();
  }
  if (e.target.name === 'email') cart.email = e.target.value;
});
document.addEventListener('submit', async (e) => {
  e.preventDefault();
  const form = e.target,
    b = form.querySelector('[type=submit]');
  if (b.disabled) return;
  const label = b.textContent;
  b.disabled = true;
  b.textContent = 'Please wait…';
  if ($('#sheet .error')) $('#sheet .error').textContent = '';
  try {
    await formAction(form, Object.fromEntries(new FormData(form)));
  } catch (err) {
    fail(err);
  } finally {
    b.disabled = false;
    b.textContent = label;
  }
});
modal.addEventListener('close', () => {
  if (!modal.open && path.startsWith('/p/')) history.replaceState({}, '', '/');
});
page().catch((err) => {
  app.innerHTML = `<div class="empty">${esc(err.message)}${button('refresh', 'Retry')}</div>`;
});

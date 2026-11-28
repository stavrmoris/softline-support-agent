const app = document.querySelector('#app');
const agentUrl = new URL('/chat-widget', window.location.origin);
const localStore = agentUrl.protocol === 'http:' && ['localhost', '127.0.0.1', '[::1]'].includes(agentUrl.hostname);
if (localStore) agentUrl.port = '8765';
const storeHome = localStore ? '/' : '/store';
document.querySelector('a[data-store-home]').href = storeHome;
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const price = p => Number.isFinite(p.price_minor) && p.price_minor > 0 && p.currency === 'RUB' ? new Intl.NumberFormat('ru-RU', {style:'currency',currency:'RUB',maximumFractionDigits:2}).format(p.price_minor / 100) : 'Цена по запросу';
const status = p => p.available === true ? 'В наличии' : p.available === false ? 'Нет в наличии' : 'Наличие уточняется';
const img = p => `<div class="image-wrap"><span class="placeholder" aria-hidden="true">Изображение<br>недоступно</span>${p.image ? `<img src="${esc(p.image)}" alt="${esc(p.name)}" loading="lazy" onload="this.parentElement.classList.add('loaded')" onerror="this.remove()">` : ''}</div>`;
const card = p => `<article class="card"><a href="/product/${encodeURIComponent(p.offer_id)}" data-link class="card-link"><div class="cardimg">${img(p)}</div><div class="vendor">${esc(p.vendor || 'Программное обеспечение')}</div><div class="cardname">${esc(p.name)}</div><div class="stock ${p.available === true ? '' : 'stock-neutral'}">● ${status(p)}</div><strong>${price(p)}</strong></a><a class="details" href="/product/${encodeURIComponent(p.offer_id)}" data-link>Подробнее</a></article>`;
async function api(url){const r=await fetch(url); if(!r.ok) throw Error(r.status===404?'Товар не найден':'Не удалось загрузить данные'); return r.json()}
function go(url){history.pushState({},'',url);render();window.scrollTo(0,0)}
document.addEventListener('click',e=>{const a=e.target.closest('a[data-link]');if(a&&!e.ctrlKey&&!e.metaKey&&!e.shiftKey&&e.button===0){e.preventDefault();go(a.getAttribute('href'))}});
document.querySelector('#search').addEventListener('submit',e=>{e.preventDefault();go('/catalog?q='+encodeURIComponent(new FormData(e.target).get('q').trim()))});
document.querySelector('#catalogBtn').onclick=()=>go('/catalog');
window.addEventListener('popstate', () => render());
const productParams = p => Object.entries(p.params||{}).filter(([,v])=>v && !/^(другое или отсутствует|не определено)$/i.test(String(v))).map(([k,v])=>[k,Array.isArray(v)?v.join(', '):v]);
const breadcrumbs = label => `<div class="crumb"><a href="${storeHome}" data-link>Главная</a><span>›</span><a href="/catalog" data-link>Каталог</a>${label?`<span>›</span>${esc(label)}`:''}</div>`;
const originalProductUrl = p => p.url || 'https://store.softline.ru/';
const rubles = minor => price({price_minor: minor, currency: 'RUB'});
const originalLink = (p, label, cls = 'text-red') =>
  `<a class="${cls}" href="${esc(originalProductUrl(p))}" target="_blank" rel="noopener">${label}</a>`;

function detailsRows(rows) {
  return `<div class="spec">${rows.map(([label, value]) =>
    `<div><span>${esc(label)}</span><b>${esc(value)}</b></div>`).join('')}</div>`;
}

function descriptionMarkup(description) {
  const blocks = [];
  for (const line of description.split('\n')) {
    if (!line) continue;
    if (line.startsWith('• ')) {
      if (!Array.isArray(blocks.at(-1))) blocks.push([]);
      blocks.at(-1).push(line.slice(2));
    } else {
      blocks.push(line);
    }
  }
  return blocks.map(block => Array.isArray(block)
    ? `<ul>${block.map(item => `<li>${esc(item)}</li>`).join('')}</ul>`
    : `<p>${esc(block)}</p>`).join('');
}

function productBrief(p, d) {
  const summary = d?.summary.length ? d.summary : productParams(p).slice(0, 5).map(([label, value]) => `${label}: ${value}`);
  return `<h2>Коротко о товаре</h2>
    ${summary.length ? `<ul>${summary.map(item => `<li>${esc(item)}</li>`).join('')}</ul>
    <a class="text-red" href="#features">Все характеристики</a>` : '<p class="muted">Характеристики уточняются.</p>'}
    ${d?.notice ? `<p class="product-notice">${esc(d.notice)}</p>` : ''}`;
}

function productFeatures(p, d) {
  if (d?.specs.length) return d.specs.map(({name, rows}) =>
    `<div class="spec-group">${name ? `<h3>${esc(name)}</h3>` : ''}${detailsRows(rows)}</div>`).join('');
  const params = productParams(p);
  return params.length ? detailsRows(params) : '<p class="muted">Характеристики не указаны.</p>';
}

function productDisclosure(title, content, preview = '') {
  if (!preview) return `<h2>${title}</h2>${content}`;
  return `<details class="product-disclosure">
    <summary>
      <span class="product-section-title">${title}</span>
      <span class="product-disclosure-label"><span class="disclosure-more">Подробнее</span><span class="disclosure-less">Свернуть</span></span>
    </summary>
    <div class="product-disclosure-content">${content}</div>
  </details><div class="product-preview">${preview}</div>`;
}

function productDescription(p, d) {
  const fromCatalog = (p.description || '').replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
  if (!d?.description_html?.trim()) {
    return productDisclosure('Описание', `<p>${esc(fromCatalog || 'Описание уточняется на сайте Softline.')}</p>`);
  }
  // This markup is rebuilt from an allowlist by the local product details API.
  const preview = d.description_preview && d.description !== d.description_preview
    ? `<p class="description-preview">${esc(d.description_preview)}</p>`
    : '';
  return productDisclosure('Описание', `<div class="product-rich-text">${d.description_html}</div>`, preview);
}

function productSpecifications(p, d) {
  const rows = d?.specs.length ? d.specs.flatMap(group => group.rows) : productParams(p);
  return productDisclosure('Характеристики', productFeatures(p, d), rows.length > 4 ? detailsRows(rows.slice(0, 4)) : '');
}

function productDelivery(p, d) {
  const fallback = p.delivery && !/^(false|true|0|1)$/i.test(String(p.delivery))
    ? `Доставка: ${esc(p.delivery)}`
    : 'Условия доставки уточняются.';
  return `${d?.delivery.length ? detailsRows(d.delivery) : `<p>${fallback}</p>`}
    ${p.sales_notes ? `<p>${esc(p.sales_notes)}</p>` : ''}
    ${d?.payment.length ? `<h3>Способы оплаты</h3><ul>${d.payment.map(item => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}
    ${originalLink(p, 'Уточнить на сайте Softline')}`;
}

function productReviews(p, reviews) {
  const content = reviews?.items.length
    ? reviews.items.map(review => `<article class="product-review">
        <div class="product-review-head"><strong>${esc(review.author || 'Покупатель')}</strong>
        ${review.stars ? `<span><span class="star" aria-hidden="true">★</span>${review.stars} из 5</span>` : ''}
        ${review.date ? `<span class="muted">${esc(review.date)}</span>` : ''}</div>
        ${review.variant ? `<p class="muted">Отзыв о варианте: ${esc(review.variant)}</p>` : ''}
        ${review.text ? descriptionMarkup(review.text) : ''}</article>`).join('')
    : '';
  return `${reviews?.summary ? `<p class="review-summary"><span class="star" aria-hidden="true">${content ? '★' : ''}</span>${esc(reviews.summary)}</p>` : '<p class="muted">Отзывы уточняются на сайте Softline.</p>'}
    ${content}
    <a class="text-red" href="${esc(originalProductUrl(p))}#reviews" target="_blank" rel="noopener">Отзывы на сайте Softline</a>`;
}

function productGallery(p, images) {
  const urls = images?.length ? images : (p.image ? [p.image] : []);
  return `<div class="product-image">${img({...p, image: urls[0]})}</div>
    ${urls.length > 1 ? `<div class="product-thumbs" aria-label="Фотографии товара">${urls.map((url, i) =>
      `<button type="button" data-image="${esc(url)}" aria-label="Фото ${i + 1}" aria-pressed="${i === 0}"><img src="${esc(url)}" alt="" loading="lazy"></button>`).join('')}</div>` : ''}`;
}

function productPurchase(p, d, unavailable = false) {
  const offer = d?.price;
  const listed = offer?.mode === 'listed';
  const available = offer ? offer.available : p.available;
  const amount = listed ? rubles(offer.minor) : offer?.mode === 'unavailable' ? '' : offer ? 'Цена по запросу' : price(p);
  const delivery = d?.delivery.find(([key]) => key === 'Способ доставки')?.[1] || p.params?.['Способ доставки'];
  const checked = d?.checked_at && new Date(d.checked_at).toLocaleString('ru-RU', {dateStyle: 'short', timeStyle: 'short'});
  const source = offer
    ? `Данные Softline · ${checked}`
    : unavailable || d
      ? 'Цена и наличие из выгрузки. Актуальные данные уточняйте в Softline.'
      : 'Данные из выгрузки. Проверяем цену и наличие в Softline…';
  return `<p class="buy-product-title">${esc(p.name)}</p>
    <div class="buy-head">${amount ? `<strong>${amount}</strong>` : ''}
    ${offer?.mode === 'request' ? '' : `<span class="availability ${available ? '' : 'stock-neutral'}">${listed && available ? 'Доступен к заказу' : status({available})}</span>`}</div>
    ${listed && offer.quantity > 1 ? `<p class="buy-quantity">За ${offer.quantity} шт.${offer.unit_minor ? ` · ${rubles(offer.unit_minor)} / шт.` : ''}</p>` : ''}
    ${originalLink(p, 'Посмотреть в Softline', 'red original')}
    ${delivery ? `<div class="buy-detail">Способ доставки: ${esc(delivery)}</div>` : ''}
    <small>${esc(source)}</small>`;
}

function productView(p) {
  return `${breadcrumbs(p.vendor || 'Товар')}
    <div class="sku">Артикул: ${esc(p.sku || p.offer_id)}</div>
    <div class="product-layout">
      <div class="product-main">
        <h1 class="product-title">${esc(p.name)}</h1>
        <p class="product-meta"><a href="#reviews" data-detail="rating">Отзывы</a></p>
        <p class="product-meta">Производитель: <a href="/catalog?q=${encodeURIComponent(p.vendor || '')}" data-link>${esc(p.vendor || 'Не указан')}</a></p>
        <nav class="product-tabs" aria-label="Разделы товара">
          <a href="#description">Описание</a><a href="#features">Характеристики</a>
          <a href="#comparison" hidden>Сравнение</a>
          <a href="#reviews">Отзывы</a><a href="#delivery">Доставка и оплата</a>
        </nav>
        <div class="product-overview">
          <div data-detail="gallery">${productGallery(p)}</div>
          <div class="product-brief" data-detail="summary">${productBrief(p)}</div>
        </div>
        <section class="product-section product-panel" id="description" aria-label="Описание" data-detail="description">${productDescription(p)}</section>
        <section class="product-section product-panel" id="features" aria-label="Характеристики" data-detail="features">${productSpecifications(p)}</section>
        <section class="product-section product-panel" id="comparison" hidden><h2>Сравнение редакций</h2>
          <div data-detail="comparison"></div>
        </section>
        <section class="product-section" id="reviews"><h2>Отзывы</h2>
          <div data-detail="reviews"><p class="muted">Загружаем отзывы Softline…</p></div>
        </section>
        <section class="product-section" id="delivery"><h2>Доставка и оплата</h2>
          <div data-detail="delivery">${productDelivery(p)}</div>
        </section>
      </div>
      <aside class="buy" data-detail="purchase">${productPurchase(p)}</aside>
    </div>`;
}

async function enrichProduct(product, id) {
  let details;
  try {
    details = await api('/api/products/' + encodeURIComponent(product.offer_id) + '/details');
  } catch {
    if (id === renderId) {
      app.querySelector('[data-detail="purchase"]').innerHTML = productPurchase(product, null, true);
      app.querySelector('[data-detail="reviews"]').innerHTML = productReviews(product);
    }
    return;
  }
  if (id !== renderId) return;
  const detail = key => app.querySelector(`[data-detail="${key}"]`);
  detail('purchase').innerHTML = productPurchase(product, details);
  detail('rating').textContent = details.reviews?.summary || 'Отзывы';
  detail('reviews').innerHTML = productReviews(product, details.reviews);
  if (details.images.length) detail('gallery').innerHTML = productGallery(product, details.images);
  detail('description').innerHTML = productDescription(product, details);
  detail('summary').innerHTML = productBrief(product, details);
  const featuresOpen = detail('features').querySelector('details')?.open;
  detail('features').innerHTML = productSpecifications(product, details);
  if (featuresOpen && detail('features').querySelector('details')) {
    detail('features').querySelector('details').open = true;
  }
  if (details.comparison_html) {
    detail('comparison').innerHTML = details.comparison_html;
    app.querySelector('#comparison').hidden = false;
    app.querySelector('a[href="#comparison"]').hidden = false;
  }
  detail('delivery').innerHTML = productDelivery(product, details);
}

app.addEventListener('click', event => {
  const selected = event.target.closest('button[data-image]');
  if (!selected || selected.getAttribute('aria-pressed') === 'true') return;
  const gallery = selected.closest('[data-detail="gallery"]');
  gallery.querySelector('[aria-pressed="true"]').setAttribute('aria-pressed', 'false');
  selected.setAttribute('aria-pressed', 'true');
  gallery.querySelector('.product-image').innerHTML = img({
    name: app.querySelector('.product-title').textContent,
    image: selected.dataset.image,
  });
});
const banners=`<div class="banners"><img src="https://img.softline.com/store-ru/790be9b68f1b8c1a016a51e849848fd0/2a5226afc02ad2a52b02/scale-dec-q_95-1160x300.avif" alt="VK WorkSpace"><img src="https://img.softline.com/store-ru/b447401188590ddd6c4ff78c0971d4ce/a27ec6b0002b9a27f802/scale-dec-q_95-1160x300.avif" alt="Удалённый рабочий стол с GPT"></div>`;
const distinct = items => { const seen = new Set(); return items.filter(p => { const key = p.group_id || p.name; if (seen.has(key)) return false; seen.add(key); return true; }); };
const section=(title,query,items)=>`<section class="shelf"><div class="shelf-head"><h2>${title}</h2><a href="/catalog?q=${encodeURIComponent(query)}" data-link>Смотреть все ›</a></div><div class="shelf-grid">${distinct(items).slice(0,5).map(card).join('')}</div></section>`;
let renderId=0;
async function render(product){const id=++renderId;const u=new URL(location.href);
 app.classList.toggle('product-from-agent', u.pathname.startsWith('/product/') && history.state?.fromAgent === true);
 if (!product) app.innerHTML='<p class="loading">Загружаем каталог…</p>';
 try{
 if (u.pathname.startsWith('/product/')) {
   const p = product ?? await api('/api/products/' + encodeURIComponent(u.pathname.split('/').pop()));
   if (id !== renderId) return;
   app.innerHTML = productView(p);
   void enrichProduct(p, id);
   return;
 }
 const home=u.pathname===storeHome || u.pathname===storeHome+'/',q=u.searchParams.get('q')||'',cat=u.searchParams.get('category')||'',page=Math.max(1,Number(u.searchParams.get('page')||1));document.querySelector('#search input').value=q;
 if(home){const [office,antivirus,crypto]=await Promise.all(['Microsoft Office','Kaspersky','КриптоПро'].map(q=>api('/api/products?'+new URLSearchParams({q}))));if(id!==renderId)return;app.innerHTML=banners+section('Антивирусы и безопасность','Kaspersky',antivirus.items)+section('Офисные программы','Microsoft Office',office.items)+section('Защита информации','КриптоПро',crypto.items)+`<section class="about"><h2>О магазине Softline</h2><p>Программное обеспечение и оборудование для бизнеса и частных лиц.</p><div><span>▣ &nbsp; Электронные лицензии</span><span>▤ &nbsp; Документы для бизнеса</span><span>◎ &nbsp; Помощь с выбором</span></div></section>`;return}
 const [cats,data]=await Promise.all([api('/api/categories'),api('/api/products?'+new URLSearchParams({q,category:cat,page}))]);if(id!==renderId)return;const category=cats.find(x=>x.id===cat);const args=n=>new URLSearchParams({q,category:cat,page:n});
 app.innerHTML=`${breadcrumbs(category?.name||'')}<h1>${q?'Результаты поиска: '+esc(q):esc(category?.name||'Каталог товаров')}</h1><div class="listing"><aside><h3>Категории</h3>${cats.map(c=>`<a class="${c.id===cat?'selected':''}" href="/catalog?category=${encodeURIComponent(c.id)}" data-link>${esc(c.name)}</a>`).join('')}</aside><div><div class="result-head"><span>${data.items.length ? 'Товары каталога' : 'Ничего не найдено'}</span><span>Страница ${page}</span></div><div class="grid">${data.items.length?data.items.map(card).join(''):'<p>Попробуйте изменить поисковый запрос.</p>'}</div><div class="pagination">${page>1?`<a href="/catalog?${args(page-1)}" data-link>← Назад</a>`:''}${data.has_more?`<a href="/catalog?${args(page+1)}" data-link>Следующая страница →</a>`:''}</div></div></div>`;
 }catch(e){if(id===renderId)app.innerHTML=`<p class="loading">${esc(e.message)}</p>`}}
render();

const agentLauncher = document.querySelector('#agent-launch');
const agentPanel = document.querySelector('#agent-panel');
const agentClose = document.querySelector('#agent-close');
const agentReset = document.querySelector('#agent-reset');
const agentExpand = document.querySelector('#agent-expand');
const agentFrame = document.querySelector('#agent-frame');
const agentStatus = document.querySelector('#agent-status');
const agentRetry = document.querySelector('#agent-retry');
const agentProductNotice = document.querySelector('#agent-product-notice');
let agentLoadTimer;
let agentLoaded = false;
let agentProductRequest = 0;

async function openAgentProduct(href) {
  if (typeof href !== 'string') return;
  let url;
  try { url = new URL(href); } catch { return; }
  if (url.origin !== 'https://store.softline.ru' || url.username || url.password) return;
  const match = /^\/[^/]+\/[^/]*-(\d+)\/?$/.exec(url.pathname);
  if (!match) return;

  const request = ++agentProductRequest;
  const previousRender = renderId;
  const path = '/product/' + match[1];
  const stillCurrent = () => request === agentProductRequest && previousRender === renderId;
  agentProductNotice.hidden = true;
  try {
    const product = await api('/api/products/' + match[1]);
    if (!stillCurrent()) return;
    const source = new URL(product.url);
    if (source.origin !== url.origin || source.pathname.replace(/\/$/, '') !== url.pathname.replace(/\/$/, '')) {
      throw new Error('Product URL mismatch');
    }

    if (location.pathname !== path) history.pushState({fromAgent: true}, '', path);
    else history.replaceState({fromAgent: true}, '', path);
    await render(product);
    if (location.pathname !== path || request !== agentProductRequest) return;

    app.scrollIntoView({block: 'start', behavior: 'instant'});
    if (app.animate && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      app.animate([{opacity: .45, transform: 'translateY(10px)'}, {opacity: 1, transform: 'translateY(0)'}],
        {duration: 280, easing: 'cubic-bezier(.2,.75,.25,1)'});
    }
  } catch {
    if (!stillCurrent()) return;
    agentProductNotice.querySelector('a').href = url.href;
    agentProductNotice.hidden = false;
  }
}

function loadAgent() {
  clearTimeout(agentLoadTimer);
  agentReset.disabled = true;
  agentStatus.hidden = false;
  agentStatus.querySelector('p').textContent = 'Подключаемся к чату…';
  agentRetry.hidden = true;
  agentFrame.src = agentUrl.href;
  agentLoadTimer = setTimeout(() => {
    agentStatus.querySelector('p').textContent = 'Не удалось открыть чат.';
    agentRetry.hidden = false;
  }, 6000);
}

function setAgentOpen(open) {
  agentPanel.classList.toggle('is-open', open);
  agentLauncher.setAttribute('aria-expanded', String(open));

  if (open) {
    agentPanel.inert = false;
    if (!agentLoaded && !agentFrame.hasAttribute('src')) loadAgent();
    agentClose.focus();
    agentLauncher.inert = true;
  } else {
    agentLauncher.inert = false;
    agentLauncher.focus();
    agentPanel.inert = true;
  }
}

agentLauncher.addEventListener('click', () => setAgentOpen(agentPanel.inert));
agentClose.addEventListener('click', () => setAgentOpen(false));
agentReset.addEventListener('click', () => {
  agentFrame.contentWindow.postMessage('softline:chat-reset', agentUrl.origin);
});
agentExpand.addEventListener('click', () => {
  const expanded = agentPanel.classList.toggle('is-wide');
  agentExpand.setAttribute('aria-pressed', String(expanded));
  agentExpand.title = expanded ? 'Вернуть компактный размер' : 'Расширить окно';
});
agentRetry.addEventListener('click', loadAgent);
agentPanel.addEventListener('keydown', event => {
  if (event.key === 'Escape') setAgentOpen(false);
});
window.addEventListener('message', event => {
  if (event.origin !== agentUrl.origin || event.source !== agentFrame.contentWindow) return;
  if (event.data === 'softline:chat-mounted') {
    agentLoaded = true;
    clearTimeout(agentLoadTimer);
    agentStatus.hidden = true;
    agentFrame.hidden = false;
  } else if (event.data === 'softline:chat-minimize' && !agentPanel.inert) {
    setAgentOpen(false);
  } else if (event.data?.type === 'softline:chat-reset-state') {
    agentReset.disabled = event.data.enabled !== true;
  } else if (event.data?.type === 'softline:chat-open-product' && !agentPanel.inert) {
    void openAgentProduct(event.data.url);
  }
});

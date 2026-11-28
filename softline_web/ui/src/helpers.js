import { appendSolar } from "./solar";

const rub = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
  minimumFractionDigits: 0,
  maximumFractionDigits: 2,
});

const stepLabels = {
  consult_products: "Проверяю различия между вариантами",
  search_products: "Поиск в каталоге",
  get_product: "Проверка карточки",
  get_product_page: "Проверка карточки на сайте",
  get_license_variants: "Варианты лицензий",
  compare_products: "Сравнение товаров",
  validate_requirements: "Сверка требований",
  calculate_price: "Расчёт стоимости",
  search_knowledge: "Поиск в справке",
  prepare_quote: "Подготовка КП",
};

function quoteTotal(draft) {
  return draft?.items.every((item) => Number.isSafeInteger(item.total_minor))
    ? draft.items.reduce((sum, item) => sum + item.total_minor, 0)
    : null;
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function safeLink(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && !parsed.username && !parsed.password
      ? parsed.href
      : null;
  } catch {
    return null;
  }
}
function external(label, url, className) {
  const target = safeLink(url);
  if (!target) return element("span", className, label);
  const link = element("a", className, label);
  link.href = target;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}
function formatMoney(minor) {
  return Number.isSafeInteger(minor)
    ? rub.format(minor / 100)
    : "Цена по запросу";
}
function inline(node, raw) {
  const pattern =
    /\[([^\]\n]+)\]\((https:\/\/[^\s)]+)\)|\*\*([^*\n]+)\*\*|`([^`\n]+)`|(https:\/\/[^\s<>]+)/g;
  let last = 0;
  for (const match of raw.matchAll(pattern)) {
    node.append(document.createTextNode(raw.slice(last, match.index)));
    if (match[2] || match[5]) {
      const link = external(match[2] ? match[1] : "Источник", match[2] || match[5]);
      if (link.localName === "a") {
        link.classList.add("icon-label");
        appendSolar(link, "arrow-right-up");
      }
      node.append(link);
    } else if (match[3]) node.append(element("strong", "", match[3]));
    else if (match[4]) node.append(element("code", "", match[4]));

    last = match.index + match[0].length;
  }
  node.append(document.createTextNode(raw.slice(last)));
}
function renderAnswer(host, markdown) {
  host.replaceChildren();
  let list;
  for (const raw of String(markdown || "").split("\n")) {
    const line = raw.trim().replace(/^(?:🔗|📌|✅|⚠️?|🔍)\s*/u, "");
    const bullet = /^([-*]|\d+\.)\s+(.+)$/.exec(line);
    if (bullet) {
      const tag = bullet[1].endsWith(".") ? "ol" : "ul";
      if (!list || list.localName !== tag) {
        list = element(tag);
        host.append(list);
      }
      const item = element("li");
      inline(item, bullet[2]);
      list.append(item);
    } else {
      list = null;
      if (!line || /^[-_*]{3,}$/.test(line)) continue;
      const title = /^#{1,6}\s+/.test(line);
      const node = element(title ? "h3" : "p");
      inline(node, line.replace(/^#{1,6}\s+|^>\s*/g, ""));
      host.append(node);
    }
  }
}

async function* events(response) {
  if (!response.ok || !response.body)
    throw new Error("Чат недоступен. Попробуйте ещё раз.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let ended = false;
  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      let next;
      while ((next = /\r?\n\r?\n/.exec(buffer))) {
        const frame = buffer.slice(0, next.index);
        buffer = buffer.slice(next.index + next[0].length);
        let kind = "message";
        const data = [];
        for (const line of frame.split(/\r?\n/)) {
          if (line.startsWith("event:")) kind = line.slice(6).trim();
          if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        }
        if (data.length) yield [kind, JSON.parse(data.join("\n"))];
        if (kind === "end") ended = true;
      }
      if (done) break;
    }
  } finally {
    reader.releaseLock();
  }
  if (!ended) throw new Error("Связь прервалась. Отправьте вопрос ещё раз.");
}
async function post(url, data, signal) {
  return fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
    signal,
  });
}

export { stepLabels, quoteTotal, safeLink, formatMoney, renderAnswer, events, post };

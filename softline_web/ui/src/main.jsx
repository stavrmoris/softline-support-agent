import React, {useEffect, useLayoutEffect, useRef, useState} from "react";
import {createRoot} from "react-dom/client";
import {
  ActionBarPrimitive, AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive,
  useAui, useAuiState, useLocalRuntime,
} from "@assistant-ui/react";
import "../assets/styles.css";
import "./theme.css";
import officialLogo from "../assets/softline-official.svg";
import {events, formatMoney, post, quoteTotal, renderAnswer, safeLink, stepLabels} from "./helpers";

import {MessageNavigation} from "./message-navigation";
import {ProductImage} from "./recommendation";
import {Operator, api, PublicText} from "./operator";
import {Solar} from "./solar";

const samples = [
  ["🛡️", "Сравнить редакции Kaspersky", "Мне нужен Kaspersky для 50 компьютеров компании на год. Какие варианты есть и сколько они стоят?"],
  ["💻", "Подобрать ПО для нового офиса", "Открываем новый офис на 20 сотрудников. Нужно подобрать операционные системы, офисные программы и антивирусы. Бюджет — 250 000 рублей. Подготовьте предложение."],
  ["📄", "Узнать про оплату и документы", "Как юрлицу получить бухгалтерские документы при электронной доставке лицензии?"],
];
const entryDuration = 620;

function fixedPosition(element) {
  const {top, left, width} = element.getBoundingClientRect();
  return {top, left, width};
}
const stock = value => value === true ? "В наличии" : value === false ? "Нет в наличии" : "Наличие уточняется";

function StoreLink({url, children}) {
  const href = safeLink(url);
  return href ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a> : <span>{children}</span>;
}

function Message({entry, beforeText, children}) {
  const body = useRef(null);
  useEffect(() => {
    if (entry.text && !entry.error && entry.role === "assistant") renderAnswer(body.current, entry.text);
  }, [entry.text, entry.error, entry.role]);
  return <MessagePrimitive.Root asChild><article className={`message ${entry.role}`} data-history-prompt={entry.role === "user" ? "" : undefined}>
    <div className="message-content">
      {beforeText}
      {entry.pending ? <div className="message-text pending" role="status"><span className="pending-solar"><Solar name="refresh"/></span>{stepLabels[entry.step] || "Читаю запрос"}</div>
        : <div className={`message-text ${entry.error ? "error-text" : ""}`} ref={body}>
          {(entry.role === "user" || entry.error) && entry.text}
        </div>}
      {children}
      {entry.role === "assistant" && !entry.error && !!entry.text &&
        <ActionBarPrimitive.Root className="answer-actions" hideWhenRunning>
          <ActionBarPrimitive.Copy className="text-button copy-answer" aria-label="Копировать ответ">
            <span className="copy-ready icon-label"><Solar name="copy"/>Копировать ответ</span>
            <span className="copy-done icon-label"><Solar name="check-circle"/>Скопировано</span>
          </ActionBarPrimitive.Copy>
        </ActionBarPrimitive.Root>}
    </div>
  </article></MessagePrimitive.Root>;
}

function catalogPrice(product) {
  return product.currency === "RUB" ? formatMoney(product.price_minor) : "Цена уточняется";
}

function coverageLabel(coverage) {
  if (!coverage) return null;
  const unit = coverage.dimension === "users" ? "польз." : coverage.package ? "мест" : "узлов";
  if (coverage.package) return `Пакет на ${coverage.package} ${unit}`;
  const ranges = coverage.ranges;
  if (ranges.length > 1 && ranges.every(([low, high], index) =>
    high === low && (index === 0 || low === ranges[index - 1][0] + 1))) {
    return `${ranges[0][0]}–${ranges.at(-1)[1]} ${unit}`;
  }
  return ranges.map(([low, high]) => high == null ? `от ${low}` : high === low ? low : `${low}–${high}`).join(", ") + ` ${unit}`;
}

function Product({product, selected, onToggle, openQuote}) {
  const coverage = product.license_coverage;
  return <article className="offer-row">
    <ProductImage src={product.image} name={product.vendor || product.name}/>
    <div>
      {product.recommended && product.available === true && <span className="offer-recommendation">Рекомендация</span>}
      <p className="muted offer-label">{[product.category || product.vendor, product.status_label || stock(product.available)].filter(Boolean).join(" · ")}</p>
      <h4>{product.display_name || product.name}</h4>
      {product.display_name && product.display_name !== product.name && <details className="muted">
        <summary>Полное название</summary><p>{product.name}</p>
      </details>}
      {product.sku && <p className="muted">Артикул {product.sku}</p>}
      {coverage && <p className="muted">{coverageLabel(coverage)}</p>}
      {!!Object.keys(product.params || {}).length && <dl className="offer-params">
        {Object.entries(product.params).map(([key, value]) =>
          <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}
      </dl>}
      <strong className="offer-price">{product.estimate ? formatMoney(product.estimate.total_minor) : catalogPrice(product)}</strong>
      {product.estimate ? <p className="muted">{coverage?.package
        ? `1 пакет покрывает ${coverage.requested} ${coverage.dimension === "users" ? "польз." : "мест"} по запросу`
        : `${product.estimate.quantity} × ${formatMoney(product.estimate.unit_price_minor)}`}
        {product.estimate.discount_bps ? ` · скидка ${product.estimate.discount_bps / 100}%` : ""}</p>
        : Number.isSafeInteger(product.price_minor) && product.currency === "RUB" && <p className="muted">За единицу по каталогу</p>}
      <div className="offer-actions">
        {onToggle && <button type="button" className="outline-pill" aria-pressed={selected}
          aria-label={`${selected ? "Убрать из сравнения" : "Сравнить"}: ${product.name}`} onClick={() => onToggle(product)}>
          <span className="icon-label"><Solar name={selected ? "check-circle" : "add-circle"}/>
            {selected ? "В сравнении" : "Сравнить"}</span>
        </button>}
        {product.quote_eligible && product.estimate && <button type="button" className="solid-pill"
          onClick={() => openQuote([{...product, quantity: product.estimate.quantity}])}>
          <span className="icon-label"><Solar name="document"/>Черновик КП</span>
        </button>}
        {safeLink(product.url) && <StoreLink url={product.url}><span className="icon-label">О продукте<Solar name="arrow-right-up"/></span></StoreLink>}
      </div>
    </div>
  </article>;
}

function Comparison({selected, onToggle, criteria = []}) {
  if (!selected.length) return <p className="compare-empty">Добавьте до трёх товаров, чтобы сравнить цены и параметры лицензий.</p>;
  const fields = new Set(selected.flatMap(product => Object.keys(product.params || {})));
  const parameters = [...fields].map(label => ({
    label, values: selected.map(product => product.params?.[label] || null),
  }));
  const common = parameters.filter(({values}) => selected.length > 1 && values[0] && values.every(value => value === values[0]));
  const differences = parameters.filter(parameter => !common.includes(parameter));
  const totals = selected.map(product => product.estimate?.total_minor);
  const allTotals = totals.every(Number.isSafeInteger);
  const lowest = allTotals ? Math.min(...totals) : null;
  const sameScope = selected.every(product => product.license_coverage?.requested === selected[0].license_coverage?.requested
    && product.license_coverage?.dimension === selected[0].license_coverage?.dimension)
    && (!!selected[0].license_coverage || selected.every(product => product.estimate?.quantity === selected[0].estimate?.quantity));
  const functional = criteria.map(({label, cells}) => ({
    label, style: "feature", values: selected.map(product => {
      const fact = cells[product.offer_id];
      return fact?.value ? <><span>{fact.value}</span>{safeLink(fact.url) && <>{" "}
        <a href={safeLink(fact.url)} target="_blank" rel="noopener noreferrer"
          aria-label={`Источник · ${label} · ${product.display_name || product.name}`}><Solar name="arrow-right-up"/></a></>}</> : null;
    }),
  }));
  const commercial = [
    ...(selected.some(product => product.license_coverage) ? [{label: "Покрытие", values: selected.map(product => coverageLabel(product.license_coverage))}] : []),
    {label: "Наличие", style: "stock", values: selected.map(product => stock(product.available))},
    ...differences,
  ];
  const sharedCommercial = functional.length ? commercial.filter(({values}) => values[0] && values.every(value => value === values[0])) : [];
  const shared = [...common, ...sharedCommercial];
  const rows = [
    {label: allTotals ? "Итого" : "Цена по каталогу", style: "price",
      values: allTotals ? totals.map(formatMoney) : selected.map(catalogPrice)},
    ...(functional.length && allTotals && sameScope && totals.some(total => total !== lowest)
      ? [{label: "Разница с минимальной ценой", values: totals.map(total => total === lowest ? "—" : `+${formatMoney(total - lowest)}`)}] : []),
    ...functional,
    ...commercial.filter(row => !sharedCommercial.includes(row) && !functional.some(feature => feature.label === row.label)),
  ];
  return <div className="comparison">
    <div className="compare-scroll" role="region" aria-label="Сравнение товаров" tabIndex={0}>
      <table className="compare-table" style={{"--compare-products": selected.length}}>
        <colgroup><col className="compare-label-column"/>{selected.map(product => <col key={product.offer_id}/>)}</colgroup>
        <thead><tr>
          <th scope="col" className="compare-label">Параметр</th>
          {selected.map(product => <th scope="col" key={product.offer_id}>
            <div className="compare-product">
              <div className="compare-product-tools">
                <ProductImage src={product.image} name={product.vendor || product.name}/>
                {onToggle && <button type="button" className="compare-remove"
                  aria-label={`Убрать из сравнения: ${product.name}`} title="Убрать из сравнения"
                  onClick={() => onToggle(product)}><Solar name="close-circle"/></button>}
              </div>
              <span title={product.name}><StoreLink url={product.url}>{product.display_name || product.name}</StoreLink></span>
              {product.sku && <span className="compare-sku">{product.sku}</span>}
            </div>
          </th>)}
        </tr></thead>
        <tbody>{rows.map(({label, style, values}) => <tr key={label} className={style ? `compare-row-${style}` : undefined}>
          <th scope="row" className="compare-label">{label}</th>
          {selected.map((product, index) => <td key={product.offer_id}>
            {style === "stock" ? <span className="compare-stock" data-available={String(product.available)}>{values[index]}</span>
              : values[index] || <span className="muted">{style === "feature" ? "Не подтверждено" : "Не указано"}</span>}
          </td>)}
        </tr>)}</tbody>
      </table>
    </div>
    {!!shared.length && <details className="compare-common">
      <summary>Общие характеристики <span>{shared.length}</span></summary>
      <dl>{shared.map(({label, values}) => <div key={label}><dt>{label}</dt><dd>{values[0]}</dd></div>)}</dl>
    </details>}
  </div>;
}

const quoteDetailsKey = "softline.quote-details";
const emptyQuoteDetails = {customer: "", inn: "", kpp: ""};

function quoteDetails(value) {
  return {
    customer: typeof value?.customer === "string" ? value.customer.slice(0, 200) : "",
    inn: typeof value?.inn === "string" ? value.inn.slice(0, 12) : "",
    kpp: typeof value?.kpp === "string" ? value.kpp.slice(0, 9) : "",
  };
}

function rememberedQuoteDetails() {
  try {
    return quoteDetails(JSON.parse(localStorage.getItem(quoteDetailsKey)));
  } catch {
    return emptyQuoteDetails;
  }
}

function Quote({quote, onClose, onSave, sessionId}) {
  const dialog = useRef(null);
  useEffect(() => {dialog.current.showModal();}, []);
  const [remembered, setRemembered] = useState(rememberedQuoteDetails);
  const [details, setDetails] = useState(() => quote.draft ? quoteDetails(quote.draft) : remembered);
  const {customer, inn, kpp} = details;
  const [items, setItems] = useState(quote.items.map(item => ({...item, quantity: String(item.quantity || 1)})));
  const [draft, setDraft] = useState(quote.draft);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [storageError, setStorageError] = useState("");
  const total = quoteTotal(draft);
  const valid = items.length && items.every(item => /^\d+$/.test(item.quantity) && Number(item.quantity) >= (item.limits?.[0] ?? 1) && Number(item.quantity) <= (item.limits?.[1] ?? 100000));
  function updateDetails(value) {
    setDetails(value);
    setDraft(null);
    setError("");
    try {
      if (Object.values(value).some(Boolean)) localStorage.setItem(quoteDetailsKey, JSON.stringify(value));
      else localStorage.removeItem(quoteDetailsKey);
      setRemembered(value);
      setStorageError("");
    } catch {
      setStorageError("Не удалось обновить реквизиты в этом браузере.");
    }
  }
  async function submit(event) {
    event.preventDefault();
    if (busy || !valid) return;
    setBusy(true);
    setError("");
    try {
      const response = await post("/api/quote", {
        session_id: sessionId,
        expected_prices: Object.fromEntries(items.map(item => [item.offer_id, item.price_minor])),
        ...(inn && {inn}),
        ...(kpp && {kpp}),
        items: items.map(item => ({offer_id: item.offer_id, quantity: Number(item.quantity)})),
        ...(customer.trim() && {customer: customer.trim()}),
      });
      if (response.status === 409) {
        const {detail} = await response.json();
        setItems(detail.items.map(item => ({...item, quantity: String(item.quantity)})));
        setDraft(null);
        throw new Error(detail.message);
      }
      if (!response.ok) throw new Error("Для КП нужна подтверждённая цена и допустимое количество.");
      const saved = await response.json();
      setDraft(saved);
      onSave(saved);
    } catch (failure) { setError(failure.message); }
    finally { setBusy(false); }
  }
  return <dialog ref={dialog} className="quote-dialog" aria-labelledby="quote-title" onClose={onClose}
    onCancel={event => {if (busy) event.preventDefault();}}>
    <div className="dialog-head">
      <div className="quote-heading"><span className="quote-heading-icon"><Solar name="document"/></span><h2 id="quote-title">Черновик КП</h2></div>
      <button type="button" className="icon-button" aria-label="Закрыть" disabled={busy} onClick={() => dialog.current.close()}><Solar name="close-circle"/></button>
    </div>
    <form className="quote-form" onSubmit={submit}>
      <section className="quote-details" aria-labelledby="quote-details-title">
        <div className="quote-details-head">
          <h3 id="quote-details-title">Реквизиты</h3>
          {(Object.values(details).some(Boolean) || Object.values(remembered).some(Boolean)) &&
            <button type="button" className="text-button" disabled={busy} onClick={() => {
              updateDetails(emptyQuoteDetails);
              onSave(null);
            }}>Очистить реквизиты</button>}
        </div>
        <div className="quote-fields">
          <label className="quote-customer quote-organization">Организация (необязательно)
            <input value={customer} disabled={busy} maxLength={200}
              onChange={event => updateDetails({...details, customer: event.target.value})}/>
          </label>
          <label className="quote-customer">ИНН
            <input value={inn} inputMode="numeric" pattern="[0-9]{10}|[0-9]{12}" maxLength={12} disabled={busy}
              onChange={event => updateDetails({...details, inn: event.target.value})}/>
          </label>
          <label className="quote-customer">КПП (если применим)
            <input value={kpp} inputMode="numeric" pattern="[0-9]{9}" maxLength={9} disabled={busy}
              onChange={event => updateDetails({...details, kpp: event.target.value})}/>
          </label>
        </div>
        <p className={storageError ? "quote-note quote-error" : "quote-note"} role="status">
          {storageError || "Реквизиты сохраняются в этом браузере."}
        </p>
      </section>
      <section className="quote-items" aria-labelledby="quote-items-title">
        <h3 id="quote-items-title">Позиции предложения</h3>
        {items.map((item, index) => <div className="quote-row" key={`${item.offer_id}-${index}`}>
          <div><strong>{item.name}</strong><p className="product-meta">{formatMoney(item.unit_price_minor ?? item.estimate?.unit_price_minor ?? item.price_minor)}</p></div>
          <label>Количество<input type="number" value={item.quantity} disabled={busy} min={item.limits?.[0] ?? 1} max={item.limits?.[1] ?? 100000} step={1}
            onChange={event => {
              const value = event.target.value;
              setItems(current => current.map((row, i) => i === index ? {...row, quantity: value} : row));
              setDraft(null);
            }} /></label>
        </div>)}
      </section>
      <div className="quote-footer">
        <div className={error ? "quote-note quote-error" : "quote-note"} role="status">
          {error || (draft && (total === null ? "Некоторые цены требуют уточнения." : <>
            <span>Итого по каталогу</span><strong className="quote-total">{formatMoney(total)}</strong>
          </>))}
        </div>
        <div className="dialog-actions">
          {draft?.pdf_url && <a className="button button-outline" href={draft.pdf_url} download><span className="icon-label"><Solar name="download"/>Скачать PDF</span></a>}
          <button className="button button-primary quote-submit" type="submit" disabled={busy || !valid}><span className="icon-label"><Solar name="document"/>{busy ? "Формируем…" : "Сформировать КП"}</span></button>
        </div>
      </div>
    </form>
  </dialog>;
}

function createAdapter(sessionId) {
  return {
    async *run({messages, abortSignal}) {
      const text = messages.at(-1)?.content
        .filter(part => part.type === "text").map(part => part.text).join("\n").trim() || "";
      let completed = false;
      try {
        const response = await post("/api/chat", {session_id: sessionId, message: text, client_message_id: messages.at(-1)?.id}, abortSignal);
        for await (const [kind, data] of events(response)) {
          if (kind === "step") {
            yield {metadata: {custom: {step: data.tool}}};
          } else if (kind === "answer") {
            completed = true;
            yield {
              content: [{type: "text", text: data.text}],
              metadata: {custom: {products: data.products || [], presentation: data.presentation, date: data.feed_date, quote: data.quote}},
            };
          } else if (kind === "saved") {
            completed = true;
          } else if (kind === "error") {
            throw new Error("Ответ не получен. Попробуйте повторить вопрос.");
          }
        }
        if (!completed) throw new Error("Консультант не вернул ответ. Отправьте вопрос снова.");
      } catch (error) {
        if (abortSignal.aborted) return;
        yield {
          content: [{type: "text", text: error.message}],
          metadata: {custom: {error: true}},
          status: {type: "incomplete", reason: "error", error: error.message},
        };
      }
    },
  };
}

function EstimateCalculator({initialRow, openQuote, sessionId}) {
  const [row, setRow] = useState(initialRow);
  const [quantity, setQuantity] = useState(String(initialRow.estimate.quantity));
  const [error, setError] = useState("");
  const units = Number(quantity);
  const validQuantity = /^\d+$/.test(quantity) && units >= 1 && units <= 100000;
  const confirmed = validQuantity && units === row.estimate.quantity;
  const pending = validQuantity && !confirmed && !error;

  useEffect(() => {
    if (!validQuantity || confirmed) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const response = await post("/api/estimate", {offer_id: row.offer_id, quantity: units, session_id: sessionId}, controller.signal);
        const data = await response.json();
        if (controller.signal.aborted) return;
        if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Не удалось пересчитать стоимость.");
        setRow({...data, quote_eligible: initialRow.quote_eligible});
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure.message);
      }
    }, 300);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [validQuantity, confirmed, units, row.offer_id, sessionId, initialRow.quote_eligible]);

  function changeQuantity(value) {
    setQuantity(value);
    setError("");
  }

  return <div className="estimate-form">
    <div className="estimate-controls">
      <strong className="estimate-title" title={row.name}>{row.display_name || row.name}</strong>
      {confirmed && row.offer_id !== initialRow.offer_id && <small className="estimate-tier">Другой диапазон · {row.sku || row.offer_id}</small>}
      <label className="estimate-quantity">
        <span>Количество единиц</span>
        <input type="number" min="1" max="100000" step="1" inputMode="numeric"
          value={quantity} onChange={event => changeQuantity(event.target.value)}
          aria-invalid={quantity !== "" && !validQuantity || undefined}/>
      </label>
    </div>
    <div className="estimate-summary">
      <div role="status" className="estimate-result">
        <span className="estimate-caption">Итого по каталогу</span>
        <strong className="estimate-total">{confirmed ? formatMoney(row.estimate.total_minor) : "—"}</strong>
        <span className={error ? "estimate-error" : "estimate-caption"}>
          {confirmed ? `${row.estimate.quantity} × ${formatMoney(row.estimate.unit_price_minor)}${row.estimate.discount_bps ? ` · скидка ${row.estimate.discount_bps / 100}%` : ""}`
            : pending ? "Пересчитываю…" : error || "Введите целое количество от 1 до 100 000."}
        </span>
      </div>
      {row.quote_eligible && <button type="button" className="solid-pill" disabled={!confirmed}
        onClick={() => openQuote([{...row, quantity: row.estimate.quantity}])}>
        <span className="icon-label"><Solar name="document"/>Черновик КП</span>
      </button>}
    </div>
  </div>;
}

function AnswerBlocks({blocks, products, selected, onToggle, openQuote, sendPrompt, allowFollowup, sessionId}) {
  const byId = new Map(products.map(product => [product.offer_id, product]));
  return blocks.map(block => {
    const rows = block.ids?.map(id => byId.get(id)).filter(Boolean);
    switch (block.type) {
      case "products":
        return <section className="answer-section" key={block.type}>
          <h3>{block.candidate ? "Кандидаты из каталога" : "Позиции в каталоге"}</h3>
          <div className={block.overview ? "overview-cards" : undefined}>{rows.map(product => <Product key={product.offer_id} product={product} openQuote={openQuote}
            selected={selected.some(item => item.offer_id === product.offer_id)} onToggle={onToggle}/>)}</div>
        </section>;
      case "comparison":
        return <section className="answer-section" key={block.type}>
          <h3>{block.criteria?.length ? "Что важно для выбора" : block.editions ? "Сравнение лицензий" : "Сравнение по каталогу"}</h3>
          <Comparison selected={rows} criteria={block.criteria}/>
          {block.comparison_note && <p className="answer-note">{block.comparison_note}</p>}
        </section>;
      case "estimate":
        return sessionId && <section className="answer-section" key={block.type}><h3>{block.alternative ? "Расчёт по вариантам" : "Калькулятор стоимости"}</h3>
          <div className="answer-panel calculator">{rows.map(row =>
            <EstimateCalculator key={row.offer_id} initialRow={row} openQuote={openQuote} sessionId={sessionId}/>)}</div>
        </section>;
      case "products_by_group":
        return <section className="answer-section" key={block.type}><h3>Позиции по задачам</h3>
          {block.groups.map((group, groupIndex) => {
            const options = group.ids.map(id => byId.get(id)).filter(Boolean);
            return <section className="answer-section" key={groupIndex}>
              <h4>{group.role}</h4>
              {options.map(product => <Product key={product.offer_id} product={product} openQuote={openQuote}
                selected={selected.some(item => item.offer_id === product.offer_id)} onToggle={onToggle}/>)}
              {group.compare && <Comparison selected={options} criteria={group.criteria}/>}
              {group.comparison_note && <p className="answer-note">{group.comparison_note}</p>}
              {sessionId && group.priced.length > 0 && group.relation === "alternatives" && <div className="answer-panel calculator">
                {group.priced.map(id => <EstimateCalculator key={id} initialRow={byId.get(id)} openQuote={openQuote} sessionId={sessionId}/>)}
              </div>}
            </section>;
          })}
        </section>;
      case "bundle":
        return <section className="answer-section" key={block.type}><h3>{block.provisional ? "Предварительная комплектация" : "Комплектация"}</h3>
          <div className="answer-panel calculator">{block.lines.map(line =>
            <p key={line.offer_id} className="calc-line"><span>{line.role} · {line.quantity} ед.</span><strong>{formatMoney(line.total_minor)}</strong></p>)}
            <p className="calc-line"><strong>Итого по рассчитанным позициям</strong><strong>{formatMoney(block.total_minor)}</strong></p>
          </div>
        </section>;
      case "budget":
        return <section className="answer-section" key={block.type}><h3>Распределение бюджета</h3>
          <div className="answer-panel budget-panel">
            <p className="calc-line"><span>Бюджет {formatMoney(block.budget_minor)}</span><strong>{formatMoney(block.total_minor)}</strong></p>
            <div className="budget-distribution" aria-hidden="true">{block.lines.map(line =>
              <span key={line.offer_id} style={{flexGrow: line.total_minor}}/>)}
              <span style={{flexGrow: Math.max(0, block.remaining_minor)}}/></div>
            <p className={block.remaining_minor < 0 ? "offer-warning" : "check"}>{block.remaining_minor < 0 ? "Превышение бюджета " : "Остаток "}{formatMoney(Math.abs(block.remaining_minor))}</p>
            {block.provisional && <p className="muted">Ориентир по рассчитанным позициям.</p>}
          </div>
        </section>;
      case "issues":
        return <section className="answer-section" key={block.type}><h3>Что нужно подтвердить</h3>
          <ul>{block.items.map(item => <li key={item}>{item}</li>)}</ul>
        </section>;
      case "advice":
        return <section className="answer-section" key={block.type}><h3>{block.title}</h3>
          <p>{block.text} {safeLink(block.url) && <StoreLink url={block.url}>Источник <Solar name="arrow-right-up"/></StoreLink>}</p>
        </section>;
      case "question":
        return <p className="answer-note" key={block.type}>{block.title}</p>;
      case "checklist":
        return <section className="answer-section" key={block.type}><h3>{block.title}</h3>
          <div className="answer-panel answer-checklist">{block.items.map(item =>
            <label key={item}><input type="checkbox"/><span>{item}</span></label>)}</div>
        </section>;
      case "choices": {
        const licenseQuestion = block.items.length === 2
          && block.items.includes("Новая лицензия") && block.items.includes("Продление");
        return allowFollowup && <section className="answer-section answer-choice-panel" key={block.type}>
          <h3>{licenseQuestion ? "Какую лицензию нужно подобрать?" : block.title}</h3>
          <p>Выберите вариант, чтобы ответить в чате.</p>
          <div className="answer-followups">{block.items.map(item => <button type="button"
            key={item} onClick={() => sendPrompt(item)}>
            <span className="answer-followup-label">{licenseQuestion ? (item === "Продление" ? "Хочу продлить действующую лицензию" : "Хочу купить новую лицензию") : item}</span>
            <span className="answer-followup-arrow" aria-hidden="true"><Solar name="arrow-right-up"/></span>
          </button>)}</div>
        </section>;
      }
      case "verified_consultation":
        return <p key={block.type} className="muted">Источник · Проверенная консультация Softline</p>;
      case "sources":
        return <footer className="answer-sources" key={block.type}>{block.items.map(([url, title]) =>
          <StoreLink key={url} url={url}><span className="icon-label">{title}<Solar name="arrow-right-up"/></span></StoreLink>)}</footer>;
      default:
        return null;
    }
  });
}

function OperatorHandoff({onClick}) {
  return <div className="answer-handoff">
    <button type="button" className="button button-primary answer-handoff-button" onClick={onClick}>
      <svg aria-hidden="true" className="solar-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
        <path d="M4 13v-2a8 8 0 0 1 16 0v2M20 17a4 4 0 0 1-4 4h-4"/>
        <rect x="3" y="11" width="5" height="7" rx="2"/>
        <rect x="16" y="11" width="5" height="7" rx="2"/>
      </svg>
      Подключить специалиста
    </button>
    <p>Специалист увидит переписку и ответит в этом чате.</p>
  </div>;
}

function ChatMessage({selected, onToggle, openQuote, sendPrompt, busy, sessionId, requestOperator}) {
  const message = useAuiState(state => state.message);
  const isLast = useAuiState(state => state.thread.messages.at(-1)?.id === state.message.id);
  const details = message.metadata?.custom || {};
  const text = message.content.filter(part => part.type === "text").map(part => part.text).join("\n");
  const products = details.products || [];
  const isCatalog = details.presentation?.kind === "catalog" || products.length > 0;
  const blocks = details.presentation?.blocks || [
    {type: "products", ids: products.map(row => row.offer_id)},
    ...(details.presentation?.compare ? [{type: "comparison", ids: products.map(row => row.offer_id)}] : []),
  ];
  const allowFollowup = isLast && !busy;
  const blockProps = {products, selected, onToggle, openQuote, sendPrompt, allowFollowup, sessionId};
  const showHandoff = message.role === "assistant" && allowFollowup && requestOperator
    && blocks.some(block => block.type === "operator_action");
  const contentBlocks = blocks.filter(block => block.type !== "operator_action");
  const answerIndex = contentBlocks.findIndex(block => block.type === "answer");
  const front = isCatalog && answerIndex > 0 ? contentBlocks.slice(0, answerIndex) : [];
  const rest = answerIndex < 0 ? contentBlocks : contentBlocks.slice(answerIndex + 1);
  if (details.publicRole) return <PublicText role={details.publicRole} name={details.name} text={text}/>;
  return <Message entry={{role: message.role, text, pending: message.status?.type === "running" && !text,
    error: details.error, step: details.step}}
    beforeText={front.length > 0 && <div className="answer-before-text"><AnswerBlocks blocks={front} {...blockProps}/></div>}>
    {showHandoff && <OperatorHandoff onClick={requestOperator}/>}
    {details.quote?.pdf_url && <a className="quote-attachment" href={details.quote.pdf_url} download>
      <Solar name="document"/>
      <span><strong>Коммерческое предложение Softline</strong><small>PDF · черновик</small></span>
      <Solar name="download"/>
    </a>}
    {isCatalog && <div className="recommendation">
      <AnswerBlocks blocks={rest} {...blockProps}/>
      {!!products.length && details.date && <footer className="answer-sources">
        Каталог Softline · {details.date.split(" ")[0].split("-").reverse().join(".")}
      </footer>}
    </div>}
  </Message>;
}

function Thread({connection, onReset, onRetry, selected, toggle, quote, setQuote, draft, setDraft, sessionId, state, requestOperator, cancelHandoff, syncError}) {
  const aui = useAui();
  const busy = useAuiState(state => state.thread.isRunning);
  const hasMessages = useAuiState(state => state.thread.messages.length > 0);
  const [showComparison, setShowComparison] = useState(false);
  const [entry, setEntry] = useState(() => hasMessages ? null : undefined);
  const welcome = useRef(null);
  const starters = useRef(null);
  const composer = useRef(null);
  const viewport = useRef(null);
  const transcript = useRef(null);
  const active = (hasMessages && entry !== undefined) || state !== "AI_ACTIVE";
  const ready = connection === "ready" && state !== "RESOLVED";
  const canReset = active && connection === "ready" && !busy && !quote;

  useEffect(() => {
    if (!widgetParentOrigin) return;
    window.parent.postMessage({type: "softline:chat-reset-state", enabled: canReset}, widgetParentOrigin);
    if (!canReset) return;

    function handleWidgetReset(event) {
      if (event.source === window.parent && event.origin === widgetParentOrigin && event.data === "softline:chat-reset") {
        void onReset();
      }
    }
    window.addEventListener("message", handleWidgetReset);
    return () => window.removeEventListener("message", handleWidgetReset);
  }, [canReset, onReset]);

  useLayoutEffect(() => {
    if (!hasMessages || entry !== undefined) return;
    if (!welcome.current || !starters.current || !composer.current?.animate || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setEntry(null);
      return;
    }
    setEntry({
      composerTop: composer.current.getBoundingClientRect().top,
      welcome: fixedPosition(welcome.current),
      starters: fixedPosition(starters.current),
    });
  }, [hasMessages, entry]);

  useLayoutEffect(() => {
    if (!entry) return;
    const from = entry.composerTop - composer.current.getBoundingClientRect().top;
    const move = composer.current.animate([
      {transform: `translateY(${from}px)`},
      {transform: "translateY(0)"},
    ], {duration: entryDuration, easing: "cubic-bezier(.24,.7,.25,1)"});
    move.finished.then(() => setEntry(null), () => {});
    return () => move.cancel();
  }, [entry]);

  function sendPrompt(prompt) {
    if (!ready || busy) return;
    aui.composer().setText(prompt);
    aui.composer().send();
  }
  return <main className={`page-grid chat-only ${active ? "thread-active" : "thread-empty"}${entry ? " thread-entering" : ""}`}>
    {pagePath !== "/chat-widget" && <header className="chat-header">
      <img className="chat-header-logo" src={officialLogo} alt="Софтлайн" aria-hidden={active || undefined}/>
      <nav aria-label="Разделы демостенда">
        <a href="/operator"><Solar name="user"/>Открыть окно оператора</a>
        <a href={storefrontUrl}><Solar name="arrow-right-up"/>Открыть демо-витрину</a>
      </nav>
    </header>}
    <ThreadPrimitive.Root asChild>
      <section className="conversation" aria-label="Консультация">
        <ThreadPrimitive.Viewport ref={viewport} className="conversation-scroll" turnAnchor="top" autoScroll={false} scrollToBottomOnInitialize={false}>
          {(!active || entry) && <div className="welcome" ref={welcome} style={entry?.welcome} aria-hidden={active || undefined}>
            {pagePath === "/chat-widget" && <div className="store-signature">
              <img src={officialLogo} alt="Логотип Софтлайн — программное обеспечение, оборудование, IT-консалтинг, лицензирование и обучение" />
            </div>}
            <h1>Какое ПО вам нужно?</h1>
            <p className="intro">Подберём продукт, редакцию и лицензию по каталогу.</p>
          </div>}
          <div className="messages" ref={transcript} role="log" aria-label="Диалог" aria-live="polite">
            <ThreadPrimitive.Messages>{() => <ChatMessage sessionId={sessionId} selected={selected} onToggle={toggle}
              openQuote={items => setQuote({items})} sendPrompt={sendPrompt} busy={busy || state !== "AI_ACTIVE"} requestOperator={requestOperator}/>}</ThreadPrimitive.Messages>
          </div>
          {(selected.length > 0 || draft) && <section className="chat-selection" aria-label="Выбранные товары">
            <div className="chat-selection-actions">
              {!!selected.length && <button type="button" className="button button-outline" aria-expanded={showComparison}
                onClick={() => setShowComparison(!showComparison)}><span className="icon-label"><Solar name="sort"/>Сравнение · {selected.length}</span></button>}
              <button type="button" className="button button-primary" onClick={() => setQuote({items: draft?.items || selected, draft})}><span className="icon-label"><Solar name="document"/>Черновик КП</span></button>
            </div>
            {showComparison && !!selected.length && <Comparison selected={selected} onToggle={toggle}/>}
          </section>}
        </ThreadPrimitive.Viewport>
        {active && <MessageNavigation viewport={viewport} transcript={transcript}/>}
        <div className="composer-area">
          {active && <ThreadPrimitive.ScrollToBottom className={`thread-bottom${busy ? " is-thinking" : ""}`}
            aria-label={busy ? "ИИ отвечает. К последнему сообщению" : "К последнему сообщению"}>
            <span className="thread-bottom-dots" aria-hidden="true"><i/><i/><i/></span>
            <Solar name="arrow-down"/>
          </ThreadPrimitive.ScrollToBottom>}
          <ComposerPrimitive.Root className="composer" ref={composer}>
            <ComposerPrimitive.Input minRows={1} maxRows={4} maxLength={4000}
              disabled={!ready} aria-label="Ваш вопрос" placeholder={state === "RESOLVED" ? "Обращение завершено" : state === "AI_ACTIVE" ? "Продукт, артикул или ваша задача…" : "Написать специалисту…"}/>
            <ComposerPrimitive.Send className="send" aria-label="Отправить" disabled={!ready || busy}><Solar name="arrow-up"/></ComposerPrimitive.Send>
          </ComposerPrimitive.Root>
          <div className="composer-footer">
            <span role="status">{syncError || (connection === "error" ? "Подключение не удалось." : {
              WAITING_OPERATOR: "Ожидаем специалиста", OPERATOR_ACTIVE: "Специалист в чате", RESOLVED: "Обращение завершено",
            }[state])}</span>
            {ready && state === "WAITING_OPERATOR" && <button className="text-button" onClick={cancelHandoff}>Отменить ожидание</button>}
            {connection === "error" && <button type="button" className="text-button" onClick={onRetry}><span className="icon-label"><Solar name="refresh"/>Подключиться снова</span></button>}
            {active && !widgetParentOrigin && <button type="button" className="text-button" onClick={onReset} disabled={busy}><span className="icon-label"><Solar name="restart"/>Новый диалог</span></button>}
          </div>
          {(!active || entry) && <div className="starter-list" ref={starters} style={entry?.starters}
            aria-label="Примеры вопросов" aria-hidden={active || undefined}>{samples.map(([emoji, title, prompt]) =>
            <button type="button" key={title} disabled={hasMessages || !ready || busy} onClick={() => sendPrompt(prompt)}>
              <span className="starter-emoji" aria-hidden="true">{emoji}</span>
              <span>{title}</span><Solar name="arrow-right-up"/>
            </button>)}</div>}
        </div>
      </section>
    </ThreadPrimitive.Root>
    {quote && <Quote sessionId={sessionId} quote={quote} onClose={() => setQuote(null)} onSave={setDraft}/>}
  </main>;
}

function Session({meta, connection, connect, reset}) {
  const [selected, setSelected] = useState([]);
  const [quote, setQuote] = useState(null);
  const [draft, setDraft] = useState(null);
  const runtime = useLocalRuntime(createAdapter(meta?.session_id), {initialMessages: meta?.history?.messages.map(toThreadMessage)});
  const [state, setState] = useState(meta?.history?.state || "AI_ACTIVE");
  const [syncError, setSyncError] = useState("");
  const version = useRef(meta?.history?.version);
  const sid = meta?.session_id;

  function apply(snapshot) {
    setState(snapshot.state);
    if (snapshot.state !== "AI_ACTIVE" && runtime.thread.getState().isRunning) runtime.thread.cancelRun();
    if (snapshot.version === version.current || runtime.thread.getState().isRunning) return;
    version.current = snapshot.version;
    const current = runtime.thread.getState().messages;
    const messages = snapshot.messages.map(toThreadMessage);
    const matches = (old, fresh) => old?.role === fresh.role
      && old.metadata?.custom?.publicRole === fresh.metadata?.custom?.publicRole
      && old.content.filter(part => part.type === "text").map(part => part.text).join("\n") === fresh.content[0].text;
    if (current.length === messages.length && messages.every((row, index) => matches(current[index], row))) return;
    if (current.length < messages.length && current.every((row, index) => matches(row, messages[index]))) {
      for (const row of messages.slice(current.length)) runtime.thread.append({...row, startRun: false});
    } else {
      runtime.thread.reset(messages);
    }
  }

  useEffect(() => {
    if (!sid) return;
    let alive = true;
    let loading = false;
    const timer = setInterval(async () => {
      if (loading) return;
      loading = true;
      try {
        const snapshot = await api(`/api/conversations/${sid}`);
        if (alive && snapshot.version >= (version.current || 0)) apply(snapshot);
      } catch {
        // Leave the last known chat visible while the connection recovers.
      } finally { loading = false; }
    }, 1200);
    return () => { alive = false; clearInterval(timer); };
  }, [sid, runtime]);

  async function change(action) {
    setSyncError("");
    try { apply(await api(`/api/conversations/${sid}/${action}`, {})); }
    catch (error) { setSyncError(error.message); }
  }

  function toggle(product) {
    const exists = selected.some(item => item.offer_id === product.offer_id);
    if (!exists && selected.length >= 3) return;
    setSelected(exists ? selected.filter(item => item.offer_id !== product.offer_id) : [...selected, product]);
    setDraft(null);
  }
  return <AssistantRuntimeProvider runtime={runtime}>
    <Thread sessionId={meta?.session_id} connection={connection} onReset={reset} onRetry={connect} selected={selected} toggle={toggle}
      quote={quote} setQuote={setQuote} draft={draft} setDraft={setDraft} state={state} syncError={syncError}
      requestOperator={() => change("handoff")} cancelHandoff={() => change("cancel-handoff")}/>
  </AssistantRuntimeProvider>;
}

function toThreadMessage(row) {
  const answer = row.answer || {};
  return {id: String(row.id), role: row.role === "user" ? "user" : "assistant",
    content: [{type: "text", text: row.text}], createdAt: new Date(row.created_at * 1000),
    metadata: {custom: {products: answer.products, presentation: answer.presentation, date: answer.feed_date,
      quote: answer.quote, publicRole: ["operator", "system"].includes(row.role) ? row.role : undefined, name: row.name}}};
}

function App() {
  const [meta, setMeta] = useState(null);
  const [connection, setConnection] = useState("loading");
  async function connect(fresh = false) {
    setConnection("loading");
    try {
      const data = await api(fresh === true ? "/api/meta?new=true" : "/api/meta");
      const history = await api(`/api/conversations/${data.session_id}`);
      setMeta({...data, history});
      setConnection("ready");
    } catch {
      setMeta(null);
      setConnection("error");
    }
  }
  useEffect(() => {void connect();}, []);

  async function reset() {
    if (connection !== "ready") return;
    await connect(true);
  }

  return <Session key={meta?.session_id || "connecting"} meta={meta}
    connection={connection} connect={connect} reset={reset}/>;
}

const pagePath = location.pathname.replace(/\/$/, "");
const localStore = location.protocol === "http:" && ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
const storefrontUrl = localStore ? `http://${location.hostname}:8780/` : "/store";
const widgetParentUrl = pagePath === "/chat-widget" && window.parent !== window && document.referrer
  ? new URL(document.referrer) : null;
const widgetParentOrigin = widgetParentUrl?.hostname === location.hostname && widgetParentUrl.protocol === location.protocol
  ? widgetParentUrl.origin : null;
if (pagePath === "/chat-widget") {
  document.documentElement.classList.add("chat-embedded");
  if (widgetParentOrigin) {
    window.parent.postMessage("softline:chat-mounted", widgetParentOrigin);
    document.addEventListener("click", event => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const link = event.target.closest?.('a[href]');
      if (!link || link.hasAttribute("download")) return;
      const url = new URL(link.href);
      if (url.origin !== "https://store.softline.ru" || !/^\/[^/]+\/[^/]*-(\d+)\/?$/.test(url.pathname)) return;

      event.preventDefault();
      window.parent.postMessage({type: "softline:chat-open-product", url: url.href}, widgetParentOrigin);
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && !event.defaultPrevented && !document.querySelector("dialog[open]")) {
        window.parent.postMessage("softline:chat-minimize", widgetParentOrigin);
      }
    });
  }
}
createRoot(document.getElementById("root")).render(pagePath === "/operator" ? <Operator logo={officialLogo} AnswerBlocks={AnswerBlocks}/> : <App/>);

import React, {useEffect, useRef, useState} from "react";
import {renderAnswer, safeLink} from "./helpers";
import {Solar} from "./solar";
import "./operator.css";

export async function api(url, payload) {
  const response = await fetch(url, {cache: "no-store", ...(payload === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload),
  })});
  const result = await response.json();
  if (!response.ok) {
    const detail = result.detail;
    const error = new Error(typeof detail === "string" ? detail : detail?.message || "Не удалось выполнить запрос.");
    error.detail = detail;
    throw error;
  }
  return result;
}

const statusLabel = {waiting: "Ожидает специалиста", active: "В работе", resolved: "Завершено", returned: "Передано ИИ"};
const tabs = [
  {key: "waiting", label: "Ожидают", icon: "clock"},
  {key: "mine", label: "Мои", icon: "user"},
  {key: "resolved", label: "Завершённые", icon: "check-circle"},
];
const time = value => new Intl.DateTimeFormat("ru", {hour: "2-digit", minute: "2-digit"}).format(value * 1000);

function Markdown({text}) {
  const body = useRef(null);
  useEffect(() => renderAnswer(body.current, text), [text]);
  return <div ref={body}/>;
}
const systemIcons = {
  "Ожидаем подключения специалиста.": "clock",
  "Специалист подключился.": "user",
  "Управление возвращено ИИ.": "sparkles",
  "Обращение завершено.": "check-circle",
  "Ожидание отменено.": "close-circle",
};

export function PublicText({role, name, text, children}) {
  if (role === "system") return <article className="live-message live-system">
    <span><Solar name={systemIcons[text] || "dialog"}/>{text}</span>
  </article>;
  return <article className={`live-message live-${role}`}>
    <strong>{role === "user" ? "Клиент" : role === "assistant" ? "ИИ-консультант" : name || "Специалист Softline"}</strong>
    {role === "assistant" ? <Markdown text={text}/> : <p>{text}</p>}{children}
  </article>;
}

function usePoll(path, interval = 1400) {
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    if (!path) return;
    let alive = true;
    let busy = false;
    async function load() {
      if (busy) return;
      busy = true;
      try {
        const data = await api(path);
        if (alive) {setResult({path, data}); setError("");}
      } catch (failure) {if (alive) setError(failure.message);}
      finally {busy = false;}
    }
    void load();
    const timer = setInterval(load, interval);
    return () => {alive = false; clearInterval(timer);};
  }, [path, interval, refresh]);
  return [result?.path === path ? result.data : null, error, () => setRefresh(value => value + 1)];
}

function Login({logo, onLogin}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true); setError("");
    try {onLogin(await api("/api/operator/login", Object.fromEntries(form)));}
    catch (failure) {setError(failure.message);}
    finally {setBusy(false);}
  }
  return <main className="operator-login">
    <form onSubmit={submit}>
      <img src={logo} alt="Softline"/>
      <h1>Вход для специалистов</h1>
      <label>Логин<input name="login" autoComplete="username" required/></label>
      <label>Пароль<input name="password" type="password" autoComplete="current-password" required/></label>
      {error && <p role="alert">{error}</p>}
      <button className="solid-pill" disabled={busy}>Войти</button>
    </form>
  </main>;
}

function Composer({label, value, setValue, onSend, disabled, inputRef, showSendLabel}) {
  return <form className="operator-composer" onSubmit={event => {event.preventDefault(); if (value.trim()) void onSend();}}>
    <textarea ref={inputRef} aria-label={label} placeholder={label} value={value} onChange={event => setValue(event.target.value)} maxLength={4000} disabled={disabled}/>
    <button className={showSendLabel ? "send operator-send" : "send"} aria-label={`Отправить · ${label}`} disabled={disabled || !value.trim()}>
      <Solar name="arrow-up"/>{showSendLabel && <span>Отправить</span>}
    </button>
  </form>;
}

function CopyReply({text, label}) {
  const [status, setStatus] = useState("");
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  async function copy() {
    clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(text);
      setStatus("Скопировано");
    } catch {
      setStatus("Не удалось скопировать");
    }
    timer.current = setTimeout(() => setStatus(""), 2400);
  }
  return <button type="button" className="outline-pill operator-action-button" onClick={copy}>
    <Solar name={status === "Скопировано" ? "check-circle" : "copy"}/><span aria-live="polite">{status || label}</span>
  </button>;
}

function Draft({text, insert}) {
  return text && <div className="copilot-draft">
    <strong>Черновик ответа</strong><p>{text}</p>
    <div className="copilot-reply-actions">
      <CopyReply text={text} label="Скопировать"/>
      {insert && <button type="button" className="outline-pill operator-action-button" onClick={() => insert(text)}>
        <Solar name="arrow-right-up"/>Вставить в ответ
      </button>}
    </div>
  </div>;
}

function ActiveTimer({acceptedAt}) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor(now / 1000 - acceptedAt));
  const hours = Math.floor(seconds / 3600);
  const minutes = String(Math.floor(seconds / 60) % 60).padStart(2, "0");
  const remainder = String(seconds % 60).padStart(2, "0");
  const elapsed = hours ? `${hours}:${minutes}:${remainder}` : `${minutes}:${remainder}`;
  return <span className="operator-active-time" role="timer" title="Время с момента принятия обращения">
    <Solar name="clock"/><span>В работе</span><strong>{elapsed}</strong>
  </span>;
}

function CopilotTurn({row, insert}) {
  const assistant = row.author_role === "assistant";
  return <article className={`copilot-message copilot-${row.author_role}`}>
    {assistant && <span className="copilot-avatar"><Solar name="sparkles"/></span>}
    <div className="copilot-bubble">
      {assistant ? <>
        <strong className="copilot-author">{row.fallback ? "Подсказка по обращению" : "AI Copilot"}</strong>
        <Markdown text={row.content}/>
        <Draft text={row.draft_reply} insert={insert}/>
        {!row.draft_reply && row.content && <div className="copilot-reply-actions">
          <CopyReply text={row.content} label="Скопировать ответ"/>
        </div>}
        {row.citations?.map((source, index) => safeLink(source.url) && <a key={index} href={safeLink(source.url)}
          target="_blank" rel="noreferrer"><Solar name="arrow-right-up"/>{source.title || "Источник"}</a>)}
      </> : <p>{row.content}</p>}
    </div>
  </article>;
}

const knowledgeFields = [
  ["question", "Вопрос", 1000],
  ["answer", "Ответ", 6000],
  ["scope", "Область применимости", 500],
];

function knowledgeValues(entry) {
  return {question: entry.question, answer: entry.answer, scope: entry.scope,
    review_at: entry.review_at ? new Date(entry.review_at * 1000).toISOString().slice(0, 10) : ""};
}

function KnowledgeFields({values, change}) {
  return <>
    {knowledgeFields.map(([key, label, length]) => <label key={key}>{label}
      <textarea rows={key === "answer" ? 5 : 2} required maxLength={length} value={values[key]}
        onChange={event => change({...values, [key]: event.target.value})}/>
    </label>)}
    <label>Пересмотреть (необязательно)<input type="date" value={values.review_at}
      onChange={event => change({...values, review_at: event.target.value})}/></label>
  </>;
}

function KnowledgeSources({entry}) {
  const products = entry.products || (entry.product_refs || []).map(offer_id => ({offer_id}));
  const sources = (entry.source_refs || []).filter(safeLink);
  return <>
    {products.length > 0 && <p><strong>Продукты:</strong> {products.map(item => item.display_name || item.sku || item.offer_id).join(", ")}</p>}
    <div><strong>Источники</strong>
      {sources.length ? <ul>{sources.map(url => <li key={url}><a href={safeLink(url)} target="_blank" rel="noreferrer">{url}</a></li>)}</ul>
        : <p className="muted">Подтверждённый ответ оператора в этом обращении.</p>}
    </div>
  </>;
}

function KnowledgeProposal({draft, base, reload, openLibrary}) {
  const [values, setValues] = useState(() => knowledgeValues(draft));
  const [editing, setEditing] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState(null);

  async function submit(action) {
    setBusy(true);
    setFailure(null);
    try {
      await api(`${base}/${action}`, action === "publish" ? {...values, review_at: values.review_at || null, confirmed} : {});
      reload();
    } catch (error) {setFailure(error);}
    finally {setBusy(false);}
  }

  return <form className="operator-knowledge-card" onSubmit={event => {event.preventDefault(); if (confirmed) void submit("publish");}}>
    <h3><Solar name="book"/> Предлагаемое знание</h3>
    {editing ? <KnowledgeFields values={values} change={next => {setValues(next); setConfirmed(false);}}/>
      : knowledgeFields.map(([key, label]) => <div key={key}><strong>{label}</strong><p>{values[key]}</p></div>)}
    <KnowledgeSources entry={draft}/>
    <p className="muted">{draft.reason}</p>
    <label className="knowledge-confirm"><input type="checkbox" checked={confirmed}
      onChange={event => setConfirmed(event.target.checked)}/>Проверены факты, область применения и отсутствие личных данных</label>
    {failure && <p role="alert">{failure.message}</p>}
    {failure?.detail?.existing_id && <button type="button" className="outline-pill" onClick={() =>
      openLibrary({id: failure.detail.existing_id, proposed: failure.detail.can_edit ? values : null})}>Открыть существующую запись</button>}
    <div className="operator-actions">
      <button className="solid-pill" disabled={busy || !confirmed}>Добавить в базу знаний</button>
      <button type="button" className="outline-pill" disabled={busy} onClick={() => setEditing(!editing)}>{editing ? "Готово" : "Редактировать"}</button>
      <button type="button" className="text-button" disabled={busy} onClick={() => submit("dismiss")}>Отклонить</button>
    </div>
  </form>;
}

function TicketKnowledge({base, openLibrary}) {
  const [item, loadError, reload] = usePoll(base);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const proposed = useRef(null);
  const status = item?.status;
  useEffect(() => {
    if (status === "ready" && proposed.current?.getClientRects().length)
      proposed.current.scrollIntoView({block: "nearest", behavior: scrollBehavior()});
  }, [status]);
  async function extract() {
    setBusy(true); setError("");
    try {await api(`${base}/extract`, {}); reload();}
    catch (failure) {setError(failure.message);}
    finally {setBusy(false);}
  }
  if (status === "ready") return <div ref={proposed}><KnowledgeProposal draft={item.draft} base={base} reload={reload} openLibrary={openLibrary}/></div>;
  if (status === "published") return <p className="operator-knowledge-status" role="status"><Solar name="check-circle"/> Знание опубликовано</p>;
  if (status === "pending") return <p className="operator-knowledge-status" role="status"><Solar name="refresh"/> Проверяю, что можно сохранить из консультации…</p>;
  return <div className="operator-knowledge-status">
    {(error || loadError) && <p role="alert">{error || loadError}</p>}
    {status === "empty" && <p>В консультации нет знания, пригодного для повторного использования.</p>}
    {status === "error" && <p>Copilot не смог извлечь знание. Можно повторить запрос.</p>}
    {item && <button type="button" className="outline-pill" disabled={busy} onClick={extract}>Извлечь знание</button>}
  </div>;
}

function KnowledgeLibrary({selection, close}) {
  const dialog = useRef(null);
  const [query, setQuery] = useState(selection.id || "");
  const [records, loadError, reload] = usePoll(`/api/operator/knowledge?query=${encodeURIComponent(query.trim())}`);
  const [editing, setEditing] = useState(null);
  const [values, setValues] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {dialog.current.showModal();}, []);
  async function change(entry, action) {
    setBusy(true); setError("");
    try {
      const body = action === "edit" ? {...values, review_at: values.review_at || null, version: entry.version} : {};
      await api(`/api/operator/knowledge/${entry.id}/${action}`, body);
      setEditing(null); reload();
    } catch (failure) {setError(failure.message);}
    finally {setBusy(false);}
  }
  return <dialog className="operator-knowledge-library" ref={dialog} onClose={close} aria-labelledby="knowledge-heading">
    <header><h2 id="knowledge-heading">База знаний</h2><button type="button" className="text-button"
      aria-label="Закрыть список знаний" onClick={close}><Solar name="close-circle"/></button></header>
    <input type="search" placeholder="Поиск по знаниям…" aria-label="Поиск по знаниям" value={query} onChange={event => setQuery(event.target.value)}/>
    {(error || loadError) && <p role="alert">{error || loadError}</p>}
    {!records && !loadError && <p role="status">Загружаю записи…</p>}
    {records?.length === 0 && <p>Записи не найдены.</p>}
    {records?.map(entry => <article className="operator-knowledge-card" key={entry.id}>
      <h3>{entry.question}</h3>
      <p className="muted">{new Date(entry.created_at * 1000).toLocaleDateString("ru-RU")} · {entry.status === "archived" ? "В архиве" : "Опубликовано"}</p>
      {editing === entry.id ? <form className="operator-knowledge-card" onSubmit={event => {event.preventDefault(); void change(entry, "edit");}}>
        <KnowledgeFields values={values} change={setValues}/>
        {selection.proposed && selection.id === entry.id && <button type="button" className="outline-pill"
          onClick={() => setValues(selection.proposed)}>Подставить предложенный текст</button>}
        <div className="operator-actions"><button className="solid-pill" disabled={busy}>Сохранить изменения</button>
          <button type="button" className="outline-pill" onClick={() => setEditing(null)}>Отмена</button></div>
      </form> : <>
        <p>{entry.answer}</p><p><strong>Область применимости:</strong> {entry.scope}</p><KnowledgeSources entry={entry}/>
        {entry.can_edit && <div className="operator-actions">
          <button type="button" className="outline-pill" disabled={busy} onClick={() => {
            setEditing(entry.id); setValues(knowledgeValues(entry)); setError("");
          }}>Редактировать</button>
          <button type="button" className="text-button" disabled={busy} onClick={() => change(entry, "archive")}>Архивировать</button>
        </div>}
      </>}
    </article>)}
  </dialog>;
}

function scrollBehavior() {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth";
}

function useConversationScroll(lastId, pending, messageSelector) {
  const ref = useRef(null);
  const follow = useRef(true);
  const initialized = useRef(false);
  const scrollTarget = useRef(null);

  useEffect(() => {
    const pane = ref.current;
    if (!pane || (lastId == null && !pending) || !follow.current) return;
    const first = !initialized.current;
    initialized.current = true;
    const frame = requestAnimationFrame(() => {
      const newest = messageSelector && !pending && pane.querySelector(`${messageSelector}:last-of-type`);
      const top = newest && newest.offsetHeight > pane.clientHeight
        ? pane.scrollTop + newest.getBoundingClientRect().top - pane.getBoundingClientRect().top
        : pane.scrollHeight;
      const target = Math.max(0, Math.min(top, pane.scrollHeight - pane.clientHeight));
      scrollTarget.current = Math.abs(target - pane.scrollTop) > 1 ? target : null;
      pane.scrollTo({top: target, behavior: first ? "instant" : scrollBehavior()});
    });
    return () => cancelAnimationFrame(frame);
  }, [lastId, pending, messageSelector]);

  function trackScroll(event) {
    const {scrollHeight, scrollTop, clientHeight} = event.currentTarget;
    if (scrollTarget.current !== null) {
      if (Math.abs(scrollTop - scrollTarget.current) > 2) return;
      scrollTarget.current = null;
    }
    follow.current = scrollHeight - scrollTop - clientHeight < 48;
  }

  function takeScrollControl(event) {
    scrollTarget.current = null;
    trackScroll(event);
  }

  const handlers = {onScroll: trackScroll, onWheel: takeScrollControl, onPointerDown: takeScrollControl};
  return [ref, handlers, follow];
}

function Ticket({id, AnswerBlocks, changed, openPublic, openLibrary}) {
  const base = `/api/operator/handoffs/${id}`;
  const [data, detailError, reload] = usePoll(base);
  const [thread, threadError, reloadThread] = usePoll(`${base}/copilot`);
  const [error, setError] = useState("");
  const [copilotError, setCopilotError] = useState("");
  const [reply, setReply] = useState("");
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [asking, setAsking] = useState(false);
  const [pendingQuestion, setPendingQuestion] = useState(null);
  const replyInput = useRef(null);
  const lastPublic = data?.messages.at(-1)?.id;
  const lastPrivate = thread?.at(-1)?.id;
  const waitingForReply = !!pendingQuestion && !thread?.some(row =>
    row.author_role === "assistant" && row.id > pendingQuestion.after);
  const [publicScroll, trackPublic] = useConversationScroll(lastPublic);
  const [privateScroll, trackPrivate, followPrivate] =
    useConversationScroll(lastPrivate, waitingForReply, ".copilot-assistant");

  async function action(suffix, body = {}) {
    setSending(true); setError("");
    try {await api(base + suffix, body); reload(); changed(); return true;}
    catch (failure) {setError(failure.message); return false;}
    finally {setSending(false);}
  }
  async function ask() {
    followPrivate.current = true;
    setPendingQuestion({text: question, after: lastPrivate ?? 0});
    setAsking(true); setCopilotError("");
    try {await api(base + "/copilot", {message: question}); setQuestion(""); reloadThread();}
    catch (failure) {setPendingQuestion(null); setCopilotError(failure.message);}
    finally {setAsking(false);}
  }
  if (!data) return <p className="operator-empty" role="status">{detailError || "Загружаем обращение…"}</p>;
  const status = data.ticket.status;
  const active = status === "active";
  function insertDraft(text) {
    const next = reply.trim() && reply.trim() !== text.trim() ? `${reply.trimEnd()}\n\n${text}` : text;
    if (next.length > 4000) {
      setCopilotError("Черновик и текущий ответ вместе длиннее 4000 символов.");
      return;
    }
    setCopilotError("");
    setReply(next);
    openPublic();
    requestAnimationFrame(() => replyInput.current?.focus());
  }
  const insert = active ? insertDraft : null;
  return <>
    <section className="operator-section operator-public">
      <header><div><h2>Обращение #{id.slice(0, 8)}</h2>{!active && <p className="muted">{statusLabel[status]}</p>}</div>
        {active && data.ticket.accepted_at && <ActiveTimer acceptedAt={data.ticket.accepted_at}/>}
        {status === "waiting" && <button className="solid-pill" disabled={sending} onClick={async () => {if (await action("/accept")) changed("mine");}}>Принять обращение</button>}</header>
      <div className="operator-scroll" role="log" aria-label="Диалог с клиентом" ref={publicScroll} {...trackPublic}>
        {data.messages.map(row => <PublicText key={row.id} role={row.role} name={row.name} text={row.text}>
          {row.answer?.quote?.pdf_url && <a href={row.answer.quote.pdf_url}>Скачать КП · PDF</a>}
          {row.answer?.presentation?.blocks && <AnswerBlocks blocks={row.answer.presentation.blocks}
            products={(row.answer.products || []).map(product => ({...product, quote_eligible: false}))}
            selected={[]} onToggle={null} sessionId={null}/>}
        </PublicText>)}
      </div>
      <footer>
        {(error || detailError) && <p role="alert">{error || detailError}</p>}
        {active && <><Composer label="Ответ клиенту" value={reply} setValue={setReply} disabled={sending} inputRef={replyInput} showSendLabel
          onSend={async () => {if (await action("/messages", {message: reply, client_message_id: crypto.randomUUID()})) setReply("");}}/>
          <div className="operator-actions operator-ticket-actions" aria-label="Действия с обращением">
            <button type="button" className="outline-pill operator-action-button" disabled={sending} onClick={() => action("/transition/returned")}>
              <Solar name="sparkles"/>Вернуть ИИ
            </button>
            <button type="button" className="outline-pill operator-action-button operator-resolve" disabled={sending} onClick={() => action("/transition/resolved")}>
              <Solar name="check-circle"/>Закрыть обращение
            </button>
          </div></>}
      </footer>
    </section>
    <section className="operator-section operator-copilot">
      <header><div><h2><Solar name="sparkles"/> AI Copilot</h2><p className="muted">Приватный чат специалиста</p></div></header>
      <div className="operator-scroll" role="log" aria-label="Приватная переписка" ref={privateScroll} {...trackPrivate}>
        {!thread?.some(row => row.kind === "opening") && !threadError &&
          <p className="copilot-thinking" role="status"><Solar name="sparkles"/>Читаю обращение и готовлю первый совет…</p>}
        {thread?.map(row => <CopilotTurn key={row.id} row={row} insert={insert}/>)}
        {(status === "resolved" || status === "returned") && <TicketKnowledge base={`${base}/knowledge`} openLibrary={openLibrary}/>}
        {waitingForReply && <>
          {!thread?.some(row => row.author_role === "user" && row.id > pendingQuestion.after) &&
            <CopilotTurn row={{author_role: "user", content: pendingQuestion.text}}/>}
          <p className="copilot-thinking" role="status"><Solar name="sparkles"/>Готовлю ответ…</p>
        </>}
      </div>
      <footer>
        {(copilotError || threadError) && <p role="alert">{copilotError || threadError}</p>}
        {status !== "waiting" && <Composer label="Спросить Copilot" value={question} setValue={setQuestion} onSend={ask} disabled={asking || waitingForReply}/>}
      </footer>
    </section>
  </>;
}

export function Operator({logo, AnswerBlocks}) {
  const [user, setUser] = useState(undefined);
  const [filter, setFilter] = useState("waiting");
  const [library, setLibrary] = useState(null);
  const [search, setSearch] = useState("");
  const [searchFilter, setSearchFilter] = useState(null);
  const [id, setId] = useState(null);
  const [mobile, setMobile] = useState("queue");
  const [error, setError] = useState("");
  const query = search.trim();
  const queueFilter = query ? searchFilter || "search" : filter;
  const [queue, queueError, reload] = usePoll(user ? `/api/operator/queue?status=${queueFilter}&query=${encodeURIComponent(query)}` : null);
  useEffect(() => {api("/api/operator/me").then(setUser).catch(() => setUser(null));}, []);
  function updateSearch(value) {
    setSearch(value);
    setSearchFilter(null);
  }
  if (user === undefined) return <p className="operator-empty">Открываем рабочее место…</p>;
  if (!user) return <Login logo={logo} onLogin={setUser}/>;
  return <main className="operator-shell" data-mobile={mobile}>
    <header className="operator-top"><img src={logo} alt="Softline"/>
      <div><strong>{user.name.replace(/\s*(?:[·|–—-]\s*)?(?:Softline|Софтлайн)\s*$/iu, "").trim() || "Специалист"}</strong>
        <button type="button" className="operator-logout" aria-label="Выйти" title="Выйти" onClick={async () => {
        try {await api("/api/operator/logout", {}); setUser(null); setId(null);} catch (failure) {setError(failure.message);}
      }}><Solar name="logout"/></button></div></header>
    <nav className="operator-mobile" aria-label="Панели">{[["queue","Очередь"],["public","Диалог"],["copilot","Copilot"]].map(([key, label]) =>
      <button key={key} aria-pressed={key === mobile} onClick={() => setMobile(key)}>{label}</button>)}</nav>
    <div className="operator-grid">
      <aside className="operator-queue">
        <h2>Обращения</h2>
        <div className="operator-search" role="search" aria-label="Обращения">
          <Solar name="search"/>
          <input type="search" aria-label="Поиск обращений" placeholder="Найти обращение…" value={search}
            maxLength={100} onChange={e => updateSearch(e.target.value)}/>
        </div>
        <nav aria-label="Фильтр обращений">{tabs.map(({key, label, icon}) =>
          <button type="button" key={key} aria-pressed={queueFilter === key}
            onClick={() => {setFilter(key); setSearchFilter(current => current === key ? null : key);}}>
            <Solar name={icon}/><span>{label}</span>{queue?.counts && <small>{queue.counts[key]}</small>}
          </button>)}</nav>
        <div className="operator-scroll">
          {(queueError || error) && <p role="alert">{queueError || error}</p>}
          {queue?.items.map(item =>
            <button className="queue-item" key={item.id} aria-pressed={id === item.id} onClick={() => {setId(item.id); setMobile("public");}}>
              <small>#{item.id.slice(0, 8)} · {time(item.updated_at)}{query && ` · ${statusLabel[item.status]}`}</small>
              <strong>{item.title || item.last_message || statusLabel[item.status]}</strong><span>{item.reason_text}</span>
            </button>)}
          {queue?.items.length === 0 && <div className="operator-queue-empty"><span className="operator-empty-icon"><Solar name="inbox"/></span>
            <p role="status">{query ? "По запросу ничего не найдено" : "Обращений пока нет"}</p>
            {query && <button type="button" className="text-button" onClick={() => updateSearch("")}>Очистить поиск</button>}
          </div>}
        </div>
        <button type="button" className="outline-pill operator-library-link" onClick={() => setLibrary({})}><Solar name="book"/> База знаний</button>
      </aside>
      {id ? <Ticket key={id} id={id} changed={status => {if (status) {setFilter(status); setSearchFilter(status);} reload();}} AnswerBlocks={AnswerBlocks} openPublic={() => setMobile("public")} openLibrary={setLibrary}/>
        : <div className="operator-public operator-no-ticket">
          <span className="operator-empty-icon"><Solar name="dialog"/></span>
          <p>Выберите обращение из очереди</p>
        </div>}
    </div>
    {library && <KnowledgeLibrary selection={library} close={() => setLibrary(null)}/>}
  </main>;
}

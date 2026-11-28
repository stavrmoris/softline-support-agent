import React, {useEffect, useRef, useState} from "react";
import {useAuiState} from "@assistant-ui/react";

const anchorInset = 24;
const activeInset = 72;

export function MessageNavigation({viewport, transcript}) {
  const messages = useAuiState(state => state.thread.messages);
  const prompts = messages.filter(message => message.role === "user");
  const [position, setPosition] = useState({visible: false, active: 0});
  const [preview, setPreview] = useState(null);
  const markers = useRef(null);

  useEffect(() => {
    const scroller = viewport.current;
    const content = transcript.current;
    if (!scroller || !content) return;

    let frame = 0;
    function measure() {
      frame = 0;
      const visible = prompts.length > 1 && scroller.scrollHeight - scroller.clientHeight > 8;
      let active = 0;
      if (visible) {
        const edge = scroller.getBoundingClientRect().top + activeInset;
        for (const [index, element] of [...content.querySelectorAll("[data-history-prompt]")].entries()) {
          if (element.getBoundingClientRect().top > edge) break;
          active = index;
        }
        if (scroller.scrollHeight - scroller.clientHeight - scroller.scrollTop <= anchorInset) {
          active = prompts.length - 1;
        }
      }
      setPosition(previous => previous.visible === visible && previous.active === active
        ? previous : {visible, active});
    }
    function schedule() {
      if (!frame) frame = requestAnimationFrame(measure);
    }
    const observer = new ResizeObserver(schedule);
    observer.observe(scroller);
    observer.observe(content);
    scroller.addEventListener("scroll", schedule, {passive: true});
    schedule();

    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      scroller.removeEventListener("scroll", schedule);
    };
  }, [viewport, transcript, prompts.length]);

  useEffect(() => {
    const list = markers.current;
    const button = list?.children[position.active];
    if (!button) return;
    const top = button.offsetTop;
    const bottom = top + button.offsetHeight;
    if (top < list.scrollTop) list.scrollTop = top;
    if (bottom > list.scrollTop + list.clientHeight) list.scrollTop = bottom - list.clientHeight;
  }, [position.active, position.visible]);

  function goTo(index) {
    const scroller = viewport.current;
    const target = transcript.current.querySelectorAll("[data-history-prompt]")[index];
    if (!target) return;
    const top = scroller.scrollTop + target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - anchorInset;
    scroller.scrollTo({top, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth"});
  }

  function showPreview(event, index, label) {
    const button = event.currentTarget;
    const list = button.parentElement;
    setPreview({index, label, top: button.offsetTop - list.scrollTop + button.offsetHeight / 2});
  }

  function handleKeys(event) {
    if (event.key === "Escape") {
      setPreview(null);
      return;
    }
    const buttons = [...event.currentTarget.children];
    const index = buttons.indexOf(event.target);
    const next = {ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: buttons.length - 1}[event.key];
    if (next === undefined || index < 0) return;
    event.preventDefault();
    buttons[Math.min(buttons.length - 1, Math.max(0, next))].focus();
  }

  if (!position.visible || prompts.length < 2) return null;
  return <nav className="message-rail" aria-label="Навигация по диалогу">
    <div ref={markers} className="message-rail-list" onKeyDown={handleKeys} onScroll={() => setPreview(null)}>
      {prompts.map((message, index) => {
        const text = message.content.filter(part => part.type === "text").map(part => part.text).join(" ").trim();
        const label = text.length > 150 ? text.slice(0, 150).trimEnd() + "…" : text;
        return <button type="button" key={message.id} className="message-marker"
          aria-current={index === position.active ? "location" : undefined}
          aria-label={`Вопрос ${index + 1}${label ? `: ${label}` : ""}`}
          onClick={() => goTo(index)} onFocus={event => showPreview(event, index, label)}
          onBlur={() => setPreview(null)} onMouseEnter={event => showPreview(event, index, label)}
          onMouseLeave={event => {if (document.activeElement !== event.currentTarget) setPreview(null);}}>
          <span aria-hidden="true"/>
        </button>;
      })}
    </div>
    {preview && <div className="message-rail-preview" aria-hidden="true" style={{"--preview-top": `${preview.top}px`}}>
      <small>Вопрос {preview.index + 1}</small>
      {preview.label}
    </div>}
  </nav>;
}

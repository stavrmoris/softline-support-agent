import React from "react";
import sprite from "../assets/solar.svg?no-inline";

const SVG = "http://www.w3.org/2000/svg";
const iconHref = name => `${sprite}#${name}`;

export function Solar({name}) {
  return <svg className="solar-icon" aria-hidden="true" focusable="false" viewBox="0 0 24 24">
    <use href={iconHref(name)}/>
  </svg>;
}

export function appendSolar(parent, name) {
  const icon = document.createElementNS(SVG, "svg");
  icon.setAttribute("class", "solar-icon");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("focusable", "false");
  icon.setAttribute("viewBox", "0 0 24 24");
  const shape = document.createElementNS(SVG, "use");
  shape.setAttribute("href", iconHref(name));
  icon.append(shape);
  parent.append(icon);
}

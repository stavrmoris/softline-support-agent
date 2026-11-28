import React, {useState} from "react";
import {safeLink} from "./helpers";

export function ProductImage({src, name}) {
  const [failedSrc, setFailedSrc] = useState(null);
  const [loadedSrc, setLoadedSrc] = useState(null);
  const image = safeLink(src);
  return <div className="offer-image" aria-hidden="true">
    {(!image || image !== loadedSrc) && <span>{name.match(/[\p{L}\p{N}]/gu)?.slice(0, 2).join("")}</span>}
    {image && image !== failedSrc && <img src={image} alt="" loading="lazy" decoding="async"
      onLoad={() => setLoadedSrc(image)} onError={() => setFailedSrc(image)}/>}
  </div>;
}


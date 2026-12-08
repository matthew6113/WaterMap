import type { PaddingOptions } from 'maplibre-gl';

const NARROW = 760; // matches the small-screen breakpoint in styles.css

function topbarBottom(): number {
  return document.querySelector('.topbar')?.getBoundingClientRect().bottom ?? 70;
}

/** Room left for the map between the top bar and the panel (a right card, or a bottom sheet on phones). */
export function fitPadding(): PaddingOptions {
  const top = topbarBottom() + 24;
  if (window.innerWidth > NARROW) return { top: Math.max(100, top), bottom: 60, left: 60, right: 460 };
  const sheet = document.getElementById('panel')?.offsetHeight || window.innerHeight * 0.5;
  return { top, bottom: Math.min(sheet, window.innerHeight * 0.6) + 24, left: 30, right: 30 };
}

/** The national view: on phones, keep the country above the intro card while it is open. */
export function overviewPadding(): PaddingOptions {
  const top = topbarBottom() + 16;
  if (window.innerWidth > NARROW) return { top: Math.max(90, top), bottom: 40, left: 20, right: 20 };
  const intro = document.body.classList.contains('intro-dismissed') ? 0 : (document.querySelector('.intro')?.getBoundingClientRect().height ?? 0);
  return { top, bottom: Math.min(intro + 24, window.innerHeight * 0.6), left: 12, right: 12 };
}

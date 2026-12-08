import { CONFIDENCE_LABELS, SOURCE_COLORS, SOURCE_LABELS } from './config';
import { OUTLET_CLASSES } from './map/flow/riversData';

export function renderLegend(el: HTMLElement, mode: 'overview' | 'selection'): void {
  if (mode === 'overview') {
    el.innerHTML = `
      <p class="legend-title">Rivers glow by where they end up</p>
      <ul>${OUTLET_CLASSES.map((c) => `<li><i class="swatch line" style="--c:${c.color}"></i>${c.label}</li>`).join('')}</ul>
      <p class="legend-title">Dots: where utilities draw water</p>
      <ul>${(['river', 'reservoir', 'groundwater', 'purchased'] as const)
        .map((k) => `<li><i class="swatch" style="--c:${SOURCE_COLORS[k]}"></i>${SOURCE_LABELS[k]}</li>`)
        .join('')}</ul>`;
  } else {
    el.innerHTML = `
      <ul>
        <li><i class="swatch line solid"></i>Its own source</li>
        <li><i class="swatch line dashed"></i>Bought, or a rough location</li>
        <li><i class="swatch ring"></i>Uncertain location</li>
      </ul>
      <p class="legend-note">${Object.entries(CONFIDENCE_LABELS).map(([, v]) => v.label).join(' · ')}: how sure we are</p>`;
  }
}

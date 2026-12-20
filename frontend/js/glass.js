import { GlassElement } from "./vendor/liquid-glass/liquid-glass.es.js";

// Sui touch la rifrazione SVG sopra la mappa WebGL si ricalcola a ogni fotogramma
// mentre la mappa si muove e rallenta il telefono: lì resta solo la sfocatura.
if (window.matchMedia("(pointer: coarse)").matches) {
  GlassElement._svgFilterSupport = false;
  document.querySelectorAll("glass-element").forEach((el) => el.updateStyles());
}

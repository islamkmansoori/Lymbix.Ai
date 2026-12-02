// Pictures for the row and the board, drawn only where the surface has an `Svg` element (not the terminal).
// Presentation only: a mark, a few small line icons and one rounded bar. They hold no word, no figure and no rule:
// what an icon stands for, and the cells and shades of a bar, are the router's. Colours here are fixed values that
// read on a light and on a dark panel. No style, script, text, outside reference or animation is in any of them.

// The official mark, exactly as `assets/brand/lymbix-mark.svg` has it (a test and a Python check compare the two).
export const MARK =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="30.16 18.87 125.5 125.5" role="img" aria-label="Lymbix.ai mark"><defs><linearGradient id="lymbix" gradientUnits="userSpaceOnUse" x1="49.3" y1="17.2" x2="136.5" y2="146"><stop offset="0" stop-color="#686CE4"/><stop offset="1" stop-color="#5934E1"/></linearGradient></defs><path d="M48.23 83.83 L48.23 52.49 L92 25.32 L116.6 40.59 L116.6 59.1 L87.5 77.17 M92 25.32 L92 50 L70.1 63.6 L70.1 90.93 L90.77 103.76 L138.1 74.38 M90.77 103.76 L90.77 95.84 M52.48 86.19 L70.1 75.25 M134.78 50.75 L138.1 52.81 L138.1 109.3 L92 137.92 L87.17 134.92 L87.17 120.45 L117.65 101.53 M48.23 104.52 L48.23 107.9 L69.03 120.81" fill="none" stroke="url(#lymbix)" stroke-width="5.8" stroke-linecap="round" stroke-linejoin="round"/><g fill="url(#lymbix)"><circle cx="134.78" cy="50.75" r="5.2"/><circle cx="138.1" cy="78.82" r="6.2"/><circle cx="70.1" cy="75.25" r="4.1"/><circle cx="69.03" cy="120.81" r="6.15"/></g><circle cx="48.23" cy="88.83" r="4.35" fill="none" stroke="url(#lymbix)" stroke-width="4.7"/></svg>\n'

// The `Svg` element of a surface's table, or `undefined` where there is none: nothing here is drawn there, and
// everything else is drawn as it always was. The terminal draws no pictures, though the engine's table may list one.
export const svgOf = (table: object, surface: string) =>
  surface !== 'terminal' && 'Svg' in table ? (table as { Svg: SvgElement }).Svg : undefined
type SvgElement = (props: { source: string; alt: string; width?: number; height?: number }) => JSX.Element

const GREEN = '#0E9A75'
const GREY = '#8a8a8a'
// A line icon on a 16 by 16 grid: round caps and joins, a stroke of 1.6.
const line = (color: string, shapes: string) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="${color}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${shapes}</svg>`

const ICONS: Record<string, string> = {
  spark: line(GREEN, '<path d="M8 2 L9.6 6.4 L14 8 L9.6 9.6 L8 14 L6.4 9.6 L2 8 L6.4 6.4 Z"/>'),
  shield: line(GREEN, '<path d="M8 1.8 L13 3.6 V8 C13 11 10.8 13.2 8 14.2 C5.2 13.2 3 11 3 8 V3.6 Z"/><path d="M5.8 8 L7.4 9.6 L10.4 6.4"/>'),
  flask: line(GREEN, '<path d="M6.2 2 H9.8 M7 2 V6 L3.5 12.3 C3 13.3 3.6 14 4.6 14 H11.4 C12.4 14 13 13.3 12.5 12.3 L9 6 V2 M5 10 H11"/>'),
  lock: line(GREEN, '<rect x="3.5" y="7" width="9" height="6.5" rx="1.5"/><path d="M5.5 7 V5 A2.5 2.5 0 0 1 10.5 5 V7"/>'),
  figures: line(GREEN, '<path d="M3 13 V9 M8 13 V3.5 M13 13 V6.5"/>'),
  pause: line(GREY, '<path d="M6 3.5 V12.5 M10 3.5 V12.5"/>'),
  starting: line(GREEN, '<circle cx="8" cy="8" r="5.5"/><path d="M8 5 V8 L10 9.5"/>'),
  working: line(GREEN, '<path d="M8 2.5 A5.5 5.5 0 1 1 2.5 8"/><path d="M2.5 4.5 V8 H6"/>'),
  done: line(GREY, '<circle cx="8" cy="8" r="5.5"/><path d="M5.7 8.1 L7.3 9.7 L10.4 6.4"/>'),
  stopped: line(GREY, '<circle cx="8" cy="8" r="5.5"/><rect x="6" y="6" width="4" height="4" rx="0.8" fill="#8a8a8a" stroke="none"/>'),
}

// The icon of a name, as an SVG document; an empty string for a name this file does not know.
export const icon = (name: string): string => (Object.prototype.hasOwnProperty.call(ICONS, name) ? (ICONS[name] ?? '') : '')

// One rounded bar: the pieces side by side, each as wide as its share of all the cells, each in the color
// `colorOf` gives its shade. An empty string where there is nothing to draw.
export const bar = (
  pieces: readonly { cells: number; shade: number }[],
  colorOf: (shade: number) => string,
  width = 220,
  height = 10,
): string => {
  const total = pieces.reduce((sum, one) => sum + one.cells, 0)

  if (pieces.length === 0 || total <= 0) {
    return ''
  }

  let at = 0
  const rects = pieces
    .filter(one => one.cells > 0)
    .map(one => {
      const from = (at / total) * width

      at += one.cells

      const to = (at / total) * width

      // Coordinates of the drawing, rounded to a hundredth of a pixel; no figure a person reads is made here.
      return `<rect x="${Math.round(from * 100) / 100}" y="0" width="${Math.round((to - from) * 100) / 100}" height="${height}" fill="${colorOf(one.shade)}"/>`
    })
    .join('')

  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${width} ${height}" width="${width}" height="${height}"><clipPath id="r"><rect width="${width}" height="${height}" rx="${height / 2}"/></clipPath><g clip-path="url(#r)">${rects}</g></svg>`
}

// Generates the Africa's Future International Academy logo SVGs and renders PNGs with Edge.
// Usage: node make.js <assetsDir> <workDir>
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const [assets, work] = process.argv.slice(2);
const brand = path.join(assets, 'brand');
fs.mkdirSync(brand, { recursive: true });
fs.mkdirSync(work, { recursive: true });

const NAVY = '#17233A', GOLD = '#F2B33D', CREAM = '#F7F1E3', LINE = '#D9CDB4', GREEN = '#2E9E5B';

// Sun rays: 9 rays across the upper half, around the sun centre (512, 560).
function rays(color) {
  let out = '';
  for (let i = 0; i < 9; i++) {
    const a = Math.PI + (i * Math.PI) / 8; // 180..360 degrees
    const x1 = 512 + 205 * Math.cos(a), y1 = 560 + 205 * Math.sin(a);
    const x2 = 512 + 272 * Math.cos(a), y2 = 560 + 272 * Math.sin(a);
    out += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}"/>`;
  }
  return `<g stroke="${color}" stroke-width="30" stroke-linecap="round">${out}</g>`;
}

// The emblem, drawn on a 1024 grid, centred on (512, 512). mono = single colour.
function mark(mono) {
  const sun = mono || GOLD, page = mono || CREAM, ribbon = mono || GREEN;
  const pageLines = mono ? '' : `
    <g stroke="${LINE}" stroke-width="10" stroke-linecap="round" fill="none">
      <path d="M300 660 Q 400 650 470 672"/><path d="M300 705 Q 400 695 470 717"/>
      <path d="M724 660 Q 624 650 554 672"/><path d="M724 705 Q 624 695 554 717"/>
    </g>`;
  // In mono, the mask "cut" (defined by the caller) notches the book around the sun
  // so the two shapes stay apart when both are one colour.
  return `<g transform="translate(0,-60)">
    ${rays(sun)}
    <circle cx="512" cy="560" r="168" fill="${sun}"/>
    ${mono ? `<g mask="url(#cut)">` : '<g>'}
    <path fill="${ribbon}" d="M496 770 L528 770 L528 872 L512 856 L496 872 Z"/>
    <path fill="${page}" d="M512 640 Q 380 590 232 610 L232 770 Q 380 750 512 800 Z"/>
    <path fill="${page}" d="M512 640 Q 644 590 792 610 L792 770 Q 644 750 512 800 Z"/>
    ${pageLines}
    </g>
    ${mono ? '' : `<path d="M512 640 L512 800" stroke="${LINE}" stroke-width="8"/>`}
  </g>`;
}

const svg = (body, w = 1024, h = 1024) =>
  `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}">${body}</svg>\n`;
const scaled = (s, inner) =>
  `<g transform="translate(512 512) scale(${s}) translate(-512 -512)">${inner}</g>`;

const files = {
  // App icon: full-bleed navy square (iOS and stores round the corners themselves).
  'icon.svg': svg(`<rect width="1024" height="1024" fill="${NAVY}"/>${scaled(0.95, mark())}`),
  // Android adaptive icon: emblem inside the 66% safe circle, on a navy layer.
  'android-icon-foreground.svg': svg(scaled(0.9, mark())),
  'android-icon-background.svg': svg(`<rect width="1024" height="1024" fill="${NAVY}"/>`),
  // Android 13+ themed icon: one colour on transparent; the system tints it.
  'android-icon-monochrome.svg': svg(`<defs><mask id="cut"><rect width="1024" height="1024" fill="#fff"/>
      <circle cx="512" cy="560" r="190" fill="#000"/></mask></defs>
      ${scaled(0.9, mark('#FFFFFF'))}`),
  // Splash: emblem on transparent, shown on the navy splash background.
  'splash-icon.svg': svg(mark()),
  'favicon.svg': svg(`<rect width="1024" height="1024" rx="200" fill="${NAVY}"/>${scaled(1.05, mark())}`),
  // Full logo with the school name, for the portal, letters and documents (light backgrounds).
  'logo-full.svg': svg(`
    <rect x="0" y="0" width="600" height="600" rx="110" fill="${NAVY}"/>
    <g transform="scale(0.5859)">${scaled(1.0, mark())}</g>
    <g font-family="Georgia, 'Times New Roman', serif" fill="${NAVY}">
      <text x="684" y="270" font-size="104" font-weight="700" textLength="1080" lengthAdjust="spacingAndGlyphs">AFRICA’S FUTURE</text>
      <rect x="684" y="312" width="1080" height="8" fill="${GOLD}"/>
      <text x="684" y="420" font-size="62" textLength="1080" lengthAdjust="spacing">INTERNATIONAL ACADEMY</text>
    </g>`, 1800, 600),
  // Same, white text, for dark backgrounds.
  'logo-full-dark.svg': svg(`
    <rect width="1800" height="600" fill="${NAVY}"/>
    <g transform="scale(0.5859)">${scaled(1.0, mark())}</g>
    <g font-family="Georgia, 'Times New Roman', serif" fill="#FFFFFF">
      <text x="684" y="270" font-size="104" font-weight="700" textLength="1080" lengthAdjust="spacingAndGlyphs">AFRICA’S FUTURE</text>
      <rect x="684" y="312" width="1080" height="8" fill="${GOLD}"/>
      <text x="684" y="420" font-size="62" textLength="1080" lengthAdjust="spacing">INTERNATIONAL ACADEMY</text>
    </g>`, 1800, 600),
};

for (const [name, content] of Object.entries(files)) fs.writeFileSync(path.join(brand, name), content);

// Render each SVG to a PNG of the given size with headless Edge.
const edge = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe';
function render(name, w, h, out) {
  const html = path.join(work, name.replace('.svg', '.html'));
  fs.writeFileSync(html, `<!DOCTYPE html><html><body style="margin:0;background:transparent">
    <img src="${'file:///' + path.join(brand, name).replace(/\\/g, '/')}" style="display:block;width:${w}px;height:${h}px"></body></html>`);
  execFileSync(edge, ['--headless=new', '--disable-gpu', '--hide-scrollbars', '--default-background-color=00000000',
    `--window-size=${w},${h}`, `--screenshot=${out}`, 'file:///' + html.replace(/\\/g, '/')], { stdio: 'ignore' });
}

render('icon.svg', 1024, 1024, path.join(assets, 'icon.png'));
render('android-icon-foreground.svg', 1024, 1024, path.join(work, 'fg.png'));
render('android-icon-background.svg', 1024, 1024, path.join(work, 'bg.png'));
render('android-icon-monochrome.svg', 1024, 1024, path.join(work, 'mono.png'));
render('splash-icon.svg', 1024, 1024, path.join(assets, 'splash-icon.png'));
render('favicon.svg', 1024, 1024, path.join(work, 'favicon.png'));
render('logo-full.svg', 1800, 600, path.join(brand, 'logo-full.png'));
render('logo-full-dark.svg', 1800, 600, path.join(brand, 'logo-full-dark.png'));
console.log('rendered');

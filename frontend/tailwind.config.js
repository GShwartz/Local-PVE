const defaults = require('tailwindcss/colors');

/*
 * Theming (light / dark) is done in the palette, not with `dark:` variants.
 *
 * - `gray-*` and `bg-white` resolve to CSS variables defined in src/CSS/index.css
 *   (`--lp-gray-*`, `--lp-surface`). Each variable is a `light-dark()` pair, so the
 *   whole UI follows the root `color-scheme` (system, or the user's override).
 * - Colored tints (`*-50` … `*-300`, used for chips, banners and soft borders) turn
 *   into dark tints of the same hue in dark mode; in light mode 50/100 are warmed
 *   toward the off-white surface.
 * - Colored text (`text-*-500` … `text-*-900`) gets lighter in dark mode so it stays
 *   readable on dark surfaces. Solid fills (`bg-*-500` and up, with `text-white`) are
 *   unchanged, because they work on both.
 *
 * `<alpha-value>` keeps opacity modifiers (`bg-gray-50/50`, `ring-blue-500/30`) working.
 */

const withAlpha = (color) => `color-mix(in srgb, ${color} calc(<alpha-value> * 100%), transparent)`;
const cssVar = (name) => withAlpha(`var(${name})`);

const grayShades = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950];
const gray = Object.fromEntries(grayShades.map((s) => [s, cssVar(`--lp-gray-${s}`)]));

const HUES = [
  'red', 'orange', 'amber', 'yellow', 'lime', 'green', 'emerald', 'teal', 'cyan',
  'sky', 'blue', 'indigo', 'violet', 'purple', 'fuchsia', 'pink', 'rose',
];

// Dark tint = the hue's 500 shade mixed into the dark surface.
const DARK_SURFACE = '#2b2825'; // keep in sync with --lp-surface (dark) in index.css
const darkTint = (hue, pct) => `color-mix(in oklab, ${defaults[hue][500]} ${pct}%, ${DARK_SURFACE})`;
const TINT_MIX = { 50: 12, 100: 20, 200: 34, 300: 50 };

// Light mode: the palest tints (50/100) are mixed into the warm surface too, so
// chips and banners aren't near-white or cool against the off-white panels.
const LIGHT_SURFACE = '#f7f4ef'; // keep in sync with --lp-surface (light) in index.css
const lightTint = (hue, pct) => `color-mix(in oklab, ${defaults[hue][500]} ${pct}%, ${LIGHT_SURFACE})`;
const LIGHT_TINT_MIX = { 50: 10, 100: 18 };

// Text shade to use in dark mode for each light-mode text shade.
const TEXT_DARK = { 500: 400, 600: 400, 700: 300, 800: 200, 900: 100, 950: 50 };

const themedHue = (hue) => {
  const out = { ...defaults[hue] };
  for (const [shade, pct] of Object.entries(TINT_MIX)) {
    const light = LIGHT_TINT_MIX[shade] ? lightTint(hue, LIGHT_TINT_MIX[shade]) : defaults[hue][shade];
    out[shade] = withAlpha(`light-dark(${light}, ${darkTint(hue, pct)})`);
  }
  return out;
};

const themedTextHue = (hue) => {
  const out = { ...defaults[hue] };
  for (const [shade, darkShade] of Object.entries(TEXT_DARK)) {
    out[shade] = withAlpha(`light-dark(${defaults[hue][shade]}, ${defaults[hue][darkShade]})`);
  }
  return out;
};

const colors = {
  inherit: 'inherit',
  current: 'currentColor',
  transparent: 'transparent',
  black: '#000',
  white: '#fff',
  slate: defaults.slate,
  gray,
  zinc: defaults.zinc,
  neutral: defaults.neutral,
  stone: defaults.stone,
  ...Object.fromEntries(HUES.map((h) => [h, themedHue(h)])),
  // Theme-aware page/panel surface. `bg-white` maps here too (see backgroundColor).
  surface: cssVar('--lp-surface'),
  'surface-raised': cssVar('--lp-surface-raised'),
};

const textColor = {
  ...colors,
  ...Object.fromEntries(HUES.map((h) => [h, themedTextHue(h)])),
};

/*
 * Enter animations: `animate-in` plus modifiers (`fade-in`, `zoom-in-95`,
 * `slide-in-from-{top,bottom,left,right}-<spacing>`), the class names the
 * tailwindcss-animate plugin uses. That plugin was never installed, so these
 * classes did nothing; this is a small local version of the same thing.
 * The modifiers set non-inheriting custom properties, so a parent's modifier
 * doesn't leak into a nested `animate-in`.
 */
const plugin = require('tailwindcss/plugin');
const enterAnimations = plugin(({ addBase, addUtilities, matchUtilities, theme }) => {
  addBase({
    '@property --lp-enter-opacity': { syntax: '"<number>"', inherits: 'false', 'initial-value': '1' },
    '@property --lp-enter-scale': { syntax: '"<number>"', inherits: 'false', 'initial-value': '1' },
    '@property --lp-enter-x': { syntax: '"<length-percentage>"', inherits: 'false', 'initial-value': '0px' },
    '@property --lp-enter-y': { syntax: '"<length-percentage>"', inherits: 'false', 'initial-value': '0px' },
    '@keyframes lp-enter': {
      from: {
        opacity: 'var(--lp-enter-opacity)',
        transform: 'translate(var(--lp-enter-x), var(--lp-enter-y)) scale(var(--lp-enter-scale))',
      },
    },
  });
  addUtilities({
    '.animate-in': {
      animation: 'lp-enter 180ms cubic-bezier(0.2, 0, 0, 1)',
      '@media (prefers-reduced-motion: reduce)': { animation: 'none' },
    },
    '.fade-in': { '--lp-enter-opacity': '0' },
    '.zoom-in-95': { '--lp-enter-scale': '0.95' },
  });
  matchUtilities(
    {
      'slide-in-from-top': (v) => ({ '--lp-enter-y': `calc(${v} * -1)` }),
      'slide-in-from-bottom': (v) => ({ '--lp-enter-y': v }),
      'slide-in-from-left': (v) => ({ '--lp-enter-x': `calc(${v} * -1)` }),
      'slide-in-from-right': (v) => ({ '--lp-enter-x': v }),
    },
    { values: theme('spacing') },
  );
});

module.exports = {
  // `dark:` follows the same source of truth as the palette: the system preference,
  // unless <meta name="color-scheme"> pins light or dark (see src/theme.ts).
  darkMode: ['variant', [
    '@media (prefers-color-scheme: dark) { &:not(:where(:root:has(meta[name="color-scheme"][content="light"]) *)) }',
    '&:where(:root:has(meta[name="color-scheme"][content="dark"]) *)',
  ]],
  content: [
    './index.html',
    './App.tsx',
    './src/**/*.{js,ts,jsx,tsx}',
    './src/**/*.css',
  ],
  theme: {
    colors,
    textColor,
    extend: {
      backgroundColor: {
        // Cards, panels and modals use `bg-white`; make it the themed surface.
        white: cssVar('--lp-surface'),
      },
      gradientColorStops: {
        white: cssVar('--lp-surface'),
      },
      // Focus-ring gap matches the surface instead of a white halo.
      ringOffsetColor: {
        DEFAULT: 'var(--lp-surface)',
        white: 'var(--lp-surface)',
      },
      keyframes: {
        // Invalid-input pulse (e.g. a snapshot name that is already taken).
        flicker: {
          '0%, 100%': { opacity: '1' },
          '25%, 75%': { opacity: '0.45' },
          '50%': { opacity: '1' },
        },
      },
      animation: {
        flicker: 'flicker 0.5s ease-in-out 2',
      },
    },
  },
  plugins: [enterAnimations],
};

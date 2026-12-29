import type { Config } from 'tailwindcss';
import colors from 'tailwindcss/colors';
import plugin from 'tailwindcss/plugin';
import { COMPACT_QUERY, PHONE_QUERY } from './src/lib/phoneQuery';
import { ERROR_SCALE } from './src/styles/errorPalette';

export default {
  content: ['./src/**/*.{ts,tsx}'],
  darkMode: 'class',
  // `hover:` only where a pointer can hover: a tap would leave the hover's look behind.
  future: { hoverOnlyWhenSupported: true },
  theme: {
    // For `@media theme('phone')` in a stylesheet.
    phone: PHONE_QUERY,
    extend: {
      colors: {
        // Tailwind's own `gray` is blue-tinted and would read as a second grey beside the zinc
        // tokens.
        gray: colors.zinc,
        // Tailwind's red was nearly the brand's crimson, so `red` is a vermilion error scale.
        red: ERROR_SCALE,
        crimson: {
          DEFAULT: '#A51C30',
          dark: '#8B1729',
          light: '#F18B9B',
        },
        surface: {
          DEFAULT: 'rgb(var(--ui-surface) / <alpha-value>)',
          raised: 'rgb(var(--ui-surface-raised) / <alpha-value>)',
          muted: 'rgb(var(--ui-surface-muted) / <alpha-value>)',
          hover: 'rgb(var(--ui-surface-hover) / <alpha-value>)',
        },
        // The three text inks: primary, secondary, tertiary.
        foreground: 'rgb(var(--ui-foreground) / <alpha-value>)',
        secondary: 'rgb(var(--ui-ink-secondary) / <alpha-value>)',
        muted: 'rgb(var(--ui-muted) / <alpha-value>)',
        // The agent's reasoning: its text, its label under the pointer, and
        // the rule beside an open one.
        reasoning: {
          DEFAULT: 'rgb(var(--ui-reasoning) / <alpha-value>)',
          strong: 'rgb(var(--ui-reasoning-strong) / <alpha-value>)',
          rule: 'rgb(var(--ui-reasoning-rule) / <alpha-value>)',
        },
        border: {
          DEFAULT: 'rgb(var(--ui-border) / <alpha-value>)',
          strong: 'rgb(var(--ui-border-strong) / <alpha-value>)',
          // The frame of a field or a secondary button; `strong` is its hover state.
          control: 'rgb(var(--ui-border-control) / <alpha-value>)',
        },
        accent: {
          DEFAULT: 'rgb(var(--ui-accent) / <alpha-value>)',
          hover: 'rgb(var(--ui-accent-hover) / <alpha-value>)',
          subtle: 'rgb(var(--ui-accent-subtle) / <alpha-value>)',
          foreground: 'rgb(var(--ui-accent-foreground) / <alpha-value>)',
          fill: 'rgb(var(--ui-accent-fill) / <alpha-value>)',
          'fill-hover': 'rgb(var(--ui-accent-fill-hover) / <alpha-value>)',
          'fill-foreground': 'rgb(var(--ui-accent-fill-foreground) / <alpha-value>)',
        },
        focus: 'rgb(var(--ui-focus) / <alpha-value>)',
        status: {
          success: 'rgb(var(--ui-status-success) / <alpha-value>)',
          'success-mark': 'rgb(var(--ui-status-success-mark) / <alpha-value>)',
          'success-tint': 'rgb(var(--ui-status-success-tint) / <alpha-value>)',
          error: 'rgb(var(--ui-status-error) / <alpha-value>)',
          'error-mark': 'rgb(var(--ui-status-error-mark) / <alpha-value>)',
          'error-tint': 'rgb(var(--ui-status-error-tint) / <alpha-value>)',
          warning: 'rgb(var(--ui-status-warning) / <alpha-value>)',
          'warning-mark': 'rgb(var(--ui-status-warning-mark) / <alpha-value>)',
          'warning-line': 'rgb(var(--ui-status-warning-line) / <alpha-value>)',
          'warning-tint': 'rgb(var(--ui-status-warning-tint) / <alpha-value>)',
          info: 'rgb(var(--ui-status-info) / <alpha-value>)',
          'info-mark': 'rgb(var(--ui-status-info-mark) / <alpha-value>)',
          'info-tint': 'rgb(var(--ui-status-info-tint) / <alpha-value>)',
        },
      },
      fontFamily: {
        // `Inter Ext` comes first because `--font-inter` ends in a fallback that covers every
        // glyph. Its `unicode-range` shares none with the Latin file, so a Latin-only page never
        // fetches it.
        sans: [
          'Inter Ext',
          'var(--font-inter)',
          'Inter',
          'system-ui',
          '-apple-system',
          'Segoe UI',
          'Roboto',
          'sans-serif',
        ],
        // The signed-out page's titles. Chinese falls to the system's own sans.
        title: [
          'Zilla Slab',
          'Zilla Slab Fallback',
          'system-ui',
          '-apple-system',
          'Segoe UI',
          'sans-serif',
        ],
        serif: ['var(--font-serif, Georgia)', 'Cambria', 'Times New Roman', 'serif'],
      },
      // The edges of the screen and of what a touch keyboard leaves of it (styles/tokens.css).
      spacing: {
        'safe-t': 'var(--ui-safe-top)',
        'safe-r': 'var(--ui-safe-right)',
        'safe-b': 'var(--ui-safe-bottom)',
        'safe-l': 'var(--ui-safe-left)',
      },
      // `view` for a layer whose ground reaches the edge, `clear` for one that stays inside it.
      inset: {
        'view-t': 'var(--ui-view-top)',
        'view-b': 'var(--ui-view-bottom)',
        'clear-t': 'calc(var(--ui-view-top) + var(--ui-safe-top))',
        'clear-b': 'calc(var(--ui-view-bottom) + var(--ui-safe-bottom))',
      },
      borderRadius: {
        md: '0.5rem',
        lg: '0.625rem',
        xl: '0.875rem',
        '2xl': '1.125rem',
      },
      // Defined once per theme: a dark shadow disappears on a dark ground.
      boxShadow: {
        xs: 'var(--ui-shadow-xs)',
        subtle: 'var(--ui-shadow-xs)',
        sm: 'var(--ui-shadow-sm)',
        DEFAULT: 'var(--ui-shadow-sm)',
        md: 'var(--ui-shadow-md)',
        lg: 'var(--ui-shadow-lg)',
        xl: 'var(--ui-shadow-xl)',
        '2xl': 'var(--ui-shadow-xl)',
        card: 'var(--ui-shadow-card)',
      },
      // A `transition-*` utility with no duration is a hover or a press.
      // styles/motionTokens.test.ts refuses any other duration or easing.
      transitionDuration: {
        DEFAULT: 'var(--ui-duration-fast)',
        fast: 'var(--ui-duration-fast)',
        enter: 'var(--ui-duration-enter)',
        exit: 'var(--ui-duration-exit)',
        snappy: 'var(--ui-duration-snappy)',
        smooth: 'var(--ui-duration-smooth)',
        gentle: 'var(--ui-duration-gentle)',
      },
      // A transform takes a spring with the duration of the same name:
      // `duration-snappy ease-spring-snappy`.
      transitionTimingFunction: {
        DEFAULT: 'var(--ui-ease)',
        'spring-snappy': 'var(--ui-spring-snappy)',
        'spring-smooth': 'var(--ui-spring-smooth)',
        'spring-gentle': 'var(--ui-spring-gentle)',
      },
    },
  },
  plugins: [
    // After a control's own classes and before `sm:`, which a phone on its side has too.
    plugin(({ addVariant }) => {
      addVariant('compact', `@media ${COMPACT_QUERY}`);
      addVariant('phone', `@media ${PHONE_QUERY}`);
    }),
    // The width of a list's own column (components/features/admin/list/listFolds.ts): the sidebar
    // beside it can be open, closed or dragged. `list-narrow` is a window of some 1,180px with it.
    plugin(({ addVariant }) => {
      addVariant('list-narrow', '@container list (max-width: 53.99rem)');
      addVariant('list-phone', '@container list (max-width: 36.49rem)');
    }),
  ],
} satisfies Config;

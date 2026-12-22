import type { Config } from 'tailwindcss';
import colors from 'tailwindcss/colors';
import { ERROR_SCALE } from './src/styles/errorPalette';

export default {
  content: ['./src/**/*.{ts,tsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        // One neutral family. The semantic tokens below are zinc, and Tailwind's
        // own `gray` is blue-tinted, so every legacy `gray-*` utility read as a
        // second grey beside them. Mapping `gray` onto zinc makes them one
        // palette without touching the components that use either.
        gray: colors.zinc,
        // `red-*` marks an error, a destructive action or a deletion. Tailwind's
        // red was nearly the brand's crimson, so `red` is the error scale, a
        // vermilion, and the components that use it keep their classes.
        red: ERROR_SCALE,
        crimson: {
          DEFAULT: '#A51C30',
          dark: '#8B1729',
          light: '#F18B9B',
        },
        // Semantic colors follow the theme without per-component dark variants.
        surface: {
          DEFAULT: 'rgb(var(--ui-surface) / <alpha-value>)',
          raised: 'rgb(var(--ui-surface-raised) / <alpha-value>)',
          muted: 'rgb(var(--ui-surface-muted) / <alpha-value>)',
          hover: 'rgb(var(--ui-surface-hover) / <alpha-value>)',
        },
        // The three text inks (globals.css): `foreground` is the primary,
        // `secondary` the secondary and `muted` the tertiary.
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
          // The frame of a field or a secondary button: firmer than a divider,
          // lighter than `strong`, which is the hover state's.
          control: 'rgb(var(--ui-border-control) / <alpha-value>)',
        },
        accent: {
          DEFAULT: 'rgb(var(--ui-accent) / <alpha-value>)',
          hover: 'rgb(var(--ui-accent-hover) / <alpha-value>)',
          subtle: 'rgb(var(--ui-accent-subtle) / <alpha-value>)',
          foreground: 'rgb(var(--ui-accent-foreground) / <alpha-value>)',
        },
        focus: 'rgb(var(--ui-focus) / <alpha-value>)',
        status: {
          success: 'rgb(var(--ui-status-success) / <alpha-value>)',
          error: 'rgb(var(--ui-status-error) / <alpha-value>)',
          warning: 'rgb(var(--ui-status-warning) / <alpha-value>)',
          info: 'rgb(var(--ui-status-info) / <alpha-value>)',
        },
      },
      fontFamily: {
        // Inter ships with the app (`app/layout.tsx` sets `--font-inter`), so
        // the page reads the same whether or not the reader has it installed.
        // `Inter Ext` comes first: `--font-inter` is a list that ends in a
        // fallback covering every glyph, so anything after it is never
        // reached. Its `unicode-range` shares no glyph with the Latin file, so
        // a Latin-only page still never fetches it.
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
        serif: ['var(--font-serif, Georgia)', 'Cambria', 'Times New Roman', 'serif'],
      },
      borderRadius: {
        md: '0.5rem',
        lg: '0.625rem',
        xl: '0.875rem',
        '2xl': '1.125rem',
      },
      // Elevation is a theme token: a shadow drawn from a fixed dark colour
      // disappears on a dark ground and one drawn from the foreground glows
      // there, so each level is defined once per theme in globals.css.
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
      // Motion takes the tokens in globals.css. A `transition-*` utility with
      // no duration of its own is a hover or a press, on the one easing;
      // `duration-enter` and `duration-exit` time something arriving or
      // leaving. styles/motionTokens.test.ts refuses any other duration or
      // easing.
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
  plugins: [],
} satisfies Config;

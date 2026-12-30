import type { Config } from 'tailwindcss';
import plugin from 'tailwindcss/plugin';
import { COMPACT_QUERY, PHONE_QUERY } from './src/lib/phoneQuery';
import { READY } from './src/design/tokens/ready';
import { COLORS } from './src/design/tokens/tailwindColors';

export default {
  content: ['./src/**/*.{ts,tsx}'],
  darkMode: 'class',
  // `hover:` only where a pointer can hover: a tap would leave the hover's look behind.
  future: { hoverOnlyWhenSupported: true },
  theme: {
    // For `@media theme('phone')` in a stylesheet.
    phone: PHONE_QUERY,
    extend: {
      colors: COLORS,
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
      // The edges of the screen and of what a touch keyboard leaves of it (src/design/tokens/edges.css).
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
        queue: 'var(--ui-shadow-queue)',
        preview: 'var(--ui-shadow-preview)',
      },
      // A `transition-*` utility with no duration is a hover or a press.
      // design/tests/motionTokens.test.ts refuses any other duration or easing.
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
    plugin(({ addVariant }) => addVariant('ready', READY)),
    // After a control's own classes and before `sm:`, which a phone on its side has too.
    plugin(({ addVariant }) => {
      addVariant('compact', `@media ${COMPACT_QUERY}`);
      addVariant('phone', `@media ${PHONE_QUERY}`);
    }),
    // Windows too low for a sidebar's pages at their full height (`SectionSidebar`). A finger keeps
    // its larger rows.
    plugin(({ addVariant }) => {
      addVariant('low', '@media (max-height: 779px) and (pointer: fine)');
      addVariant('lower', '@media (max-height: 719px) and (pointer: fine)');
    }),
    // The width of a list's own column (components/features/admin/list/listFolds.ts): the sidebar
    // beside it can be open, closed or dragged. `list-narrow` is a window of some 1,180px with it.
    plugin(({ addVariant }) => {
      addVariant('list-narrow', '@container list (max-width: 53.99rem)');
      addVariant('list-phone', '@container list (max-width: 36.49rem)');
    }),
  ],
} satisfies Config;

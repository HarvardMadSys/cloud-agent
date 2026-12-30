import palettes from 'tailwindcss/colors';
import { ERROR_SCALE } from './errorPalette';

/** The colour names a class can use, such as `bg-status-info-tint`, and the token of each. */
export const COLORS = {
  // Tailwind's own `gray` is blue-tinted and would read as a second grey beside the zinc
  // tokens.
  gray: palettes.zinc,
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
  // A tile that stays light in the dark theme, under a logo or a picture made for white.
  tile: {
    DEFAULT: 'rgb(var(--ui-tile) / <alpha-value>)',
    ink: 'rgb(var(--ui-tile-ink) / <alpha-value>)',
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
  hue: {
    teal: 'rgb(var(--ui-hue-teal) / <alpha-value>)',
    'teal-tint': 'rgb(var(--ui-hue-teal-tint) / <alpha-value>)',
    plum: 'rgb(var(--ui-hue-plum) / <alpha-value>)',
    'plum-tint': 'rgb(var(--ui-hue-plum-tint) / <alpha-value>)',
    gold: 'rgb(var(--ui-hue-gold) / <alpha-value>)',
    'gold-tint': 'rgb(var(--ui-hue-gold-tint) / <alpha-value>)',
    rose: 'rgb(var(--ui-hue-rose) / <alpha-value>)',
    'rose-tint': 'rgb(var(--ui-hue-rose-tint) / <alpha-value>)',
    graphite: 'rgb(var(--ui-hue-graphite) / <alpha-value>)',
    'graphite-tint': 'rgb(var(--ui-hue-graphite-tint) / <alpha-value>)',
  },
  data: {
    turns: 'rgb(var(--ui-data-turns) / <alpha-value>)',
    cpu: 'rgb(var(--ui-data-cpu) / <alpha-value>)',
    memory: 'rgb(var(--ui-data-memory) / <alpha-value>)',
    cost: 'rgb(var(--ui-data-cost) / <alpha-value>)',
    'cost-shown': 'rgb(var(--ui-data-cost-shown) / <alpha-value>)',
    'cost-part': 'rgb(var(--ui-data-cost-part) / <alpha-value>)',
    lease: 'rgb(var(--ui-data-lease) / <alpha-value>)',
    'in-use': 'rgb(var(--ui-data-in-use) / <alpha-value>)',
    idle: 'rgb(var(--ui-data-idle) / <alpha-value>)',
  },
  ramp: {
    1: 'rgb(var(--ui-ramp-1) / <alpha-value>)',
    2: 'rgb(var(--ui-ramp-2) / <alpha-value>)',
    3: 'rgb(var(--ui-ramp-3) / <alpha-value>)',
    4: 'rgb(var(--ui-ramp-4) / <alpha-value>)',
    5: 'rgb(var(--ui-ramp-5) / <alpha-value>)',
    6: 'rgb(var(--ui-ramp-6) / <alpha-value>)',
    7: 'rgb(var(--ui-ramp-7) / <alpha-value>)',
  },
  context: {
    'system-prompt': 'rgb(var(--ui-context-system-prompt) / <alpha-value>)',
    'tool-schemas': 'rgb(var(--ui-context-tool-schemas) / <alpha-value>)',
    summary: 'rgb(var(--ui-context-summary) / <alpha-value>)',
    inject: 'rgb(var(--ui-context-inject) / <alpha-value>)',
    skill: 'rgb(var(--ui-context-skill) / <alpha-value>)',
    user: 'rgb(var(--ui-context-user) / <alpha-value>)',
    assistant: 'rgb(var(--ui-context-assistant) / <alpha-value>)',
    reasoning: 'rgb(var(--ui-context-reasoning) / <alpha-value>)',
    'tool-calls': 'rgb(var(--ui-context-tool-calls) / <alpha-value>)',
    'tool-results': 'rgb(var(--ui-context-tool-results) / <alpha-value>)',
    'mcp-tools': 'rgb(var(--ui-context-mcp-tools) / <alpha-value>)',
    instructions: 'rgb(var(--ui-context-instructions) / <alpha-value>)',
    agents: 'rgb(var(--ui-context-agents) / <alpha-value>)',
    'platform-context': 'rgb(var(--ui-context-platform-context) / <alpha-value>)',
    'turn-prompts': 'rgb(var(--ui-context-turn-prompts) / <alpha-value>)',
    messages: 'rgb(var(--ui-context-messages) / <alpha-value>)',
    other: 'rgb(var(--ui-context-other) / <alpha-value>)',
    folded: 'rgb(var(--ui-context-folded) / <alpha-value>)',
  },
};

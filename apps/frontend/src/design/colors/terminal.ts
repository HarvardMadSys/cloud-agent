import type { ITheme } from '@xterm/xterm';
import type { ResolvedTheme } from '@/lib/theme';

// xterm paints to a canvas from a JS palette, which `dark:` classes cannot reach. Theme changes
// swap the palette on the live terminal: a rebuild would drop the scrollback.
export const TERMINAL_THEMES: Record<ResolvedTheme, ITheme> = {
  light: {
    background: '#ffffff',
    foreground: '#202124',
    cursor: '#202124',
    cursorAccent: '#ffffff',
    selectionBackground: '#dbeafe',
    black: '#202124',
    red: '#b42318',
    green: '#34766f',
    yellow: '#9a6700',
    blue: '#0969da',
    magenta: '#8250df',
    cyan: '#267f99',
    white: '#f6f8fa',
    brightBlack: '#6e7781',
    brightRed: '#cf222e',
    brightGreen: '#1a7f37',
    brightYellow: '#bf8700',
    brightBlue: '#218bff',
    brightMagenta: '#a475f9',
    brightCyan: '#3192aa',
    brightWhite: '#ffffff',
  },
  dark: {
    // The pane's own `dark:bg-gray-900`.
    background: '#111827',
    foreground: '#e5e7eb',
    cursor: '#e5e7eb',
    cursorAccent: '#111827',
    selectionBackground: '#1e40af',
    black: '#484f58',
    red: '#ff7b72',
    green: '#3fb950',
    yellow: '#d29922',
    blue: '#58a6ff',
    magenta: '#bc8cff',
    cyan: '#39c5cf',
    white: '#b1bac4',
    brightBlack: '#6e7681',
    brightRed: '#ffa198',
    brightGreen: '#56d364',
    brightYellow: '#e3b341',
    brightBlue: '#79c0ff',
    brightMagenta: '#d2a8ff',
    brightCyan: '#56d4dd',
    brightWhite: '#f0f6fc',
  },
};

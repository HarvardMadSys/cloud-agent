import { vi } from 'vitest';

type Handler = (data: string) => void;

/** What panes did with the stand-in xterm since `resetXterm`. */
export const xterm = {
  instances: [] as Terminal[],
  fits: [] as FitAddon[],
  /** All output, in order. */
  written: '',
  /** Parse callbacks of writes xterm has not finished, while a test holds them. */
  heldWrites: null as Array<() => void> | null,
};

export function resetXterm() {
  Object.assign(xterm, { instances: [], fits: [], written: '', heldWrites: null });
}

/** Mocked in as `vi.mock('@xterm/xterm', () => import('@/test/xterm'))`, with addon-fit alike. */
export class Terminal {
  rows = 24;
  cols = 80;
  write = vi.fn((data: Uint8Array | string, callback?: () => void) => {
    xterm.written += typeof data === 'string' ? data : new TextDecoder().decode(data);
    if (callback && xterm.heldWrites) xterm.heldWrites.push(callback);
    else callback?.();
  });
  writeln = vi.fn((line: string) => {
    xterm.written += line;
  });
  reset = vi.fn();
  focus = vi.fn();
  dispose = vi.fn();
  emitData: Handler = () => {};
  emitBinary: Handler = () => {};

  constructor(public options: Record<string, unknown>) {
    xterm.instances.push(this);
  }

  loadAddon() {}
  open() {}
  onData(handler: Handler) {
    this.emitData = handler;
    return { dispose: vi.fn() };
  }
  onBinary(handler: Handler) {
    this.emitBinary = handler;
    return { dispose: vi.fn() };
  }
}

export class FitAddon {
  fit = vi.fn();
  constructor() {
    xterm.fits.push(this);
  }
}

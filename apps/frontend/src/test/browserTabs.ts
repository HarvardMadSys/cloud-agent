// Web Locks and BroadcastChannel as several tabs of one browser share them,
// for tests that open tabs as separate module instances in one test file.
//
// Each tab's requests go through its own `facade`, so a test can crash a tab:
// its locks are released and its queued requests dropped, as the browser does
// when a tab's process dies.

type LockCallback = (lock: Lock | null) => unknown;

interface Waiter {
  tab: string;
  callback: LockCallback;
  resolve: (value: unknown) => void;
  reject: (reason: unknown) => void;
  signal?: AbortSignal;
}

export class FakeLocks {
  private readonly held = new Map<string, Waiter>();
  private readonly queues = new Map<string, Waiter[]>();

  /** The lock manager one tab sees. */
  facade(tab: string): LockManager {
    return {
      request: ((name: string, ...args: [LockCallback] | [LockOptions, LockCallback]) => {
        const [options, callback] = args.length === 1 ? [{}, args[0]] : args;
        return this.request(tab, name, options, callback);
      }) as LockManager['request'],
      query: async () => ({ held: [], pending: [] }),
    };
  }

  /** The tab holding `name`, if any. */
  holder(name: string): string | undefined {
    return this.held.get(name)?.tab;
  }

  /** Release what `tab` holds and forget what it waits for, as a crash does. */
  crash(tab: string): void {
    for (const [name, queue] of this.queues)
      this.queues.set(
        name,
        queue.filter((waiter) => waiter.tab !== tab),
      );
    for (const [name, waiter] of [...this.held])
      if (waiter.tab === tab) {
        this.held.delete(name);
        this.grant(name);
      }
  }

  private request(
    tab: string,
    name: string,
    options: LockOptions,
    callback: LockCallback,
  ): Promise<unknown> {
    return new Promise((resolve, reject) => {
      const { signal } = options;
      if (signal?.aborted) {
        reject(new DOMException('The request was aborted.', 'AbortError'));
        return;
      }
      const waiter: Waiter = { tab, callback, resolve, reject, signal };
      signal?.addEventListener(
        'abort',
        () => {
          const queue = this.queues.get(name) ?? [];
          if (!queue.includes(waiter)) return;
          this.queues.set(
            name,
            queue.filter((queued) => queued !== waiter),
          );
          reject(new DOMException('The request was aborted.', 'AbortError'));
        },
        { once: true },
      );
      this.queues.set(name, [...(this.queues.get(name) ?? []), waiter]);
      this.grant(name);
    });
  }

  private grant(name: string): void {
    if (this.held.has(name)) return;
    const [next, ...rest] = this.queues.get(name) ?? [];
    if (!next) return;
    this.queues.set(name, rest);
    this.held.set(name, next);
    queueMicrotask(() => {
      let result: Promise<unknown>;
      try {
        result = Promise.resolve(next.callback({ name, mode: 'exclusive' } as Lock));
      } catch (cause) {
        result = Promise.reject(cause);
      }
      void result.then(next.resolve, next.reject).finally(() => {
        // A crashed tab's lock was already released and may be held again.
        if (this.held.get(name) !== next) return;
        this.held.delete(name);
        this.grant(name);
      });
    });
  }
}

/** BroadcastChannel: a message reaches every other open channel of its name. */
export class FakeBroadcastChannel extends EventTarget {
  private static readonly open = new Map<string, Set<FakeBroadcastChannel>>();
  onmessage: ((event: MessageEvent) => void) | null = null;
  private closed = false;

  constructor(readonly name: string) {
    super();
    const peers = FakeBroadcastChannel.open.get(name) ?? new Set();
    peers.add(this);
    FakeBroadcastChannel.open.set(name, peers);
  }

  /** How many channels of `name` are open, across every tab. */
  static count(name: string): number {
    return FakeBroadcastChannel.open.get(name)?.size ?? 0;
  }

  static names(): string[] {
    return [...FakeBroadcastChannel.open.keys()].filter((name) => FakeBroadcastChannel.count(name));
  }

  static reset(): void {
    FakeBroadcastChannel.open.clear();
  }

  postMessage(message: unknown): void {
    if (this.closed) throw new DOMException('The channel is closed.', 'InvalidStateError');
    const data = structuredClone(message);
    for (const peer of FakeBroadcastChannel.open.get(this.name) ?? []) {
      if (peer === this) continue;
      queueMicrotask(() => {
        if (peer.closed) return;
        const event = new MessageEvent('message', { data });
        peer.onmessage?.(event);
        peer.dispatchEvent(event);
      });
    }
  }

  close(): void {
    this.closed = true;
    FakeBroadcastChannel.open.get(this.name)?.delete(this);
  }
}

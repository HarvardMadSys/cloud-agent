import type { Place } from './weatherPlace';

const rounded = (degrees: number) => Math.round(degrees * 10) / 10;

/** How long the browser may look for the place once the reader has allowed it. */
export const FIND_MS = 15_000;
/** How long it may take with the reader's answer, which not every browser tells. */
export const ASK_MS = 60_000;

/** Why there is no place: nobody shared it, or the browser did not find it. */
export type NoPlace = 'refused' | 'notFound';

/** Calls `then` once the browser has the reader's permission, where it tells. */
async function whenAllowed(then: () => void) {
  try {
    const permission = await navigator.permissions.query({ name: 'geolocation' });
    if (permission.state === 'granted') then();
    else permission.onchange = () => permission.state === 'granted' && then();
  } catch {
    // A browser that does not tell.
  }
}

/**
 * Asks the browser, which asks the reader unless they have answered it before, and rejects with a
 * `NoPlace`. It listens until a place comes: right after the permission a browser may fail once or
 * twice first, and some never answer, not even with their own timeout. `signal` ends it.
 */
export function locate(onAllowed: () => void = () => {}, signal?: AbortSignal): Promise<Place> {
  return new Promise((resolve, reject) => {
    let over = false;
    let allowed = false;
    let watch: number | null = null;
    let timer = 0;
    const stop = () => {
      over = true;
      window.clearTimeout(timer);
      if (watch !== null) navigator.geolocation.clearWatch(watch);
    };
    const fail = (why: NoPlace) => {
      stop();
      reject(why);
    };
    const giveUpIn = (ms: number, why: NoPlace) => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => fail(why), ms);
    };
    const looks = () => {
      if (over || allowed) return;
      allowed = true;
      onAllowed();
      giveUpIn(FIND_MS, 'notFound');
    };
    giveUpIn(ASK_MS, 'refused');
    signal?.addEventListener('abort', () => !over && fail('refused'), { once: true });
    void whenAllowed(looks);
    watch = navigator.geolocation.watchPosition(
      ({ coords }) => {
        if (over) return;
        stop();
        resolve({
          latitude: rounded(coords.latitude),
          longitude: rounded(coords.longitude),
          at: Date.now(),
        });
      },
      ({ code }) => {
        if (over) return;
        if (code === 1) fail('refused');
        // It has the permission, and goes on looking.
        else looks();
      },
      { enableHighAccuracy: false, maximumAge: 60 * 60_000 },
    );
    // It may have answered before it said which watch this is.
    if (over) stop();
  });
}

// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest';

import type { KeptModelOffer } from '@/lib/api/modelConnections';

import {
  DISMISSED_KEPT_MODELS,
  newModels,
  offersShown,
  rememberSetAside,
  setAsideModels,
} from './newModels';

function offer(connection: string, models: string[], room = 10): KeptModelOffer {
  return { connection_id: connection, connection_name: connection, models, room };
}

beforeEach(() => localStorage.clear());

describe('newModels', () => {
  it('counts each offered model once, whichever connections offer it', () => {
    expect(newModels([offer('a', ['m1', 'm2']), offer('b', ['m2', 'm3'])], [])).toEqual([
      'm1',
      'm2',
      'm3',
    ]);
  });

  it('leaves out the models set aside in this browser', () => {
    expect(newModels([offer('a', ['m1', 'm2'])], ['m1'])).toEqual(['m2']);
  });
});

describe('offersShown', () => {
  it('lists each connection’s new models, and drops a connection left with none', () => {
    expect(offersShown([offer('a', ['m1']), offer('b', ['m2', 'm3'])], ['m1', 'm3'], [])).toEqual([
      offer('b', ['m2']),
    ]);
  });

  it('drops a model added from the list on its connection only, and counts it in that room', () => {
    const shown = offersShown(
      [offer('a', ['m1', 'm2'], 2), offer('b', ['m1', 'm3'], 5)],
      [],
      [{ connection: 'a', model: 'm1' }],
    );
    expect(shown).toEqual([offer('a', ['m2'], 1), offer('b', ['m1', 'm3'], 5)]);
  });

  it('stops counting an addition once the offer read again no longer lists it', () => {
    // Read again: m1 is on connection a now, and its room counts it.
    const shown = offersShown([offer('a', ['m2'], 1)], [], [{ connection: 'a', model: 'm1' }]);
    expect(shown).toEqual([offer('a', ['m2'], 1)]);
  });
});

describe('the models set aside', () => {
  it('are remembered in this browser, the newest 200 at most', () => {
    const many = Array.from({ length: 205 }, (_, index) => `m${index}`);
    rememberSetAside(many);
    expect(setAsideModels()).toEqual(many.slice(5));
  });

  it('read as none when what is stored is not a list of models', () => {
    localStorage.setItem(DISMISSED_KEPT_MODELS, '{"not":"a list"}');
    expect(setAsideModels()).toEqual([]);
    localStorage.setItem(DISMISSED_KEPT_MODELS, '[1, "m1", null]');
    expect(setAsideModels()).toEqual(['m1']);
    localStorage.setItem(DISMISSED_KEPT_MODELS, 'not json');
    expect(setAsideModels()).toEqual([]);
  });
});

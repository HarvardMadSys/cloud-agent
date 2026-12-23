import { describe, expect, it } from 'vitest';

import {
  connectionChanges,
  keyRequired,
  modelListSource,
  rebased,
  sameBaseUrl,
  type ConnectionFields,
} from './modelConnectionChanges';
import { modelConnection } from '@/test/modelConnections';

const saved = modelConnection({
  id: 'mconn_01234567890123456789012345678901',
  base_url: 'https://api.example.com/custom/v1',
  models: ['shared-model'],
  updated_at: '2026-10-27T00:00:00Z',
});

const editedTo = (base_url: string): ConnectionFields => ({
  name: saved.name,
  base_url,
  models: saved.models,
  key: '',
});

describe('a Base URL the server saves as the saved one', () => {
  // The server lowers the scheme and host and drops the default port and
  // trailing slashes (`clean_base_url`), and keeps the saved key for it.
  it('is no change: the saved key lists, and nothing is sent', () => {
    for (const typed of [
      'https://api.example.com/custom/v1',
      'https://api.example.com/custom/v1/',
      'https://API.Example.COM/custom/v1',
      'HTTPS://api.example.com/custom/v1',
      'https://api.example.com:443/custom/v1',
      'https://api.example.com:0443/custom/v1//',
    ]) {
      expect.soft(sameBaseUrl(typed, saved.base_url), typed).toBe(true);
      expect.soft(keyRequired(saved, editedTo(typed)), typed).toBe(false);
      expect.soft(connectionChanges(saved, editedTo(typed)), typed).toEqual({});
      expect.soft(modelListSource(saved, editedTo(typed)), typed).toEqual({
        request: { base_url: typed, connection_id: saved.id },
      });
    }
  });

  it('is not the case for another path or host, which needs the key typed in', () => {
    for (const typed of [
      'https://api.example.com/Custom/v1',
      'https://api.example.com/custom/v1/chat',
      'https://other.example.com/custom/v1',
      'https://api.example.com',
    ]) {
      expect.soft(sameBaseUrl(typed, saved.base_url), typed).toBe(false);
      expect.soft(keyRequired(saved, editedTo(typed)), typed).toBe(true);
      expect.soft(connectionChanges(saved, editedTo(typed)), typed).toEqual({ base_url: typed });
      expect.soft(modelListSource(saved, editedTo(typed)), typed).toEqual({ missing: 'newKey' });
    }
  });
});

describe('an edit on a newer version of its connection', () => {
  const from = modelConnection({ name: 'Name', models: ['a', 'b'], updated_at: 'first' });
  const untouched: ConnectionFields = {
    name: from.name,
    base_url: from.base_url,
    models: from.models,
    key: '',
  };
  const to = modelConnection({
    name: 'Their name',
    base_url: 'https://moved.example/v1',
    models: ['b', 'c'],
    updated_at: 'second',
  });
  const theirs = { name: to.name, base_url: to.base_url, models: to.models, key: '' };

  it('follows it in every field left alone, so nothing is sent for them', () => {
    expect(rebased(untouched, from, to)).toEqual(theirs);
    expect(connectionChanges(to, rebased(untouched, from, to))).toEqual({});
  });

  it('keeps what was typed, and what either side did to the models', () => {
    const typed = { ...untouched, name: 'Mine', models: ['a', 'd'] };
    expect(rebased(typed, from, to)).toEqual({ ...theirs, name: 'Mine', models: ['c', 'd'] });
    // Added on both sides, it is there once.
    expect(rebased({ ...untouched, models: ['a', 'b', 'c'] }, from, to).models).toEqual(['b', 'c']);
  });

  it('keeps a typed key only with the Base URL it was typed for', () => {
    expect(rebased({ ...untouched, key: 'k' }, from, to).key).toBe('');
    expect(rebased({ ...untouched, key: 'k' }, from, { ...to, base_url: from.base_url }).key).toBe(
      'k',
    );
    const mine = { ...untouched, base_url: 'https://mine.example/v1', key: 'k' };
    expect(rebased(mine, from, to)).toMatchObject({ base_url: mine.base_url, key: 'k' });
  });
});

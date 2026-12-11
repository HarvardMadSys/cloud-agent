import { describe, expect, it } from 'vitest';

import type { ModelConnection } from '@/lib/api/modelConnections';

import {
  connectionChanges,
  keyRequired,
  modelListSource,
  sameBaseUrl,
  type ConnectionFields,
} from './modelConnectionChanges';

/** A saved connection: its Base URL as the server saved it. */
const saved: ModelConnection = {
  id: 'mconn_01234567890123456789012345678901',
  name: 'My provider',
  base_url: 'https://api.example.com/custom/v1',
  models: ['shared-model'],
  enabled: true,
  has_api_key: true,
  runtimes: [],
  model_status: [],
  created_at: '2026-10-27T00:00:00Z',
  updated_at: '2026-10-27T00:00:00Z',
};

const editedTo = (base_url: string): ConnectionFields => ({
  name: saved.name,
  base_url,
  models: saved.models,
  key: '',
});

describe('a Base URL the server saves as the saved one', () => {
  // The server lowers the scheme and host and drops the default port and
  // trailing slashes (`clean_base_url`), and keeps the saved key for it.
  it.each([
    'https://api.example.com/custom/v1',
    'https://api.example.com/custom/v1/',
    'https://API.Example.COM/custom/v1',
    'HTTPS://api.example.com/custom/v1',
    'https://api.example.com:443/custom/v1',
    'https://api.example.com:0443/custom/v1//',
  ])('%s is no change: the saved key lists, and nothing is sent', (typed) => {
    expect(sameBaseUrl(typed, saved.base_url)).toBe(true);
    expect(keyRequired(saved, editedTo(typed))).toBe(false);
    expect(connectionChanges(saved, editedTo(typed))).toEqual({});
    expect(modelListSource(saved, editedTo(typed))).toEqual({
      request: { base_url: typed, connection_id: saved.id },
    });
  });

  // A path is the provider's to read, case and all; another host is another endpoint.
  it.each([
    'https://api.example.com/Custom/v1',
    'https://api.example.com/custom/v1/chat',
    'https://other.example.com/custom/v1',
    'https://api.example.com',
  ])('%s is a change that needs the key typed in', (typed) => {
    expect(sameBaseUrl(typed, saved.base_url)).toBe(false);
    expect(keyRequired(saved, editedTo(typed))).toBe(true);
    expect(connectionChanges(saved, editedTo(typed))).toEqual({ base_url: typed });
    expect(modelListSource(saved, editedTo(typed))).toEqual({ missing: 'newKey' });
  });
});

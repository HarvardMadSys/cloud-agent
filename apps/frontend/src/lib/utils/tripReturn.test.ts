import { describe, expect, it } from 'vitest';
import { departure, tripReturnOrigin } from './tripReturn';

const PAGE = { origin: 'https://alias.example', pathname: '/login', search: '?return_to=%2F' };

function startUrl(param: string, back: string): string {
  return `https://provider.example/authorize?client_id=cloud-agent&${param}=${encodeURIComponent(back)}&state=s`;
}

describe('a trip that comes back to another address', () => {
  it('starts again from this page at that address', () => {
    const url = startUrl('redirect_uri', 'https://app.example/sign-in/provider');
    expect(departure(url, PAGE)).toEqual({
      to: 'https://app.example/login?return_to=%2F',
      moved: true,
    });
  });

  it('reads the callback a model sign-in names', () => {
    const url = startUrl('callback_url', 'https://app.example/settings/models/connected?state=x');
    expect(tripReturnOrigin(url)).toBe('https://app.example');
    expect(departure(url, PAGE).moved).toBe(true);
  });
});

describe('a trip that comes back here', () => {
  it('leaves for the trip itself', () => {
    const url = startUrl('redirect_uri', 'https://alias.example/sign-in/provider');
    expect(departure(url, PAGE)).toEqual({ to: url, moved: false });
  });

  it('leaves for a start URL that names no return, or cannot be read', () => {
    expect(departure('https://github.com/apps/example/installations/new', PAGE).moved).toBe(false);
    expect(departure('not a url', PAGE)).toEqual({ to: 'not a url', moved: false });
    expect(departure(startUrl('redirect_uri', 'not a url'), PAGE).moved).toBe(false);
  });
});

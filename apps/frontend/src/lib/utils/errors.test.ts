import { describe, expect, it } from 'vitest';

import {
  APIError,
  ERROR_MESSAGES,
  failureText,
  getErrorMessage,
  httpStatusToErrorCode,
  ownWords,
} from './errors';

describe('getErrorMessage', () => {
  it('maps APIError codes to product copy', () => {
    expect(getErrorMessage(new APIError('RATE_LIMIT_EXCEEDED', 'raw backend message', 429))).toBe(
      ERROR_MESSAGES.RATE_LIMIT_EXCEEDED,
    );
  });

  it('falls back to the provided Error message', () => {
    expect(getErrorMessage(new Error('Backend unavailable'))).toBe('Backend unavailable');
  });

  it('returns a stable default for unknown thrown values', () => {
    expect(getErrorMessage({ unexpected: true })).toBe(ERROR_MESSAGES.UNKNOWN_ERROR);
  });

  it('returns the backend detail when APIError code is the default UNKNOWN_ERROR sentinel', () => {
    expect(
      getErrorMessage(new APIError('UNKNOWN_ERROR', 'subject and body_html are required', 422)),
    ).toBe('subject and body_html are required');
  });

  it('returns the curated UNKNOWN_ERROR copy when APIError has no message', () => {
    expect(getErrorMessage(new APIError('UNKNOWN_ERROR', '', 500))).toBe(
      ERROR_MESSAGES.UNKNOWN_ERROR,
    );
  });

  it('returns the backend message when a plain Error has UNKNOWN_ERROR code attached', () => {
    const err = new Error('boom from backend') as Error & { code?: string };
    err.code = 'UNKNOWN_ERROR';
    expect(getErrorMessage(err)).toBe('boom from backend');
  });

  it('falls back to the message for a code that is not its own entry, even `__proto__`', () => {
    // It used to return Object.prototype, which callers render as the message.
    expect(getErrorMessage(new APIError('__proto__', 'The server refused', 409))).toBe(
      'The server refused',
    );
  });
});

describe('ownWords', () => {
  it("is an error's message, the service's own words included", () => {
    expect(ownWords(new Error('Backend unavailable'))).toBe('Backend unavailable');
    expect(ownWords(new APIError('UNKNOWN_ERROR', 'repo is not connected', 400))).toBe(
      'repo is not connected',
    );
    expect(ownWords(new APIError('revision_conflict', 'Someone changed it first', 409))).toBe(
      'Someone changed it first',
    );
  });

  it('is nothing for a message that would show as nothing', () => {
    for (const blank of ['', ' ', '\n\t ']) {
      expect(ownWords(new APIError('UNKNOWN_ERROR', blank, 500))).toBeNull();
      expect(ownWords(new Error(blank))).toBeNull();
    }
    expect(ownWords('offline')).toBeNull();
    expect(ownWords(undefined)).toBeNull();
  });

  it('is nothing for the words the client wrote for a code it gave itself', () => {
    expect(ownWords(new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: ', 502))).toBeNull();
    expect(
      ownWords(new APIError('SERVER_ERROR', 'HTTP 500: Internal Server Error', 500)),
    ).toBeNull();
    expect(ownWords(new APIError('NETWORK_ERROR', 'Failed to fetch'))).toBeNull();
    // Read by own entry only, as getErrorMessage reads it.
    expect(ownWords(new APIError('__proto__', 'The server refused', 409))).toBe(
      'The server refused',
    );
  });
});

describe('failureText', () => {
  it("says an error's own words, and the fallback when it has none", () => {
    expect(failureText(new Error('Repository already exists'), 'Could not add it.')).toBe(
      'Repository already exists',
    );
    // Shown as sent, these said nothing, or only the client's English.
    for (const silent of [new APIError('UNKNOWN_ERROR', '', 500), new Error(' \n'), 'offline']) {
      expect(failureText(silent, 'Could not add it.')).toBe('Could not add it.');
    }
    // A request that got no answer says so: the reader can check the connection.
    expect(failureText(new APIError('NETWORK_ERROR', 'Failed to fetch'), 'Could not add it.')).toBe(
      ERROR_MESSAGES.NETWORK_ERROR,
    );
  });
});

describe('httpStatusToErrorCode', () => {
  it('maps gateway-timeout statuses to TIMEOUT_ERROR', () => {
    for (const status of [408, 504, 522, 524, 598]) {
      expect(httpStatusToErrorCode(status)).toBe('TIMEOUT_ERROR');
    }
  });

  it('maps bad-gateway / unavailable statuses to SERVICE_UNAVAILABLE', () => {
    for (const status of [502, 503, 521, 523]) {
      expect(httpStatusToErrorCode(status)).toBe('SERVICE_UNAVAILABLE');
    }
  });

  it('maps other 5xx statuses to SERVER_ERROR', () => {
    for (const status of [500, 520, 525]) {
      expect(httpStatusToErrorCode(status)).toBe('SERVER_ERROR');
    }
  });

  it('never returns NETWORK_ERROR (a response was received)', () => {
    for (const status of [400, 404, 413, 500, 502, 504]) {
      expect(httpStatusToErrorCode(status)).not.toBe('NETWORK_ERROR');
    }
  });

  it('falls back to UNKNOWN_ERROR for non-JSON 4xx pages', () => {
    expect(httpStatusToErrorCode(413)).toBe('UNKNOWN_ERROR');
  });

  it('maps 429 to RATE_LIMIT_EXCEEDED', () => {
    expect(httpStatusToErrorCode(429)).toBe('RATE_LIMIT_EXCEEDED');
  });
});

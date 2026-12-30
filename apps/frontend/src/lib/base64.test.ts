import { expect, it } from 'vitest';

import { fromBase64, toBase64 } from './base64';

it('gives back every byte, of a file of megabytes too', () => {
  const bytes = Uint8Array.from({ length: 1_000_001 }, (_, index) => index % 256);
  expect(toBase64(bytes.subarray(0, 4))).toBe('AAECAw==');
  expect(Buffer.from(fromBase64(toBase64(bytes))).equals(bytes)).toBe(true);
  expect(toBase64(new Uint8Array())).toBe('');
});

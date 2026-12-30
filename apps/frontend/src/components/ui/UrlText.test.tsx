// @vitest-environment jsdom
import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { EmailText, UrlText } from './UrlText';

afterEach(cleanup);

/** The rendered text with `|` where a line may break, and the text a reader copies. */
function shown(text: string) {
  const { container } = render(<UrlText>{text}</UrlText>);
  return {
    breaks: container.innerHTML.replaceAll('<wbr>', '|'),
    copied: container.textContent,
  };
}

describe('UrlText', () => {
  it('lets an address break after its slashes and dots, never inside its scheme', () => {
    const url = 'https://api.example.com/v1/models';
    expect(shown(url)).toEqual({ breaks: 'https://api.|example.|com/|v1/|models', copied: url });
  });

  it('breaks only the addresses in a sentence', () => {
    const text = 'With any prefix, such as https://agent.example.com/api. Not e.g. and/or.';
    expect(shown(text)).toEqual({
      breaks: 'With any prefix, such as https://agent.|example.|com/|api. Not e.g. and/or.',
      copied: text,
    });
  });

  it('keeps every character of an address, repeated separators included', () => {
    for (const text of ['', 'No address.', 'http://', 'https://a..b//c/?q=1.2#x', 'https:///x'])
      expect(shown(text).copied).toBe(text);
  });
});

describe('EmailText', () => {
  it('lets an address break after its @ and its dots, and keeps every character', () => {
    for (const [text, breaks] of [
      ['ada.marsh@example.edu', 'ada.|marsh@|example.|edu'],
      ['no address', 'no address'],
      ['', ''],
    ]) {
      const { container } = render(<EmailText>{text}</EmailText>);
      expect(container.innerHTML.replaceAll('<wbr>', '|')).toBe(breaks);
      expect(container.textContent).toBe(text);
    }
  });
});

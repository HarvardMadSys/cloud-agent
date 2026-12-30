import { describe, expect, it } from 'vitest';
import { withStarter } from './suggestionStarter';

describe('withStarter', () => {
  it('starts an empty draft, and puts the words on a line of their own after one', () => {
    expect(withStarter('', 'Verify with: ')).toBe('Verify with: ');
    expect(withStarter(' \n', 'Verify with: ')).toBe('Verify with: ');
    expect(withStarter('Fix the login  \n\n', 'Verify with: ')).toBe(
      'Fix the login\nVerify with: ',
    );
  });

  it('adds nothing to a draft that already ends with the words', () => {
    expect(withStarter('Fix it\nVerify with: ', 'Verify with: ')).toBe('Fix it\nVerify with: ');
    expect(withStarter('Fix it\nVerify with:', 'Verify with: ')).toBe('Fix it\nVerify with:');
    expect(withStarter('Verify with: npm test', 'Verify with: ')).toBe(
      'Verify with: npm test\nVerify with: ',
    );
  });

  it('puts a whole task in the place of another one, and never of the reader’s own words', () => {
    const instead = ['Make a game.', 'Draw a chart.'];
    const chart = { text: 'Draw a chart.', instead };
    expect(withStarter('', chart)).toBe('Draw a chart.');
    expect(withStarter('Make a game.\n', chart)).toBe('Draw a chart.');
    expect(withStarter('Make a game. With sound.', chart)).toBe(
      'Make a game. With sound.\nDraw a chart.',
    );
    expect(withStarter('My words\nDraw a chart.', chart)).toBe('My words\nDraw a chart.');
  });
});

// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';

import { drawsTooMuch } from './svgReferences';

const svg = (content: string) =>
  `<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="9" height="9">${content}</svg>`;

/** Levels that each hold ten of what refers to the level before. */
function nested(
  count: number,
  level: (id: string, content: string) => string,
  reference: (id: string) => string,
): string {
  const levels = Array.from({ length: count }, (_, index) =>
    level(`a${index + 1}`, reference(`a${index}`).repeat(10)),
  );
  return level('a0', '<rect width="1" height="1"/>') + levels.join('');
}

const group = (id: string, content: string) => `<g id="${id}">${content}</g>`;
const used = (id: string) => `<use href="#${id}"/>`;
const line = (points: number, attribute: string) =>
  `<path d="M0 0${'L1 1'.repeat(points)}" ${attribute}/>`;
const marker = (id: string, content: string) => `<marker id="${id}">${content}</marker>`;
const image = (address: string) => `<image href="${address}"/>`;

const FOUR_LEVELS = svg(nested(4, group, used));
const ENCODED = `data:image/svg+xml,${encodeURIComponent(FOUR_LEVELS)}`;

const TOO_MUCH: Record<string, string> = {
  'uses inside uses': nested(5, group, used),
  'names with a space, a bracket and a comma': nested(
    5,
    (id, content) => group(`${id} (1, 2)`, content),
    (id) => used(`${id} (1, 2) `),
  ),
  'names with a letter that an address encodes': nested(
    5,
    (id, content) => group(`${id}é`, content),
    (id) => used(`${id}%C3%A9`),
  ),
  'patterns inside patterns': nested(
    5,
    (id, content) => `<pattern id="${id}">${content}</pattern>`,
    (id) => `<rect style="fill: url('#${id}')"/>`,
  ),
  'masks inside masks, with letters written as codes': nested(
    5,
    (id, content) => `<mask id="${id}">${content}</mask>`,
    (id) => `<rect mask="&#117;rl(#${id.replace('a', '%61')})"/>`,
  ),
  'groups that all use one another': Array.from({ length: 9 }, (_, own) =>
    group(`a${own}`, Array.from({ length: 9 }, (_, other) => used(`a${other}`)).join('')),
  ).join(''),
  'a chain of references deeper than the stack': Array.from({ length: 6000 }, (_, index) =>
    group(`a${index}`, used(`a${index + 1}`)),
  ).join(''),
  'patterns inside patterns, that links are filled with': nested(
    5,
    (id, content) => `<pattern id="${id}">${content}</pattern>`,
    (id) => `<a href="#${id}" fill="url(#${id})"><rect/></a>`,
  ),
  'markers at both ends of lines in markers': nested(
    4,
    marker,
    (id) => `<line style="marker: url(#${id})"/>`,
  ),
  'markers at every point of lines in markers': [
    marker('a', '<rect/>'),
    marker('b', line(100, 'marker-mid="url(#a)"')),
    line(100, 'id="c"'),
    `<g marker-mid="url(#b)">${used('c')}</g>`,
  ].join(''),
  'a pattern for each shape in a group': [
    `<pattern id="a (1)">${'<path/>'.repeat(300)}</pattern>`,
    `<g style='fill: url("#a (1)")'>${'<path/>'.repeat(300)}</g>`,
  ].join(''),
  'a long text used often': `<text id="a">${'a'.repeat(3000)}</text>${used('a').repeat(60)}`,
  'a long list used often': `<text id="a" x="${'1 '.repeat(50_000)}"/>${used('a').repeat(120)}`,
  'embedded drawings': image(ENCODED).repeat(2),
  'embedded drawings in a style': `<rect style="mask-image: url('${ENCODED}')"/>`.repeat(2),
  'embedded drawings in Base64': image(`data:image/svg+xml;base64,${btoa(FOUR_LEVELS)}`).repeat(2),
};

const DRAWN: Record<string, string> = {
  'a page of a PDF, which uses a path for each letter':
    group('a', line(1200, '')) + used('a').repeat(3000),
  'a picture used eleven times':
    group('a', image('data:image/png;base64,'.padEnd(1_000_000, 'A'))) + used('a').repeat(11),
  'a style sheet in a group used eleven times':
    group('a', `<style>${'a'.repeat(20_000)}</style>`) + used('a').repeat(11),
  'one gradient for the shapes in a group': [
    `<linearGradient id="a">${'<stop/>'.repeat(300)}</linearGradient>`,
    `<g fill="url(#a)">${'<path/>'.repeat(300)}</g>`,
  ].join(''),
  'a shape filled and outlined with one pattern': [
    `<pattern id="a">${'<path/>'.repeat(300)}</pattern>`,
    '<path fill="url(#a)" stroke="url(#a)"/>',
  ].join(''),
  'long lines with arrows at their ends':
    marker('a', line(3, '')) + line(500, 'marker-end="url(#a)"').repeat(200),
  'a large group used nine times, whose name is a color too':
    group('add', '<g/>'.repeat(5400)) +
    '<use href="#add" color="#add" style="fill: #add; stroke: url(#none)"/>'.repeat(9),
  'a link and an animation inside what they name': group('a', '<a href="#a"/><set href="#a"/>'),
  'chapters whose links lead to each other': [
    group('one', '<a href="#two"><text>Next</text></a>'),
    group('two', '<a xlink:href="#one"><text>Back</text></a>'),
  ].join(''),
  'a large group that many links lead to':
    group('a', '<g/>'.repeat(300)) + '<a href="#a"><rect/></a>'.repeat(300),
  'links that lead to embedded drawings': `<a href="${ENCODED}"/>`.repeat(2),
  'names with a bare percent sign': `<g id="100%" fill="url(#a%b)"/>${used('100%')}`,
  'a long text that nothing refers to': `<g id="a"/>${used('a')}<text>${'a'.repeat(200_000)}</text>`,
  'an embedded drawing with a bare percent sign': image(
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='100%'/%3E",
  ),
};

describe('the references in an SVG', () => {
  it.each(Object.entries(TOO_MUCH))('draw too much: %s', (_name, content) => {
    expect(drawsTooMuch(svg(content))).toBe(true);
  });

  it.each(Object.entries(DRAWN))('do not draw too much: %s', (_name, content) => {
    expect(drawsTooMuch(svg(content))).toBe(false);
  });

  it('are counted with one reading of a drawing that is embedded often', () => {
    const parse = vi.spyOn(DOMParser.prototype, 'parseFromString');
    drawsTooMuch(svg(image('data:image/svg+xml,%3Csvg/%3E').repeat(9)));
    expect(parse).toHaveBeenCalledTimes(2);
    parse.mockRestore();
  });
});

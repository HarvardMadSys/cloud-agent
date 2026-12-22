import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { DOCUMENT_PATH, OUTPUT_PATH, render, renderApiTypes } from './generate-api-types.mjs';

describe('generated API types', () => {
  it('match the committed OpenAPI document', () => {
    const document = JSON.parse(readFileSync(DOCUMENT_PATH, 'utf8'));
    const committed = readFileSync(OUTPUT_PATH, 'utf8');
    // On failure: run `npm run generate:api-types` in apps/frontend and commit the result.
    expect(committed === renderApiTypes(document)).toBe(true);
  });

  it('renders nullable, optional and nested shapes', () => {
    const schema = {
      type: 'object',
      required: ['id', 'tags'],
      properties: {
        id: { type: 'string' },
        tags: { type: 'array', items: { anyOf: [{ type: 'string' }, { type: 'null' }] } },
        'kind-name': { enum: ['a', "b'c"] },
        parent: { anyOf: [{ $ref: '#/components/schemas/Node' }, { type: 'null' }] },
        counts: {
          type: 'object',
          propertyNames: { enum: ['x', 'y'] },
          additionalProperties: { type: 'integer' },
        },
      },
      additionalProperties: false,
    };
    expect(render(schema)).toBe(
      [
        '{',
        '  id: string;',
        '  tags: (string | null)[];',
        "  'kind-name'?: 'a' | 'b\\'c';",
        "  parent?: ApiSchemas['Node'] | null;",
        "  counts?: Partial<Record<'x' | 'y', number>>;",
        '}',
      ].join('\n'),
    );
  });

  it('groups a union that is an array element', () => {
    expect(
      render({
        type: 'array',
        items: {
          anyOf: [{ type: 'object', properties: { a: { type: 'string' } } }, { type: 'null' }],
        },
      }),
    ).toBe('({\n  a?: string;\n} | null)[]');
  });
});

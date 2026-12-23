// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ModelIdsField } from './ModelIdsField';

afterEach(cleanup);

function show() {
  const onModels = vi.fn();
  render(
    <ModelIdsField
      models={[]}
      draft="glm-5.4"
      max={5}
      results={{}}
      invalid={false}
      disabled={false}
      suggest={{ suggestions: null, missing: null, onLoad: vi.fn() }}
      onModels={onModels}
      onDraft={vi.fn()}
    />,
  );
  return { field: screen.getByRole('textbox'), onModels };
}

it('keeps a typed model on Enter, without saving the form', () => {
  const { field, onModels } = show();
  expect(fireEvent.keyDown(field, { key: 'Enter' })).toBe(false);
  expect(onModels).toHaveBeenCalledExactlyOnceWith(['glm-5.4']);
});

it.each([{ isComposing: true }, { keyCode: 229 }])(
  'leaves an Enter that commits an input method’s word alone (%o)',
  (composing) => {
    const { field, onModels } = show();
    expect(fireEvent.keyDown(field, { key: 'Enter', ...composing })).toBe(true);
    expect(onModels).not.toHaveBeenCalled();
  },
);

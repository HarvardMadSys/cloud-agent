// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { AppliedFilter, FilterChip } from './FilterChip';

afterEach(cleanup);

describe('FilterChip', () => {
  it('is a button that says whether it applies, with its name and count apart', () => {
    const onClick = vi.fn();
    const { rerender } = render(
      <FilterChip
        pressed={false}
        count="1,204"
        title="Rows read"
        data-step="read"
        onClick={onClick}
      >
        Read
      </FilterChip>,
    );
    const chip = screen.getByRole('button', { name: 'Read 1,204' });
    expect(chip).toHaveAttribute('type', 'button');
    expect(chip).toHaveAttribute('title', 'Rows read');
    expect(chip).toHaveAttribute('data-step', 'read');
    expect(chip).toHaveAttribute('aria-pressed', 'false');
    fireEvent.click(chip);
    expect(onClick).toHaveBeenCalledOnce();
    rerender(
      <FilterChip pressed onClick={onClick}>
        Read
      </FilterChip>,
    );
    expect(screen.getByRole('button', { name: 'Read' })).toHaveAttribute('aria-pressed', 'true');
  });

  it('has a hairline only while pressed, drawn inside so that nothing moves', () => {
    const { rerender } = render(<FilterChip pressed={false}>Read</FilterChip>);
    const chip = screen.getByRole('button');
    expect(chip).not.toHaveClass('ring-1');
    rerender(<FilterChip pressed>Read</FilterChip>);
    expect(chip).toHaveClass('ring-1', 'ring-inset', 'ring-border');
    expect(chip.className).not.toMatch(/(?:^|\s)border(?:\s|-)/);
  });

  it('has a fill only while pressed, so one just turned off does not look on under the pointer', () => {
    const { rerender } = render(<FilterChip pressed>Read</FilterChip>);
    const chip = screen.getByRole('button');
    expect(chip.className).toMatch(/\bbg-/);
    rerender(<FilterChip pressed={false}>Read</FilterChip>);
    expect(chip.className).not.toMatch(/\bbg-/);
  });

  it('counts nothing as 0, and draws no count without one', () => {
    const { container, rerender } = render(
      <FilterChip pressed={false} count={0}>
        Images
      </FilterChip>,
    );
    expect(container).toHaveTextContent(/^Images 0$/);
    rerender(<FilterChip pressed={false}>Images</FilterChip>);
    expect(container.textContent).toBe('Images');
  });

  it('keeps its width when pressed: its words have one weight', () => {
    const weight = () => screen.getByRole('button').className.match(/\bfont-\w+/g);
    const { rerender } = render(<FilterChip pressed={false}>Read</FilterChip>);
    const before = weight();
    rerender(<FilterChip pressed>Read</FilterChip>);
    expect(weight()).toEqual(before);
  });
});

describe('AppliedFilter', () => {
  it('names what is filtered, gives the value in full on hover, and is removed by its button', () => {
    const onRemove = vi.fn();
    const button = createRef<HTMLButtonElement>();
    render(
      <AppliedFilter
        ref={button}
        label="Model"
        title="a-model-with-a-long-name"
        removeLabel="Remove the model filter"
        onRemove={onRemove}
      >
        a-model
      </AppliedFilter>,
    );
    expect(screen.getByText('Model')).toBeInTheDocument();
    expect(screen.getByTitle('a-model-with-a-long-name')).toHaveTextContent('a-model');
    const remove = screen.getByRole('button', { name: 'Remove the model filter' });
    expect(button.current).toBe(remove);
    fireEvent.click(remove);
    expect(onRemove).toHaveBeenCalledOnce();
  });
});

// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { StrictMode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { REFUSALS, sayYesTwice } from '@/test/dialogs';
import { useConfirm } from './useConfirm';

afterEach(cleanup);

const answered = vi.fn();
let ask: ReturnType<typeof useConfirm>['confirm'];

function Page() {
  const { confirm, confirmation } = useConfirm({ cancelLabel: 'Cancel', lang: 'en' });
  ask = confirm;
  return (
    <>
      <button
        onClick={() =>
          void confirm({ title: 'Remove server', confirmLabel: 'Remove', children: 'Sure?' }).then(
            answered,
          )
        }
      >
        Open
      </button>
      {confirmation}
    </>
  );
}

/** Opens the question on a page rendered as `next dev` renders it, where effects run twice. */
function open() {
  answered.mockClear();
  const page = render(
    <StrictMode>
      <Page />
    </StrictMode>,
  );
  const opener = screen.getByRole('button', { name: 'Open' });
  opener.focus();
  fireEvent.click(opener);
  expect(screen.getByRole('dialog', { name: 'Remove server' })).toHaveAttribute('lang', 'en');
  return { page, opener };
}

describe('a question before an action', () => {
  it('answers yes once', async () => {
    const { opener } = open();
    await act(async () => sayYesTwice());
    expect(answered.mock.calls).toEqual([[true]]);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(opener).toHaveFocus();
  });

  it.each(REFUSALS)('takes %s for a no', async (_name, refuse) => {
    const { opener } = open();
    await act(async () => refuse());
    expect(answered.mock.calls).toEqual([[false]]);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(opener).toHaveFocus();
  });

  it('is a no once the page is left, and for a second question', async () => {
    const { page } = open();
    await expect(ask({ title: 'Other', confirmLabel: 'Yes', children: '' })).resolves.toBe(false);
    expect(screen.queryByRole('dialog', { name: 'Other' })).toBeNull();
    expect(answered).not.toHaveBeenCalled();
    page.unmount();
    await act(async () => {});
    expect(answered.mock.calls).toEqual([[false]]);
  });
});

describe('the source', () => {
  it('asks with the app’s own confirmations, never the browser’s', () => {
    const source = join(__dirname, '../..');
    const files = readdirSync(source, { recursive: true, encoding: 'utf8' }).filter(
      (name) => /\.tsx?$/.test(name) && !name.includes('.test.'),
    );
    const using = (pattern: RegExp) =>
      files.filter((name) => pattern.test(readFileSync(join(source, name), 'utf8')));
    expect(files.length).toBeGreaterThan(100);
    expect(using(/\b(window|globalThis)\.(confirm|alert|prompt)\(/)).toEqual([]);
    expect(using(/role="alertdialog"/)).toEqual(['components/ui/ConfirmInline.tsx']);
  });
});

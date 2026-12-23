// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { ReadNotice } from './ReadNotice';

afterEach(cleanup);

const LOST = 'Connection lost.';

describe('the notice of a failed read', () => {
  it('is not there while nothing failed', () => {
    const { container } = render(<ReadNotice error={null} stale onRetry={vi.fn()} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('says why, and reads again on Retry', () => {
    const retry = vi.fn();
    render(<ReadNotice error={LOST} what="turns" onRetry={retry} />);
    expect(screen.getByRole('alert')).toHaveTextContent(/^Connection lost\.Retry$/);
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(retry).toHaveBeenCalledTimes(1);
  });

  it('says what on the page is from before', () => {
    const { rerender } = render(<ReadNotice error={LOST} stale what="turns" />);
    expect(screen.getByRole('alert')).toHaveTextContent(
      /^Connection lost\. The turns below are from the previous read\.$/,
    );
    rerender(<ReadNotice error={LOST} stale />);
    expect(screen.getByRole('alert')).toHaveTextContent(
      /^Connection lost\. What follows is from the previous read\.$/,
    );
  });

  it('ends a reason that has no full stop before it goes on', () => {
    const { rerender } = render(<ReadNotice error="Try again in a moment" stale what="turns" />);
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Try again in a moment. The turns below are from the previous read.',
    );
    rerender(<ReadNotice error="Try again in a moment" what="turns" />);
    expect(screen.getByRole('alert')).toHaveTextContent(/^Try again in a moment$/);
  });

  it('is in the language of the page: English, or the administrator’s', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    onTestFinished(() => localStorage.clear());
    const page = (translated: boolean) => (
      <LocaleProvider>
        <ReadNotice error={LOST} stale translated={translated} onRetry={vi.fn()} />
      </LocaleProvider>
    );
    const { rerender } = render(page(false));
    expect(screen.getByRole('alert')).toHaveTextContent(/previous read\.Retry$/);
    rerender(page(true));
    expect(screen.getByRole('alert')).toHaveTextContent('以下内容来自上一次读取。重试');
  });
});

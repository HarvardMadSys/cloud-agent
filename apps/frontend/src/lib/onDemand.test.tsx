// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { useEffect } from 'react';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { renderToString } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { onceIdle, onDemand, useLoadWhen } from './onDemand';

const idle = vi.hoisted(() => ({ tasks: [] as (() => void)[] }));
vi.mock('./whenIdle', () => ({
  whenIdle: (task: () => void) => {
    idle.tasks.push(task);
    return () => idle.tasks.splice(idle.tasks.indexOf(task), 1);
  },
}));

afterEach(cleanup);

const mounted = vi.fn();
function Dialog({ title }: { title: string }) {
  useEffect(() => {
    mounted();
  }, []);
  return <p>{title}</p>;
}

function deferred() {
  let resolve!: () => void;
  let reject!: (cause: Error) => void;
  const importer = vi.fn(
    () =>
      new Promise<typeof Dialog>((done, fail) => {
        resolve = () => done(Dialog);
        reject = fail;
      }),
  );
  const OnDemand = onDemand<{ title: string }>(importer, ({ title }, { failed, retry }) => (
    <div>
      <p>
        {failed ? 'No' : 'Loading'} {title}
      </p>
      {retry ? <button onClick={retry}>Retry</button> : null}
    </div>
  ));
  return {
    OnDemand,
    importer,
    arrive: () => act(async () => resolve()),
    fail: () => act(async () => reject(new Error('offline'))),
  };
}

describe('onDemand', () => {
  it('renders at once when its code was loaded ahead', async () => {
    const { OnDemand, importer, arrive } = deferred();
    const loading = OnDemand.load();
    await arrive();
    await loading;
    render(<OnDemand title="Environment" />);
    expect(screen.getByText('Environment')).toBeInTheDocument();
    expect(importer).toHaveBeenCalledTimes(1);
  });

  it('renders at once, and downloads nothing, when a page has brought its code', async () => {
    const { OnDemand, importer } = deferred();
    OnDemand.provide(Dialog);
    render(<OnDemand title="Environment" />);
    expect(screen.getByText('Environment')).toBeInTheDocument();
    await OnDemand.load();
    expect(importer).not.toHaveBeenCalled();
  });

  it('is in the server’s HTML when a page has brought its code', () => {
    const { OnDemand } = deferred();
    OnDemand.provide(Dialog);
    expect(renderToString(<OnDemand title="Environment" />)).toBe('<p>Environment</p>');
  });

  it('shows what is already open once a page brings its code, whatever its own download does', async () => {
    const { OnDemand, fail } = deferred();
    render(<OnDemand title="Environment" />);
    expect(screen.getByText('Loading Environment')).toBeInTheDocument();
    act(() => OnDemand.provide(Dialog));
    expect(screen.getByText('Environment')).toBeInTheDocument();
    await fail();
    expect(screen.getByText('Environment')).toBeInTheDocument();
  });

  it('waits for the code when opened before it, and opens at once from then on', async () => {
    const { OnDemand, importer, arrive } = deferred();
    const first = render(<OnDemand title="Environment" />);
    expect(screen.getByText('Loading Environment')).toBeInTheDocument();
    await arrive();
    expect(screen.getByText('Environment')).toBeInTheDocument();
    first.unmount();
    render(<OnDemand title="Another" />);
    expect(screen.getByText('Another')).toBeInTheDocument();
    expect(importer).toHaveBeenCalledTimes(1);
  });

  it('keeps what is open when another load finishes', async () => {
    mounted.mockClear();
    const { OnDemand, arrive } = deferred();
    const view = render(<OnDemand title="Environment" />);
    await arrive();
    await OnDemand.load();
    view.rerender(<OnDemand title="Another" />);
    expect(screen.getByText('Another')).toBeInTheDocument();
    expect(mounted).toHaveBeenCalledTimes(1);
  });

  it('says that a download failed in its own place, and keeps focus on Retry until it is in', async () => {
    const { OnDemand, importer, arrive, fail } = deferred();
    render(
      <>
        <textarea defaultValue="A draft" />
        <OnDemand title="Environment" />
      </>,
    );
    await fail();
    expect(screen.getByText('No Environment')).toBeInTheDocument();
    expect(screen.getByRole('textbox')).toHaveValue('A draft');

    const retry = screen.getByRole('button', { name: 'Retry' });
    retry.focus();
    fireEvent.click(retry);
    expect(screen.getByText('Loading Environment')).toBeInTheDocument();
    await fail();
    expect(screen.getByText('No Environment')).toBeInTheDocument();
    expect(retry).toHaveFocus();

    fireEvent.click(retry);
    expect(importer).toHaveBeenCalledTimes(3);
    await arrive();
    expect(screen.getByText('Environment')).toBeInTheDocument();
  });
});

describe('useLoadWhen', () => {
  it('loads once the part can be opened, and again on opening after a failure', async () => {
    const { OnDemand, importer, arrive, fail } = deferred();
    function Opener({ reachable, open }: { reachable: boolean; open: boolean }) {
      useLoadWhen(reachable, OnDemand);
      return open ? <OnDemand title="Environment" /> : null;
    }
    const view = render(<Opener reachable={false} open={false} />);
    expect(importer).not.toHaveBeenCalled();
    view.rerender(<Opener reachable open={false} />);
    expect(importer).toHaveBeenCalledTimes(1);
    await fail();
    view.rerender(<Opener reachable open />);
    expect(importer).toHaveBeenCalledTimes(2);
    await arrive();
    expect(screen.getByText('Environment')).toBeInTheDocument();
  });
});

describe('onceIdle', () => {
  const Notice = () => <p>Notice</p>;
  const pageIsIdle = () => act(async () => idle.tasks.splice(0).forEach((task) => task()));

  it('downloads nothing until the page is idle, then mounts the part', async () => {
    const importer = vi.fn(async () => Notice);
    const Part = onceIdle(importer);
    render(<Part />);
    expect(importer).not.toHaveBeenCalled();
    await pageIsIdle();
    expect(screen.getByText('Notice')).toBeInTheDocument();
  });

  it.each([
    ['the network is back', () => window.dispatchEvent(new Event('online'))],
    ['the page is hidden or shown', () => document.dispatchEvent(new Event('visibilitychange'))],
  ])('asks again after a failed download once %s', async (_, happens) => {
    const importer = vi.fn(async () => Notice).mockRejectedValueOnce(new Error('offline'));
    const Part = onceIdle(importer);
    render(<Part />);
    await pageIsIdle();
    expect(importer).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Notice')).not.toBeInTheDocument();
    await act(async () => happens());
    expect(screen.getByText('Notice')).toBeInTheDocument();
    await act(async () => happens());
    expect(importer).toHaveBeenCalledTimes(2);
  });

  it('asks again after a minute, for a page that stays in view', async () => {
    vi.useFakeTimers();
    try {
      const importer = vi.fn(async () => Notice).mockRejectedValueOnce(new Error('offline'));
      const Part = onceIdle(importer);
      const { rerender } = render(<Part />);
      await pageIsIdle();
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      // The page around it is drawn again, which starts no new minute.
      rerender(<Part />);
      await act(() => vi.advanceTimersByTimeAsync(29_000));
      expect(importer).toHaveBeenCalledTimes(1);
      await act(() => vi.advanceTimersByTimeAsync(1_000));
      expect(screen.getByText('Notice')).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });
});

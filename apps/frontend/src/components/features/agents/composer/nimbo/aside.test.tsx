// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { aside } from './aside';

afterEach(cleanup);

it('draws what it was given in place of a part that cannot come, and asks again next time', async () => {
  const Part = () => <p>part</p>;
  const load = vi.fn<() => Promise<typeof Part>>().mockRejectedValueOnce(new Error('offline'));
  load.mockResolvedValue(Part);
  const Aside = aside(load, () => <p>without</p>);
  const { unmount } = render(<Aside />);
  await waitFor(() => expect(load).toHaveBeenCalledOnce());
  expect(screen.getByText('without')).toBeInTheDocument();
  unmount();
  render(<Aside />);
  expect(await screen.findByText('part')).toBeInTheDocument();
});

it('draws nothing in its place unless told what', async () => {
  const load = vi.fn().mockRejectedValue(new Error('offline'));
  const Aside = aside(load);
  const { container } = render(<Aside />);
  await waitFor(() => expect(load).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
});

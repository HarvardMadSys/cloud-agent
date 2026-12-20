// @vitest-environment jsdom

import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { toDiffFileDetails } from '../adapt/diff';
import { RecordedDiffPanel } from './RecordedDiffPanel';

afterEach(cleanup);

it('draws a recorded file from its hunks and says what its headers said', () => {
  const [file] = toDiffFileDetails(
    [
      'diff --git a/run.sh b/run.sh',
      'old mode 100644',
      'new mode 100755',
      'index 111..222',
      '--- a/run.sh',
      '+++ b/run.sh',
      '@@ -1 +1 @@',
      '-echo hi',
      '+echo hello',
    ].join('\n'),
  );
  render(<RecordedDiffPanel selection={{ jobId: 'turn-1', file }} turnNo={1} onClose={() => {}} />);

  const panel = screen.getByRole('region', { name: 'Recorded changes · Turn 1' });
  expect(Array.from(panel.querySelectorAll('code > span'), (row) => row.textContent)).toEqual([
    '@@ -1 +1 @@',
    '-echo hi',
    '+echo hello',
  ]);
  expect(screen.getByText('Mode 100644 → 100755')).toBeInTheDocument();
  expect(panel).not.toHaveTextContent(/old mode|new mode|--- a\/|\+\+\+ b\//);
});

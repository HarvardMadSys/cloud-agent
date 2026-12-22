'use client';
// The four ways an administrator takes an account's access away, side by side.
// Each cell says what the code does (`domain/accounts.py` and
// `application/owner_termination.py`): withdrawing access keeps sign-in;
// suspending and closing revoke every session, and closing also takes the
// account off every browser; all three clear administration, turn an approval
// into a revocation, stop the account's work and keep its data. Erasing (only
// of a closed account, once its work has stopped and its sandboxes are
// deleted) removes its identity and Agent data for good.
import { useT } from '@/components/providers/LocaleProvider';
import type { TranslationKey } from '@/lib/i18n/translate';

const COLUMNS: TranslationKey[] = [
  'adminAccounts.compare.withdraw',
  'adminAccounts.compare.suspend',
  'adminAccounts.compare.close',
  'adminAccounts.compare.erase',
];

/**
 * Each row: its label, then its cells in the order above. A cell the first
 * three actions share spans their three columns, so the table says once what
 * they have in common and fits a narrow panel.
 */
const ROWS: [TranslationKey, (TranslationKey | [TranslationKey, number])[]][] = [
  [
    'adminAccounts.compare.signIn',
    [
      'adminAccounts.compare.signIn.withdraw',
      'adminAccounts.compare.signIn.suspend',
      'adminAccounts.compare.signIn.close',
      'adminAccounts.compare.signIn.erase',
    ],
  ],
  [
    'adminAccounts.compare.access',
    [['adminAccounts.compare.access.ended', 3], 'adminAccounts.compare.access.erase'],
  ],
  [
    'adminAccounts.compare.work',
    [['adminAccounts.compare.work.ended', 3], 'adminAccounts.compare.work.erase'],
  ],
  [
    'adminAccounts.compare.data',
    [['adminAccounts.compare.data.kept', 3], 'adminAccounts.compare.data.erase'],
  ],
  [
    'adminAccounts.compare.undo',
    [
      'adminAccounts.compare.undo.withdraw',
      'adminAccounts.compare.undo.suspend',
      'adminAccounts.compare.undo.close',
      'adminAccounts.compare.undo.erase',
    ],
  ],
];

const CELL = 'border-t border-border px-1.5 py-1.5 align-top';

/** A disclosure under the action menu that opens the comparison. */
export function ActionComparison() {
  const t = useT();
  return (
    <details className="group text-sm">
      <summary className="ui-focus-ring cursor-pointer rounded text-xs font-medium text-secondary hover:text-foreground">
        {t('adminAccounts.compare.show')}
      </summary>
      <div className="mt-2 overflow-x-auto rounded-lg border border-border">
        <table className="w-full text-left text-xs">
          <caption className="sr-only">{t('adminAccounts.compare.caption')}</caption>
          <thead className="bg-surface-muted text-secondary">
            <tr>
              <th scope="col" className="px-1.5 py-1.5 font-medium">
                {t('adminAccounts.compare.row')}
              </th>
              {COLUMNS.map((column) => (
                <th key={column} scope="col" className="px-1.5 py-1.5 font-medium">
                  {t(column)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {ROWS.map(([label, cells]) => (
              <tr key={label}>
                <th scope="row" className={`${CELL} font-medium text-secondary`}>
                  {t(label)}
                </th>
                {cells.map((cell) => {
                  const [key, span] = typeof cell === 'string' ? [cell, 1] : cell;
                  return (
                    <td key={key} colSpan={span} className={CELL}>
                      {t(key)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

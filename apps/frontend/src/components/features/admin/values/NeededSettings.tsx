import { ErrorText } from '@/components/ui/ErrorText';

import type { Needed } from './besides';
import type { SettingField } from './types';

/** What a change needs from settings that are not in the review, each with the way to it. */
export function NeededSettings({
  id,
  needs,
  onGo,
  className = '',
}: {
  id?: string;
  needs: Needed[];
  onGo?: (field: SettingField) => void;
  className?: string;
}) {
  return (
    <div id={id} role="alert" className={`min-w-0 break-words ${className}`}>
      {needs.map(({ id: named, field, message }) => (
        <ErrorText key={named}>
          {field && onGo ? (
            <>
              <button
                type="button"
                onClick={() => onGo(field)}
                className="ui-focus-ring rounded-sm font-medium underline underline-offset-2 [@media(pointer:coarse)]:relative [@media(pointer:coarse)]:after:absolute [@media(pointer:coarse)]:after:-inset-x-2 [@media(pointer:coarse)]:after:-inset-y-1"
              >
                {field.label}
              </button>
              {/* Many messages begin with the name. */}
              {message.startsWith(`${field.label}:`)
                ? message.slice(field.label.length)
                : `: ${message}`}
            </>
          ) : (
            message
          )}
        </ErrorText>
      ))}
    </div>
  );
}

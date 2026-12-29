import { About } from '@/components/ui/About';
import { CopyButton } from '@/components/ui/CopyButton';
import { Fact, Facts } from '@/components/ui/Facts';
import { UrlText } from '@/components/ui/UrlText';

import { LearnMore } from '../LearnMore';
import type { Saved, SettingField } from './types';
import { allowedInWords, isChange, valueInWords } from './words';

const ACTION = 'ui-button ui-button-ghost px-2.5 text-xs';

interface SettingInfoProps {
  field: SettingField;
  saved: Saved;
  /** Its address in the console, for a link to give to somebody. */
  link?: string;
  onReset: () => void;
  /** Opens every value it had. */
  onHistory?: () => void;
  className?: string;
}

/** What is seldom done with a setting, under its notes. */
function InfoActions({
  field,
  saved,
  link,
  onReset,
  onHistory,
  close,
}: SettingInfoProps & { close: () => void }) {
  const secret = field.kind === 'secret';
  const act = (action: () => void) => () => {
    close();
    action();
  };
  const reset = secret
    ? 'Remove'
    : saved.everyServer === undefined
      ? 'Use default'
      : 'Use the value for every server';
  return (
    <>
      {onHistory ? (
        <button type="button" onClick={act(onHistory)} className={ACTION}>
          History
        </button>
      ) : null}
      {canReset(field, saved) ? (
        <button
          type="button"
          onClick={act(onReset)}
          className={`${ACTION} ${secret ? '!text-status-error' : ''}`}
        >
          {reset}
        </button>
      ) : null}
      {link ? (
        <CopyButton
          text={link}
          label="Copy link"
          copiedLabel="Copied"
          className={`${ACTION} ml-auto`}
        />
      ) : null}
    </>
  );
}

const canReset = (field: SettingField, saved: Saved) =>
  field.readOnly === undefined && isChange(field, saved, null);

/**
 * The (i) beside a setting's name: what it does, what it may be, and what is seldom done with it.
 */
export function SettingInfo(props: SettingInfoProps) {
  const { field, saved, link, onHistory, className } = props;
  const { description, guide } = field;
  const allowed = allowedInWords(field);
  const acts = canReset(field, saved) || link || onHistory;
  return (
    <About
      name={field.label}
      className={className}
      actions={acts ? (close) => <InfoActions {...props} close={close} /> : undefined}
    >
      {description || guide ? (
        <p>
          {description ? <UrlText>{description}</UrlText> : null}
          {description && guide ? ' ' : null}
          {guide ? <LearnMore guide={guide} about={field.label} /> : null}
        </p>
      ) : null}
      <Facts look="small">
        {field.kind === 'secret' ? null : (
          <Fact label="Default">{valueInWords(field, field.default)}</Fact>
        )}
        {saved.everyServer === undefined ? null : (
          <Fact label="Every server">{valueInWords(field, saved.everyServer)}</Fact>
        )}
        {allowed ? <Fact label="Allowed">{allowed}</Fact> : null}
        {field.appliesTo ? <Fact label="Applies to">{field.appliesTo}</Fact> : null}
        <Fact label="Key">
          <code className="font-mono">{field.key}</code>
        </Fact>
      </Facts>
    </About>
  );
}

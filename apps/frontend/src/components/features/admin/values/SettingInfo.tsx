import type { ReactNode } from 'react';

import { About } from '@/components/ui/About';
import { Button, buttonClass } from '@/components/ui/Button';
import { CopyButton } from '@/components/ui/CopyButton';
import { Fact, Facts } from '@/components/ui/Facts';
import { UrlText } from '@/components/ui/UrlText';

import { LearnMore } from '../LearnMore';
import type { Saved, SettingField } from './types';
import { useValueWords } from './valueWords';
import { allowedInWords, isChange, rolloutInWords, valueInWords } from './words';

const SMALL = 'px-2.5 text-xs';

interface SettingInfoProps {
  field: SettingField;
  saved: Saved;
  /** Its address in the console, for a link to give to somebody. */
  link?: string;
  onReset: () => void;
  /** Gives the server a value of its own, the one that it has from every server. */
  onKeep?: () => void;
  /** Opens every value it had. */
  onHistory?: () => void;
  /** When it was changed last, and by whom. */
  lastChange?: ReactNode;
  className?: string;
}

/** What is seldom done with a setting, under its notes. */
function InfoActions({
  field,
  saved,
  link,
  onReset,
  onKeep,
  onHistory,
  close,
}: SettingInfoProps & { close: () => void }) {
  const { settings, shared } = useValueWords();
  const secret = field.kind === 'secret';
  const act = (action: () => void) => () => {
    close();
    action();
  };
  const reset = secret
    ? settings.remove
    : saved.everyServer === undefined
      ? settings.useDefault
      : shared.use;
  return (
    <>
      {onHistory ? (
        <Button look="ghost" onClick={act(onHistory)} className={SMALL}>
          {settings.history}
        </Button>
      ) : null}
      {canReset(field, saved) ? (
        <Button
          look="ghost"
          onClick={act(onReset)}
          className={secret ? `${SMALL} !text-status-error` : SMALL}
        >
          {reset}
        </Button>
      ) : null}
      {onKeep ? (
        <Button look="ghost" onClick={act(onKeep)} className={SMALL}>
          {shared.keepHere}
        </Button>
      ) : null}
      {link ? (
        <CopyButton
          text={link}
          label={settings.copyLink}
          copiedLabel={settings.copied}
          className={`${buttonClass('ghost')} ${SMALL} ml-auto`}
        />
      ) : null}
    </>
  );
}

const canReset = (field: SettingField, saved: Saved) =>
  field.readOnly === undefined &&
  !(field.ownOnly && saved.everyServer === undefined) &&
  isChange(field, saved, null);

/** Where on the servers the value is used, and what they have instead. */
function OnServers({ field, saved }: Pick<SettingInfoProps, 'field' | 'saved'>) {
  const { everyServer, inUse, ownOn, rollout } = saved;
  const words = useValueWords();
  const { inUseNow, ownValueOn, inUseOn } = words.settings;
  return (
    <>
      {inUse === undefined ? null : (
        <Fact label={inUseNow}>{valueInWords(field, inUse, words)}</Fact>
      )}
      {everyServer === undefined ? null : (
        <Fact label={words.shared.label}>{valueInWords(field, everyServer, words)}</Fact>
      )}
      {ownOn?.length ? (
        <Fact label={ownValueOn}>
          {words.list(
            ownOn.map(({ server, value }) => `${server}: ${valueInWords(field, value, words)}`),
          )}
        </Fact>
      ) : null}
      {rollout ? <Fact label={inUseOn}>{rolloutInWords(rollout)}</Fact> : null}
    </>
  );
}

function SettingFacts({ field, saved, lastChange }: SettingInfoProps) {
  const words = useValueWords();
  const { settings } = words;
  const allowed = allowedInWords(field, words);
  const usual = valueInWords(field, field.default, words);
  return (
    <Facts look="small">
      {field.kind === 'secret' || field.ownOnly ? null : (
        <Fact label={settings.default}>
          {field.defaultOf ? settings.defaultOf(usual, field.defaultOf) : usual}
        </Fact>
      )}
      <OnServers field={field} saved={saved} />
      {allowed ? <Fact label={words.allowed}>{allowed}</Fact> : null}
      {field.appliesTo ? <Fact label={words.appliesTo}>{field.appliesTo}</Fact> : null}
      {lastChange ? <Fact label={settings.changed}>{lastChange}</Fact> : null}
      {field.ownOnly ? null : (
        <Fact label={settings.key}>
          <code className="font-mono">{field.key}</code>
        </Fact>
      )}
    </Facts>
  );
}

/**
 * The (i) beside a setting's name: what it does, what it may be, and what is seldom done with it.
 */
export function SettingInfo(props: SettingInfoProps) {
  const { field, saved, link, onKeep, onHistory, className } = props;
  const { description, guide } = field;
  const acts = canReset(field, saved) || link || onKeep || onHistory;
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
      <SettingFacts {...props} />
    </About>
  );
}

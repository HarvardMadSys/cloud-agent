'use client';

import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useNimboTalks } from '@/components/features/agents/composer/nimbo/useNimboTalks';
import { useWeatherOn } from '@/components/features/agents/composer/nimbo/useLocalWeather';
import { WeatherSource } from '@/components/features/agents/composer/nimbo/WeatherSource';
import { useAgentConfig } from '@/components/features/agents/useAgentConfig';
import { Switch } from '@/components/ui/Switch';
import '@/lib/i18n/dictionaries/nimbo';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';

/** Nimbo, the cloud on New task: whether it says lines, and the weather it shows. */
export function NimboSettings() {
  const t = useT();
  const account = useSignedInAccount();
  const { data: config } = useAgentConfig();
  const [talks, setTalks] = useNimboTalks(account);
  return (
    <SettingsSection id="settings-nimbo" title={t('nimbo.weather.title')}>
      <SettingsGroup>
        <SettingsRow
          title={t('nimbo.talks.setting')}
          titleId="settings-nimbo-talks"
          about={<p>{t('nimbo.talks.about')}</p>}
        >
          <Switch checked={talks} onChange={setTalks} aria-labelledby="settings-nimbo-talks" />
        </SettingsRow>
        {config?.weather_enabled ? <WeatherRow account={account} /> : null}
      </SettingsGroup>
    </SettingsSection>
  );
}

/** The weather Nimbo shows, where the deployment offers it. */
function WeatherRow({ account }: { account?: string }) {
  const t = useT();
  const [on, choose] = useWeatherOn(account);
  return (
    <SettingsRow
      title={t('nimbo.weather.setting')}
      titleId="settings-nimbo-weather"
      about={
        <>
          <p>{t('nimbo.weather.about')}</p>
          <WeatherSource />
        </>
      }
    >
      <Switch
        checked={on}
        onChange={(next) => choose(() => next)}
        aria-labelledby="settings-nimbo-weather"
      />
    </SettingsRow>
  );
}

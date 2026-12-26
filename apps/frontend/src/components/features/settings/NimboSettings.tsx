'use client';

import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useWeatherOn } from '@/components/features/agents/composer/nimbo/useLocalWeather';
import { WeatherSource } from '@/components/features/agents/composer/nimbo/WeatherSource';
import { useAgentConfig } from '@/components/features/agents/useAgentConfig';
import { Switch } from '@/components/ui/Switch';
import '@/lib/i18n/dictionaries/nimbo';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';

/** The weather Nimbo shows, where the deployment offers it. */
export function NimboSettings() {
  const t = useT();
  const { data: config } = useAgentConfig();
  const [on, choose] = useWeatherOn(useSignedInAccount());
  if (!config?.weather_enabled) return null;
  return (
    <SettingsSection id="settings-nimbo" title={t('nimbo.weather.title')}>
      <SettingsGroup>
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
      </SettingsGroup>
    </SettingsSection>
  );
}

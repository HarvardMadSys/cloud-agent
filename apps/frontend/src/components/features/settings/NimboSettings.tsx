'use client';

import { useT } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useWeatherSwitch } from '@/components/features/agents/composer/nimbo/useLocalWeather';
import { canLocate } from '@/components/features/agents/composer/nimbo/weatherPlace';
import { WeatherSource } from '@/components/features/agents/composer/nimbo/WeatherSource';
import { useAgentConfig } from '@/components/features/agents/useAgentConfig';
import { Switch } from '@/components/ui/Switch';
import '@/lib/i18n/dictionaries/nimbo';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';

/** The weather Nimbo shows, where the deployment offers it. */
export function NimboSettings() {
  const t = useT();
  const { data: config } = useAgentConfig();
  const { on, asking, refused, turnOn, turnOff } = useWeatherSwitch(useSignedInAccount());
  if (!config?.weather_enabled) return null;
  const supported = canLocate();
  const problem = !supported
    ? 'nimbo.weather.unsupported'
    : refused
      ? 'nimbo.weather.refused'
      : null;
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
          description={<span aria-live="polite">{problem ? t(problem) : null}</span>}
          descriptionId="settings-nimbo-weather-problem"
        >
          <Switch
            checked={on}
            onChange={(next) => {
              if (next) void turnOn();
              else turnOff();
            }}
            disabled={!on && !supported}
            busy={asking}
            aria-labelledby="settings-nimbo-weather"
            aria-describedby={problem ? 'settings-nimbo-weather-problem' : undefined}
          />
        </SettingsRow>
      </SettingsGroup>
    </SettingsSection>
  );
}

// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as client from '@/lib/api/client';
import type { ModelSignInOffer } from '@/lib/api/modelConnections';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { setModelSetup } from './modelSetup';
import { ModelSignInButton } from './ModelSignInButton';
// Loaded on first use: here before the first test, so that no wait includes it.
import './ModelSetupProgress';
import './runModelSetup';

vi.mock('@/components/features/agents/githubAccess', () => ({ leaveFor: vi.fn() }));

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

afterEach(() => {
  cleanup();
  setModelSetup({});
  vi.restoreAllMocks();
  localStorage.clear();
});

const trip: ModelSignInOffer = {
  name: 'Example Inference',
  base_url: 'https://inference.example/v1',
  creates_account: false,
};

it.each([
  [
    trip,
    '创建或关联 Example Inference 账号',
    429,
    'model_sign_in_rate_limited',
    'You started signing in too many times in the last hour. Try again later, or add the connection by hand.',
    '过去一小时内你发起登录的次数过多。请稍后再试，或手动添加连接。',
  ],
  [
    { ...trip, creates_account: true },
    '设置模型',
    403,
    'model_connections_disabled',
    'This deployment has not turned on model connections.',
    '此部署尚未开启模型连接功能。',
  ],
])('says a refusal in Chinese: %#', async (offer, button, status, type, message, said) => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    Response.json({ detail: { error: { type, message } } }, { status }),
  );
  render(
    <LocaleProvider>
      <ModelSignInButton offer={offer} />
    </LocaleProvider>,
  );

  fireEvent.click(await screen.findByRole('button', { name: button }));

  expect(await screen.findByRole('alert')).toHaveTextContent(said);
  expect(screen.getByRole('alert')).not.toHaveTextContent(message);
});

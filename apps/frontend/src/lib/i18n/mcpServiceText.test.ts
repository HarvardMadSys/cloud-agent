import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { beforeAll, describe, expect, it } from 'vitest';
import { mcpServiceEn } from './dictionaries/mcpService';
import { serviceText } from './mcpServiceText';
import { loadDictionary, translate, type Translator } from './translate';

const BACKEND = join(process.cwd(), '../backend/cloud_agent');
/** The Python with each string that is written over several lines put together. */
const python = (path: string) =>
  readFileSync(join(BACKEND, path), 'utf8').replace(/"\s*\n\s*f?"/g, '');
const presets = python('api/mcp_connections.py') + python('mcp/sandbox_servers.py');
const service = [
  presets,
  ...['api/mcp_authorization.py', 'api/mcp_oauth_callback_checks.py'].map(python),
  ...['mcp/oauth_authorization.py', 'mcp/config_import.py', 'mcp/server_words.py'].map(python),
  ...['client id', 'client id and secret'].map((credentials) =>
    python('mcp/oauth.py').replace('{credentials}', credentials),
  ),
].join('\n');

const zh: Translator = (key, vars) => translate('zh-CN', key, vars);

beforeAll(() => loadDictionary('zh-CN'));

describe('the sentences the service sends about MCP servers', () => {
  it('are written here as the service writes them', () => {
    expect(Object.values(mcpServiceEn).filter((text) => !service.includes(`"${text}"`))).toEqual(
      [],
    );
  });

  it('cover every preset’s description', () => {
    const descriptions = [...presets.matchAll(/"description": \(?\s*"([^"]+)"/g)].map(
      (match) => match[1],
    );
    expect(descriptions.length).toBeGreaterThan(5);
    expect(descriptions.filter((text) => serviceText(zh, text) === text)).toEqual([]);
  });

  it('are said in the reader’s language, and any other text as it came', () => {
    expect(serviceText(zh, 'this flow could not be read')).toBe('无法读取此次授权流程。');
    expect(serviceText(zh, 'the server answered 500')).toBe('the server answered 500');
  });
});

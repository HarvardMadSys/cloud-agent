import { beforeAll, describe, expect, it } from 'vitest';
import { serviceText } from './mcpServiceText';
import { loadDictionary, translate, type Translator } from './translate';

const zh: Translator = (key, vars) => translate('zh-CN', key, vars);

beforeAll(() => loadDictionary('zh-CN'));

describe('the sentences the service sends about MCP servers', () => {
  it('are said in the reader’s language, and any other text as it came', () => {
    expect(serviceText(zh, 'this flow could not be read')).toBe('无法读取此次授权流程。');
    expect(serviceText(zh, 'the server answered 500')).toBe('the server answered 500');
  });
});

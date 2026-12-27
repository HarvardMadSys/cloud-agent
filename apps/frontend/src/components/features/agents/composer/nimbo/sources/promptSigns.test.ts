import { expect, it } from 'vitest';
import { isOnlySigns, wordsIn } from './promptSigns';

it.each(['???', '...', '!!!', '?!?', '？？？', '。。。', '. . .', '$$$', '……！'])(
  'takes %j for nothing but signs',
  (text) => expect(isOnlySigns(text)).toBe(true),
);

it.each([
  ['a short task', 'fix it'],
  ['one letter among signs', '??a'],
  ['too few signs', '??'],
  ['one sign', '…'],
  ['Chinese', '你好吗'],
  ['Japanese', 'これは'],
  ['Korean', '안녕하세요'],
  ['Arabic', 'مرحبا'],
  ['numbers', '123'],
  ['emoji', '👍👍👍'],
  ['the start of code', '```'],
  ['the start of a heading', '###'],
  ['the start of a list', '- - -'],
  ['a rule', '---'],
  ['the start of a command', '/??'],
  ['the start of a quote', '"..."'],
  ['a long row of signs', '?'.repeat(41)],
  ['nothing', ''],
  ['spaces', '     '],
])('does not take %s for signs', (_name, text) => expect(isOnlySigns(text)).toBe(false));

it.each(['Nimbo', 'hey nimbo, fix this', 'NIMBO!', '让Nimbo来看看', '(nimbo)'])(
  'finds its name in %j',
  (text) => expect(wordsIn(text, 'en').name).toBe(true),
);

it.each(['nimbostratus', 'cumulonimbo2', 'nimbo_config', 'animbo', 'nimb o'])(
  'does not find its name in %j',
  (text) => expect(wordsIn(text, 'en').name).toBe(false),
);

it.each(['Please fix it', 'thanks', 'Thank you so much', 'fix it, please.'])(
  'finds a kind word in %j',
  (text) => expect(wordsIn(text, 'en').polite).toBe(true),
);

it.each(['displeased', 'thanksgiving', 'pleaser', 'thank', '请帮我', '谢谢'])(
  'finds no English kind word in %j',
  (text) => expect(wordsIn(text, 'en').polite).toBe(false),
);

it.each(['请帮我修一下', '谢谢', '麻烦了，请看看'])('finds a Chinese kind word in %j', (text) =>
  expect(wordsIn(text, 'zh-CN').polite).toBe(true),
);

it.each(['请求超时了', '申请表单', '处理拉取请求', '邀请页面', '请假流程'])(
  'finds no kind word in %j, where 请 is part of another word',
  (text) => expect(wordsIn(text, 'zh-CN').polite).toBe(false),
);

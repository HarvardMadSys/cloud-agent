// The Chinese for `./metrics.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { metricsEn } from './metrics';

export const metricsZhCN: Record<keyof typeof metricsEn, string> = {
  'metric.recordedExecution':
    '每次运行从开始到结束的耗时，按运行相加。输入框下方那一行的算法相同。“上下文”中的活跃时间更短：它从每次运行的第一个记录事件算到最后一个。',
  'metric.usingTools':
    '沙箱测得的工具调用运行时间；重叠的调用只算一次。“上下文”中的“工具运行”按平台收到调用和结果的时间计算同一批调用，所以两者可能差几秒。',
  'metric.otherWork': '记录的执行时间减去工具用时：模型请求、思考和运行框架自身的工作。',
  'metric.activeTime':
    '每次执行从第一个记录事件到最后一个的时间，相加。轨迹中的“记录的执行时间”还包括每次运行的启动和收尾，所以更长。',
  'metric.toolRuns':
    '从工具调用到结果，以平台收到的时间为准，扣除与模型请求重叠的部分；并行调用只算一次。轨迹中的“工具用时”按沙箱的测量计算同一批调用，所以两者可能差几秒。',
  'metric.inputTokens':
    '模型读取的全部内容，以 Agent 的报告为准，包含缓存读取和缓存写入。每个页面都这样计算输入 token。',
  'metric.inputTokensCount': '输入 {count} Token，包含缓存读取和缓存写入。',
  'metric.inputRaw':
    '这个 Agent 的计数没有说明输入是否包含缓存读取，所以这里是它报告的数字，用它自己的名称列出。',
  'metric.uncachedInput':
    '输入中既不是从缓存读取、也没有写入缓存的部分。其他地方的输入 token 两者都包含。',
  'metric.cacheRead': '服务商从提示词缓存中提供的输入。它是输入 token 的一部分，不另外相加。',
  'metric.cacheUnknown': '以 Agent 的报告为准。它的计数没有说明输入数字是否包含这一项。',
  'metric.cacheWrite':
    '服务商为后续请求存入提示词缓存的输入。它是输入 token 的一部分，不另外相加。',
};

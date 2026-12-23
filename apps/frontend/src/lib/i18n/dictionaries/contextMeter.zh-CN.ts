import type { contextMeterEn } from './contextMeter';

export const contextMeterZhCN: Record<keyof typeof contextMeterEn, string> = {
  'contextMeter.size': '最近的请求：{tokens} token',
  'contextMeter.ofWindow': '最近的请求：{window} token 的窗口中用了 {tokens}，{share}',
  'contextMeter.notReported': '未报告',
  'contextMeter.noSize': '最近的请求：未报告大小',
  'contextMeter.noSizeOfWindow': '最近的请求：未报告大小，窗口为 {window} token',
  'contextMeter.withLevel': '{size}。{level}',
  'contextMeter.high': '偏高',
  'contextMeter.nearlyFull': '快满了',
  'contextMeter.hint':
    '主 agent 最近一次完成的请求的输入，按报告的数值显示，不是窗口此刻的内容。点击打开“上下文”。',
  'contextMeter.noSizeHint':
    '模型的端点没有报告主 agent 最近一次完成的请求的输入有多大。点击打开“上下文”。',
  'contextMeter.earlierWindow': '窗口大小由之前使用同一模型的一次运行报告。',
  'contextMeter.compacted': 'agent 在那之后压缩过对话。',
  'contextMeter.mayCompact': 'agent 可能在接近上限时压缩对话。',

  'contextBar.label': '为这条消息选用',
  'contextBar.environment': '环境',
  'contextBar.goalTitle': '这条消息会作为任务的目标发送。',
  'contextBar.toolSchemas': '工具定义',
  'contextBar.toolSchemasTitle':
    '最近一次请求所在的运行发送的工具定义的估算大小，共 {count} 个工具。点击打开“上下文”。',
  'context.loading': '正在加载上下文…',
  'context.loadError': '无法加载这个任务的上下文。',
  'context.about': '关于{card}',
  'context.noteTerm': '{term}：',
};

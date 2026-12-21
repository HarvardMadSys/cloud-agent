// The Chinese for `./homeSuggestions.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { homeSuggestionsEn } from './homeSuggestions';

export const homeSuggestionsZhCN: Record<keyof typeof homeSuggestionsEn, string> = {
  'home.suggestions.title': '下一次请求的改进建议',
  'home.suggestions.description':
    '根据你近期在各项目中的活动，提供让请求更清晰、更有效的实用建议。',
  'home.suggestions.loading': '正在加载建议…',
  'home.suggestions.error': '无法加载建议，你仍然可以开始任务。',
  'home.suggestions.empty': '当任务活动提供足够背景时，系统会生成建议。',
  'home.suggestions.retry': '重试建议',
  'home.suggestion.tip': '{reason}{action}',
  'home.suggestion.starter': '{title}：',
  'home.suggestion.acceptanceChecks.title': '把成功标准说清楚',
  'home.suggestion.acceptanceChecks.reason.one': '最近 {count} 个修改请求没有写清成功标准。',
  'home.suggestion.acceptanceChecks.reason.other': '最近 {count} 个修改请求没有写清成功标准。',
  'home.suggestion.acceptanceChecks.action': '在下一个修改请求里写明预期行为，以及一个边界情况。',
  'home.suggestion.acceptanceChecks.starter': '预期行为：',
  'home.suggestion.verification.title': '要求验证',
  'home.suggestion.verification.reason.one': '最近 {count} 个修改请求没有提到验证。',
  'home.suggestion.verification.reason.other': '最近 {count} 个修改请求没有提到验证。',
  'home.suggestion.verification.action': '写出相关的测试或检查命令，并让 Agent 报告运行结果。',
  'home.suggestion.verification.starter': '验证方式：',
  'home.suggestion.reproduction.title': '附上失败的复现方法',
  'home.suggestion.reproduction.reason.one': '最近 {count} 个请求提到了失败，但没有给出复现步骤。',
  'home.suggestion.reproduction.reason.other':
    '最近 {count} 个请求提到了失败，但没有给出复现步骤。',
  'home.suggestion.reproduction.action': '提供触发问题的输入、复现步骤，以及预期行为与实际行为。',
  'home.suggestion.reproduction.starter': '复现步骤：',
  'home.suggestion.reviewScope.title': '明确审查范围',
  'home.suggestion.reviewScope.reason.one': '你在最近 {count} 条消息中请求了审查或审计。',
  'home.suggestion.reviewScope.reason.other': '你在最近 {count} 条消息中请求了审查或审计。',
  'home.suggestion.reviewScope.action': '写明要审查的文件或 PR，以及希望审查关注的风险。',
  'home.suggestion.reviewScope.starter': '审查范围：',
};

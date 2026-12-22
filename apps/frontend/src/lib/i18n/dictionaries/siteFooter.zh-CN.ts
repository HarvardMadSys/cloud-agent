// The Chinese for `./siteFooter.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`), and the server's
// `../signedOutStrings.server.ts`, which sends it with a signed-out page.

import type { siteFooterEn } from './siteFooter';

export const siteFooterZhCN: Record<keyof typeof siteFooterEn, string> = {
  'credit.builtAt': '诞生于',
  'footer.terms': '服务条款',
  'footer.team': '团队',
  'about.menuItem': '关于',
  'about.title': '关于 {app_name}',
  'about.close': '关闭',
  'about.operatedBy': '运营方',
  'team.title': '团队',
  'team.eyebrow': '我们的团队',
  'team.intro': '让编程智能体更好地融入每个人的工作。',
  'team.description': '{app_name} 背后的团队。',
  'team.none': '本部署尚未公布团队信息。',
  'team.website': '个人主页',
  'team.photoAlt': '{name} 的照片',
  'deployment.version': '版本',
  'deployment.date': '部署日期',
  'deployment.unavailable': '暂无信息',
  'deployment.newVersion': '有新版本可用。',
  'deployment.reload': '重新加载',
  'deployment.notNow': '以后再说',
};

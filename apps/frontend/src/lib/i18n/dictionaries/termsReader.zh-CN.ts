// The Chinese for `./termsReader.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { termsReaderEn } from './termsReader';

export const termsReaderZhCN: Record<keyof typeof termsReaderEn, string> = {
  'terms.eyebrow': '法律条款',
  'terms.loadFailed': '服务条款加载失败。',
  'terms.shownIn': '未提供你所用语言的版本，以下为{language}版本。',
  'terms.textLabel': '服务条款正文',
  'terms.externalIntro': '本部署的服务条款发布在其他网站上。',
  'terms.externalOpen': '打开服务条款',
  'terms.externalNote':
    '条款会在新标签页中打开，本页保持不变。本页无法显示该文档，也无法判断你是否读过，请读完后再同意。',
  'terms.alsoPublished': '在其他网站上查看发布版本',
  'terms.noneConsent': '创建账号仍需同意服务条款。',
  'terms.scrollHint': '请阅读至条款末尾，然后才能同意。',
  'terms.reachedEnd': '你已阅读至条款末尾。',
  'terms.agreeButton': '同意',
  'terms.disagreeButton': '不同意',
  'terms.close': '关闭',
  'terms.statusPending': '创建账号前，请阅读并同意服务条款。',
  'terms.statusAgreed': '你已同意服务条款。',
  'terms.statusDeclined': '你没有同意服务条款。不同意则无法创建账号。',
  'terms.statusChanged': '你同意之后，服务条款有了变更。请重新阅读后继续。',
  'terms.read': '阅读并同意',
  'terms.readAgain': '再次阅读',
  'signup.termsRequired': '请先同意服务条款，再创建账号。',
  'signup.captchaRequired': '请先完成人机验证，再创建账号。',
  'signup.codeRequired': '请输入发送到手机的 6 位验证码。',
  'signup.optionsFailed': '注册页面加载失败。',
};

import type { providerSignInEn } from './providerSignIn';

export const providerSignInZhCN: Record<keyof typeof providerSignInEn, string> = {
  'providerSignIn.continue': '使用 {name} 继续',
  'providerSignIn.leaving': '正在打开 {name}…',
  'providerSignIn.termsBefore': '使用 {name} 继续，即表示你同意',
  'providerSignIn.termsLink': '服务条款',
  'providerSignIn.termsAfter': '。',
  'providerSignIn.existingHint': '已有这里的账号？请先登录该账号，再到“账号”页面关联 {name}。',
  'providerSignIn.startFailed': '无法开始使用 {name} 登录，请重试。',

  'providerSignIn.finishing': '正在完成登录…',
  'providerSignIn.finishingLink': '正在关联账号…',
  'providerSignIn.failedTitle': '无法登录',
  'providerSignIn.linkFailedTitle': '无法关联账号',
  'providerSignIn.incomplete': '打开此页面时缺少登录服务返回的信息，请重新开始。',
  'providerSignIn.denied': '登录服务没有让你登录。如需继续，请重新开始。',
  'providerSignIn.expired': '此次登录已过期或已被使用，请重新开始。',
  'providerSignIn.refused': '登录服务无法确认你的身份，请重新开始。',
  'providerSignIn.accountUnavailable':
    '登录服务不允许那个账号登录。请向登录服务方咨询，或用其他方式登录。',
  'providerSignIn.unavailable': '暂时无法连接登录服务。请几分钟后重试，或用其他方式登录。',
  'providerSignIn.signupClosed':
    '这里没有与你所登录账号关联的账号，且目前无法创建新账号。请用其他方式登录，或联系管理员。',
  'providerSignIn.notLinkedHere':
    '这里没有与你所登录账号关联的账号。请先用其他方式登录你在这里的账号，再到“账号”页面关联。',
  'providerSignIn.identityLinked':
    '你登录所用的账号已关联到这里的另一个账号。如要使用那个账号，请退出后再次通过登录服务继续。如要改为关联到此账号，请先删除那个账号。',
  'providerSignIn.identityInUse':
    '你登录所用的账号已关联到这里的另一个账号。如要改为关联到此账号，请先在那个账号中取消关联。如果那个账号没有其他登录方式，请先添加一种再取消关联，或联系管理员。',
  'providerSignIn.identityNotAccepted':
    '你登录所用的账号已关联到这里的另一个账号。那个账号的申请已被拒绝或权限已被撤销，因此会保留该关联。请退出后再次通过登录服务继续，用那个账号重新申请，或联系管理员。',
  'providerSignIn.identityOutOfUse':
    '你登录所用的账号关联着这里一个已关闭或已停用的账号。管理员可以恢复那个账号，也可以将其彻底清除，之后你就能关联到此账号。',
  'providerSignIn.alreadyLinked': '此账号已关联登录服务的一个账号。请先在“账号”页面取消关联。',
  'providerSignIn.accountChanged': '进行期间你的账号发生了变化，请重新开始。',
  'providerSignIn.notOffered': '目前无法使用此登录服务。',
  'providerSignIn.finishFailed': '无法完成登录，请重试。',
  'providerSignIn.backToAccount': '返回“账号”页面',

  'providerSignIn.linked': '已关联',
  'providerSignIn.notLinked': '未关联',
  'providerSignIn.link': '关联',
  'providerSignIn.linkName': '关联 {name} 账号',
  'providerSignIn.linkExplain':
    '先确认是你本人，然后在 {name} 登录要关联的账号。之后可以用它登录此账号。',
  'providerSignIn.linkContinue': '前往 {name}',
  'providerSignIn.linkStartFailed': '无法开始关联，请重试。',
  'providerSignIn.linkedNotice': '已关联 {name}。现在可以使用 {name} 继续来登录。',
  'providerSignIn.modelsLabel': '{name} 模型',
  'providerSignIn.modelsGiven': '使用已关联的账号',
  'providerSignIn.modelsNeeded': '尚未允许',
  'providerSignIn.allow': '允许',
  'providerSignIn.allowName': '允许使用 {name} 的模型',
  'providerSignIn.allowExplain':
    '先确认是你本人，然后在 {name} 登录已关联的账号，并允许它在这里运行你的模型。模型将使用该账号的额度。',
  'providerSignIn.open': '打开账号',
  'providerSignIn.openName': '打开你的 {name} 账号',
  'providerSignIn.openExplain':
    '先确认是你本人。如果这个账号是为你创建的，{name} 会请你填写邮箱并设置密码，之后你也可以在那里登录。',
  'providerSignIn.openFailed': '无法打开你的账号，请重试。',
  'providerSignIn.unlink': '取消关联',
  'providerSignIn.unlinkName': '取消关联 {name}',
  'providerSignIn.unlinkExplain':
    '取消后，使用 {name} 继续将不再登录此账号，此账号的其他登录会话也会退出。之后可以重新关联。',
  'providerSignIn.unlinked': '已取消关联 {name}。此账号的其他登录会话已退出。',
  'providerSignIn.lastMethod':
    '请先添加邮箱和密码；如果这里支持手机号登录，也可以添加手机号：否则此账号将无法登录。',
  'providerSignIn.notLinkedNow': '此账号已不再关联。',
  'providerSignIn.signInAgain': '使用 {name} 重新登录',
};

import type { nimboEn } from './nimbo';

export const nimboZhCN: Record<keyof typeof nimboEn, string> = {
  'nimbo.weather.now': '{sky}，{celsius} °C / {fahrenheit} °F',
  'nimbo.weather.source': '天气数据来自 Open-Meteo.com',
  'nimbo.weather.title': 'Nimbo',
  'nimbo.weather.setting': '本地天气',
  'nimbo.weather.about':
    '“新建任务”页面上的小云朵 Nimbo 会显示你附近的天气。位置根据你的网络地址估算，因此可能不准，例如使用 VPN 时。我们的服务器把位置取整到约 11 公里，再向 Open-Meteo 查询那里的天气，不会透露你是谁。Open-Meteo 的日志可能会保留该位置 90 天。',
  'nimbo.weather.turnOff': '你可以在“我的设置”中关闭。',
  'nimbo.talks.setting': 'Nimbo 会说话',
  'nimbo.talks.about':
    '“新建任务”页面上的小云朵 Nimbo 会不时说一句话。关闭后，服务出现问题时它仍会告诉你。',
  'nimbo.sky.clear': '晴',
  'nimbo.sky.partly_cloudy': '少云',
  'nimbo.sky.cloudy': '阴',
  'nimbo.sky.fog': '雾',
  'nimbo.sky.drizzle': '毛毛雨',
  'nimbo.sky.rain': '雨',
  'nimbo.sky.snow': '雪',
  'nimbo.sky.thunder': '雷雨',
  'nimbo.sky.heavyDrizzle': '较强毛毛雨',
  'nimbo.sky.heavyRain': '大雨',
  'nimbo.sky.heavySnow': '大雪',
  'nimbo.sky.heavyThunder': '强雷雨',
};

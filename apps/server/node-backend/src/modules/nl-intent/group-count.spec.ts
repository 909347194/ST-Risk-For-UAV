// 「N 架去 X」分组架数单测。
//
// 回归背景：
//   ① 模型经常把「五架去大昭寺，另外五架去八廓街」压成每个地点一个任务，10 架最后只派出 2 架；
//   ② 模型反过来会把「派五架去大昭寺、八廓街」自己拆成 5+5 共 10 个任务（2/4/6 架时不拆），
//      奇偶机数结果不一致。
// 服务层按这里抠出来的架数**双向**校准任务点，所以这段规则的边界必须钉死：
// 总机数不展开、巡回（一段多个地名）不展开、没点名架数的按 1 对 1。

import { groupCountsInText, hasCraftGrouping, placeQuotasInText } from './craft-plan';

describe('groupCountsInText', () => {
  it('用户原句：五架去大昭寺 + 另外五架去八廓街', () => {
    const text = '派十架无人机去大昭寺、八廓街，五架无人机去大昭寺，另外五架去八廓街。';
    expect(groupCountsInText(text, ['大昭寺', '八廓街'])).toEqual([
      { place: '大昭寺', count: 5 },
      { place: '八廓街', count: 5 },
    ]);
  });

  it('没有总机数时，每个「N 架」都按分组算', () => {
    const text = '五架去大昭寺，另外五架去八廓街';
    expect(groupCountsInText(text, ['大昭寺', '八廓街'])).toEqual([
      { place: '大昭寺', count: 5 },
      { place: '八廓街', count: 5 },
    ]);
  });

  it('紧跟派单动词的第一个「N 架」是总机数，不展开', () => {
    expect(groupCountsInText('派两架无人机去大昭寺', ['大昭寺'])).toEqual([]);
    expect(groupCountsInText('派十架无人机去大昭寺、八廓街', ['大昭寺', '八廓街'])).toEqual([]);
  });

  it('总机数之后再说「两架去大昭寺」：只展开大昭寺', () => {
    const text = '派三架无人机，两架去大昭寺，一架去八廓街';
    expect(groupCountsInText(text, ['大昭寺', '八廓街'])).toEqual([{ place: '大昭寺', count: 2 }]);
  });

  it('同一地点被点名两次：相加（5 + 3 = 8 架）', () => {
    const text = '派八架无人机，五架去大昭寺，另外三架也去大昭寺';
    expect(groupCountsInText(text, ['大昭寺'])).toEqual([{ place: '大昭寺', count: 8 }]);
  });

  it('一段里多个地名是巡回，不展开', () => {
    expect(groupCountsInText('三架依次去大昭寺、八廓街', ['大昭寺', '八廓街'])).toEqual([]);
    expect(groupCountsInText('两架去大昭寺和八廓街', ['大昭寺', '八廓街'])).toEqual([]);
  });

  it('架数为 1 的分组不展开（另一架 / 一架）', () => {
    const text = '派两架无人机，一架依次巡航大昭寺、八廓街，另一架飞到仙足岛';
    expect(groupCountsInText(text, ['大昭寺', '八廓街', '仙足岛'])).toEqual([]);
  });

  it('第一个「N 架」后面没有地名（待命 / 描述）时不误判', () => {
    const text = '三架无人机待命，派最近的一架去大昭寺';
    expect(groupCountsInText(text, ['大昭寺'])).toEqual([]);
  });

  it('地名不在原文里 / 没有架数：返回空', () => {
    expect(groupCountsInText('派两架无人机去大昭寺', ['八廓街'])).toEqual([]);
    expect(groupCountsInText('去大昭寺看看', ['大昭寺'])).toEqual([]);
    expect(groupCountsInText('', ['大昭寺'])).toEqual([]);
  });

  it('阿拉伯数字与「台」同样识别', () => {
    expect(groupCountsInText('派6架无人机，4台去大昭寺，2台去八廓街', ['大昭寺', '八廓街'])).toEqual([
      { place: '大昭寺', count: 4 },
      { place: '八廓街', count: 2 },
    ]);
  });
});

describe('placeQuotasInText（任务点数校准）', () => {
  it('点名了每个地点几架：按点名值', () => {
    const text = '派十架无人机去大昭寺、八廓街，五架无人机去大昭寺，另外五架去八廓街。';
    expect(placeQuotasInText(text, ['大昭寺', '八廓街'])).toEqual([
      { place: '大昭寺', count: 5, explicit: true },
      { place: '八廓街', count: 5, explicit: true },
    ]);
  });

  it('机数大于任务数、没说谁去哪：1 对 1，不展开', () => {
    // 这是奇偶不一致的那一句：模型会自己拆成 5+5，必须能收敛回 2
    for (const n of ['两', '三', '四', '五', '六', '七']) {
      const text = `派${n}架无人机去大昭寺、八廓街`;
      expect(placeQuotasInText(text, ['大昭寺', '八廓街'])).toEqual([
        { place: '大昭寺', count: 1, explicit: false },
        { place: '八廓街', count: 1, explicit: false },
      ]);
    }
  });

  it('只有一个地点、只说一次架数：N 架都去这个地点', () => {
    expect(placeQuotasInText('派三架无人机去大昭寺', ['大昭寺'])).toEqual([
      { place: '大昭寺', count: 3, explicit: true },
    ]);
  });

  it('单地点但有两个架数标记（待命 + 派最近的）：不展开', () => {
    expect(placeQuotasInText('三架无人机待命，派最近的一架去大昭寺', ['大昭寺'])).toEqual([
      { place: '大昭寺', count: 1, explicit: false },
    ]);
  });

  it('原文有逐架分组标记：完全不校准，交给 craft 分组', () => {
    const text = '派两架无人机，一架去大昭寺，另一架也去大昭寺';
    expect(hasCraftGrouping(text)).toBe(true);
    expect(placeQuotasInText(text, ['大昭寺'])).toEqual([]);
  });

  it('巡回（一段多个地名）：1 对 1', () => {
    expect(placeQuotasInText('派三架无人机依次巡航大昭寺、八廓街、罗布林卡', ['大昭寺', '八廓街', '罗布林卡'])).toEqual([
      { place: '大昭寺', count: 1, explicit: false },
      { place: '八廓街', count: 1, explicit: false },
      { place: '罗布林卡', count: 1, explicit: false },
    ]);
  });

  it('没有地名：返回空', () => {
    expect(placeQuotasInText('派三架无人机', [])).toEqual([]);
  });
});

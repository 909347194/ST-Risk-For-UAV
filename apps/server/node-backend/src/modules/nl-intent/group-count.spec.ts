// 「N 架去 X」分组架数单测。
//
// 回归背景：模型经常把「五架去大昭寺，另外五架去八廓街」压成每个地点一个任务，
// 10 架最后只派出 2 架（同一句话实测 3 次解析里 2 次如此）。
// 服务层按这里抠出来的架数补齐任务点，所以这段规则的边界必须钉死：
// 总机数不展开、巡回（一段多个地名）不展开、没点名架数的不展开。

import { groupCountsInText } from './craft-plan';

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

  it('同一地点被点名两次：以最后一次为准', () => {
    const text = '派八架无人机，五架去大昭寺，另外三架也去大昭寺';
    expect(groupCountsInText(text, ['大昭寺'])).toEqual([{ place: '大昭寺', count: 3 }]);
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

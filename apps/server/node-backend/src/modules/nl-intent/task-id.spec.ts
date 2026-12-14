// 任务 id 生成单测 — 同批内同地点多任务不得撞 id。
//
// 回归背景：原来 id 只按「地名 + 坐标」哈希，同一句话里「两架去大昭寺」会生成
// 两个完全相同的 id，导致 `INSERT ... ON CONFLICT (id) DO UPDATE` 整批报错
// （ON CONFLICT DO UPDATE command cannot affect row a second time），
// 任务一条都写不进库。语义确立为：一个任务 = 地点 × 架次。

import { nextTaskId } from './nl-intent.service';

const DAZHAO = { x: 175.04, y: 319.15 };
const BAKUO = { x: 210.5, y: 356.8 };

describe('nextTaskId', () => {
  it('同一地点单任务：裸 id，跨指令可复用同一行', () => {
    const a = nextTaskId('大昭寺', DAZHAO, new Map());
    const b = nextTaskId('大昭寺', DAZHAO, new Map());
    expect(a).toBe(b);
    expect(a).toMatch(/^nl-[0-9a-f]{12}$/);
  });

  it('同批内同地点出现两次：第二个追加 -2（两架去大昭寺）', () => {
    const used = new Map<string, number>();
    const first = nextTaskId('大昭寺', DAZHAO, used);
    const second = nextTaskId('大昭寺', DAZHAO, used);

    expect(first).not.toBe(second);
    expect(second).toBe(`${first}-2`);
  });

  it('同批内同地点出现三次：依次 -2 / -3', () => {
    const used = new Map<string, number>();
    const ids = [1, 2, 3].map(() => nextTaskId('大昭寺', DAZHAO, used));

    expect(new Set(ids).size).toBe(3);
    expect(ids[1]).toBe(`${ids[0]}-2`);
    expect(ids[2]).toBe(`${ids[0]}-3`);
  });

  it('不同地点互不影响：各自保持裸 id', () => {
    const used = new Map<string, number>();
    const a = nextTaskId('大昭寺', DAZHAO, used);
    const b = nextTaskId('八廓街', BAKUO, used);
    const a2 = nextTaskId('大昭寺', DAZHAO, used);

    expect(a).not.toBe(b);
    expect(a2).toBe(`${a}-2`);
  });

  it('任务名不同但地点相同（巡检 vs 物资配送）：仍视为同一地点', () => {
    const used = new Map<string, number>();
    const a = nextTaskId('大昭寺巡检', DAZHAO, used);
    const b = nextTaskId('大昭寺物资配送', DAZHAO, used);

    // 地名归一后相同 → 同批内必须拆开，否则落库整批失败
    expect(a).not.toBe(b);
  });

  it('同地点但坐标不同：本身就是不同任务，不加后缀', () => {
    const used = new Map<string, number>();
    const a = nextTaskId('大昭寺', DAZHAO, used);
    const b = nextTaskId('大昭寺', { x: 500, y: 500 }, used);

    expect(a).not.toBe(b);
    expect(b).toMatch(/^nl-[0-9a-f]{12}$/);
  });
});

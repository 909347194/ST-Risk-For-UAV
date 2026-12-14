// 会话工程 store — 每次「新建对话」都会在本地磁盘生成一个 <hash>.uav 目录

import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import type { ChatMessage, SpaceEvent, SpaceMeta } from '@/api/types';
import { spaceApi } from '../lib/space';

function uid(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export const useSessionStore = defineStore('workspace-session', () => {
  const spaces = ref<SpaceMeta[]>([]);
  const current = ref<SpaceMeta | null>(null);
  const messages = ref<ChatMessage[]>([]);
  const events = ref<SpaceEvent[]>([]);
  const loadedState = ref<Record<string, unknown>>({});
  const ready = ref(false);
  const bootError = ref('');
  const saving = ref(false);

  let messageTimer: ReturnType<typeof setTimeout> | null = null;

  const shortHash = computed(() => current.value?.id ?? '------');
  const title = computed(() => current.value?.title || '新工程');

  async function refresh() {
    try {
      spaces.value = await spaceApi.list();
    } catch (err) {
      bootError.value = err instanceof Error ? err.message : '工程列表读取失败';
    }
  }

  async function create(titleText = '新工程') {
    const meta = await spaceApi.create(titleText);
    current.value = meta;
    messages.value = [];
    events.value = [];
    loadedState.value = {};
    await refresh();
    return meta;
  }

  async function open(id: string) {
    const data = await spaceApi.load(id);
    current.value = data.meta;
    messages.value = Array.isArray(data.messages) ? data.messages : [];
    events.value = Array.isArray(data.events) ? data.events : [];
    loadedState.value = data.state ?? {};
    return data;
  }

  async function boot() {
    ready.value = false;
    try {
      await refresh();
      if (spaces.value.length > 0) {
        await open(spaces.value[0].id);
      } else {
        await create();
      }
    } catch (err) {
      bootError.value = err instanceof Error ? err.message : '工程初始化失败';
    } finally {
      ready.value = true;
    }
  }

  function persistMessages() {
    if (messageTimer) clearTimeout(messageTimer);
    messageTimer = setTimeout(() => {
      if (!current.value) return;
      saving.value = true;
      spaceApi
        .save(current.value.id, 'messages.json', messages.value)
        .catch(() => undefined)
        .finally(() => {
          saving.value = false;
        });
    }, 250);
  }

  // 非当前对话的写入必须串行：messages.json 是「读-改-写」，并发会互相覆盖
  let remoteWrites: Promise<unknown> = Promise.resolve();
  function queueRemote<T>(task: () => Promise<T>): Promise<T> {
    const next = remoteWrites.then(task, task);
    remoteWrites = next.then(
      () => undefined,
      () => undefined,
    );
    return next;
  }

  /**
   * 往**非当前**对话追加一条消息：读-改-写 messages.json，不动当前界面。
   * 异步规划在用户切走对话后才返回时走这条路，结果落回原对话而不是串到新对话里。
   */
  async function appendRemoteMessage(spaceId: string, msg: ChatMessage) {
    await queueRemote(async () => {
      const data = await spaceApi.load(spaceId).catch(() => null);
      const list = Array.isArray(data?.messages) ? data!.messages : [];
      list.push(msg);
      await spaceApi.save(spaceId, 'messages.json', list).catch(() => undefined);
    });
  }

  function pushMessage(
    role: ChatMessage['role'],
    text: string,
    kind: ChatMessage['kind'] = 'text',
    meta?: Record<string, unknown>,
    /** 目标对话；省略 = 当前对话。传了别的 id 时只落盘，不推当前界面 */
    spaceId?: string | null,
  ): ChatMessage {
    const msg: ChatMessage = {
      id: uid(),
      role,
      text,
      kind,
      ts: new Date().toISOString(),
      meta,
    };
    const target = spaceId ?? current.value?.id ?? null;
    if (!target) return msg;
    if (target === current.value?.id) {
      messages.value.push(msg);
      persistMessages();
    } else {
      void appendRemoteMessage(target, msg);
    }
    return msg;
  }

  async function updateTitle(text: string) {
    if (!current.value) return;
    const clean = text.trim().replace(/\s+/g, ' ').slice(0, 20);
    if (!clean) return;
    if (current.value.title !== '新工程' && current.value.title !== '') return;
    const next = { ...current.value, title: clean, updatedAt: new Date().toISOString() };
    current.value = next;
    await spaceApi.save(current.value.id, 'meta.json', next).catch(() => undefined);
    await refresh();
  }

  /** 手动改名：工程标题是首句截断的，一堆「派三架无人机去…」根本分不清 */
  async function rename(id: string, text: string) {
    const clean = text.trim().replace(/\s+/g, ' ').slice(0, 40);
    if (!clean) return;
    const meta = spaces.value.find((s) => s.id === id) ?? (current.value?.id === id ? current.value : null);
    if (!meta) return;
    const next = { ...meta, title: clean, updatedAt: new Date().toISOString() };
    if (current.value?.id === id) current.value = next;
    await spaceApi.save(id, 'meta.json', next).catch(() => undefined);
    await refresh();
  }

  /**
   * 删除工程：连同它的对话 / 航线一起删。
   * 删的正好是当前工程时自动切到列表里下一个（一个都不剩就新建），
   * 返回 true 表示当前工程变了，调用方需要重置界面状态。
   */
  async function remove(id: string): Promise<boolean> {
    const wasCurrent = current.value?.id === id;
    await spaceApi.remove(id);
    await refresh();
    if (!wasCurrent) return false;
    if (spaces.value.length > 0) await open(spaces.value[0].id);
    else await create();
    return true;
  }

  async function saveState(state: Record<string, unknown>, spaceId?: string | null) {
    const target = spaceId ?? current.value?.id ?? null;
    if (!target) return;
    await spaceApi.save(target, 'state.json', state).catch(() => undefined);
  }

  async function log(event: Omit<SpaceEvent, 'ts' | 'space'>, spaceId?: string | null) {
    const target = spaceId ?? current.value?.id ?? null;
    if (!target) return;
    const full: SpaceEvent = { ...event, space: target, ts: new Date().toISOString() };
    if (target === current.value?.id) {
      events.value.push(full);
      if (events.value.length > 200) events.value.shift();
    }
    await spaceApi.log(target, event).catch(() => undefined);
  }

  async function saveRoute(name: string, payload: unknown, spaceId?: string | null) {
    const target = spaceId ?? current.value?.id ?? null;
    if (!target) return;
    await spaceApi.save(target, `routes/${name}.json`, payload).catch(() => undefined);
  }

  return {
    spaces,
    current,
    messages,
    events,
    loadedState,
    ready,
    bootError,
    saving,
    shortHash,
    title,
    boot,
    refresh,
    create,
    open,
    pushMessage,
    updateTitle,
    rename,
    remove,
    saveState,
    saveRoute,
    log,
  };
});

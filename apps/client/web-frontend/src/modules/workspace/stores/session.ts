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

  function pushMessage(
    role: ChatMessage['role'],
    text: string,
    kind: ChatMessage['kind'] = 'text',
    meta?: Record<string, unknown>,
  ): ChatMessage {
    const msg: ChatMessage = {
      id: uid(),
      role,
      text,
      kind,
      ts: new Date().toISOString(),
      meta,
    };
    messages.value.push(msg);
    persistMessages();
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

  async function saveState(state: Record<string, unknown>) {
    if (!current.value) return;
    await spaceApi.save(current.value.id, 'state.json', state).catch(() => undefined);
  }

  async function log(event: Omit<SpaceEvent, 'ts' | 'space'>) {
    if (!current.value) return;
    const full: SpaceEvent = { ...event, space: current.value.id, ts: new Date().toISOString() };
    events.value.push(full);
    if (events.value.length > 200) events.value.shift();
    await spaceApi.log(current.value.id, event).catch(() => undefined);
  }

  async function saveRoute(name: string, payload: unknown) {
    if (!current.value) return;
    await spaceApi.save(current.value.id, `routes/${name}.json`, payload).catch(() => undefined);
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
    saveState,
    saveRoute,
    log,
  };
});

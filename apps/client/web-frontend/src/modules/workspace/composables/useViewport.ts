// 视口断点 — 布局自适应用
//
// narrow  (< 1400px)：侧栏默认折叠成图标条
// compact (< 1100px)：右栏与工具抽屉改浮层，不再挤地图

import { computed, onBeforeUnmount, onMounted, ref } from 'vue';

const NARROW = 1400;
const COMPACT = 1100;

export function useViewport() {
  const width = ref(typeof window === 'undefined' ? 1440 : window.innerWidth);

  function update() {
    width.value = window.innerWidth;
  }

  onMounted(() => {
    update();
    window.addEventListener('resize', update);
  });

  onBeforeUnmount(() => {
    window.removeEventListener('resize', update);
  });

  const narrow = computed(() => width.value < NARROW);
  const compact = computed(() => width.value < COMPACT);

  return { width, narrow, compact };
}

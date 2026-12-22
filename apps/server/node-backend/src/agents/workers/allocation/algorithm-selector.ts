export type AllocationAlgorithm = 'auto' | 'mpnn_multi' | 'hungarian' | 'auction' | 'mpnn_hungarian' | 'mpnn_greedy';

export interface AlgorithmSelectionInput {
  /** 任务规模（任务数 × 无人机数，用于复杂度判断）。 */
  taskCount?: number;
  uavCount?: number;
  /** 显式指定（Planner 工具可传 algorithm 参数透传）。 */
  requested?: string;
}

export function selectAllocationAlgorithm(input: AlgorithmSelectionInput): AllocationAlgorithm {
  if (
    input.requested === 'mpnn_multi' || input.requested === 'hungarian' || input.requested === 'auction' ||
    input.requested === 'mpnn_hungarian' || input.requested === 'mpnn_greedy'
  ) {
    return input.requested;
  }
  return 'auto';
}

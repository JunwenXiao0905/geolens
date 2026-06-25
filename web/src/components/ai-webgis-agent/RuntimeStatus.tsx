
import { CheckCircle2, XCircle } from 'lucide-react';
import type { AiWebgisRuntimeHealthResult } from '@/lib/ai-webgis-agent/runtime';

interface RuntimeStatusProps {
  health: AiWebgisRuntimeHealthResult | null;
  /** 紧凑模式：只显示图标和简短状态 */
  compact?: boolean;
}

/**
 * 渲染后端运行时健康状态的紧凑指示器。
 */
export function RuntimeStatus({ health, compact = false }: RuntimeStatusProps) {
  if (!health) {
    return (
      <div className={`flex items-center gap-1.5 ${compact ? 'px-0 py-0' : 'px-3 py-1.5'} text-xs text-muted`}>
        <div className="h-2 w-2 animate-pulse rounded-full bg-muted" />
        {compact ? null : <span>正在检测后端...</span>}
      </div>
    );
  }

  if (health.ok) {
    return (
      <div className={`flex items-center gap-1.5 ${compact ? 'px-0 py-0' : 'px-3 py-1.5'} text-xs text-success`}>
        <CheckCircle2 size={compact ? 12 : 14} className="shrink-0" aria-hidden="true" />
        {compact ? (
          <span>{health.modelConfigured ? health.model : '确定性'}</span>
        ) : (
          <span>
            后端已就绪
            {health.modelConfigured ? ` (${health.model})` : ' (确定性模式)'}
          </span>
        )}
      </div>
    );
  }

  return (
    <div className={`flex items-center gap-1.5 ${compact ? 'px-0 py-0' : 'px-3 py-1.5'} text-xs text-error`}>
      <XCircle size={compact ? 12 : 14} className="shrink-0" aria-hidden="true" />
      {compact ? <span>后端离线</span> : <span>后端不可用 - 请先启动 uvicorn</span>}
    </div>
  );
}
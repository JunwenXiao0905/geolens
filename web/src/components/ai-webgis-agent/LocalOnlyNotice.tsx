
import { RefreshCw, ExternalLink, Server, MapPinned } from 'lucide-react';

interface LocalOnlyNoticeProps {
  /** 重新探测后端可达性。 */
  onRetry: () => void;
  /** 探测进行中（驱动按钮 spinner / 文案）。 */
  isRetrying: boolean;
}

/**
 * AI WebGIS Agent 在当前部署下不可用时的友好降级屏。
 *
 * 线上（2 核 2G 轻量云）未部署 AI 后端：对话大模型 + 本地遥感识别模型（建筑/水体）
 * 体量较大，不适合常驻小机。此屏引导用户前往独立项目或按本地启动指南运行。
 *
 * 独立项目链接取自 VITE_STANDALONE_URL（留空则隐藏该按钮）。
 */
const STANDALONE_URL = import.meta.env.VITE_STANDALONE_URL;

export function LocalOnlyNotice({ onRetry, isRetrying }: LocalOnlyNoticeProps) {
  return (
    <main className="h-screen w-screen overflow-y-auto bg-base text-primary flex items-center justify-center p-6">
      <div className="max-w-lg w-full rounded-ios-lg border border-subtle bg-surface p-8 shadow-ios-md">
        <div className="flex items-center gap-3 mb-4">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-ios-md bg-muted text-accent">
            <Server size={22} />
          </div>
          <div>
            <h1 className="text-lg font-semibold">AI WebGIS Agent 需本地运行</h1>
            <p className="text-sm text-muted">当前服务未部署该案例的 AI 后端</p>
          </div>
        </div>

        <p className="text-sm text-muted leading-relaxed mb-5">
          本 Agent 依赖对话大模型 + 本地遥感识别模型（建筑 / 水体），体量较大，
          不适合常驻在 2 核 2G 的轻量云服务器上。它已被独立为单独项目，
          推荐在本地或更高配的机器上运行。
        </p>

        {STANDALONE_URL ? (
          <a
            href={STANDALONE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="mb-5 inline-flex w-full items-center justify-center gap-2 rounded-ios-md bg-accent px-4 py-2.5 text-sm font-semibold text-white shadow-ios-sm transition-all hover:bg-accent/90"
          >
            前往独立项目 <ExternalLink size={15} />
          </a>
        ) : null}

        <div className="rounded-ios-md border border-subtle bg-base p-4 mb-5">
          <div className="flex items-center gap-2 mb-2 text-sm font-medium text-primary">
            <MapPinned size={15} className="text-accent" /> 本地启动
          </div>
          <ol className="text-xs text-muted space-y-1.5 list-decimal list-inside leading-relaxed">
            <li>
              后端：
              <code className="px-1 py-0.5 rounded bg-muted text-primary">
                uv run uvicorn ai_webgis_agent.main:app --port 2024
              </code>
            </li>
            <li>
              前端：
              <code className="px-1 py-0.5 rounded bg-muted text-primary">pnpm dev</code>
            </li>
            <li>回到本页，点下方“重新检测 AI 服务”。</li>
          </ol>
        </div>

        <button
          type="button"
          onClick={onRetry}
          disabled={isRetrying}
          className="w-full inline-flex items-center justify-center gap-2 rounded-ios-md border border-subtle px-4 py-2 text-sm text-primary transition-colors hover:bg-muted disabled:opacity-50"
        >
          <RefreshCw size={15} className={isRetrying ? 'animate-spin' : ''} />
          {isRetrying ? '检测中…' : '重新检测 AI 服务'}
        </button>
      </div>
    </main>
  );
}

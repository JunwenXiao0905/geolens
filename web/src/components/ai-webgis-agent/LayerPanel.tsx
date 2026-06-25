
import { useState } from 'react';
import { ChevronDown, Eye, EyeOff, Layers, Trash2 } from 'lucide-react';
import type { AiWebgisLayerState } from '@/lib/ai-webgis-agent/actions';

interface LayerPanelProps {
  layers: AiWebgisLayerState[];
  onToggleLayer: (layerId: string, visible: boolean) => void;
  onRemoveLayer: (layerId: string) => void;
  /** 紧凑模式（移动端）：更小尺寸 */
  compact?: boolean;
}

function getResultKindLabel(layer: AiWebgisLayerState) {
  if (layer.resultKind === 'generated_analysis') return '生成';
  if (layer.resultKind === 'uploaded_dataset') return '上传';
  if (layer.resultKind === 'runtime_result') return '结果';
  if (layer.resultKind === 'imagery_coverage') return '影像';
  return '源数据';
}

/**
 * 图层管理面板 - 单一结构，内容区可折叠
 */
export function LayerPanel({ layers, onToggleLayer, onRemoveLayer, compact = false }: LayerPanelProps) {
  const [isOpen, setIsOpen] = useState(true);

  return (
    <section className={`absolute z-10 text-primary ${
      compact
        ? 'right-3 top-3 w-[min(200px,calc(100vw-6rem))]'
        : 'right-4 top-4 w-[min(300px,calc(100%-2rem))]'
    }`}>
      <div className={`rounded-lg border border-border bg-elevated shadow-lg overflow-hidden`}>
        {/* 标题栏（始终可见） */}
        <button
          type="button"
          onClick={() => setIsOpen((current) => !current)}
          aria-expanded={isOpen}
          className={`flex items-center gap-2 px-3 text-sm font-medium transition hover:bg-hover ${
            compact ? 'py-2' : 'py-2.5'
          } w-full`}
        >
          <Layers size={compact ? 14 : 16} className="shrink-0 text-muted" aria-hidden="true" />
          <span className="flex-1 text-left">结果</span>
          {layers.length > 0 && (
            <span className="rounded bg-base px-1.5 py-0.5 text-xs text-muted">{layers.length}</span>
          )}
          <ChevronDown
            size={14}
            className={`text-muted transition-transform ${isOpen ? 'rotate-180' : ''}`}
            aria-hidden="true"
          />
        </button>

        {/* 内容区（可折叠） */}
        <div
          className={`overflow-hidden transition-all ${
            isOpen ? 'max-h-[min(360px,calc(100vh-7rem))]' : 'max-h-0'
          }`}
        >
          <div className={`border-t border-border ${compact ? 'p-1.5' : 'p-2'}`}>
            {layers.length === 0 ? (
              <div className={`text-center text-muted ${compact ? 'py-2 text-xs' : 'py-3 text-sm'}`}>
                暂无地图结果
              </div>
            ) : (
              <div className={compact ? 'space-y-0.5' : 'space-y-1'}>
                {layers.map((layer) => (
                  <div
                    key={layer.id}
                    className={`flex items-center justify-between gap-2 rounded-lg px-2 hover:bg-hover ${
                      compact ? 'py-1' : 'py-1.5'
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex min-w-0 items-center gap-1.5">
                        <div className={`truncate font-medium ${
                          compact ? 'text-xs text-primary' : 'text-sm text-primary'
                        }`}>
                          {layer.name}
                        </div>
                        {compact || (
                          <span className={`shrink-0 rounded px-1 py-0.5 text-[11px] font-medium ${
                            layer.resultKind === 'generated_analysis'
                              ? 'bg-warning/10 text-warning'
                              : layer.resultKind === 'uploaded_dataset'
                                ? 'bg-accent/10 text-accent'
                                : layer.resultKind === 'imagery_coverage'
                                  ? 'bg-accent/10 text-accent'
                              : 'bg-success/10 text-success'
                          }`}>
                            {getResultKindLabel(layer)}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1">
                      <button
                        type="button"
                        aria-label={layer.visible ? `隐藏 ${layer.name}` : `显示 ${layer.name}`}
                        onClick={() => onToggleLayer(layer.id, !layer.visible)}
                        className={`flex items-center justify-center rounded text-muted transition hover:bg-hover hover:text-primary ${
                          compact ? 'h-6 w-6' : 'h-7 w-7'
                        }`}
                      >
                        {layer.visible ? (
                          <Eye size={compact ? 13 : 15} aria-hidden="true" />
                        ) : (
                          <EyeOff size={compact ? 13 : 15} aria-hidden="true" />
                        )}
                      </button>
                      {layer.removable && (
                        <button
                          type="button"
                          aria-label={`移除 ${layer.name}`}
                          onClick={() => onRemoveLayer(layer.id)}
                          className={`flex items-center justify-center rounded text-muted transition hover:bg-hover hover:text-error ${
                            compact ? 'h-6 w-6' : 'h-7 w-7'
                          }`}
                        >
                          <Trash2 size={compact ? 13 : 14} aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}

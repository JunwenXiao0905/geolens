
import '@/lib/cesium-config';

import { useEffect, useRef, useState } from 'react';
import * as Cesium from 'cesium';

interface CesiumMapPanelProps {
  onViewerReady: (viewer: Cesium.Viewer, instanceId: string) => void;
  activeInstanceIdRef: { current: string };
}

type BasemapKey = 'cesium-ion' | 'tianditu';
type BasemapLayerGroups = Record<BasemapKey, Cesium.ImageryLayer[]>;

const CESIUM_ION_TOKEN = (import.meta.env.VITE_CESIUM_ION_TOKEN ?? '').trim();
const TIANDITU_TOKEN = (import.meta.env.VITE_TIANDITU_TOKEN ?? '').trim();
const TIANDITU_TILE_SUBDOMAINS = ['0', '1', '2', '3', '4', '5', '6', '7'];
const INITIAL_BASEMAP: BasemapKey = CESIUM_ION_TOKEN ? 'cesium-ion' : 'tianditu';

function createTiandituProvider(layer: 'img' | 'cia', token: string) {
  return new Cesium.WebMapTileServiceImageryProvider({
    url: `https://t{s}.tianditu.gov.cn/${layer}_w/wmts?service=wmts&request=GetTile&version=1.0.0&LAYER=${layer}&tileMatrixSet=w&TileMatrix={TileMatrix}&TileRow={TileRow}&TileCol={TileCol}&style=default&format=tiles&tk=${encodeURIComponent(token)}`,
    layer,
    style: 'default',
    format: 'tiles',
    tileMatrixSetID: 'w',
    maximumLevel: 18,
    subdomains: TIANDITU_TILE_SUBDOMAINS,
    credit: '天地图',
  });
}

function setBasemapLayerVisibility(groups: BasemapLayerGroups, activeBasemap: BasemapKey) {
  Object.entries(groups).forEach(([key, layers]) => {
    layers.forEach((layer) => {
      layer.show = key === activeBasemap;
    });
  });
}

export function CesiumMapPanel({ onViewerReady, activeInstanceIdRef }: CesiumMapPanelProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const viewerRef = useRef<Cesium.Viewer | null>(null);
  const instanceIdRef = useRef('');
  const basemapLayersRef = useRef<BasemapLayerGroups>({
    'cesium-ion': [],
    tianditu: [],
  });
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [basemap, setBasemap] = useState<BasemapKey>(INITIAL_BASEMAP);
  const [basemapError, setBasemapError] = useState<string | null>(null);

  useEffect(() => {
    if (!containerRef.current) return;

    // 生成新的实例 ID 并立即标记为活跃
    const instanceId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
    instanceIdRef.current = instanceId;
    activeInstanceIdRef.current = instanceId;

    const timeoutIds: number[] = [];
    let resizeObserver: ResizeObserver | null = null;
    let viewer: Cesium.Viewer | null = null;
    let removeCesiumLayerErrorListener: (() => void) | null = null;
    const defer = (callback: () => void) => {
      const timeoutId = window.setTimeout(callback, 0);
      timeoutIds.push(timeoutId);
    };

    if (!CESIUM_ION_TOKEN && !TIANDITU_TOKEN) {
      defer(() => {
        setError('缺少 VITE_CESIUM_ION_TOKEN 或 VITE_TIANDITU_TOKEN，无法加载底图。');
        setIsLoading(false);
      });
      return () => {
        timeoutIds.forEach((timeoutId) => window.clearTimeout(timeoutId));
        if (activeInstanceIdRef.current === instanceId) {
          activeInstanceIdRef.current = '';
        }
        if (instanceIdRef.current === instanceId) {
          instanceIdRef.current = '';
        }
      };
    }

    try {
      if (CESIUM_ION_TOKEN) {
        // Token is public/build-time → hit Cesium Ion directly, no server-side proxy.
        Cesium.Ion.defaultAccessToken = CESIUM_ION_TOKEN;
      }

      viewer = new Cesium.Viewer(containerRef.current, {
        animation: false,
        baseLayerPicker: false,
        fullscreenButton: false,
        geocoder: false,
        homeButton: false,
        infoBox: false,
        navigationHelpButton: false,
        sceneModePicker: false,
        selectionIndicator: false,
        shouldAnimate: false,
        timeline: false,
        vrButton: false,
        baseLayer: false,
      });

      const basemapLayers: BasemapLayerGroups = {
        'cesium-ion': [],
        tianditu: [],
      };
      const fallBackFromCesiumIon = () => {
        if (activeInstanceIdRef.current !== instanceId) return;

        if (basemapLayers.tianditu.length > 0) {
          setBasemapLayerVisibility(basemapLayers, 'tianditu');
          setBasemap('tianditu');
          setBasemapError('Cesium Ion 底图加载失败，已切回天地图。请检查 Cesium/Bing 本地代理或 token 权限。');
          viewer?.scene.requestRender();
          return;
        }

        setBasemapError('Cesium Ion 底图加载失败。请检查 Cesium/Bing 本地代理或 token 权限。');
      };

      if (CESIUM_ION_TOKEN) {
        const cesiumLayer = Cesium.ImageryLayer.fromWorldImagery({});
        removeCesiumLayerErrorListener = cesiumLayer.errorEvent.addEventListener(() => {
          defer(fallBackFromCesiumIon);
        });
        viewer.imageryLayers.add(cesiumLayer);
        basemapLayers['cesium-ion'].push(cesiumLayer);

        const ionReadyTimeoutId = window.setTimeout(() => {
          if (!cesiumLayer.ready && cesiumLayer.show) {
            fallBackFromCesiumIon();
          }
        }, 15000);
        timeoutIds.push(ionReadyTimeoutId);
      }

      if (TIANDITU_TOKEN) {
        basemapLayers.tianditu.push(
          viewer.imageryLayers.addImageryProvider(createTiandituProvider('img', TIANDITU_TOKEN)),
          viewer.imageryLayers.addImageryProvider(createTiandituProvider('cia', TIANDITU_TOKEN)),
        );
      }

      basemapLayersRef.current = basemapLayers;
      setBasemapLayerVisibility(basemapLayers, INITIAL_BASEMAP);
      defer(() => {
        setBasemap(INITIAL_BASEMAP);
        setBasemapError(null);
      });

      viewer.camera.setView({
        destination: Cesium.Cartesian3.fromDegrees(116.31, 39.96, 52000),
        orientation: {
          heading: Cesium.Math.toRadians(0),
          pitch: Cesium.Math.toRadians(-55),
          roll: 0,
        },
      });

      viewerRef.current = viewer;
      resizeObserver = new ResizeObserver(() => {
        if (viewer && !viewer.isDestroyed()) {
          viewer.resize();
        }
      });
      resizeObserver.observe(containerRef.current);
      onViewerReady(viewer, instanceId);
      defer(() => {
        if (viewer && !viewer.isDestroyed()) {
          viewer.resize();
        }
      });
      defer(() => setIsLoading(false));
    } catch (caught) {
      defer(() => {
        setError(caught instanceof Error ? caught.message : String(caught));
        setIsLoading(false);
      });
    }

    return () => {
      timeoutIds.forEach((timeoutId) => window.clearTimeout(timeoutId));
      removeCesiumLayerErrorListener?.();
      resizeObserver?.disconnect();

      // 销毁逻辑：
      // 1. 如果这是当前活跃实例，说明组件卸载，先清除活跃标记再销毁
      // 2. 如果这不是当前活跃实例，说明被新实例取代，直接销毁
      if (activeInstanceIdRef.current === instanceId) {
        activeInstanceIdRef.current = '';
      }

      if (viewer && !viewer.isDestroyed()) {
        viewer.destroy();
      }

      if (viewerRef.current === viewer) {
        viewerRef.current = null;
      }
      if (instanceIdRef.current === instanceId) {
        instanceIdRef.current = '';
      }
      viewer = null;
    };
  }, [onViewerReady, activeInstanceIdRef]);

  const handleBasemapChange = (nextBasemap: BasemapKey) => {
    const targetLayers = basemapLayersRef.current[nextBasemap];
    if (targetLayers.length === 0) {
      setBasemapError(nextBasemap === 'cesium-ion' ? 'Cesium Ion 底图未配置。' : '天地图底图未配置。');
      return;
    }
    if (nextBasemap === 'cesium-ion' && targetLayers.some((layer) => !layer.ready)) {
      setBasemapError('Cesium Ion 底图尚未加载成功。请检查 Cesium/Bing 本地代理或 token 权限。');
      return;
    }

    setBasemap(nextBasemap);
    setBasemapError(null);
    setBasemapLayerVisibility(basemapLayersRef.current, nextBasemap);
    viewerRef.current?.scene.requestRender();
  };

  return (
    <section className="relative h-full min-h-0 overflow-hidden bg-slate-950">
      <style>
        {`
          .ai-webgis-cesium-root .cesium-viewer,
          .ai-webgis-cesium-root .cesium-viewer-cesiumWidgetContainer,
          .ai-webgis-cesium-root .cesium-widget,
          .ai-webgis-cesium-root .cesium-widget canvas {
            width: 100% !important;
            height: 100% !important;
          }

          .ai-webgis-cesium-root .cesium-viewer-bottom {
            display: none;
          }
        `}
      </style>
      <div ref={containerRef} className="ai-webgis-cesium-root absolute inset-0" />

      {!error && (
        <div className="absolute left-4 top-4 z-10">
          <div className="flex h-9 overflow-hidden rounded-lg border border-border bg-elevated/95 shadow-lg">
            <button
              type="button"
              className={`min-w-20 px-3 text-xs font-medium transition-colors ${
                basemap === 'cesium-ion' ? 'bg-accent text-white' : 'text-secondary hover:bg-surface'
              } disabled:cursor-not-allowed disabled:opacity-45`}
              aria-pressed={basemap === 'cesium-ion'}
              disabled={!CESIUM_ION_TOKEN}
              onClick={() => handleBasemapChange('cesium-ion')}
              title="切换到 Cesium Ion 影像底图"
            >
              Cesium
            </button>
            <button
              type="button"
              className={`min-w-20 border-l border-border px-3 text-xs font-medium transition-colors ${
                basemap === 'tianditu' ? 'bg-accent text-white' : 'text-secondary hover:bg-surface'
              } disabled:cursor-not-allowed disabled:opacity-45`}
              aria-pressed={basemap === 'tianditu'}
              disabled={!TIANDITU_TOKEN}
              onClick={() => handleBasemapChange('tianditu')}
              title="切换到天地图影像底图"
            >
              天地图
            </button>
          </div>
          {basemapError && (
            <div className="mt-2 max-w-sm rounded-md border border-warning bg-elevated px-3 py-2 text-xs text-warning">
              {basemapError}
            </div>
          )}
        </div>
      )}

      {isLoading && (
        <div className="absolute inset-0 z-20 flex items-center justify-center bg-primary text-sm text-white/75">
          加载 Cesium 地图...
        </div>
      )}

      {error && (
        <div className="absolute inset-0 z-20 flex items-center justify-center bg-primary p-6">
          <div className="max-w-lg rounded-lg border border-error bg-elevated px-4 py-3 text-sm text-error">
            Cesium 初始化失败：{error}
          </div>
        </div>
      )}
    </section>
  );
}

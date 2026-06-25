import type { LoadGeoJsonLayerAction, MapBounds } from './actions';

export interface BoundarySample {
  id: string;
  name: string;
  description: string;
  sourceUrl: string;
  sourceNote: string;
  bounds: MapBounds;
}

export const haidianBoundarySample: BoundarySample = {
  id: 'haidian-boundary',
  name: '北京市海淀区边界',
  description: '用于 AI WebGIS Agent Phase 1 的本地真实区县边界 GeoJSON。',
  sourceUrl: '/data/ai-webgis-agent/haidian-boundary.geojson',
  sourceNote: '数据来自 MIT licensed npm package echarts-china-counties-js@1.0.1，文件路径 src/直辖市/北京/海淀区.geojson。',
  bounds: {
    west: 116.0498046875,
    south: 39.88671875,
    east: 116.3955078125,
    north: 40.1611328125,
  },
};

export function createHaidianBoundaryAction(): LoadGeoJsonLayerAction {
  return {
    type: 'load_geojson_layer',
    layerId: haidianBoundarySample.id,
    layerName: haidianBoundarySample.name,
    source: {
      kind: 'url',
      url: haidianBoundarySample.sourceUrl,
    },
    style: {
      strokeColor: '#14B8A6',
      fillColor: '#0F766E',
      strokeWidth: 3,
      fillOpacity: 0.28,
    },
    bounds: haidianBoundarySample.bounds,
  };
}

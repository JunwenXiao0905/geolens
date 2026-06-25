import assert from 'node:assert/strict';
import { it } from 'vitest';
import { validateMapAction } from './schemas';

it('accepts valid map actions and rejects invalid ones (parity with the former validator)', () => {
  const validLoadAction = {
    type: 'load_geojson_layer',
    layerId: 'haidian-boundary',
    layerName: '北京市海淀区边界',
    source: {
      kind: 'url',
      url: '/data/ai-webgis-agent/haidian-boundary.geojson',
    },
    style: {
      strokeColor: '#14B8A6',
      fillColor: '#0F766E',
      strokeWidth: 3,
      fillOpacity: 0.28,
    },
  };

  assert.equal(validateMapAction(validLoadAction).ok, true);

  assert.equal(
    validateMapAction({
      ...validLoadAction,
      source: {
        kind: 'url',
        url: '/data/ai-webgis-agent/generated/run-1-buffer.geojson',
        metadata: {
          resultKind: 'generated_analysis',
          generated: true,
        },
      },
    }).ok,
    true,
  );

  const singlePointBounds = {
    west: 104.06049786626444,
    south: 30.661417303613167,
    east: 104.06049786626444,
    north: 30.661417303613167,
  };

  assert.equal(
    validateMapAction({
      ...validLoadAction,
      layerId: 'amap-poi-7b3b06c98a4a',
      layerName: '博物馆 POI',
      source: {
        kind: 'url',
        url: '/data/ai-webgis-agent/generated/amap-poi-poi-7b3b06c98a4a.geojson',
        metadata: {
          resultKind: 'generated_analysis',
          datasetId: 'amap_poi_7b3b06c98a4a',
          generated: true,
        },
      },
      bounds: singlePointBounds,
    }).ok,
    true,
  );

  assert.equal(
    validateMapAction({
      type: 'fit_bounds',
      bounds: singlePointBounds,
    }).ok,
    true,
  );

  assert.equal(
    validateMapAction({
      ...validLoadAction,
      source: {
        kind: 'url',
        url: '/data/ai-webgis-agent/uploads/abc123-schools.geojson',
        metadata: {
          resultKind: 'uploaded_dataset',
          datasetId: 'uploaded_abc123',
        },
      },
    }).ok,
    true,
  );

  assert.equal(
    validateMapAction({
      ...validLoadAction,
      layerId: 'runtime-poi-layer',
      layerName: '当前地图结果',
      source: {
        kind: 'url',
        url: '/data/ai-webgis-agent/generated/runtime-poi-layer.geojson',
        metadata: {
          resultKind: 'runtime_result',
          datasetId: 'amap_poi_runtime',
        },
      },
    }).ok,
    true,
  );

  assert.equal(
    validateMapAction({
      ...validLoadAction,
      layerId: 'whu-building-coverage',
      layerName: 'WHU 建筑识别样例影像覆盖面',
      source: {
        kind: 'url',
        url: '/data/ai-webgis-agent/whu-building-coverage.geojson',
        metadata: {
          resultKind: 'imagery_coverage',
          datasetId: 'whu_building_coverage',
          imageryId: 'whu_building_test',
          supportedTasks: ['target_extract_buildings', 'target_describe_view'],
        },
      },
    }).ok,
    true,
  );

  const samWaterLayerResult = validateMapAction({
    ...validLoadAction,
    layerId: 'naip_water_test-water',
    layerName: '识别水体',
    source: {
      kind: 'url',
      url: '/data/ai-webgis-agent/generated/target-recognition/sam-water-naip_water_test-water.geojson',
      metadata: {
        resultKind: 'generated_analysis',
        datasetId: 'naip_water_test_water',
        imageryId: 'naip_water_test',
        sourceModel: 'sam',
        targetClass: 'water',
        sourceViewport: { west: -99.12, south: 47.0, east: -99.118, north: 47.002 },
        sourceRoi: {
          bounds: { west: -99.12, south: 47.0, east: -99.118, north: 47.002 },
          width: 152,
          height: 221,
          pixelCount: 33592,
          areaSqKm: 0.034,
        },
        generated: true,
      },
    },
  }).ok;
  assert.equal(samWaterLayerResult, true);

  const moondreamLayerResult = validateMapAction({
    ...validLoadAction,
    layerId: 'moondream-water',
    layerName: 'Moondream 水体图层',
    source: {
      kind: 'url',
      url: '/data/ai-webgis-agent/generated/target-recognition/moondream-water.geojson',
      metadata: {
        resultKind: 'generated_analysis',
        imageryId: 'naip_water_test',
        sourceModel: 'moondream',
        targetClass: 'water',
        generated: true,
      },
    },
  });
  assert.equal(moondreamLayerResult.ok, false);
  assert.match(moondreamLayerResult.errors.join('\n'), /moondream/);

  assert.equal(
    validateMapAction({
      type: 'show_analysis_summary',
      title: '当前视角描述',
      summary: '当前 NAIP 视角内可见水体，适合进行水体识别 QA。',
      metrics: [
        { label: '影像', value: 'naip_water_test' },
        { label: '模型', value: 'moondream' },
        { label: '预览尺寸', value: '512x486' },
      ],
    }).ok,
    true,
  );

  const invalidCoverageMetadataResult = validateMapAction({
    ...validLoadAction,
    source: {
      kind: 'url',
      url: '/data/ai-webgis-agent/whu-building-coverage.geojson',
      metadata: {
        resultKind: 'imagery_coverage',
        imageryId: '',
        supportedTasks: ['target_extract_buildings', ''],
      },
    },
  });
  assert.equal(invalidCoverageMetadataResult.ok, false);
  assert.match(invalidCoverageMetadataResult.errors.join('\n'), /imageryId/);
  assert.match(invalidCoverageMetadataResult.errors.join('\n'), /supportedTasks/);

  const invalidMetadataResult = validateMapAction({
    ...validLoadAction,
    source: {
      kind: 'url',
      url: '/data/ai-webgis-agent/generated/run-1-buffer.geojson',
      metadata: {
        resultKind: 'temporary',
      },
    },
  });
  assert.equal(invalidMetadataResult.ok, false);
  assert.match(invalidMetadataResult.errors.join('\n'), /resultKind/);

  const invalidLoadAction = {
    type: 'load_geojson_layer',
    layerName: '缺少 layerId',
    source: {
      kind: 'url',
      url: '/data/ai-webgis-agent/haidian-boundary.geojson',
    },
    style: {
      strokeColor: '#14B8A6',
      fillColor: '#0F766E',
      strokeWidth: 3,
      fillOpacity: 0.28,
    },
  };

  const invalidResult = validateMapAction(invalidLoadAction);
  assert.equal(invalidResult.ok, false);
  assert.match(invalidResult.errors.join('\n'), /layerId/);

  assert.equal(
    validateMapAction({
      type: 'fit_bounds',
      bounds: { west: 116.04, south: 39.88, east: 116.4, north: 40.17 },
    }).ok,
    true,
  );

  assert.equal(
    validateMapAction({
      type: 'fit_bounds',
      bounds: { west: -180, south: -90, east: 180, north: 90 },
      padding: 0,
    }).ok,
    true,
  );

  const reversedBoundsResult = validateMapAction({
    type: 'fit_bounds',
    bounds: { west: 120, south: 39, east: 116, north: 40 },
  });
  assert.equal(reversedBoundsResult.ok, false);
  assert.match(reversedBoundsResult.errors.join('\n'), /west/);

  assert.equal(
    validateMapAction({
      type: 'delete_everything',
    }).ok,
    false,
  );
});

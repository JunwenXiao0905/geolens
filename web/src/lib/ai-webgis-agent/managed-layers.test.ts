import assert from 'node:assert/strict';
import { it } from 'vitest';
import {
  applyManagedLayerRemoval,
  createManagedLayerFromAction,
  inferLayerResultKind,
  updateManagedLayerVisibility,
  upsertManagedLayer,
} from './managed-layers';
import { useMapStore } from './store';

it('managed-layer helpers classify and mutate layers correctly', async () => {
  const staticAction = {
    type: 'load_geojson_layer' as const,
    layerId: 'haidian-boundary',
    layerName: '海淀区边界',
    source: {
      kind: 'url' as const,
      url: '/data/ai-webgis-agent/haidian-boundary.geojson',
      metadata: { datasetId: 'haidian_boundary' },
    },
    style: { strokeColor: '#14B8A6', fillColor: '#0F766E', strokeWidth: 3, fillOpacity: 0.28 },
  };

  const staticLayer = createManagedLayerFromAction(staticAction);
  assert.deepEqual(staticLayer, {
    id: 'haidian-boundary',
    name: '海淀区边界',
    visible: true,
    source: '/data/ai-webgis-agent/haidian-boundary.geojson',
    resultKind: 'static_dataset',
    removable: true,
    datasetId: 'haidian_boundary',
  });

  const generatedAction = {
    ...staticAction,
    layerId: 'run-1-haidian-school-poi-buffer',
    layerName: '海淀学校 1000 米缓冲区',
    source: { kind: 'url' as const, url: '/data/ai-webgis-agent/generated/run-1-haidian-school-poi-buffer.geojson' },
  };
  assert.equal(inferLayerResultKind(generatedAction), 'generated_analysis');
  assert.equal(createManagedLayerFromAction(generatedAction).resultKind, 'generated_analysis');

  const uploadedAction = {
    ...staticAction,
    layerId: 'uploaded-schools',
    layerName: '上传学校数据',
    source: {
      kind: 'url' as const,
      url: '/data/ai-webgis-agent/uploads/abc123-schools.geojson',
      metadata: { datasetId: 'uploaded_abc123', resultKind: 'uploaded_dataset' as const },
    },
  };
  assert.equal(inferLayerResultKind(uploadedAction), 'uploaded_dataset');
  assert.equal(createManagedLayerFromAction(uploadedAction).resultKind, 'uploaded_dataset');

  const explicitGeneratedAction = {
    ...staticAction,
    source: {
      kind: 'url' as const,
      url: '/data/ai-webgis-agent/results/custom.geojson',
      metadata: { resultKind: 'generated_analysis' as const },
    },
  };
  assert.equal(inferLayerResultKind(explicitGeneratedAction), 'generated_analysis');

  const runtimeResultAction = {
    ...staticAction,
    layerId: 'runtime-poi-result',
    layerName: '当前博物馆 POI 结果',
    source: {
      kind: 'url' as const,
      url: '/data/ai-webgis-agent/generated/runtime-poi-result.geojson',
      metadata: { datasetId: 'amap_poi_runtime', resultKind: 'runtime_result' as const },
    },
  };
  const runtimeResultLayer = createManagedLayerFromAction(runtimeResultAction);
  assert.equal(runtimeResultLayer.name, '当前博物馆 POI 结果');
  assert.equal(runtimeResultLayer.resultKind, 'runtime_result');
  assert.equal(runtimeResultLayer.removable, true);
  assert.equal(runtimeResultLayer.datasetId, 'amap_poi_runtime');

  const coverageAction = {
    ...staticAction,
    layerId: 'whu-building-coverage',
    layerName: 'WHU 建筑识别样例影像覆盖面',
    source: {
      kind: 'url' as const,
      url: '/data/ai-webgis-agent/whu-building-coverage.geojson',
      metadata: {
        datasetId: 'whu_building_coverage',
        resultKind: 'imagery_coverage' as const,
        imageryId: 'whu_building_test',
        supportedTasks: ['target_extract_buildings', 'target_describe_view'],
      },
    },
  };
  const coverageLayer = createManagedLayerFromAction(coverageAction);
  assert.equal(inferLayerResultKind(coverageAction), 'imagery_coverage');
  assert.equal(coverageLayer.resultKind, 'imagery_coverage');
  assert.equal(coverageLayer.datasetId, 'whu_building_coverage');
  assert.equal(coverageLayer.imageryId, 'whu_building_test');
  assert.deepEqual(coverageLayer.supportedTasks, ['target_extract_buildings', 'target_describe_view']);

  const samWaterAction = {
    ...staticAction,
    layerId: 'naip_water_test-water',
    layerName: '识别水体',
    source: {
      kind: 'url' as const,
      url: '/data/ai-webgis-agent/generated/target-recognition/sam-water-naip_water_test-water.geojson',
      metadata: {
        datasetId: 'naip_water_test_water',
        resultKind: 'generated_analysis' as const,
        imageryId: 'naip_water_test',
        sourceModel: 'sam',
        targetClass: 'water',
        sourceViewport: { west: -99.12, south: 47.0, east: -99.118, north: 47.002 },
        sourceRoi: {
          bounds: { west: -99.12, south: 47.0, east: -99.118, north: 47.002 },
          width: 152, height: 221, pixelCount: 33592, areaSqKm: 0.034,
        },
        generated: true,
      },
    },
  };
  const samWaterLayer = createManagedLayerFromAction(samWaterAction);
  assert.equal(samWaterLayer.resultKind, 'generated_analysis');
  assert.equal(samWaterLayer.imageryId, 'naip_water_test');
  assert.equal(samWaterLayer.sourceModel, 'sam');
  assert.equal(samWaterLayer.targetClass, 'water');
  assert.deepEqual(samWaterLayer.sourceViewport, samWaterAction.source.metadata!.sourceViewport);
  assert.deepEqual(samWaterLayer.sourceRoi, samWaterAction.source.metadata!.sourceRoi);

  const layers = upsertManagedLayer([], staticLayer);
  assert.equal(layers.length, 1);
  assert.equal(layers[0].visible, true);

  const hiddenLayers = updateManagedLayerVisibility(layers, 'haidian-boundary', false);
  assert.equal(hiddenLayers[0].visible, false);

  const removedLayers = applyManagedLayerRemoval(hiddenLayers, {
    ok: true,
    layerId: 'haidian-boundary',
    layerName: '海淀区边界',
    message: 'Removed layer: 海淀区边界',
  });
  assert.deepEqual(removedLayers, []);

  const preservedLayers = applyManagedLayerRemoval(hiddenLayers, {
    ok: false,
    layerId: 'haidian-boundary',
    message: 'Layer removal failed: 海淀区边界',
    errors: ['Cesium refused to remove data source'],
  });
  assert.deepEqual(preservedLayers, hiddenLayers);

  let executorCleared = false;
  const fakeExecutor = {
    getLayerStates() {
      return [staticLayer, runtimeResultLayer];
    },
    async clearManagedLayers() {
      executorCleared = true;
    },
    async execute() {
      return { ok: true, message: 'ok' };
    },
    async removeLayer(layerId: string) {
      return { ok: true, layerId, layerName: layerId, message: 'removed' };
    },
  };

  useMapStore.setState({ executor: fakeExecutor as any, layers: fakeExecutor.getLayerStates() });
  assert.equal(useMapStore.getState().layers.length, 2);
  await fakeExecutor.clearManagedLayers();
  useMapStore.getState().updateLayers([]);
  assert.equal(executorCleared, true);
  assert.deepEqual(useMapStore.getState().layers, []);

  useMapStore.setState({
    executor: null,
    layers: [coverageLayer],
    camera: { lng: 116.4, lat: 39.9, zoom: 10, heading: 0, pitch: -90 },
    viewer: {
      isDestroyed: () => false,
      camera: {
        positionCartographic: { longitude: Math.PI / 2, latitude: Math.PI / 4 },
        heading: Math.PI,
        pitch: -Math.PI / 2,
        computeViewRectangle: () => ({
          west: Math.PI / 3, south: Math.PI / 6, east: Math.PI / 2, north: Math.PI / 4,
        }),
      },
      scene: { globe: { ellipsoid: {} } },
    } as any,
  });
  const snapshot = useMapStore.getState().getState();
  assert.equal(snapshot.layers[0].imageryId, 'whu_building_test');
  assert.deepEqual(snapshot.viewport, {
    west: 59.99999999999999, south: 29.999999999999996, east: 90, north: 45,
  });
  assert.equal(snapshot.camera.lng, 90);
  assert.equal(snapshot.camera.lat, 45);
});

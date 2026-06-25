import '@/lib/cesium-config';

import * as Cesium from 'cesium';
import type {
  AiWebgisLayerState,
  MapAction,
  POISearchResultAction,
  RouteLayerAction,
  RequestLocationAction,
  POIItem,
  FlyToAction,
  AddPolygonAction,
  RemoveLayerAction,
  MeasureDistanceAction,
  MapBounds,
} from './actions';
import { validateMapAction } from './schemas';
import { createManagedLayerFromAction } from './managed-layers';
import { transformPolyline, transformLocation } from './coord-transform';

export interface CesiumActionSuccess {
  ok: true;
  actionType: MapAction['type'];
  message: string;
  layer?: AiWebgisLayerState;
}

export interface CesiumActionFailure {
  ok: false;
  actionType?: string;
  message: string;
  errors: string[];
}

export type CesiumActionResult = CesiumActionSuccess | CesiumActionFailure;

export interface CesiumLayerRemovalSuccess {
  ok: true;
  layerId: string;
  layerName: string;
  message: string;
}

export interface CesiumLayerRemovalFailure {
  ok: false;
  layerId: string;
  message: string;
  errors: string[];
}

export type CesiumLayerRemovalResult = CesiumLayerRemovalSuccess | CesiumLayerRemovalFailure;

const MIN_FIT_BOUNDS_SPAN_DEGREES = 0.02;

function expandSpanForCamera(min: number, max: number, lower: number, upper: number): [number, number] {
  if (max > min) return [min, max];

  const center = (min + max) / 2;
  const halfSpan = Math.max((max - min) / 2, MIN_FIT_BOUNDS_SPAN_DEGREES / 2);
  let nextMin = Math.max(lower, center - halfSpan);
  let nextMax = Math.min(upper, center + halfSpan);

  if (nextMin === nextMax) {
    if (nextMin <= lower) nextMax = Math.min(upper, nextMin + MIN_FIT_BOUNDS_SPAN_DEGREES);
    else nextMin = Math.max(lower, nextMax - MIN_FIT_BOUNDS_SPAN_DEGREES);
  }

  return [nextMin, nextMax];
}

function expandBoundsForCamera(bounds: MapBounds): MapBounds {
  const [west, east] = expandSpanForCamera(bounds.west, bounds.east, -180, 180);
  const [south, north] = expandSpanForCamera(bounds.south, bounds.north, -90, 90);
  return { west, south, east, north };
}

export class CesiumActionExecutor {
  private readonly dataSources = new Map<string, Cesium.DataSource>();
  private readonly layerStates = new Map<string, AiWebgisLayerState>();
  private readonly managedEntityIds = new Set<string>();

  constructor(private readonly viewer: Cesium.Viewer) {}

  async execute(rawAction: unknown): Promise<CesiumActionResult> {
    // 检查 viewer 是否已销毁
    if (this.viewer.isDestroyed()) {
      return {
        ok: false,
        message: 'Cesium viewer 已销毁，无法执行操作。',
        errors: ['Viewer destroyed'],
      };
    }

    const validation = validateMapAction(rawAction);

    if (!validation.ok) {
      const actionType = typeof rawAction === 'object' && rawAction !== null && 'type' in rawAction
        ? String((rawAction as { type?: unknown }).type)
        : undefined;

      return {
        ok: false,
        actionType,
        message: 'Action validation failed. Cesium map was not modified.',
        errors: validation.errors,
      };
    }

    const action = validation.action;

    try {
      switch (action.type) {
        case 'load_geojson_layer':
          return await this.loadGeoJsonLayer(action);
        case 'fit_bounds':
          return await this.fitBounds(action);
        case 'set_layer_visibility':
          return this.setLayerVisibility(action);
        case 'show_analysis_summary':
          return {
            ok: true,
            actionType: action.type,
            message: action.summary,
          };
        case 'poi_search_result':
          return await this.handlePOISearchResult(action);
        case 'route_layer':
          return await this.loadRouteLayer(action);
        case 'request_location':
          return this.handleRequestLocation(action);
        case 'mark_location':
          return this.handleMarkLocation(action);
        case 'fly_to':
          return this.flyTo(action);
        case 'add_polygon':
          return this.addPolygon(action);
        case 'remove_layer':
          return this.handleRemoveLayer(action);
        case 'measure_distance':
          return this.measureDistance(action);
      }
    } catch (error) {
      return {
        ok: false,
        actionType: action.type,
        message: `Failed to execute ${action.type}.`,
        errors: [error instanceof Error ? error.message : String(error)],
      };
    }
  }

  getLayerStates(): AiWebgisLayerState[] {
    return Array.from(this.layerStates.values()).map((layer) => {
      const dataSource = this.dataSources.get(layer.id);
      return {
        ...layer,
        visible: dataSource?.show ?? layer.visible,
      };
    });
  }

  async removeLayer(layerId: string): Promise<CesiumLayerRemovalResult> {
    const dataSource = this.dataSources.get(layerId);
    const layer = this.layerStates.get(layerId);

    if (!dataSource || !layer) {
      return {
        ok: false,
        layerId,
        message: `Layer not found: ${layerId}`,
        errors: [`No Cesium data source registered for layerId "${layerId}"`],
      };
    }

    try {
      const removed = await this.viewer.dataSources.remove(dataSource, true);
      if (!removed) {
        return {
          ok: false,
          layerId,
          message: `Layer removal failed: ${layer.name}`,
          errors: [`Cesium refused to remove data source for layerId "${layerId}"`],
        };
      }

      this.dataSources.delete(layerId);
      this.layerStates.delete(layerId);

      return {
        ok: true,
        layerId,
        layerName: layer.name,
        message: `Removed layer: ${layer.name}`,
      };
    } catch (error) {
      return {
        ok: false,
        layerId,
        message: `Layer removal failed: ${layer.name}`,
        errors: [error instanceof Error ? error.message : String(error)],
      };
    }
  }

  destroy(): void {
    this.dataSources.clear();
    this.layerStates.clear();
    this.routeStates.clear();
    this.managedEntityIds.clear();
  }

  async clearManagedLayers(): Promise<void> {
    if (!this.viewer.isDestroyed()) {
      // 兜底:删 viewer 上所有 dataSource。executor 重建(handleViewerReady new executor)
      // 或 replay 重复加载会留下不在 dataSources map 的"孤儿" dataSource,只遍历 map 删不到,
      // 导致清空对话后地图仍残留图层。demo 的 dataSource 全是 agent managed,删所有安全。
      const dataSources = this.viewer.dataSources;
      for (let i = dataSources.length - 1; i >= 0; i--) {
        dataSources.remove(dataSources.get(i), true);
      }

      for (const layerId of this.layerStates.keys()) {
        const entity = this.viewer.entities.getById(layerId);
        if (entity) this.viewer.entities.remove(entity);
      }

      for (const entityId of this.managedEntityIds) {
        const entity = this.viewer.entities.getById(entityId);
        if (entity) this.viewer.entities.remove(entity);
      }
    }

    this.dataSources.clear();
    this.layerStates.clear();
    this.routeStates.clear();
    this.managedEntityIds.clear();
  }

  private async loadGeoJsonLayer(action: Extract<MapAction, { type: 'load_geojson_layer' }>): Promise<CesiumActionResult> {
    const oldDataSource = this.dataSources.get(action.layerId);
    if (oldDataSource) {
      await this.viewer.dataSources.remove(oldDataSource, true);
      this.dataSources.delete(action.layerId);
      this.layerStates.delete(action.layerId);
    }
    // 兜底:executor 重建(handleViewerReady new executor)后 dataSources map 是空的,
    // 但 viewer 可能残留同名旧 dataSource(孤儿)。按 layerName 从 viewer 清掉,
    // 否则 replay 会再 load 一份,地图出现双份图层。
    for (const orphan of this.viewer.dataSources.getByName(action.layerName)) {
      await this.viewer.dataSources.remove(orphan, true);
    }

    const dataSource = await Cesium.GeoJsonDataSource.load(action.source.url, {
      clampToGround: false,
      stroke: Cesium.Color.fromCssColorString(action.style.strokeColor),
      fill: Cesium.Color.fromCssColorString(action.style.fillColor).withAlpha(action.style.fillOpacity),
      strokeWidth: action.style.strokeWidth,
    });

    dataSource.name = action.layerName;
    dataSource.show = true;

    await this.viewer.dataSources.add(dataSource);
    this.dataSources.set(action.layerId, dataSource);
    const layer = createManagedLayerFromAction(action);
    this.layerStates.set(action.layerId, layer);

    return {
      ok: true,
      actionType: action.type,
      message: `Loaded GeoJSON layer: ${action.layerName}`,
      layer,
    };
  }

  private async fitBounds(action: Extract<MapAction, { type: 'fit_bounds' }>): Promise<CesiumActionResult> {
    const { west, south, east, north } = expandBoundsForCamera(action.bounds);
    const paddingRatio = Math.min(action.padding ?? 0, 200) / 1000;
    const longitudePadding = (east - west) * paddingRatio;
    const latitudePadding = (north - south) * paddingRatio;
    const rectangle = Cesium.Rectangle.fromDegrees(
      west - longitudePadding,
      south - latitudePadding,
      east + longitudePadding,
      north + latitudePadding,
    );

    await new Promise<void>((resolve) => {
      this.viewer.camera.flyTo({
        destination: rectangle,
        duration: 0.8,
        complete: resolve,
        cancel: resolve,
      });
    });

    return {
      ok: true,
      actionType: action.type,
      message: `Camera fitted to bounds ${west.toFixed(4)}, ${south.toFixed(4)}, ${east.toFixed(4)}, ${north.toFixed(4)}`,
    };
  }

  private setLayerVisibility(action: Extract<MapAction, { type: 'set_layer_visibility' }>): CesiumActionResult {
    const dataSource = this.dataSources.get(action.layerId);

    if (!dataSource) {
      return {
        ok: false,
        actionType: action.type,
        message: `Layer not found: ${action.layerId}`,
        errors: [`No Cesium data source registered for layerId "${action.layerId}"`],
      };
    }

    dataSource.show = action.visible;
    const currentLayer = this.layerStates.get(action.layerId);
    const layer = currentLayer
      ? { ...currentLayer, visible: action.visible }
      : {
        id: action.layerId,
        name: dataSource.name || action.layerId,
        visible: action.visible,
        source: action.layerId,
        resultKind: 'static_dataset' as const,
        removable: true,
      };
    this.layerStates.set(action.layerId, layer);

    return {
      ok: true,
      actionType: action.type,
      message: `Layer ${action.layerId} is now ${action.visible ? 'visible' : 'hidden'}`,
      layer,
    };
  }

  private async handlePOISearchResult(action: Extract<MapAction, { type: 'poi_search_result' }>): Promise<CesiumActionResult> {
    const layerId = action.layerId ?? `poi-${action.query}-${action.location || 'all'}`;
    const layerName = action.layerName ?? `${action.query} POI`;
    const oldDataSource = this.dataSources.get(layerId);
    if (oldDataSource) {
      await this.viewer.dataSources.remove(oldDataSource, true);
      this.dataSources.delete(layerId);
      this.layerStates.delete(layerId);
    }

    const dataSource = new Cesium.CustomDataSource(layerName);
    dataSource.name = layerName;

    // POI数据来自高德API，使用GCJ-02坐标系
    const needsTransform = true; // 高德POI始终使用GCJ-02

    // 为每个POI创建点位实体
    const poiIds: string[] = [];
    const positions: Cesium.Cartesian3[] = [];

    for (const poi of action.pois) {
      if (!poi.location) continue;

      const location = needsTransform ? transformLocation(poi.location) : poi.location;
      const [lng, lat] = location.split(',');
      const lngNum = parseFloat(lng);
      const latNum = parseFloat(lat);

      if (!lngNum || !latNum || isNaN(lngNum) || isNaN(latNum)) continue;

      const poiId = `${layerId}-${poi.id || poiIds.length}`;
      poiIds.push(poiId);
      positions.push(Cesium.Cartesian3.fromDegrees(lngNum, latNum));

      dataSource.entities.add({
        id: poiId,
        name: poi.name,
        position: Cesium.Cartesian3.fromDegrees(lngNum, latNum),
        point: {
          pixelSize: 10,
          color: Cesium.Color.RED.withAlpha(0.8),
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 2,
          heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
        },
        label: {
          text: poi.name,
          font: '14px sans-serif',
          fillColor: Cesium.Color.WHITE,
          outlineColor: Cesium.Color.BLACK,
          outlineWidth: 2,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -15),
          heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
          showBackground: true,
          backgroundColor: Cesium.Color.fromCssColorString('#333333').withAlpha(0.7),
        },
        description: this._buildPOIDescription(poi),
      });
    }

    await this.viewer.dataSources.add(dataSource);
    this.dataSources.set(layerId, dataSource);

    const layer: AiWebgisLayerState = {
      id: layerId,
      name: layerName,
      visible: true,
      source: action.location || action.query,
      resultKind: 'runtime_result',
      removable: true,
    };
    this.layerStates.set(layerId, layer);

    // 自动缩放到POI区域
    if (positions.length > 0) {
      const rectangle = Cesium.Rectangle.fromCartesianArray(positions);
      this.viewer.camera.flyTo({
        destination: rectangle,
        duration: 1.5,
      });
    }

    return {
      ok: true,
      actionType: action.type,
      message: `在地图上标记了 ${poiIds.length} 个POI点位`,
      layer,
    };
  }

  private _buildPOIDescription(poi: POIItem): string {
    const parts = [
      `<b>${poi.name}</b>`,
      poi.address ? `地址: ${poi.address}` : '',
      poi.rating ? `评分: ${poi.rating}` : '',
      poi.cost ? `人均: ¥${poi.cost}` : '',
      poi.distance ? `距离: ${poi.distance}米` : '',
    ];
    return parts.filter(Boolean).join('<br>');
  }

  private async loadRouteLayer(action: Extract<MapAction, { type: 'route_layer' }>): Promise<CesiumActionResult> {
    const oldDataSource = this.dataSources.get(action.routeId);
    if (oldDataSource) {
      await this.viewer.dataSources.remove(oldDataSource, true);
      this.dataSources.delete(action.routeId);
      this.layerStates.delete(action.routeId);
    }

    const dataSource = new Cesium.CustomDataSource(action.routeName);
    dataSource.name = action.routeName;

    // 只有明确标记 coordSystem='gcj02' 的才转换坐标
    // 默认（undefined）或 'wgs84' 都不转换
    const needsTransform = action.coordSystem === 'gcj02';

    const polyline = needsTransform ? transformPolyline(action.polyline) : action.polyline;

    // Parse polyline coordinates
    const coordinates: number[] = [];
    for (const coordPair of polyline.split(';')) {
      const [lng, lat] = coordPair.split(',');
      if (lng && lat) {
        coordinates.push(parseFloat(lng), parseFloat(lat));
      }
    }

    // Create route positions
    const positions: Cesium.Cartesian3[] = [];
    for (let i = 0; i < coordinates.length; i += 2) {
      positions.push(Cesium.Cartesian3.fromDegrees(coordinates[i], coordinates[i + 1]));
    }

    // 不同出行方式使用不同颜色
    const modeColors: Record<string, string> = {
      driving: '#3B82F6',   // 蓝色 - 驾车
      walking: '#22C55E',   // 绿色 - 步行
      transit: '#F97316',   // 橙色 - 公交地铁
    };
    const routeColor = modeColors[action.mode ?? 'driving'] ?? '#3B82F6';

    // Add route polyline entity
    dataSource.entities.add({
      id: action.routeId,
      name: action.routeName,
      polyline: {
        positions: positions,
        width: 5,
        material: Cesium.Color.fromCssColorString(routeColor).withAlpha(0.8),
        clampToGround: true,
      },
    });

    // Add origin marker
    if (action.origin.location) {
      const originLocation = needsTransform ? transformLocation(action.origin.location) : action.origin.location;
      const [lng, lat] = originLocation.split(',');
      dataSource.entities.add({
        id: `${action.routeId}-origin`,
        name: `起点: ${action.origin.name}`,
        position: Cesium.Cartesian3.fromDegrees(
          parseFloat(lng),
          parseFloat(lat)
        ),
        point: {
          pixelSize: 12,
          color: Cesium.Color.GREEN,
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 2,
        },
        label: {
          text: '起',
          font: '14px sans-serif',
          fillColor: Cesium.Color.WHITE,
          outlineColor: Cesium.Color.BLACK,
          outlineWidth: 2,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -15),
        },
      });
    }

    // Add destination marker
    if (action.destination.location) {
      const destLocation = needsTransform ? transformLocation(action.destination.location) : action.destination.location;
      const [lng, lat] = destLocation.split(',');
      dataSource.entities.add({
        id: `${action.routeId}-destination`,
        name: `终点: ${action.destination.name}`,
        position: Cesium.Cartesian3.fromDegrees(
          parseFloat(lng),
          parseFloat(lat)
        ),
        point: {
          pixelSize: 12,
          color: Cesium.Color.RED,
          outlineColor: Cesium.Color.WHITE,
          outlineWidth: 2,
        },
        label: {
          text: '终',
          font: '14px sans-serif',
          fillColor: Cesium.Color.WHITE,
          outlineColor: Cesium.Color.BLACK,
          outlineWidth: 2,
          style: Cesium.LabelStyle.FILL_AND_OUTLINE,
          verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
          pixelOffset: new Cesium.Cartesian2(0, -15),
        },
      });
    }

    await this.viewer.dataSources.add(dataSource);
    this.dataSources.set(action.routeId, dataSource);

    // Fly to route bounds
    if (positions.length > 0) {
      const boundingSphere = Cesium.BoundingSphere.fromPoints(positions);
      this.viewer.camera.flyToBoundingSphere(boundingSphere, {
        duration: 0.8,
        offset: new Cesium.HeadingPitchRange(0, -Math.PI / 4, boundingSphere.radius * 2),
      });
    }

    // Store route state
    this.routeStates.set(action.routeId, {
      id: action.routeId,
      name: action.routeName,
      distance: action.distance,
      duration: action.duration,
    });

    const layer: AiWebgisLayerState = {
      id: action.routeId,
      name: action.routeName,
      visible: true,
      source: `${action.origin.name} → ${action.destination.name}`,
      resultKind: 'runtime_result',
      removable: true,
    };
    this.layerStates.set(action.routeId, layer);

    const durationMin = Math.round(action.duration / 60);
    const modeLabels: Record<string, string> = {
      driving: '驾车',
      walking: '步行',
      transit: '公交',
    };
    const modeLabel = modeLabels[action.mode ?? 'driving'] ?? '驾车';
    return {
      ok: true,
      actionType: action.type,
      message: `${modeLabel}路线已加载：${action.distance}米，约${durationMin}分钟`,
      layer,
    };
  }

  private handleRequestLocation(action: Extract<MapAction, { type: 'request_location' }>): CesiumActionResult {
    // Location request is handled by frontend components
    return {
      ok: true,
      actionType: action.type,
      message: action.reason,
    };
  }

  private handleMarkLocation(action: Extract<MapAction, { type: 'mark_location' }>): CesiumActionResult {
    // Parse location string "lng,lat"
    let location = action.location;
    const parts = location.split(',');
    if (parts.length !== 2) {
      return {
        ok: false,
        actionType: action.type,
        message: 'Invalid location format',
        errors: ['Location must be in "lng,lat" format'],
      };
    }

    let lng = parseFloat(parts[0]);
    let lat = parseFloat(parts[1]);

    if (isNaN(lng) || isNaN(lat)) {
      return {
        ok: false,
        actionType: action.type,
        message: 'Invalid coordinates',
        errors: ['Coordinates must be valid numbers'],
      };
    }

    // Transform GCJ-02 to WGS-84 if needed (default is gcj02 for Amap data)
    const needsTransform = action.coordSystem !== 'wgs84';
    if (needsTransform) {
      const transformed = transformLocation(`${lng},${lat}`);
      const [transLng, transLat] = transformed.split(',');
      lng = parseFloat(transLng);
      lat = parseFloat(transLat);
    }

    // Create unique ID for this marker
    const markId = `mark-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;

    // Add entity to viewer
    this.viewer.entities.add({
      id: markId,
      name: action.name,
      position: Cesium.Cartesian3.fromDegrees(lng, lat),
      point: {
        pixelSize: 12,
        color: Cesium.Color.BLUE.withAlpha(0.8),
        outlineColor: Cesium.Color.WHITE,
        outlineWidth: 2,
        heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
      },
      label: {
        text: action.name,
        font: '14px sans-serif',
        fillColor: Cesium.Color.WHITE,
        outlineColor: Cesium.Color.BLACK,
        outlineWidth: 2,
        style: Cesium.LabelStyle.FILL_AND_OUTLINE,
        verticalOrigin: Cesium.VerticalOrigin.BOTTOM,
        pixelOffset: new Cesium.Cartesian2(0, -12),
        heightReference: Cesium.HeightReference.CLAMP_TO_GROUND,
      },
      description: action.description || `坐标: ${lng.toFixed(4)}, ${lat.toFixed(4)}`,
    });
    this.managedEntityIds.add(markId);

    // Fly to the marked location
    this.viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(lng, lat, 5000),
      duration: 1.5,
    });

    return {
      ok: true,
      actionType: action.type,
      message: `已在地图上标注 ${action.name}`,
    };
  }

  private flyTo(action: Extract<MapAction, { type: 'fly_to' }>): CesiumActionResult {
    this.viewer.camera.flyTo({
      destination: Cesium.Cartesian3.fromDegrees(action.lng, action.lat, action.height),
      duration: action.duration ?? 2,
    });
    return {
      ok: true,
      actionType: 'fly_to',
      message: `飞行至 (${action.lng}, ${action.lat})`,
    };
  }

  private addPolygon(action: Extract<MapAction, { type: 'add_polygon' }>): CesiumActionResult {
    const positions = action.coordinates.map(([lng, lat]) =>
      Cesium.Cartesian3.fromDegrees(lng, lat)
    );

    const entity = this.viewer.entities.add({
      id: action.id,
      polygon: {
        hierarchy: new Cesium.PolygonHierarchy(positions),
        material: Cesium.Color.fromCssColorString(action.style?.fill ?? '#FF0000').withAlpha(0.5),
        outline: true,
        outlineColor: Cesium.Color.fromCssColorString(action.style?.stroke ?? '#000000'),
        outlineWidth: action.style?.strokeWidth ?? 2,
      },
    });

    const layerState: AiWebgisLayerState = {
      id: action.id,
      name: `Polygon ${action.id}`,
      visible: true,
      source: 'entity',
      resultKind: 'generated_analysis',
      removable: true,
    };

    this.layerStates.set(action.id, layerState);

    return {
      ok: true,
      actionType: 'add_polygon',
      message: `多边形 ${action.id} 已添加`,
      layer: layerState,
    };
  }

  private handleRemoveLayer(action: Extract<MapAction, { type: 'remove_layer' }>): CesiumActionResult {
    const layerId = action.layerId;

    // Try to remove from dataSources
    const dataSource = this.viewer.dataSources.getByName(layerId)[0];
    if (dataSource) {
      this.viewer.dataSources.remove(dataSource, true);
      this.dataSources.delete(layerId);
    }

    // Try to remove from entities
    const entity = this.viewer.entities.getById(layerId);
    if (entity) {
      this.viewer.entities.remove(entity);
    }

    // Update layerStates
    const layerName = this.layerStates.get(layerId)?.name ?? layerId;
    this.layerStates.delete(layerId);

    return {
      ok: true,
      actionType: 'remove_layer',
      message: `图层 ${layerName} 已删除`,
    };
  }

  private measureDistance(action: Extract<MapAction, { type: 'measure_distance' }>): CesiumActionResult {
    const fromPoint = Cesium.Cartesian3.fromDegrees(action.from.lng, action.from.lat);
    const toPoint = Cesium.Cartesian3.fromDegrees(action.to.lng, action.to.lat);

    const distance = Cesium.Cartesian3.distance(fromPoint, toPoint);

    // Draw line
    const measureId = `measure-${Date.now()}`;
    this.viewer.entities.add({
      id: measureId,
      polyline: {
        positions: [fromPoint, toPoint],
        material: Cesium.Color.YELLOW.withAlpha(0.8),
        width: 2,
      },
    });
    this.managedEntityIds.add(measureId);

    return {
      ok: true,
      actionType: 'measure_distance',
      message: `距离: ${Math.round(distance)} 米`,
    };
  }

  private readonly routeStates = new Map<string, { id: string; name: string; distance: number; duration: number }>();

  getRouteStates(): Array<{ id: string; name: string; distance: number; duration: number }> {
    return Array.from(this.routeStates.values());
  }
}

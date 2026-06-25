/**
 * 坐标系转换工具
 *
 * 高德地图使用 GCJ-02（火星坐标系）
 * Cesium 使用 WGS-84（国际标准坐标系）
 * 在中国境内，GCJ-02 相对 WGS-84 有系统性偏移（约100-500米）
 */

// 偏移参数
const A = 6378245.0;
const EE = 0.00669342162296594323;

// 判断是否在中国境内
function isInChina(lng: number, lat: number): boolean {
  return lng >= 72.004 && lng <= 137.8347 && lat >= 0.8293 && lat <= 55.8271;
}

// 计算偏移
function transformLat(lng: number, lat: number): number {
  let ret = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat +
            0.1 * lng * lat + 0.2 * Math.sqrt(Math.abs(lng));
  ret += (20.0 * Math.sin(6.0 * lng * Math.PI) + 20.0 * Math.sin(2.0 * lng * Math.PI)) * 2.0 / 3.0;
  ret += (20.0 * Math.sin(lat * Math.PI) + 40.0 * Math.sin(lat / 3.0 * Math.PI)) * 2.0 / 3.0;
  ret += (160.0 * Math.sin(lat / 12.0 * Math.PI) + 320 * Math.sin(lat * Math.PI / 30.0)) * 2.0 / 3.0;
  return ret;
}

function transformLng(lng: number, lat: number): number {
  let ret = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng +
            0.1 * lng * lat + 0.1 * Math.sqrt(Math.abs(lng));
  ret += (20.0 * Math.sin(6.0 * lng * Math.PI) + 20.0 * Math.sin(2.0 * lng * Math.PI)) * 2.0 / 3.0;
  ret += (20.0 * Math.sin(lng * Math.PI) + 40.0 * Math.sin(lng / 3.0 * Math.PI)) * 2.0 / 3.0;
  ret += (150.0 * Math.sin(lng / 12.0 * Math.PI) + 300.0 * Math.sin(lng / 30.0 * Math.PI)) * 2.0 / 3.0;
  return ret;
}

/**
 * GCJ-02（火星坐标）转 WGS-84（国际标准坐标）
 *
 * @param lng 经度
 * @param lat 纬度
 * @returns [WGS84_lng, WGS84_lat]
 */
export function gcj02ToWgs84(lng: number, lat: number): [number, number] {
  if (!isInChina(lng, lat)) {
    // 在中国境外，不做转换
    return [lng, lat];
  }

  const dLat = transformLat(lng - 105.0, lat - 35.0);
  const dLng = transformLng(lng - 105.0, lat - 35.0);
  const radLat = lat / 180.0 * Math.PI;
  let magic = Math.sin(radLat);
  magic = 1 - EE * magic * magic;
  const sqrtMagic = Math.sqrt(magic);

  const wgsLat = lat - (dLat * 180.0) / (A * sqrtMagic * Math.PI);
  const wgsLng = lng - (dLng * 180.0) / (A / sqrtMagic * Math.cos(radLat) * Math.PI);

  return [wgsLng, wgsLat];
}

/**
 * 批量转换 polyline 坐标
 *
 * @param polyline 高德返回的 polyline，格式 "lng,lat;lng,lat;..."
 * @returns 转换后的 polyline
 */
export function transformPolyline(polyline: string): string {
  return polyline.split(';')
    .map(pair => {
      const [lng, lat] = pair.split(',');
      if (lng && lat) {
        const [wgsLng, wgsLat] = gcj02ToWgs84(parseFloat(lng), parseFloat(lat));
        return `${wgsLng.toFixed(6)},${wgsLat.toFixed(6)}`;
      }
      return '';
    })
    .filter(s => s)
    .join(';');
}

/**
 * 转换单个坐标点
 *
 * @param location 高德返回的坐标，格式 "lng,lat"
 * @returns 转换后的坐标
 */
export function transformLocation(location: string): string {
  const [lng, lat] = location.split(',');
  if (lng && lat) {
    const [wgsLng, wgsLat] = gcj02ToWgs84(parseFloat(lng), parseFloat(lat));
    return `${wgsLng.toFixed(6)},${wgsLat.toFixed(6)}`;
  }
  return location;
}
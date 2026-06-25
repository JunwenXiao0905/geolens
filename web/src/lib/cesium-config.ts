/**
 * Cesium 配置初始化
 *
 *必须在导入 Cesium 模块之前设置 CESIUM_BASE_URL
 * 这个文件应该在任何使用 Cesium 的文件中第一个被导入
 */

// 设置 Cesium 静态资源基础路径
if (typeof window !== 'undefined') {
  const baseUrl = '/cesium';
  console.log('[cesium-config] 设置 CESIUM_BASE_URL:', baseUrl);
  (window as unknown as { CESIUM_BASE_URL?: string }).CESIUM_BASE_URL = baseUrl;

  // 验证设置是否生效
  setTimeout(() => {
    console.log('[cesium-config] 验证 CESIUM_BASE_URL:',
      (window as unknown as { CESIUM_BASE_URL?: string }).CESIUM_BASE_URL);
  }, 100);
}

export {};
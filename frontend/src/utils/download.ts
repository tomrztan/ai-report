/** 浏览器端文件保存工具 */
import type { DownloadResult } from '@/api/http';

/** 触发浏览器下载 Blob */
export function saveBlob(result: DownloadResult): void {
  const url = URL.createObjectURL(result.blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = result.filename;
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  // 延迟释放，避免部分浏览器提前回收
  window.setTimeout(() => URL.revokeObjectURL(url), 2000);
}

/** 下载纯文本（如提示词版本对比导出） */
export function saveTextFile(content: string, filename: string, mime = 'text/plain;charset=utf-8'): void {
  saveBlob({ blob: new Blob([content], { type: mime }), filename, contentType: mime });
}

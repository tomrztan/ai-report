/** 资料上传 store：批量限制 ≤10（LIM-01）、上传进度与解析状态轮询 */
import { create } from 'zustand';
import { BATCH_LIMITS } from '@/types/common';
import { newLocalId } from '@/utils/trace';

export type UploadItemStatus = 'waiting' | 'uploading' | 'uploaded' | 'parsing' | 'parsed' | 'failed';

export interface UploadItem {
  uid: string;
  filename: string;
  size: number;
  fileType: string;
  percent: number;
  status: UploadItemStatus;
  materialId?: string;
  errorMessage?: string;
}

interface UploadState {
  items: UploadItem[];
  /** 目标关联（task_id 或 session_id） */
  taskId?: string;
  sessionId?: string;
  setTarget: (target: { taskId?: string; sessionId?: string }) => void;
  addFiles: (files: File[]) => number;
  updateItem: (uid: string, patch: Partial<UploadItem>) => void;
  removeItem: (uid: string) => void;
  clearItems: () => void;
}

/** 返回实际被接收的数量，超限部分调用方负责提示 */
export const MAX_UPLOAD_FILES = BATCH_LIMITS.MAX_UPLOAD_FILES_PER_BATCH;

export const useUploadStore = create<UploadState>((set) => ({
  items: [],
  taskId: undefined,
  sessionId: undefined,
  setTarget: (target) => set({ taskId: target.taskId, sessionId: target.sessionId }),
  addFiles: (files) => {
    let acceptedCount = 0;
    set((state) => {
      const remain = MAX_UPLOAD_FILES - state.items.length;
      if (remain <= 0) return { items: state.items };
      // 防御性去重：同名且同大小的文件在列时不重复入列（onChange 累计清单等
      // 上游重复触发的兜底；同名不同大小视为不同文件正常入列）
      const existingKeys = new Set(state.items.map((item) => `${item.filename}:${item.size}`));
      const accepted = files
        .filter((file) => !existingKeys.has(`${file.name}:${file.size}`))
        .slice(0, remain)
        .map<UploadItem>((file) => ({
          uid: newLocalId('file'),
          filename: file.name,
          size: file.size,
          fileType: guessFileType(file.name),
          percent: 0,
          status: 'waiting',
        }));
      acceptedCount = accepted.length;
      return { items: [...state.items, ...accepted] };
    });
    return acceptedCount;
  },
  updateItem: (uid, patch) =>
    set((state) => ({
      items: state.items.map((item) => (item.uid === uid ? { ...item, ...patch } : item)),
    })),
  removeItem: (uid) =>
    set((state) => ({ items: state.items.filter((item) => item.uid !== uid) })),
  clearItems: () => set({ items: [] }),
}));

/** 按扩展名粗判文件类型（与契约 file_type 枚举对齐） */
export function guessFileType(filename: string): string {
  const ext = filename.slice(filename.lastIndexOf('.') + 1).toLowerCase();
  if (ext === 'pdf') return 'pdf';
  if (['doc', 'docx', 'rtf', 'odt'].includes(ext)) return 'word';
  if (['xls', 'xlsx', 'csv'].includes(ext)) return 'excel';
  if (['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp'].includes(ext)) return 'image';
  if (['mp3', 'wav', 'm4a', 'aac', 'flac'].includes(ext)) return 'audio';
  if (['mp4', 'mov', 'avi', 'mkv', 'webm'].includes(ext)) return 'video';
  return 'other';
}

/** 解析状态 → 文案 */
export const UPLOAD_STATUS_TEXT: Record<UploadItemStatus, string> = {
  waiting: '待上传',
  uploading: '上传中',
  uploaded: '已上传',
  parsing: '解析中',
  parsed: '已解析',
  failed: '解析失败',
};

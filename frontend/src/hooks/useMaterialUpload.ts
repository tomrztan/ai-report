/**
 * 资料上传 Hook：上传 → 触发解析（DP-01~04）→ 轮询解析状态直至 parsed / failed。
 * 列表状态与单次 ≤10 限制（LIM-01）复用全局 uploadStore，供对话上传面板与
 * 补充填报面板共用。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { message as antdMessage, Modal } from 'antd';
import type { UploadFile } from 'antd';
import { deleteMaterial, getMaterial, parseMaterial, uploadMaterials } from '@/api/material';
import { notifyError } from '@/api/http';
import {
  MAX_UPLOAD_FILES,
  useUploadStore,
  type UploadItemStatus,
} from '@/stores/uploadStore';

const POLL_INTERVAL_MS = 2000;
const POLL_MAX_ATTEMPTS = 30;

export interface UseMaterialUploadOptions {
  /** 目标会话 ID（契约 B1 要求归属；会话未创建时调用方传临时 ID） */
  sessionId: string;
  /** 上传成功（尚未解析）回调 */
  onUploaded?: (materialId: string) => void;
  /** 解析成功回调 */
  onParsed?: (materialId: string, filename: string) => void;
  /** 行移除/清空后回调（调用方同步解除会话上下文挂载；仅对话上传抽屉需要） */
  onRemoved?: (materialId: string) => void;
  /** 行移除/清空时同步删除后端资料（级联删拆分片段、不再解析；默认 false 仅移除本地行） */
  deleteOnRemove?: boolean;
}

export function useMaterialUpload({
  sessionId,
  onUploaded,
  onParsed,
  onRemoved,
  deleteOnRemove = false,
}: UseMaterialUploadOptions) {
  const queryClient = useQueryClient();
  const items = useUploadStore((state) => state.items);
  const addFiles = useUploadStore((state) => state.addFiles);
  const updateItem = useUploadStore((state) => state.updateItem);
  const removeStoreItem = useUploadStore((state) => state.removeItem);
  const clearStoreItems = useUploadStore((state) => state.clearItems);
  const setTarget = useUploadStore((state) => state.setTarget);
  const [uploading, setUploading] = useState(false);
  const timers = useRef<number[]>([]);
  /** 已移除行的 uid：轮询回调命中即放弃（不更新状态、不触发回调） */
  const cancelledUidsRef = useRef(new Set<string>());
  const callbacksRef = useRef({ onUploaded, onParsed, onRemoved, deleteOnRemove });
  callbacksRef.current = { onUploaded, onParsed, onRemoved, deleteOnRemove };

  useEffect(() => {
    setTarget({ sessionId });
  }, [sessionId, setTarget]);

  useEffect(
    () => () => {
      timers.current.forEach((timer) => window.clearTimeout(timer));
      timers.current = [];
    },
    [],
  );

  const count = items.length;
  const limitReached = count >= MAX_UPLOAD_FILES;

  /** 轮询单个资料的解析状态直至 parsed / failed */
  const pollParseStatus = useCallback(
    (materialId: string, uid: string, attempt = 0) => {
      const timer = window.setTimeout(async () => {
        // 行已被移除：放弃本轮状态回写与回调（后端资料由删除接口级联清理）
        if (cancelledUidsRef.current.has(uid)) return;
        try {
          const detail = await getMaterial(materialId);
          const status = detail.processing_status;
          updateItem(uid, { status: status as UploadItemStatus, materialId });
          if (status === 'parsed') {
            // 解析完成即失效「已解析资料」相关缓存：ParsedMaterialPicker /
            // 任务详情关联资料等处立即可见（Tabs 非激活页签保持挂载不重拉，
            // 不主动失效会一直显示上传前的旧列表）
            void queryClient.invalidateQueries({ queryKey: ['chat-parsed-materials'] });
            void queryClient.invalidateQueries({ queryKey: ['materials'] });
            callbacksRef.current.onParsed?.(materialId, detail.filename);
            return;
          }
          if (status === 'failed') {
            updateItem(uid, { status: 'failed', errorMessage: detail.error_message ?? '解析失败' });
            return;
          }
          if (attempt < POLL_MAX_ATTEMPTS) {
            pollParseStatus(materialId, uid, attempt + 1);
          } else {
            updateItem(uid, { status: 'failed', errorMessage: '解析超时，请稍后在资料页查看' });
          }
        } catch (error) {
          updateItem(uid, { status: 'failed', errorMessage: '状态查询失败' });
          notifyError(error);
        }
      }, POLL_INTERVAL_MS);
      timers.current.push(timer);
    },
    [updateItem, queryClient],
  );

  /** 行移除：取消轮询 + 通知调用方解除挂载 + 可选删除后端资料（级联删拆分片段） */
  const removeItem = useCallback((uid: string) => {
    const target = useUploadStore
      .getState()
      .items.find((item) => item.uid === uid);
    cancelledUidsRef.current.add(uid);
    removeStoreItem(uid);
    const materialId = target?.materialId;
    if (!materialId) return;
    callbacksRef.current.onRemoved?.(materialId);
    if (callbacksRef.current.deleteOnRemove) {
      void deleteMaterial(materialId).catch((error: unknown) => notifyError(error));
    }
  }, [removeStoreItem]);

  /** 清空列表：逐行走 removeItem 同款清理（取消轮询/解除挂载/可选删后端） */
  const clearItems = useCallback(() => {
    const current = useUploadStore.getState().items;
    current.forEach((item) => {
      cancelledUidsRef.current.add(item.uid);
      if (!item.materialId) return;
      callbacksRef.current.onRemoved?.(item.materialId);
      if (callbacksRef.current.deleteOnRemove) {
        void deleteMaterial(item.materialId).catch((error: unknown) => notifyError(error));
      }
    });
    clearStoreItems();
  }, [clearStoreItems]);

  /** 上传 → 解析（超限部分拒绝并提示）。
   * 入参兼容两种形态：antd UploadFile[]（取 originFileObj）与原生 File[]
   * （ChatFileUpload 已按 uid 增量去重后直传，2026-10-25） */
  const handleUpload = useCallback(
    async (fileList: Array<UploadFile | File>) => {
      const files = fileList.flatMap((item) => {
        if (item instanceof File) return [item];
        return item.originFileObj ? [item.originFileObj] : [];
      });
      if (files.length === 0) return;
      const state = useUploadStore.getState();
      if (state.items.length + files.length > MAX_UPLOAD_FILES) {
        antdMessage.error(
          `单次最多上传 ${MAX_UPLOAD_FILES} 个文件（LIM-01），当前还可上传 ${MAX_UPLOAD_FILES - state.items.length} 个`,
        );
        return;
      }

      const created = addFiles(files);
      if (created === 0) return;
      const accepted = useUploadStore.getState().items.slice(-created);
      setUploading(true);
      try {
        const result = await uploadMaterials(files, { sessionId }, (percent) => {
          accepted.forEach((item) => updateItem(item.uid, { status: 'uploading', percent }));
        });
        // 按文件名匹配（后端命中同名查重的文件不在 items 中，索引对位不可靠）
        const remoteByName = new Map(result.items.map((remote) => [remote.filename, remote]));
        const dupNames = new Set((result.duplicates ?? []).map((item) => item.filename));
        accepted.forEach((local) => {
          if (dupNames.has(local.filename)) return; // 重名项走下方确认覆盖流程
          const remote = remoteByName.get(local.filename);
          if (!remote) {
            updateItem(local.uid, { status: 'failed', percent: 100, errorMessage: '上传失败' });
            return;
          }
          if (remote.error) {
            updateItem(local.uid, {
              status: 'failed',
              percent: 100,
              materialId: remote.material_id,
              errorMessage: remote.error,
            });
            return;
          }
          updateItem(local.uid, {
            status: 'uploaded',
            percent: 100,
            materialId: remote.material_id,
          });
          callbacksRef.current.onUploaded?.(remote.material_id);
          void parseMaterial(remote.material_id).catch((error: unknown) => {
            notifyError(error);
          });
          pollParseStatus(remote.material_id, local.uid);
        });
        // 同名资料已存在（2026-10-24）：提示确认，确认后覆盖旧解析记录重传
        const dupFiles = files.filter((file) => dupNames.has(file.name));
        if (dupFiles.length > 0) {
          const dupRows = accepted.filter((row) => dupNames.has(row.filename));
          Modal.confirm({
            title: '文档已存在',
            content: `以下文档已存在解析记录：${dupFiles.map((file) => file.name).join('、')}。是否覆盖？（将删除旧记录及其拆分结果后重新上传解析）`,
            okText: '覆盖',
            cancelText: '取消',
            onOk: async () => {
              try {
                const retry = await uploadMaterials(dupFiles, { sessionId, overwrite: true });
                const retryByName = new Map(retry.items.map((remote) => [remote.filename, remote]));
                dupRows.forEach((local) => {
                  const remote = retryByName.get(local.filename);
                  if (!remote || remote.error) {
                    updateItem(local.uid, {
                      status: 'failed',
                      percent: 100,
                      errorMessage: remote?.error ?? '覆盖上传失败',
                    });
                    return;
                  }
                  updateItem(local.uid, {
                    status: 'uploaded',
                    percent: 100,
                    materialId: remote.material_id,
                  });
                  callbacksRef.current.onUploaded?.(remote.material_id);
                  void parseMaterial(remote.material_id).catch((error: unknown) => notifyError(error));
                  pollParseStatus(remote.material_id, local.uid);
                });
              } catch (error) {
                notifyError(error);
                dupRows.forEach((row) =>
                  updateItem(row.uid, { status: 'failed', errorMessage: '覆盖上传失败' }),
                );
              }
            },
            onCancel: () => {
              dupRows.forEach((row) =>
                updateItem(row.uid, {
                  status: 'failed',
                  percent: 100,
                  errorMessage: '同名文档已存在，已取消覆盖',
                }),
              );
            },
          });
        }
      } catch (error) {
        notifyError(error);
        accepted.forEach((item) =>
          updateItem(item.uid, { status: 'failed', errorMessage: '上传失败' }),
        );
      } finally {
        setUploading(false);
      }
    },
    [addFiles, pollParseStatus, sessionId, updateItem],
  );

  return {
    items,
    count,
    uploading,
    limitReached,
    maxFiles: MAX_UPLOAD_FILES,
    handleUpload,
    pollParseStatus,
    removeItem,
    clearItems,
  };
}

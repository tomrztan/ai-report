/**
 * IdSelect —— ID 查询/筛选通用下拉组件（下拉列表框 + 模糊匹配）。
 *
 * 替代「手输 UUID/编号」的文本筛选框，两种模式：
 * - `remote`（默认）：选项经 `loadOptions(keyword)` 远程检索，onSearch 300ms 防抖、
 *   丢弃过期响应（竞态保护），打开下拉时以空关键字预加载；适合大数据量 ID 集
 *   （trace_id / task_id / result_id 等）。
 * - `local`：`options` 一次性传入，本地包含式模糊过滤（大小写不敏感）；适合
 *   小数据量 ID 集（如记忆用户 user_id）。
 *
 * 用法示例：
 * ```tsx
 * <IdSelect
 *   placeholder="按 user_id 筛选"
 *   options={userOptions}                       // local 模式
 *   onChange={(v) => setUserId(v ?? '')}
 * />
 * <IdSelect
 *   placeholder="trace_id 全链路联查"
 *   loadOptions={(kw) => suggestTraceIds(kw)}   // remote 模式
 *   onChange={(v) => setTraceId(v ?? '')}
 * />
 * ```
 */
import { Select } from 'antd';
import type { SelectProps } from 'antd';
import { useEffect, useRef, useState } from 'react';

/** 下拉选项（value 传 ID，label 带业务信息便于人读） */
export interface IdSelectOption {
  value: string;
  label: string;
}

export interface IdSelectProps {
  /** 受控值（undefined = 未选择，allowClear 清空时回传 undefined） */
  value?: string;
  /** 选择/清空回调 */
  onChange?: (value: string | undefined) => void;
  placeholder?: string;
  /** local 模式选项（一次性传入，本地模糊过滤） */
  options?: IdSelectOption[];
  /** remote 模式远程检索函数（keyword → 选项），与 options 二选一 */
  loadOptions?: (keyword: string) => Promise<IdSelectOption[]>;
  /** 宽度（默认 240px） */
  width?: number | string;
  /** 是否禁用 */
  disabled?: boolean;
}

const DEBOUNCE_MS = 300;

/** 包含式模糊匹配（大小写不敏感；keyword 与候选均做去空白规整） */
function fuzzyMatch(keyword: string, text: string): boolean {
  const normKey = keyword.trim().toLowerCase();
  if (!normKey) return true;
  return text.toLowerCase().includes(normKey);
}

export default function IdSelect({
  value,
  onChange,
  placeholder,
  options,
  loadOptions,
  width = 240,
  disabled = false,
}: IdSelectProps) {
  const isRemote = typeof loadOptions === 'function';
  const [innerOptions, setInnerOptions] = useState<IdSelectOption[]>(options ?? []);
  const [loading, setLoading] = useState(false);
  /** 防抖句柄与请求序号（竞态保护：只采纳最后一次检索的结果） */
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    // options 变更时同步候选（remote 模式下作为预加载/回填初始集；远程检索结果会覆盖）
    setInnerOptions(options ?? []);
  }, [options]);

  /** 远程检索（防抖 + 竞态保护） */
  const handleSearch = (keyword: string) => {
    const load = loadOptions;
    if (!load) return; // local 模式交给 filterOption
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(async () => {
      const seq = ++requestSeqRef.current;
      setLoading(true);
      try {
        const fetched = await load(keyword ?? '');
        if (seq === requestSeqRef.current) {
          setInnerOptions(fetched);
        }
      } catch (error) {
        // ID 候选失败静默降级（保留旧选项），不弹全局报错打断筛选
        console.warn('[IdSelect] 候选加载失败', error);
      } finally {
        if (seq === requestSeqRef.current) {
          setLoading(false);
        }
      }
    }, DEBOUNCE_MS);
  };

  const selectProps: SelectProps<string> = {
    showSearch: true,
    allowClear: true,
    disabled,
    loading,
    placeholder: placeholder ?? '选择 ID',
    style: { width },
    value: value || undefined,
    options: innerOptions,
    onChange: (v) => {
      if (onChange) onChange(typeof v === 'string' && v ? v : undefined);
    },
    notFoundContent: loading ? '加载中…' : '无匹配项',
  };
  if (isRemote) {
    // 远程模式：选项完全由服务端返回，本地不过滤
    selectProps.filterOption = false;
    selectProps.onSearch = handleSearch;
    selectProps.onDropdownVisibleChange = (open) => {
      if (open && innerOptions.length === 0) handleSearch('');
    };
  } else {
    // 本地模式：包含式模糊过滤（大小写不敏感）
    selectProps.filterOption = (keyword, option) =>
      fuzzyMatch(String(keyword ?? ''), String(option?.label ?? option?.value ?? ''));
  }
  return <Select<string> {...selectProps} />;
}

/** 列表/详情通用加载、空、错误状态封装（AntD Skeleton / Empty / Result） */
import type { ReactNode } from 'react';
import { Button, Empty, Result, Skeleton } from 'antd';
import type { QueryStatus } from '@tanstack/react-query';

export interface QueryStateProps {
  status: QueryStatus;
  error: unknown;
  /** 是否有数据（用于区分首次加载与刷新） */
  hasData: boolean;
  isEmpty: boolean;
  onRetry?: () => void;
  emptyText?: string;
  emptyExtra?: ReactNode;
  children: ReactNode;
}

/** 从 unknown 提取错误文案 */
function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  if (typeof error === 'string') return error;
  return '数据加载失败，请稍后重试';
}

export default function QueryState({
  status,
  error,
  hasData,
  isEmpty,
  onRetry,
  emptyText = '暂无数据',
  emptyExtra,
  children,
}: QueryStateProps) {
  if (status === 'pending' && !hasData) {
    return (
      <div>
        <Skeleton active paragraph={{ rows: 6 }} />
      </div>
    );
  }

  if (status === 'error' && !hasData) {
    return (
      <Result
        status="error"
        title="加载失败"
        subTitle={errorText(error)}
        extra={
          onRetry ? (
            <Button type="primary" onClick={onRetry}>
              重试
            </Button>
          ) : null
        }
      />
    );
  }

  if (isEmpty) {
    return <Empty description={emptyText} style={{ padding: '32px 0' }}>{emptyExtra}</Empty>;
  }

  return (
    <>
      {status === 'error' ? (
        <Result
          status="warning"
          title="部分数据加载失败"
          subTitle={errorText(error)}
          extra={
            onRetry ? (
              <Button size="small" onClick={onRetry}>
                重试
              </Button>
            ) : null
          }
        />
      ) : null}
      {children}
    </>
  );
}

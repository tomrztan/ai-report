/**
 * 填报来源统计标签组（confidence_details.fill_sources 可视化）：
 * 规则命中 / 历史复用 / AI 抽取 / 待补 各来源命中字段数小 Tag（0 计数项不展示）。
 * 后端未上线（键缺失/结构不符）时渲染 null，零影响。
 */
import { Fragment } from 'react';
import type { ReactNode } from 'react';
import { Tag, Tooltip } from 'antd';
import { HistoryOutlined } from '@ant-design/icons';
import type { AiResult } from '@/types/agent';
import { buildFillSourceTags, buildHistoryTooltip } from '@/utils/fillSources';
import styles from './FillSourceTags.module.css';

export interface FillSourceTagsProps {
  /** 目标填报结果（来源统计取自其 confidence_details.fill_sources） */
  result: AiResult;
}

/** 历史复用 Tooltip 内容：多行文案（来源结果 ID + 填写时间） */
function renderHistoryTip(tip: string): ReactNode {
  const lines = tip.split('\n');
  return (
    <>
      历史复用字段
      {lines.map((line) => (
        <Fragment key={line}>
          <br />
          {line}
        </Fragment>
      ))}
    </>
  );
}

export default function FillSourceTags({ result }: FillSourceTagsProps) {
  const tags = buildFillSourceTags(result);
  if (tags.length === 0) return null;
  const historyTip = buildHistoryTooltip(result);
  return (
    <span className={styles.fillSourceTags}>
      {tags.map((item) => {
        const tag = (
          <Tag
            bordered={false}
            color={item.color}
            icon={item.key === 'history' ? <HistoryOutlined /> : undefined}
            className={styles.fillSourceTag}
          >
            {item.label} {item.count}
          </Tag>
        );
        return item.key === 'history' && historyTip ? (
          <Tooltip key={item.key} title={renderHistoryTip(historyTip)}>
            {tag}
          </Tooltip>
        ) : (
          <Fragment key={item.key}>{tag}</Fragment>
        );
      })}
    </span>
  );
}
